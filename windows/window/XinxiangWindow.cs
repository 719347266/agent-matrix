using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed partial class XinxiangWindow : Form
{
    private Uri start;
    private readonly WebView2 view = new WebView2 { Dock = DockStyle.Fill };

    [DllImport("user32.dll")]
    private static extern bool SetProcessDpiAwarenessContext(IntPtr context);

    [DllImport("dwmapi.dll")]
    private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int value, int size);

    [STAThread]
    private static int Main(string[] args)
    {
        Uri uri = null;
        if (args.Length != 0 && (args.Length != 1 || !Uri.TryCreate(args[0], UriKind.Absolute, out uri) ||
            uri.Scheme != "http" || uri.Host != "127.0.0.1" || uri.AbsolutePath != "/" || uri.UserInfo != "")) return 1;
        try { SetProcessDpiAwarenessContext(new IntPtr(-4)); } catch (EntryPointNotFoundException) { }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        using (var window = new XinxiangWindow(uri)) Application.Run(window);
        return 0;
    }

    private XinxiangWindow(Uri uri)
    {
        start = uri;
        Text = "超级清单";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        StartPosition = FormStartPosition.CenterScreen;
        var area = Screen.FromPoint(Cursor.Position).WorkingArea.Size;
        Size = new Size(Math.Min(1320, area.Width), Math.Min(880, area.Height));
        if (Width == area.Width || Height == area.Height) WindowState = FormWindowState.Maximized;
        Controls.Add(view);
        if (uri == null) InstallStartup();
        Shown += async (sender, args) =>
        {
            try
            {
                var data = Environment.GetEnvironmentVariable("XINXIANG_HOME") ??
                    Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Xinxiang");
                var environment = await CoreWebView2Environment.CreateAsync(null, Path.Combine(data, "WebView2"));
                if (IsDisposed) return;
                if (useStartup) await StartLocalPage(environment);
                await view.EnsureCoreWebView2Async(environment);
                if (IsDisposed) return;
                var web = view.CoreWebView2;
                web.Settings.IsStatusBarEnabled = false;
                web.Settings.AreHostObjectsAllowed = false;
                web.NavigationStarting += (s, e) =>
                {
                    if (IsAppPage(e.Uri)) return;
                    e.Cancel = true;
                    if (e.IsUserInitiated) OpenLink(e.Uri);
                };
                web.NewWindowRequested += (s, e) => { e.Handled = true; if (e.IsUserInitiated) OpenLink(e.Uri); };
                web.WebMessageReceived += (s, e) =>
                {
                    if (!IsAppPage(e.Source)) return;
                    var value = e.WebMessageAsJson;
                    if (useStartup && waitingForPage)
                    {
                        if (value == "\"startup-request\"") { marks["stateRequest"]=Now; return; }
                        if (value == "\"startup-response\"") { marks["stateResponse"]=Now; return; }
                        if (value == "\"startup-error\"") { Fail("read"); return; }
                        if (value == "\"startup-data\"") { DataLoaded(); return; }
                        if (value == "\"startup-ready\"") { PageReady(); return; }
                    }
                    if (Regex.IsMatch(value, @"^""#[0-9a-fA-F]{6}""$"))
                        SetCaption(ColorTranslator.FromHtml(value.Substring(1, 7)));
                };
                web.NavigationCompleted += (s,e) => { if (waitingForPage && !e.IsSuccess) Fail("read"); };
                productInitialized = true;
                if (useStartup) NavigateWhenReady(); else web.Navigate(start.AbsoluteUri);
            }
            catch (Exception e)
            {
                if (IsDisposed) return;
                Trace.TraceWarning("Window could not start: " + e.Message);
                if (useStartup) { ShowNativeFailure(); return; }
                // A machine without the WebView2 runtime can still use the local application.
                OpenLink(new UriBuilder(start) { Query = "" }.Uri.AbsoluteUri);
                Close();
            }
        };
    }

    private bool IsAppPage(string address)
    {
        Uri uri;
        return start != null && Uri.TryCreate(address, UriKind.Absolute, out uri) && uri.Scheme == start.Scheme &&
            uri.Host == start.Host && uri.Port == start.Port && uri.AbsolutePath == "/" && uri.UserInfo == "";
    }

    private static void OpenLink(string address)
    {
        Uri uri;
        if (!Uri.TryCreate(address, UriKind.Absolute, out uri) || (uri.Scheme != "https" && uri.Scheme != "http")) return;
        try { Process.Start(new ProcessStartInfo(uri.AbsoluteUri) { UseShellExecute = true }); }
        catch (System.ComponentModel.Win32Exception e) { Trace.TraceWarning(e.Message); }
    }

    private void SetCaption(Color color)
    {
        bool highContrast = SystemInformation.HighContrast;
        bool lightText = color.GetBrightness() < 0.45;
        int dark = !highContrast && lightText ? 1 : 0;
        int background = highContrast ? -1 : ColorTranslator.ToWin32(color);
        int foreground = highContrast ? -1 : ColorTranslator.ToWin32(lightText ? Color.White : Color.Black);
        DwmSetWindowAttribute(Handle, 20, ref dark, 4);        // immersive dark mode
        DwmSetWindowAttribute(Handle, 35, ref background, 4);  // caption and caption controls, Windows 11+
        DwmSetWindowAttribute(Handle, 36, ref foreground, 4);
    }
}
