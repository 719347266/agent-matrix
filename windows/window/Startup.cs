using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed partial class XinxiangWindow
{
    private readonly string dataRoot = Environment.GetEnvironmentVariable("XINXIANG_HOME") ??
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Xinxiang");
    private readonly string runtime = Directory.GetParent(AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\')).FullName;
    private readonly JavaScriptSerializer json = new JavaScriptSerializer();
    private readonly Dictionary<string,long> marks = new Dictionary<string,long>();
    private readonly string[] steps = {"检查运行组件","启动后台","读取数据","打开超级清单"};
    private readonly Timer clock = new Timer { Interval = 100 };
    private WebView2 splash;
    private Label statusLabel;
    private Panel native;
    private FlowLayoutPanel actions;
    private Process client;
    private string receipt, failure, reason, report, detail;
    private string[] log = new string[0];
    private bool useStartup, productInitialized, waitingForPage, localVisible, repairing;
    private int step;
    private long begin, failedAt;
    private static long Now { get { return DateTimeOffset.UtcNow.ToUnixTimeMilliseconds(); } }
    private string Logs { get { return Path.Combine(dataRoot,"logs"); } }

    private void InstallStartup()
    {
        useStartup = true;
        BackColor = Color.FromArgb(245,248,253);
        native = new Panel { Dock=DockStyle.Fill, BackColor=BackColor };
        var card = new FlowLayoutPanel { FlowDirection=FlowDirection.TopDown, WrapContents=false,
            AutoSize=true, Padding=new Padding(22), BackColor=Color.White };
        using (var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("face.png"))
        using (var original=Image.FromStream(stream))
            card.Controls.Add(new PictureBox { Image=new Bitmap(original), Size=new Size(52,52), SizeMode=PictureBoxSizeMode.Zoom });
        statusLabel = new Label { AutoSize=true, MaximumSize=new Size(400,0), Font=new Font("Microsoft YaHei UI",13),
            ForeColor=Color.FromArgb(31,65,103), Text="超级清单\n正在检查运行组件…" };
        card.Controls.Add(statusLabel);
        actions = new FlowLayoutPanel { AutoSize=true, MaximumSize=new Size(410,0), Visible=false };
        string[] labels={"重试","自动修复","复制诊断信息","打开日志文件夹","发邮件反馈"};
        string[] ops={"retry","repair","copy","logs","mail"};
        for (int i=0;i<labels.Length;i++) {
            var op=ops[i]; var button=new Button {Text=labels[i], AutoSize=true};
            button.Click+=(s,e)=>Act(op); actions.Controls.Add(button);
        }
        card.Controls.Add(actions); native.Controls.Add(card);
        Action center=()=>card.Location=new Point(Math.Max(0,(native.Width-card.Width)/2),Math.Max(0,(native.Height-card.Height)/2));
        native.Resize+=(s,e)=>center(); card.SizeChanged+=(s,e)=>center();
        splash=new WebView2 {Dock=DockStyle.Fill};
        Controls.Add(splash); Controls.Add(native); native.BringToFront();
        Shown+=(s,e)=>{ BeginAttempt(false); };
        clock.Tick+=(s,e)=>Poll();
        FormClosed+=(s,e)=>{clock.Stop(); CancelAttempt(); clock.Dispose(); client?.Dispose();};
    }

    private async Task StartLocalPage(CoreWebView2Environment env)
    {
        await splash.EnsureCoreWebView2Async(env);
        if (IsDisposed) return;
        var web=splash.CoreWebView2;
        web.Settings.AreHostObjectsAllowed=false;
        web.Settings.IsStatusBarEnabled=false;
        web.Settings.AreDefaultContextMenusEnabled=false;
        const string local="https://startup.hyperlist.invalid/";
        web.NavigationStarting+=(s,e)=>{ if(e.Uri!=local) e.Cancel=true; };
        web.NewWindowRequested+=(s,e)=>e.Handled=true;
        web.WebMessageReceived+=(s,e)=>{
            if(e.Source!=local) return;
            var op=e.TryGetWebMessageAsString();
            if(op=="visible") {localVisible=true; splash.BringToFront(); if(!marks.ContainsKey("splash")) {marks["splash"]=Now; SaveResult();} Draw();}
            else Act(op);
        };
        var assembly=Assembly.GetExecutingAssembly();
        using(var page=new StreamReader(assembly.GetManifestResourceStream("startup.html")))
        using(var face=assembly.GetManifestResourceStream("face.png"))
        using(var bytes=new MemoryStream()) {
            face.CopyTo(bytes);
            byte[] html=Encoding.UTF8.GetBytes(page.ReadToEnd().Replace("__FACE__",Convert.ToBase64String(bytes.ToArray())));
            // A stable local origin for both navigation and its message bridge. No DNS or listener.
            web.AddWebResourceRequestedFilter(local,CoreWebView2WebResourceContext.Document);
            web.WebResourceRequested+=(s,e)=>{
                if(e.Request.Uri==local)
                    e.Response=env.CreateWebResourceResponse(new MemoryStream(html,false),200,"OK","Content-Type: text/html; charset=utf-8\r\nCache-Control: no-store");
            };
            web.Navigate(local);
        }
    }

    private void CancelAttempt()
    {
        if(receipt==null || step>=2) return;  // the working listener and tray survive closing the window
        try {File.WriteAllText(Path.ChangeExtension(receipt,".cancel"),"");} catch(IOException){} catch(UnauthorizedAccessException){}
    }

    private void BeginAttempt(bool repair)
    {
        CancelAttempt();
        client?.Dispose(); client=null;
        long started = receipt==null ? new DateTimeOffset(Process.GetCurrentProcess().StartTime).ToUnixTimeMilliseconds() : Now;
        marks.Clear(); begin=started; marks["window"]=Now; failure=reason=detail=null; failedAt=0; step=0; log=new string[0];
        waitingForPage=false; start=null; repairing=repair; actions.Visible=false;
        if(localVisible) splash.BringToFront(); else native.BringToFront();
        try {
            var id=Guid.NewGuid().ToString("N");
            var dir=Path.Combine(Logs,"startup"); Directory.CreateDirectory(dir);
            receipt=Path.Combine(dir,id+".jsonl");
            var info=new ProcessStartInfo(Path.Combine(runtime,"pythonw.exe"),"-I -X utf8 -m agent_matrix.winclient --startup-id "+id+(repair?" --repair":"")) {
                UseShellExecute=false, CreateNoWindow=true, WorkingDirectory=runtime };
            client=Process.Start(info); clock.Start(); Draw();
        } catch(UnauthorizedAccessException) { Fail("storage"); }
          catch(IOException) { Fail("storage"); }
          catch(Exception) { Fail("components"); }
    }

    // Share the file with the worker. Ignore an unfinished trailing journal entry.
    private Dictionary<string,object> Read(string path)
    {
        using(var f=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete))
        using(var reader=new StreamReader(f)) {
            var content=reader.ReadToEnd();
            if(path.EndsWith(".jsonl")) {
                var last=content.LastIndexOf('\n');
                if(last<0) return null;
                var previous=last==0?-1:content.LastIndexOf('\n',last-1);
                content=content.Substring(previous+1,last-previous-1);
            }
            return json.Deserialize<Dictionary<string,object>>(content);
        }
    }

    private void Poll()
    {
        if(failure!=null || step==4) return;
        try {
            if(File.Exists(receipt)) {
                var r=Read(receipt);
                if(r==null) return;
                foreach(var kv in (Dictionary<string,object>)r["times"]) marks[kv.Key]=Convert.ToInt64(kv.Value);
                step=Math.Max(step,Convert.ToInt32(r["step"]));
                object value;
                if(r.TryGetValue("failure",out value)) {
                    if(r.ContainsKey("log")) {
                        var safe=new List<string>();
                        foreach(var line in (System.Collections.IEnumerable)r["log"]) safe.Add(Convert.ToString(line));
                        log=safe.ToArray();
                    }
                    if(r.ContainsKey("port")) detail="本机端口 "+Convert.ToString(r["port"]);
                    if(r.ContainsKey("exit_code") && r["exit_code"]!=null) detail+="，退出码 "+Convert.ToString(r["exit_code"]);
                    Fail(Convert.ToString(value));return;
                }
                if(step>=2 && start==null) {
                    int port=Convert.ToInt32(r["port"]);
                    if(port<1 || port>65535) {Fail("start");return;}
                    start=new Uri("http://127.0.0.1:"+port+"/?window=windows&startup=1");
                    NavigateWhenReady();
                }
            }
            if(step<2 && client!=null && client.HasExited) {
                // A final atomic receipt may have landed between the read and process exit.
                if(File.Exists(receipt)){
                    var final=Read(receipt);
                    if(final!=null && (final.ContainsKey("failure") || Convert.ToInt32(final["step"])>=2)) return;
                }
                Fail(step==0?"components":"exit");return;
            }
            if(Now-begin>95000 || (marks.ContainsKey("navigate") && Now-marks["navigate"]>35000)) Fail("timeout");
            else Draw();
        } catch(FileNotFoundException) {} catch(IOException) {} catch(UnauthorizedAccessException) {Fail("storage");}
          catch(ArgumentException) {Fail("start");} catch(InvalidOperationException) {Fail("start");}
    }

    private void NavigateWhenReady()
    {
        if(start==null || !productInitialized || waitingForPage || failure!=null) return;
        waitingForPage=true; marks["navigate"]=Now; view.CoreWebView2.Navigate(start.AbsoluteUri);
    }
    private void DataLoaded()
    {
        if(!waitingForPage || failure!=null) return;
        step=3; marks["data"]=Now; view.BringToFront();
    }
    private void PageReady()
    {
        if(step!=3 || failure!=null) return;
        step=4; marks["ready"]=Now; waitingForPage=false; clock.Stop();
        SaveResult(); view.BringToFront(); view.Focus();
        if(splash!=null){splash.Dispose(); splash=null;} native.Dispose();
        try{File.Delete(receipt);}catch(IOException){}catch(UnauthorizedAccessException){}
    }

    private void Draw()
    {
        statusLabel.Text="超级清单\n"+(reason??steps[Math.Min(step,3)]+"…");
        if(!localVisible || splash==null || splash.IsDisposed) return;
        long[] ends=Array.ConvertAll(new[]{"checked","service","data","ready"},key=>marks.ContainsKey(key)?marks[key]:0L);
        // The fix for this failure comes first on the page (e.g. open the data folder), then the usual buttons.
        object[] fixes=failure=="storage"?new object[]{new{op="data",label="打开数据文件夹"},new{op="retry",label="已处理，重试"}}:new object[0];
        splash.CoreWebView2.PostWebMessageAsJson(json.Serialize(new {step,begin,ends,error=reason,at=failedAt,actions=fixes}));
    }
    private void ShowNativeFailure()
    {
        localVisible=false; native.BringToFront(); Fail("webview");
    }
    private void Fail(string code)
    {
        if(failure!=null) return;
        clock.Stop(); waitingForPage=false; failedAt=Now; failure=code;
        switch(code) {
            case "components": reason=repairing?"修复后仍缺少运行组件，请重新下载安装包覆盖安装。":"运行组件缺失或损坏，请点击自动修复。";break;
            case "port": reason="本机端口已被其他程序占用。请关闭占用程序后重试。";break;
            case "exit": reason="后台刚启动就退出了。请重试，若再次退出可复制诊断信息。";break;
            case "timeout": reason="等待"+steps[Math.Min(step,3)]+"超时，请重试。";break;
            case "read": reason="未能读取本机数据，请重试。";break;
            case "webview": reason="窗口组件无法启动，请修复 Microsoft Edge WebView2 Runtime 后重试。";break;
            case "storage": reason="超级清单读写不了自己的数据文件夹（"+dataRoot+"）：多半是这个文件夹被设成了只读，或被杀毒软件拦住了。请打开文件夹检查，或在杀毒软件里放行超级清单，然后点「已处理，重试」。";break;
            default: reason="后台未能启动，请重试或运行自动修复。";break;
        }
        if(localVisible && splash!=null) splash.BringToFront();else native.BringToFront();
        actions.Visible=true;Draw();SaveResult();
    }
    private void SaveResult()
    {
        string version="未知";
        try {version=Convert.ToString(Read(Path.Combine(Directory.GetParent(runtime).FullName,"BUILD.json"))["version"]);}catch(Exception){}
        report="超级清单 Windows "+version+"\r\n步骤："+steps[Math.Min(step,3)]+"\r\n结果："+(reason??"已打开")+" "+detail+
            "\r\n已用："+((failedAt!=0?failedAt:Now)-begin)+" ms\r\n日志末尾："+(log.Length==0?"无可分享的错误分类":string.Join("，",log));
        try {
            Directory.CreateDirectory(Logs);
            File.WriteAllText(Path.Combine(Logs,"startup-last.json"),json.Serialize(new {version,step,begin,marks,failure,reason}));
            if(failure!=null) File.WriteAllText(Path.Combine(Logs,"startup-failure.txt"),report,Encoding.UTF8);
        }catch(IOException){}catch(UnauthorizedAccessException){}
    }
    private void OpenSystem(string action, string destination)
    {
        Process.Start(new ProcessStartInfo(destination) {UseShellExecute=true});
        // Record the OS handoff alone. A mail draft can include diagnostics.
        try {File.AppendAllText(Path.Combine(Logs,"startup-actions.log"), action+Environment.NewLine);}
        catch(IOException){} catch(UnauthorizedAccessException){}
    }
    private void Act(string op)
    {
        if(failure==null) return;
        try {
            if(op=="copy") Clipboard.SetText(report);
            else if(op=="logs") OpenSystem("logs", Logs);
            else if(op=="data") OpenSystem("data", dataRoot);
            else if(op=="mail") OpenSystem("mail","mailto:ppt1748@gmail.com?subject="+Uri.EscapeDataString("超级清单 Windows 启动反馈")+"&body="+Uri.EscapeDataString(report+"\r\n\r\n"));
            else if(op=="retry" || op=="repair"){
                if(failure=="webview"){
                    if(op=="repair"){
                        OpenLink("https://developer.microsoft.com/microsoft-edge/webview2/");
                        statusLabel.Text="请在微软页面安装或修复 WebView2 Runtime，完成后点重试。";
                    } else { Process.Start(Application.ExecutablePath); Close(); }
                }
                else BeginAttempt(op=="repair");
            }
        }catch(Exception) {statusLabel.Text="系统未能打开此操作，可在日志文件夹查看启动诊断。";native.BringToFront();}
    }
}
