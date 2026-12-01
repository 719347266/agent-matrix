/* 开发者账号的密码登录：只在开发版里有。
   打包时 tools/protect.py 删掉这个文件（和 devlogin.py），并检查安装包里没有这段文字和接口调用。
   登录页在开发版打开了开关时才按需加载它；它只用页面的全局函数（S、render、load、api、$），不引入其它模块。 */
(()=>{
  const g=globalThis;
  const STYLE=`.dev-login{display:grid;grid-template-columns:auto minmax(0,1fr);align-items:center;gap:8px 10px;border:1px solid var(--line);border-radius:12px;background:var(--sheet);padding:14px}
.dev-login label{font-size:13.5px;color:var(--ink2);white-space:nowrap}
.dev-login input{width:100%;min-width:0;height:32px;box-sizing:border-box;border:1px solid var(--line);border-radius:8px;background:var(--sheet);color:var(--ink);padding:0 10px;font:inherit;font-size:14px}
.dev-login-foot{grid-column:1/-1;display:flex;align-items:center;gap:10px;min-width:0}
.dev-login-foot [role=status]{flex:1;min-width:0;font-size:12.5px;color:var(--ink2)}
.dev-login-open{justify-self:center}`;
  const doc=g.document;
  if(doc?.getElementById&&doc.head&&!doc.getElementById("dev-login-style")){
    const s=doc.createElement("style"); s.id="dev-login-style"; s.textContent=STYLE; doc.head.appendChild(s);
  }
  function form(region){
    if(!/^[a-z]+$/.test(String(region))) return "";
    if(g.S.devLoginRegion!==region) return `<button type="button" class="lnk quiet dev-login-open" onclick="S.devLoginRegion='${region}';render();setTimeout(()=>$('#dev-login-user')?.focus?.(),20)">使用专用账号登录</button>`;
    return `<form class="dev-login" onsubmit="event.preventDefault();devLogin.submit(this,'${region}')">
      <label for="dev-login-user">专用账号</label><input id="dev-login-user" name="username" data-draft="dev-login-user" autocomplete="username" required maxlength="254">
      <label for="dev-login-pass">密码</label><input id="dev-login-pass" name="password" type="password" autocomplete="current-password" required maxlength="256">
      <div class="dev-login-foot"><button class="btn pri" type="submit">登录</button><span role="status" aria-live="polite"></span><button class="lnk quiet" type="button" onclick="S.devLoginRegion=null;render()">取消</button></div></form>`;
  }
  async function submit(form,region){
    const send=form.querySelector('[type="submit"]'), status=form.querySelector('[role="status"]');
    if(send.disabled) return;
    send.disabled=true; status.textContent="正在登录…";
    try{
      await g.api("/api/cloud",{op:"password_login",region,username:form.elements.username.value.trim(),password:form.elements.password.value},40000);
      form.elements.password.value=""; g.S.devLoginRegion=null; await g.load();
    }catch(e){
      status.textContent=e?.name==="AbortError"?"等待超时，请稍后重试":e?.message||"登录失败，请重试"; send.disabled=false;
    }
  }
  g.devLogin={form,submit};
})();
