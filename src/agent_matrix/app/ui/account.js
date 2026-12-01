import {
  $, D, LIVE, S, api, drafts, esc, load, openConfirm, toast,
} from "./core.js";
import {
  render,
} from "./frame.js";
import {
  brandIcon,
} from "./onboarding.js";
import {
  aiDialog, cloudSeen,
} from "./settings.js";

const cloudView=()=>(D.settings||{}).cloud||{servers:{},methods:{},usage:{wechat:{},meetings:{}},limits:{}};
function cloudIcon(p,size=26){
  if(p==="apple")return `<span aria-hidden="true" class="cloud-ic apple">${APPLE_LOGO}</span>`;
  const icon=brandIcon(p==="google"?"googleworkspace":p,size);
  if(!CLOUD_ICONS[p]&&icon)return icon;
  return `<span aria-hidden="true" class="cloud-ic"><svg viewBox="0 0 24 24">${CLOUD_ICONS[p]||CLOUD_ICONS.cloud}</svg></span>`;
}
function cloudRegion(c){ const have=Object.keys(c.servers||{}); return have.includes(S.cloudRegion)?S.cloudRegion:have.includes(c.region)?c.region:have[0]||"cn"; }
const APPLE_LOGO='<svg viewBox="0 0 16 20" aria-hidden="true"><path fill="currentColor" d="M13.2 10.6c0-2.4 2-3.5 2.1-3.6-1.1-1.7-2.9-1.9-3.5-1.9-1.5-.2-2.9.9-3.7.9-.8 0-1.9-.9-3.2-.8-1.6 0-3.1.9-4 2.4-1.7 2.9-.4 7.3 1.2 9.7.8 1.2 1.800 2.500 3.100 2.500 1.200 0 1.700-.8 3.200-.8 1.500 0 1.900.8 3.200.8 1.300 0 2.200-1.200 3-2.400.9-1.400 1.300-2.700 1.300-2.800 0 0-2.500-1-2.500-4zM10.800 3.500c.7-.8 1.100-1.900 1-3-1 0-2.100.7-2.800 1.500-.6.700-1.200 1.800-1 2.900 1.100.1 2.100-.6 2.800-1.400z"/></svg>';
function loginMethods(region){
  const c=cloudView(), wait=S.cloudLogin, M=S.cloudMethods||(S.cloudMethods={});
  return (M[region]||[]).filter(m=>m.provider!=="email"&&m.provider!=="password").map(m=>{
    const native=m.provider==="apple"&&window.superlistApple?.available&&m.native&&(m.client_ids||[]).includes(window.superlistApple.bundleID);
    const usable=m.configured&&(m.provider!=="apple"||native||m.browser);
    return usable?{...m,native,busy:!!(wait&&wait.provider===m.provider)}:null;
  }).filter(Boolean);
}
function passwordForm(region){
  if(S.passwordRegion!==region) return `<button type="button" class="lnk quiet" onclick="S.passwordRegion='${region}';render();$('#pw-user')?.focus()">使用专用账号登录</button>`;
  return `<form class="em-form" onsubmit="event.preventDefault();submitPassword(this,'${region}')">
    <label>专用账号<input id="pw-user" name="username" autocomplete="username" required maxlength="254"></label>
    <label>密码<input name="password" type="password" autocomplete="current-password" required maxlength="256"></label>
    <button class="btn pri" type="submit">登录</button><button class="lnk quiet" type="button" onclick="S.passwordRegion=null;render()">取消</button>
    <span role="status" aria-live="polite"></span></form>`;
}
async function submitPassword(form,region){
  const send=form.querySelector('[type="submit"]'),status=form.querySelector('[role="status"]');
  if(send.disabled||!LIVE) return;
  send.disabled=true;status.textContent="正在登录…";
  try{
    await cloudCall({op:"password_login",region,username:form.elements.username.value.trim(),password:form.elements.password.value},40000);
    form.elements.password.value="";S.passwordRegion=null;await load();
  }catch(e){status.textContent=e.message||"登录失败，请重试";send.disabled=false;}
}
function cloudLoginRows(c,inGuide){
  const have=Object.keys(c.servers||{});
  if(!have.length) return `<div class="ai-list"><div class="ai-line">${cloudIcon("cloud")}<span class="ai-line-info" style="cursor:default"><span><b>账号服务尚未开通</b><small>按免费版在本机运行</small></span></span></div></div>`;
  const region=cloudRegion(c), wait=S.cloudLogin;
  const seg=have.length>1?`<div class="vendor-segments cloud-regions" role="group" aria-label="地区">${have.map(r=>`<button aria-pressed="${r===region}" onclick="S.cloudRegion='${r}';render()">${esc((c.regions||{})[r]||r)}</button>`).join("")}</div>`:"";
  const M=S.cloudMethods||(S.cloudMethods={});
  if(LIVE&&!(region in M)) emailOn(region);
  const rows=(M[region]||[]).filter(m=>m.provider!=="email"&&m.provider!=="password").map(m=>{
    const busy=wait&&wait.provider===m.provider, native=m.provider==="apple"&&window.superlistApple?.available&&m.native&&(m.client_ids||[]).includes(window.superlistApple.bundleID);
    const enabled=m.configured&&(m.provider!=="apple"||native||m.browser);
    if(!enabled) return "";   // 没开通的登录方式整行不出现
    const note=busy?(native?"等待 Apple 授权…":"等待浏览器授权…"):native?"使用这台 Mac 的 Apple 账户":"在浏览器中授权";
    return `<div class="ai-line">${cloudIcon(m.provider)}<span class="ai-line-info" style="cursor:default"><span><b>${esc(m.name)}</b><small>${note}</small></span></span>${busy?`<button class="btn" onclick="cloudCancel()">取消</button>`:`<button class="btn ${inGuide?"":"pri"}" ${wait||!enabled?"disabled":""} onclick="${native?`cloudAppleNative('${region}')`:`cloudLogin('${region}','${m.provider}')`}">${m.provider==="apple"?"通过 Apple 登录":"登录"}</button>`}</div>`;}).join("");
  const L=c.legal||{}, legal=L.terms&&L.privacy?`<p class="legal-line">登录即表示你同意<a href="${esc(L.terms)}" target="_blank" rel="noopener">《用户协议》</a>和<a href="${esc(L.privacy)}" target="_blank" rel="noopener">《隐私政策》</a></p>`:"";
  const methodError=S.cloudMethodsError?.[region];
  const methodNotice=methodError?`<div class="ai-line"><span>${esc(methodError)}</span><button class="btn" onclick="delete S.cloudMethods['${region}'];delete S.cloudMethodsError['${region}'];render()">重试</button></div>`:M[region]===null?`<div class="hint">正在读取登录方式…</div>`:"";
  return `${seg}<div class="ai-list">${methodNotice}${rows}${emailRow(region,inGuide)}</div>${legal}${S.cloudLoginUrl?`<p class="hint" style="margin:8px 3px 0">浏览器没有打开？<a href="${esc(S.cloudLoginUrl)}" target="_blank" rel="noopener">点此打开授权页</a></p>`:""}`;
}
/* 邮箱验证码登录：服务器说能发码才出现；填邮箱 → 手动点「获取验证码」（回车不发码，避免补全邮箱时误发；60 秒后可重发）→ 填 6 位码 → 登录 */
function emailOn(region){
  const M=S.cloudMethods||(S.cloudMethods={});
  if(LIVE&&!(region in M)){ M[region]=null; cloudCall({op:"methods",region}).then(r=>{ M[region]=r.methods||[]; if(S.cloudMethodsError)delete S.cloudMethodsError[region]; render(); }).catch(()=>{ M[region]=[]; (S.cloudMethodsError||={})[region]="账号服务暂时无法连接，请稍后重试"; render(); }); }
  return (M[region]||[]).some(m=>m.provider==="email");
}
/* 本机测试环境（服务器声明 test_login）才放行测试账号的输入；正式服务器照常只收邮箱和 6 位码 */
const emailTest=region=>((S.cloudMethods||{})[region]||[]).some(m=>m.provider==="email"&&m.test_login);
const emailLeft=e=>Math.max(0,Math.ceil((((e&&e.until)||0)-Date.now())/1000));
const emailHint=(left,e)=>left?`没收到？看看垃圾邮件，或 ${left} 秒后重发`:`没收到？看看垃圾邮件，或<button class="lnk quiet" ${e&&e.busy?"disabled":""} onclick="cloudEmailCode()">重新发送</button>`;
function emailRow(region,inGuide){
  if(!emailOn(region)) return "";
  const e=S.emailLogin&&S.emailLogin.region===region?S.emailLogin:null, busy=!!S.cloudLogin;
  if(!e) return `<div class="ai-line">${cloudIcon("mail")}<span class="ai-line-info" style="cursor:default"><span><b>邮箱</b><small>用验证码登录</small></span></span><button class="btn ${inGuide?"":"pri"}" ${busy?"disabled":""} onclick="S.emailLogin={region:'${region}'};render();setTimeout(()=>$('#em-addr')?.focus?.(),20)">登录</button></div>`;
  const left=emailLeft(e);
  return `<div class="email-login" role="group" aria-label="邮箱验证码登录">
    <div class="em-row"><input id="em-addr" type="email" data-draft="em-addr" autocomplete="email" placeholder="你的邮箱" aria-label="邮箱" value="${esc(e.addr||"")}"><button id="em-send" class="btn" ${left||e.busy?"disabled":""} onclick="cloudEmailCode()">${left?`${left} 秒后重发`:e.sent?"重新发送":"获取验证码"}</button></div>
    ${e.sent?`<div class="em-row"><input id="em-code" data-draft="em-code" inputmode="numeric" maxlength="6" autocomplete="one-time-code" placeholder="6 位验证码" aria-label="验证码" onkeydown="if(event.key==='Enter')cloudEmailLogin()"><button class="btn pri" ${e.busy?"disabled":""} onclick="cloudEmailLogin()">登录</button></div><div id="em-hint" class="hint" style="margin:2px 2px 0">${emailHint(left,e)}</div>`:""}
    <div class="em-foot"><span class="em-msg${e.bad?" bad":""}" role="status">${esc(e.msg||"")}</span><button class="lnk quiet" onclick="closeEmailForm()">取消</button></div></div>`;
}
function emailTick(){
  clearTimeout(emailTick.t); const e=S.emailLogin, b=$("#em-send"); if(!e) return;
  const left=emailLeft(e);
  if(b&&b.textContent!==undefined){ b.textContent=left?`${left} 秒后重发`:e.sent?"重新发送":"获取验证码"; b.disabled=!!left||!!e.busy; }
  const h=$("#em-hint"); if(h){ const k=left?`t${left}`:"r"; if(h.dataset.k!==k){ h.dataset.k=k; h.innerHTML=emailHint(left,e); } }
  if(left) emailTick.t=setTimeout(emailTick,1000);
}
function clearEmailCode(){
  const field=$("#em-code");
  if(field) field.value="";
  drafts.delete("em-code");
}
function closeEmailForm(){
  clearEmailCode();
  S.emailLogin=null; render();
}
async function cloudEmailCode(){
  const e=S.emailLogin; if(!e||emailLeft(e)||e.busy) return;
  const addr=String($("#em-addr")?.value||"").trim();
  if(!/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(addr)&&!(emailTest(e.region)&&/^[A-Za-z0-9_.-]{1,40}$/.test(addr))){ Object.assign(e,{msg:"邮箱格式不对",bad:true}); render(); return $("#em-addr")?.focus?.(); }
  if(!LIVE){ Object.assign(e,{msg:"演示模式下暂不支持登录",bad:true}); return render(); }
  clearEmailCode();
  Object.assign(e,{busy:true,msg:"正在发送验证码…",bad:false}); render();
  try{ const r=await cloudCall({op:"email_code",region:e.region,email:addr},40000);
    if(S.emailLogin!==e) return;
    clearEmailCode();
    Object.assign(e,{sent:true,addr,until:Date.now()+60000,msg:`验证码已发到 ${addr}，${Math.max(1,Math.round((r.expires_in||300)/60))} 分钟内有效`,bad:false}); }
  catch(err){ Object.assign(e,{msg:err.message||"验证码发送失败，请稍后再试",bad:true}); }
  if(S.emailLogin!==e) return;
  e.busy=false; render(); emailTick(); if(e.sent) setTimeout(()=>$("#em-code")?.focus?.(),20);
}
async function cloudEmailLogin(){
  const e=S.emailLogin; if(!e||e.busy) return;
  if(!e.sent) return;
  if(String($("#em-addr")?.value||"").trim().toLowerCase()!==e.addr.toLowerCase()){
    Object.assign(e,{msg:"邮箱已更改，请为这个邮箱重新获取验证码",bad:true}); render(); return;
  }
  const code=String($("#em-code")?.value||"").trim();
  if(!/^\d{6}$/.test(code)&&!(emailTest(e.region)&&/^\d{4,6}$/.test(code))){ Object.assign(e,{msg:"验证码是 6 位数字",bad:true}); render(); return $("#em-code")?.focus?.(); }
  Object.assign(e,{busy:true,msg:"正在登录…",bad:false}); render();
  try{ await cloudCall({op:"email_login",region:e.region,email:e.addr,code},40000);
    S.emailLogin=null; ["em-addr","em-code"].forEach(k=>drafts.delete(k)); toast("已登录"); await load(); }
  catch(err){ if(S.emailLogin!==e) return; clearEmailCode(); Object.assign(e,{busy:false,msg:err.message||"登录没有成功，请稍后再试",bad:true}); render(); }
}
function cloudOffline(c){ return c.offline?`<div class="cloud-note bad">账号服务暂时连不上，本机功能照常使用。</div>`:c.error?`<div class="cloud-note bad">${esc(c.error)}</div>`:""; }
/* opening an account page asks the account service once a minute at most; the page itself never waits for it */
function cloudFresh(c){
  if(!LIVE||!c.logged_in||Date.now()-(S.cloudAt||0)<60000) return;
  S.cloudAt=Date.now(); setTimeout(()=>cloudCall({op:"refresh"}).then(render).catch(()=>{}),0);
}
function accountPage(){
  const c=cloudView(); cloudFresh(c);
  if(!c.logged_in) return `${c.notice?`<div class="cloud-note">${esc(c.notice)}</div>`:""}<div class="ai-group"><h3>登录</h3>${cloudLoginRows(c)}</div><p class="hint" style="margin:-8px 3px 0">登录后可使用超级清单，本机资料不会自动上传。</p>`;
  const where=[c.provider_name,(c.regions||{})[c.region]].filter(Boolean).join(" · ");
  return `${cloudOffline(c)}<div class="ai-group"><div class="ai-current">${cloudIcon(c.provider)}<b title="${esc(c.label)}">${esc(c.label)}</b><span class="ai-current-state"><span class="ai-dot ${c.offline?"bad":"ok"}"></span>${esc(where)}</span></div></div>
    ${mbOf().account_id?`<div class="ai-group"><h3>账号 ID</h3><div class="ai-list"><div class="ai-line"><span class="ai-line-info" style="cursor:default"><span><b>用于开通会员</b><small class="mb-id">${esc(mbOf().account_id)}</small></span></span><button class="btn" data-cmd="${esc(mbOf().account_id)}" onclick="copyText(this.dataset.cmd,'已复制账号 ID')">复制</button></div></div></div>`:""}
    <div class="ai-group"><h3>手机</h3><div class="ai-list"><div class="ai-line">${cloudIcon("phone")}<span class="ai-line-info" style="cursor:default"><span><b>手机扫码登录</b><small>用手机扫描电脑上的二维码</small></span></span><button class="btn" ${c.offline?"disabled":""} onclick="cloudQr()">显示二维码</button></div></div></div>
    ${S.cloudDeletion?`<p class="vendor-note">${esc(S.cloudDeletion.message)}</p>${S.cloudDeletion.manual_revoke_url?`<a href="https://account.apple.com/" target="_blank" rel="noopener">前往 Apple 账户撤销授权</a>`:""}`:""}<div class="vendor-actions"><button class="btn ghost" onclick="cloudDeleteAccount()">注销账号</button>${c.deletion_at||S.cloudDeletion?.deletion_at?`<button class="btn ghost" onclick="cloudUndoDeletion()">撤销注销</button>`:""}<button class="btn" onclick="cloudLogout()">退出登录</button></div>`;
}
const cloudPct=(u,l)=>l?Math.min(100,Math.round(u*100/l)):0;
function usageLine(name,u,l,extra="",shown=""){
  const pct=l==null?0:cloudPct(u,l), warn=l!=null&&l>0&&u>=l*0.8;
  const val=shown||(l==null?`${u} · 不限`:`${u} / ${l}`);
  return `<div class="ai-line usage-line"><span class="ai-line-info" style="cursor:default"><span><b>${esc(name)}</b><small>${warn?(u>=l?"已用完":"已用 80%"):extra||"&nbsp;"}</small></span></span><span class="usage-meter${warn?" warn":""}" aria-hidden="true"><i style="width:${pct}%"></i></span><span class="usage-val${warn?" warn":""}">${esc(val)}</span></div>`;
}
const mbOf=()=>cloudView().membership||{};
function isWin(){ return !!(cloudView()||{}).windows_edition; }   // Windows 版：不显示会员页、价格、升级入口和「仅 Pro」文案；额度照常生效
const mbMoney=n=>Number.isInteger(n)?String(n):(Math.round(n*10)/10).toFixed(1);
function mbPrices(p){
  if(!p||p.monthly_cny==null||p.yearly_cny==null) return "";
  return `<div class="mb-prices"><div class="mb-price"><b>月付 ¥${mbMoney(p.monthly_cny)}</b><span>按月，随时停</span></div><div class="mb-price rec"><em>推荐</em><b>年付 ¥${mbMoney(p.yearly_cny)}</b><span>约 ¥${mbMoney(p.yearly_cny/12)}/月</span></div></div>`;
}
function mbCompare(){
  const rows=[["接入来源","2 种","不限"],["每月自动收进","30 件","不限"],["AI","不限","不限"],["手机 App","（开发中）","（开发中）"]];
  return `<div class="mb-compare" role="table" aria-label="免费版与 Pro 对比"><div class="mb-row head" role="row"><span></span><span>免费</span><span>Pro</span></div>${rows.map(([n,a,b])=>`<div class="mb-row" role="row"><span>${n}</span><span>${a}</span><span>${b}</span></div>`).join("")}</div>`;
}
function purchaseLabel(){
  const c=cloudView(), plan=mbOf().plan||c.plan;
  return c.logged_in&&plan&&plan!=="free"?(c.trial?"购买 Pro":"续费"):"升级 Pro";
}
function memberPage(){
  const c=cloudView(); cloudFresh(c); const mb=mbOf(), pro=(mb.plan||c.plan)&&(mb.plan||c.plan)!=="free"&&c.logged_in;
  const plan=c.logged_in?(pro?"Pro":"免费版"):"免费版";
  const left=!c.logged_in?"未登录":!pro?"":c.trial&&c.days_left!=null?`试用剩余 ${c.days_left} 天`:c.days_left!=null?`剩余 ${c.days_left} 天`:"长期有效";
  const src=mb.sources||{}, ink=mb.intake||{}, conn=src.connected||[];
  const sources=usageLine("接入来源",(src.detail||[]).length?(src.detail.filter(x=>x.reading).length):conn.length,pro?null:mb.max_sources??2,pro?"按种类计，不限":"按来源种类计，同一来源多个账号算 1 个",pro?`${conn.length} 种 · 不限`:"");
  const intake=usageLine("本月自动收进",ink.used||0,pro?null:ink.limit??30,pro?"不限":"手动新建、合并进已有事项不计",pro?`${ink.used||0} 件 · 不限`:"");
  const det=(src.detail||[]).filter(x=>x.paused!=="wechat_pro_only"), reading=det.filter(x=>x.reading).length, canChoose=!pro&&src.choose_count&&det.filter(x=>x.kind!=="wechat").length>src.choose_count;
  const PAUSED={over_limit:"已暂停 · 超出免费版",wechat_pro_only:"已暂停 · 微信仅 Pro",quota:"已暂停 · 当前额度不支持"};
  const srcRows=det.length?`<div class="ai-group"><h3>已接入的来源</h3><div class="ai-list">${det.map(x=>`<div class="ai-line">${brandIcon(x.kind,26)}<span class="ai-line-info" style="cursor:default"><span><b>${esc(x.name)}</b><small>${x.reading?"正在读取":esc(PAUSED[x.paused]||"已暂停")}</small></span></span><span class="ai-dot ${x.reading?"ok":"bad"}" role="img" aria-label="${x.reading?"正在读取":"已暂停"}"></span></div>`).join("")}</div>${src.default_applied?`<p class="hint" style="margin:6px 2px 0">已先帮你保留最早接入的 ${src.choose_count} 种，可以改。</p>`:""}${canChoose?`<div class="vendor-actions"><button class="btn" onclick="mbPickSources()">选择保留的 ${src.choose_count} 种</button></div>`:""}</div>`:"";
  const pick=src.selection_required?`<div class="ai-line"><span class="ai-line-info" style="cursor:default"><span><b>来源超出免费版</b><small>选择要继续读取的 ${mb.max_sources||2} 种，其余暂停，授权和数据都保留</small></span></span><span class="ai-dot bad"></span><button class="btn pri" onclick="mbPickSources()">选择</button></div>`:"";
  const wx="";   // 「微信仅 Pro」只在微信绑定处标「Pro」，不在会员页单列
  const full=ink.full&&!pro?`<div class="ai-line"><span class="ai-line-info" style="cursor:default"><span><b>本月自动收进已满 ${ink.limit} 件</b><small>已读到的消息会保留，升级后自动补上；手动新建不受限</small></span></span><button class="btn" onclick="S.cloudDlg={kind:'plans'};render()">升级 Pro</button></div>`:"";
  const held=c.selection_required||c.wechat_held?`<div class="ai-line">${brandIcon("wechat",26)}<span class="ai-line-info" style="cursor:default"><span><b>${c.selection_required?"微信会话超出额度":`${c.wechat_held} 个会话暂不读取`}</b><small>选择要保留的会话</small></span></span><span class="ai-dot bad"></span><button class="btn pri" onclick="cloudWechat()">选择</button></div>`:"";
  const waiting=c.meetings_waiting?`<div class="ai-line">${cloudIcon("meeting")}<span class="ai-line-info" style="cursor:default"><span><b>${c.meetings_waiting} 场会议等待额度</b><small>额度恢复后自动整理</small></span></span></div>`:"";
  const cr=c.credits||{}, credits=!c.logged_in?"":cr.limit>0?usageLine("AI 点数",cr.used??0,cr.limit,`余额 ${cr.remaining??0}`):"";
  return `${c.logged_in?cloudOffline(c):""}<div class="ai-group"><h3>当前档位</h3><div class="ai-current">${cloudIcon("member")}<b>${esc(plan)}</b><span class="ai-current-state">${esc(left)}</span><button class="btn pri" onclick="S.cloudDlg={kind:'plans'};render()">${purchaseLabel()}</button></div></div>
    <div class="ai-group"><h3>本月用量</h3><div class="ai-list">${sources}${intake}${credits}${pick}${wx}${full}${held}${waiting}</div></div>
    ${srcRows}
    ${pro?"":`<div class="ai-group"><h3>免费版与 Pro</h3>${mbCompare()}${mbPrices(mb.prices)}</div>`}
    ${!c.logged_in?`<div class="vendor-actions"><button class="btn" onclick="S.setTab='account';render()">登录账号</button></div>`:""}`;
}
function mbPickSources(){
  const mb=mbOf(), conn=(mb.sources?.connected||[]).filter(x=>x.kind!=="wechat");
  S.cloudDlg={kind:"sources",keep:conn.filter(x=>x.allowed).map(x=>x.kind).slice(0,mb.sources?.choose_count||mb.max_sources||2)}; render();
}
function mbToggle(kind){ const d=S.cloudDlg, lim=mbOf().max_sources||2, i=d.keep.indexOf(kind); if(i>=0) d.keep.splice(i,1); else if(d.keep.length<lim) d.keep.push(kind); render(); }
async function mbSaveSources(){
  const d=S.cloudDlg; d.busy=true; render();
  try{ await cloudCall({op:"sources_keep",keep:d.keep}); S.cloudDlg=null; toast("已保存，未选的来源暂停读取，授权和数据都保留"); await load(); }
  catch(e){ d.busy=false; toast(e.message||"保存失败"); render(); }
}
function upgradeDialog(){
  const c=cloudView(), mb=mbOf(), up=mb.upgrade||{}, id=mb.account_id||"";
  const qr=up.qr?`<div class="mb-qr"><img src="${esc(up.qr)}" alt="微信二维码" width="168" height="154"></div>`:"";
  const wid=up.wechat_id?`<p class="mb-wid">微信号 <b>${esc(up.wechat_id)}</b></p>`:"";
  const none=!up.qr&&!up.wechat_id?`<p class="vendor-note">联系方式即将提供。</p>`:"";
  return aiDialog(purchaseLabel(),`${mbCompare()}${mbPrices(mb.prices)}<div class="mb-pay">${qr}<div class="mb-pay-tx"><b>扫码加我微信，付款后开通</b>${wid}${none}<p class="vendor-note" style="margin:6px 0 8px">添加时发送你的账号 ID</p>${id?`<div class="cmd"><code>${esc(id)}</code><button class="btn" data-cmd="${esc(id)}" onclick="copyText(this.dataset.cmd,'已复制账号 ID')">复制账号 ID</button></div>`:""}</div></div>
    <div class="vendor-actions"><button class="btn pri" onclick="closeAiDialog()">知道了</button></div>`);
}
function devicesPage(){
  const c=cloudView(); cloudFresh(c);
  if(!c.logged_in) return `<div class="ai-group"><div class="ai-list"><div class="ai-line">${cloudIcon("desktop")}<span class="ai-line-info" style="cursor:default"><span><b>这台电脑</b><small>登录后可管理账号下的电脑和手机</small></span></span><button class="btn" onclick="S.setTab='account';render()">登录</button></div></div></div>`;
  const list=(c.devices||[]).filter(d=>!d.revoked_at);
  const rows=list.map(d=>{ const me=d.id===c.device_id, sub=[d.kind==="mobile"?"手机":"电脑",me?"这台电脑":d.online?"在线":d.last_seen?`最近在线 ${fmtSeen(d.last_seen)}`:"离线"].join(" · ");
    return `<div class="ai-line">${cloudIcon(d.kind==="mobile"?"phone":"desktop")}<button type="button" class="ai-line-info" onclick="S.cloudDlg={kind:'device',id:'${esc(d.id)}'};render()" aria-label="${esc(d.name)}，管理"><span><b>${esc(d.name)}</b><small>${esc(sub)}</small></span></button><span class="ai-dot ${me||d.online?"ok":""}" role="img" aria-label="${me||d.online?"在线":"离线"}"></span><button class="btn" onclick="S.cloudDlg={kind:'device',id:'${esc(d.id)}'};render()">管理</button></div>`; }).join("");
  return `${cloudOffline(c)}<div class="ai-group"><div class="ai-list">${rows||`<div class="ai-line"><span class="ai-line-info" style="cursor:default"><span><b>暂无设备</b><small>&nbsp;</small></span></span></div>`}<button class="ai-add" ${c.offline?"disabled":""} onclick="cloudQr()"><span>＋</span>添加手机</button></div></div>`;
}
function fmtSeen(iso){ const d=new Date(iso); if(isNaN(d)) return ""; const p=n=>String(n).padStart(2,"0"); return `${p(d.getMonth()+1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`; }
const CLOUD_ICONS={mail:'<rect x="3" y="5.5" width="18" height="13" rx="2"/><path d="M3.5 7l8.5 6 8.5-6"/>',phone:'<rect x="7" y="3" width="10" height="18" rx="2"/><path d="M11 18h2"/>',desktop:'<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M9 20h6M12 16v4"/>',member:'<path d="M12 3l2.6 5.4 5.9.8-4.3 4.1 1 5.8L12 16.3 6.8 19.1l1-5.8L3.5 9.2l5.9-.8z"/>',meeting:'<rect x="3" y="6" width="13" height="12" rx="2"/><path d="M16 10l5-3v10l-5-3"/>',cloud:'<path d="M7 18h10a4 4 0 0 0 .5-8 6 6 0 0 0-11.5 1.5A3.3 3.3 0 0 0 7 18z"/>'};
function cloudDialog(){
  const d=S.cloudDlg, c=cloudView();
  if(d.kind==="plans") return isWin()?"":upgradeDialog();
  if(d.kind==="sources"){ const mb=mbOf(), conn=(mb.sources?.connected||[]).filter(x=>x.kind!=="wechat"), lim=mb.max_sources||2, n=d.keep.length;
    const rows=conn.map(x=>`<label class="wx-pick"><input type="checkbox" ${d.keep.includes(x.kind)?"checked":""} ${n>=lim&&!d.keep.includes(x.kind)?"disabled":""} onchange="mbToggle('${x.kind}')"><span>${brandIcon(x.kind,18)} ${esc(x.name)}</span><small>${x.allowed?"正在读取":"暂停"}</small></label>`).join("");
    return aiDialog("选择继续读取的来源",`<p class="vendor-note">${isWin()?"当前额度最多读取":"免费版最多读取"} ${lim} 种来源。未选的暂停读取，授权和已有数据都保留${isWin()?"":"，升级 Pro 后恢复"}。</p><div class="wx-list">${rows}</div><div class="vendor-actions"><span class="hint" style="margin:0 auto 0 0">已选 ${n} / ${lim}</span><button class="btn" onclick="closeAiDialog()">取消</button><button class="btn pri" ${d.busy||n<1?"disabled":""} onclick="mbSaveSources()">保存</button></div>`); }
  if(d.kind==="device"){ const x=(c.devices||[]).find(v=>v.id===d.id)||{}, me=x.id===c.device_id;
    return aiDialog(x.name||"设备",`<div class="vendor-form"><label class="v-field">名称<input id="cloud-dev-name" data-draft="cloud-dev-${esc(d.id)}" maxlength="80" value="${esc(x.name||"")}"></label>
      <div class="vendor-actions"><button class="lnk quiet" style="color:var(--red)" ${d.busy?"disabled":""} onclick="cloudRemove('${esc(d.id)}',${me})">${me?"让这台电脑下线":"下线"}</button><button class="btn" onclick="closeAiDialog()">取消</button><button class="btn pri" ${d.busy?"disabled":""} onclick="cloudRename('${esc(d.id)}')">保存</button></div></div>`); }
  if(d.kind==="qr"){
    const q=d.q||{}, st=q.status;
    const body=!q.svg?`<p class="vendor-note">${d.error?esc(d.error):"正在生成二维码…"}</p>`
      :st==="scanned"?`<p class="vendor-note">「${esc(q.device_name||"手机")}」请求登录。请确认手机上显示的确认码与下方一致，不是你本人操作请取消。</p><div class="qr-code-confirm">${esc(String(q.confirmation_code||"").replace(/(\d{3})(\d{3})/,"$1 $2"))}</div><div class="vendor-actions"><button class="btn" onclick="cloudQrCancel()">不是我，取消</button><button class="btn pri" ${d.busy?"disabled":""} onclick="cloudQrConfirm()">确认登录</button></div>`
      :st==="confirmed"||st==="consumed"?`<p class="vendor-note">手机已登录。</p><div class="vendor-actions"><button class="btn pri" onclick="closeAiDialog()">完成</button></div>`
      :st==="expired"||st==="cancelled"?`<p class="vendor-note">二维码已${st==="expired"?"过期":"取消"}。</p><div class="vendor-actions"><button class="btn pri" onclick="cloudQr()">重新生成</button></div>`
      :`<div class="qr-box">${q.svg}</div><p class="vendor-note" style="text-align:center">用超级清单手机版扫描，3 分钟内有效</p>`;
    return aiDialog("手机扫码登录",body);
  }
  if(d.kind==="wechat"){ const w=d.w;
    if(!w) return aiDialog("选择保留的微信会话",`<p class="vendor-note">${d.error?esc(d.error):"正在读取…"}</p>`);
    const keep=d.keep, lim=w.limit, n=keep.length;
    const rows=w.chats.map(x=>`<label class="wx-pick"><input type="checkbox" ${keep.includes(x.id)?"checked":""} ${lim!=null&&n>=lim&&!keep.includes(x.id)?"disabled":""} onchange="cloudWxToggle(${esc(JSON.stringify(x.id))})"><span>${esc(x.name)}</span><small>${x.allowed?"正在读取":"暂不读取"}</small></label>`).join("");
    return aiDialog("选择保留的微信会话",`<p class="vendor-note">当前档位最多读取 ${lim==null?"不限":lim} 个会话，未选的不再读取，已有事项不受影响。${w.other?`另有 ${w.other} 个会话在其他电脑上读取，保存后将停止。`:""}</p><div class="wx-list">${rows||`<p class="vendor-note">暂无会话</p>`}</div>
      <div class="vendor-actions"><span class="hint" style="margin:0 auto 0 0">已选 ${n}${lim==null?"":` / ${lim}`}</span><button class="btn" onclick="closeAiDialog()">取消</button><button class="btn pri" ${d.busy?"disabled":""} onclick="cloudWxSave()">保存</button></div>`);
  }
  return "";
}
async function cloudCall(body,ms=20000){
  try{ const r=await api("/api/cloud",body,ms); if(r.switch){ openOwnSpace(); return r; } if(r.cloud&&D.settings) D.settings.cloud=r.cloud; return r; }
  catch(e){ if(e.name==="AbortError"||e instanceof TypeError){ const err=new Error(e.name==="AbortError"?"等待超时，请稍后重试":"连接中断，请检查网络后重试"); err.status=503; throw err; } throw e; }
}
/* 换了一个账号登录：资料跟着账号走，后台重新启动进这个账号自己的空间。等它停下再起来（最多一分钟）后重新载入页面。 */
let switchingSpace=false;
async function openOwnSpace(){
  if(switchingSpace) return; switchingSpace=true; S.switchingSpace=true; render();
  const wait=ms=>new Promise(r=>setTimeout(r,ms)), up=async()=>{ try{ return (await fetch("/api/startup",{cache:"no-store"})).ok; }catch{ return false; } };
  const deadline=Date.now()+60000; let wentDown=false;
  await wait(600);
  while(Date.now()<deadline){
    const ok=await up();
    if(!ok) wentDown=true;
    else if(wentDown||Date.now()>deadline-55000) break;   // back up after the restart (or it never visibly went down)
    await wait(400);
  }
  globalThis.location?.reload?.();
}
async function cloudDeleteAccount(){
  if(!(await openConfirm({title:"注销超级清单账号",body:"冷静期后删除云端账号、设备、权益与中转数据。Apple 授权将撤销。本机事项不会由此删除。",confirmText:"申请注销",danger:true}))) return;
  try{ const r=await cloudCall({op:"account_deletion"}); S.cloudDeletion=r; render(); }catch(e){ toast(e.message||"注销未提交，请稍后重试"); }
}
async function cloudUndoDeletion(){
  try{ const r=await cloudCall({op:"cancel_deletion"}); S.cloudDeletion=null; toast(r.message||"已撤销注销"); render(); }catch(e){ toast(e.message||"操作失败"); }
}
async function cloudAppleNative(region){
  const bridge=window.webkit?.messageHandlers?.superlistApple;
  if(!window.superlistApple?.available||!bridge) return toast("此版本尚未启用原生 Apple 登录，请使用邮箱验证码");
  const attempt={provider:"apple",native:true}; S.cloudLogin=attempt; render();
  try{
    const flow=await cloudCall({op:"apple_native_start",region,client_id:window.superlistApple.bundleID});
    if(S.cloudLogin!==attempt) return;
    const result=await bridge.postMessage({op:"authorize",nonce:flow.nonce,state:flow.state});
    if(S.cloudLogin!==attempt) return;
    if(!result?.ok) throw new Error(result?.cancelled?"已取消 Apple 登录":result?.message||"Apple 授权未完成，请重试");
    if(result.state!==flow.state) throw new Error("Apple 授权与当前请求不匹配");
    await cloudCall({op:"apple_native_complete",state:flow.state,id_token:result.id_token,code:result.code});
    S.cloudLogin=null; toast("已登录"); await load();
  }catch(e){
    if(S.cloudLogin!==attempt) return;
    S.cloudLogin=null; toast(e.message||"Apple 登录未完成");
    try{ await cloudCall({op:"cancel"}); }catch{}
    render();
  }
}
// A native revocation signal only signs this client out; it never deletes business data.
window.addEventListener("superlist-apple-revoked",async()=>{
  if((D?.settings?.cloud||{}).provider!=="apple") return;
  try{ await cloudCall({op:"logout"}); await load(); toast("Apple 授权已撤销，请重新登录"); }catch{ toast("Apple 授权已撤销，请在账号设置退出后重新登录"); }
});
async function cloudLogin(region,provider){
  if(!LIVE) return toast("演示模式下暂不支持登录");
  if(S.cloudLogin) return;
  const attempt={provider}; S.cloudLogin=attempt; render();
  try{ const r=await cloudCall({op:"login",region,provider}); if(S.cloudLogin!==attempt) return; S.cloudLoginUrl=r.url; render(); cloudPoll(); }
  catch(e){ if(S.cloudLogin===attempt){ S.cloudLogin=null; render(); toast(e.message||"登录未开始"); } }
}
async function cloudPoll(){
  clearTimeout(cloudPoll.t); const attempt=S.cloudLogin; if(!attempt) return;
  try{ const r=await cloudCall({op:"poll"}); if(S.cloudLogin!==attempt) return;
    if(r.state==="done"){ S.cloudLogin=null; S.cloudLoginUrl=""; toast("已登录"); await load(); return; }
    if(r.state==="expired"){ S.cloudLogin=null; S.cloudLoginUrl=""; toast("授权已过期，请重新登录"); render(); return; } }
  catch(e){ if(S.cloudLogin!==attempt) return; if(e.status!==503){ S.cloudLogin=null; S.cloudLoginUrl=""; toast(e.message||"登录未完成"); render(); return; } }
  cloudPoll.t=setTimeout(cloudPoll,2000);
}
async function cloudCancel(){ clearTimeout(cloudPoll.t); S.cloudLogin=null; S.cloudLoginUrl=""; render(); try{ await cloudCall({op:"cancel"}); }catch(e){} }
async function cloudLogout(){
  if(!(await openConfirm({title:"退出登录",body:"退出后返回登录页，暂停新的业务处理。本机资料保留。",confirmText:"退出登录"}))) return;
  try{ await cloudCall({op:"logout"}); toast("已退出登录"); await load(); }catch(e){ toast(e.message||"退出失败"); }
}
async function cloudRename(id){
  const d=S.cloudDlg, name=$("#cloud-dev-name").value.trim(); if(!name) return $("#cloud-dev-name").focus();
  d.busy=true; render();
  try{ await cloudCall({op:"rename",id,name}); drafts.delete("cloud-dev-"+id); S.cloudDlg=null; toast("已保存"); await load(); }catch(e){ d.busy=false; toast(e.message||"保存失败"); render(); }
}
async function cloudRemove(id,me){
  if(!(await openConfirm({title:me?"让这台电脑下线":"让设备下线",body:me?"这台电脑将退出登录，本机数据不受影响。":"该设备将退出登录，需要重新登录才能使用。",confirmText:"下线",danger:true}))) return;
  try{ await cloudCall({op:"remove",id}); S.cloudDlg=null; toast("已下线"); await load(); }catch(e){ toast(e.message||"操作失败"); }
}
async function cloudQr(){
  if(!LIVE) return toast("演示模式下暂不支持");
  clearTimeout(cloudQrPoll.t); S.cloudDlg={kind:"qr"}; render();
  try{ const r=await cloudCall({op:"qr"}); if(S.cloudDlg?.kind!=="qr") return; S.cloudDlg.q=r; render(); cloudQrPoll.t=setTimeout(cloudQrPoll,3000); }
  catch(e){ if(S.cloudDlg) S.cloudDlg.error=e.message||"二维码生成失败"; render(); }
}
async function cloudQrPoll(){
  const d=S.cloudDlg; if(d?.kind!=="qr"||!d.q?.id) return;
  try{ const r=await cloudCall({op:"qr_status",id:d.q.id}); if(S.cloudDlg!==d) return; d.q={...d.q,...r}; render();
    if(["confirmed","consumed","expired","cancelled"].includes(r.status)){ if(r.status!=="expired"&&r.status!=="cancelled") load(); if(r.status!=="confirmed") return; } }
  catch(e){}
  cloudQrPoll.t=setTimeout(cloudQrPoll,3000);
}
async function cloudQrConfirm(){
  const d=S.cloudDlg; d.busy=true; render();
  try{ const r=await cloudCall({op:"qr_confirm",id:d.q.id,code:d.q.confirmation_code}); d.q={...d.q,...r}; }catch(e){ toast(e.message||"确认失败"); }
  d.busy=false; render();
}
async function cloudQrCancel(){
  const d=S.cloudDlg; clearTimeout(cloudQrPoll.t);
  try{ if(d?.q?.id) await cloudCall({op:"qr_cancel",id:d.q.id}); }catch(e){}
  S.cloudDlg=null; render();
}
async function cloudWechat(){
  S.cloudDlg={kind:"wechat"}; render();
  if(!LIVE){ S.cloudDlg.error="演示模式下暂不支持"; return render(); }
  try{ const w=await cloudCall({op:"wechat"}); if(S.cloudDlg?.kind!=="wechat") return; S.cloudDlg.w=w; S.cloudDlg.keep=w.chats.filter(x=>x.allowed).map(x=>x.id).slice(0,w.limit??undefined); render(); }
  catch(e){ S.cloudDlg.error=e.message||"读取失败"; render(); }
}
function cloudWxToggle(id){ const d=S.cloudDlg, i=d.keep.indexOf(id); if(i>=0) d.keep.splice(i,1); else if(d.w.limit==null||d.keep.length<d.w.limit) d.keep.push(id); render(); }
async function cloudWxSave(){
  const d=S.cloudDlg; d.busy=true; render();
  try{ await cloudCall({op:"wechat_keep",keep:d.keep}); S.cloudDlg=null; cloudSeen("xx.wxHeldSeen",""); toast("已保存，未选的会话不再读取"); await load(); }
  catch(e){ d.busy=false; toast(e.message||"保存失败"); render(); }
}
/* 微信会话超出额度：弹出一次让用户自己挑，之后在顶部留一条提示 */
function quotaCard(){
  const c=cloudView(), mb=mbOf(), ink=mb.intake||{};
  if(isWin()){
    if(mb.sources?.selection_required) return `<div class="sum bad quota-card"><div><b>当前额度不支持更多来源</b><br><span>选择要继续读取的 ${mb.max_sources||2} 种，其余暂停，授权和数据都保留。</span></div><button class="btn pri" onclick="mbPickSources()">选择</button></div>`;
    const stopped=(mb.sources?.detail||[]).filter(x=>x.paused);
    if(stopped.length) return `<div class="cloud-note" role="status"><span>${stopped.map(x=>esc(x.name)).join("、")} 当前额度不支持，已暂停读取</span></div>`;
    if(ink.full) return `<div class="cloud-note" role="status"><span>本月自动收进已满 ${ink.limit} 件，已读到的消息会保留，下个月自动补上</span></div>`;
    return "";
  }
  if(mb.sources?.selection_required) return `<div class="sum bad quota-card"><div><b>来源超出免费版</b><br><span>选择要继续读取的 ${mb.max_sources||2} 种，其余暂停，授权和数据都保留。</span></div><button class="btn pri" onclick="mbPickSources()">选择</button></div>`;
  const paused=(mb.sources?.detail||[]).filter(x=>x.paused==="over_limit");
  if(mb.plan==="free"&&paused.length) return `<div class="cloud-note" role="status"><span>${paused.map(x=>esc(x.name)).join("、")} 因免费版来源上限已暂停读取</span><button class="lnk quiet" onclick="S.setTab='member';go('sys')">去选择</button></div>`;
  if(mb.plan==="free"&&ink.full) return `<div class="cloud-note" role="status"><span>本月自动收进已满 ${ink.limit} 件，升级 Pro 继续；已读到的消息会在升级后自动补上</span><button class="lnk quiet" onclick="S.cloudDlg={kind:'plans'};render()">升级 Pro</button></div>`;
  if(!(c.selection_required||c.wechat_held)) return "";
  const key=`${c.selection_required?"s":""}${c.wechat_held}`;
  if(LIVE&&!S.cloudDlg&&!S.ob&&cloudSeen("xx.wxHeldSeen")!==key){ cloudSeen("xx.wxHeldSeen",key); setTimeout(cloudWechat,0); }
  return `<div class="sum bad quota-card"><div><b>${c.selection_required?"微信会话超出额度":`${c.wechat_held} 个微信会话超出额度，暂不读取`}</b><br><span>选择要保留的会话，未选的不再读取。</span></div><button class="btn pri" onclick="cloudWechat()">选择</button></div>`;
}

export {
  APPLE_LOGO, accountPage, cloudCall, cloudDialog, cloudIcon, cloudQrPoll, cloudRegion, cloudView, openOwnSpace,
  devicesPage, emailOn, emailRow, isWin, loginMethods, mbOf, memberPage, passwordForm, quotaCard,
};

// Entry points used by inline controls and the native window.
export const accountActions = {
  closeEmailForm, cloudAppleNative, cloudCancel, cloudDeleteAccount, cloudEmailCode,
  cloudEmailLogin, cloudLogin, cloudLogout, cloudQr, cloudQrCancel, cloudQrConfirm, cloudRegion,
  cloudRemove, cloudRename, cloudUndoDeletion, cloudWechat, cloudWxSave, cloudWxToggle,
  mbPickSources, mbSaveSources, mbToggle, submitPassword,
};
