import { esc, scrollInPane } from "./core.js";
import { brandIcon } from "./onboarding.js";

// Rows contain [value, label, optional {icon, note, disabled}]. Form readers use the
// button's standard value property. Committing dispatches one bubbling change.
function choiceField({label, rows, value, id="", change="", disabled=false, cls="", book}){
  const selected=rows.find(row=>String(row[0])===String(value)) || rows.find(row=>!row[2]?.disabled);
  const current=selected?.[0] ?? "";
  return `<button type="button" class="choice-field ${esc(cls)}" ${id?`id="${esc(id)}"`:""} ${book!==undefined?`data-book="${esc(book)}"`:""} aria-label="${esc(label)}" aria-description="${esc(selected?.[1])}" aria-haspopup="listbox" aria-expanded="false" value="${esc(current)}" data-initial="${esc(current)}" data-choices="${esc(JSON.stringify(rows))}" ${change?`onchange="${esc(change)}"`:""} ${disabled||!rows.length?"disabled":""}><span class="choice-text">${esc(selected?.[1])}</span><span class="choice-chevron" aria-hidden="true"></span></button>`;
}
let opened=null;
function updateChoice(button, value){
  const row=JSON.parse(button.dataset.choices).find(([key])=>String(key)===String(value));
  if(!row)return;
  button.value=String(row[0]);
  button.querySelector(".choice-text").textContent=row[1];
  button.setAttribute("aria-description",row[1]);
}
function closeChoice(restore=true){
  if(!opened)return;
  const {button,menu,observer}=opened;opened=null;
  observer.disconnect();menu.remove();button.setAttribute("aria-expanded","false");button.removeAttribute("aria-controls");
  if(restore&&button.isConnected)button.focus({preventScroll:true});
}
function markChoice(index){
  const {menu}=opened, opt=menu.children[index];
  if(!opt || opt.getAttribute("aria-disabled")==="true")return;
  menu.children[opened.index]?.classList.remove("active");
  opened.index=index;opt.classList.add("active");
  menu.setAttribute("aria-activedescendant",opt.id);
  scrollInPane(opt);
}
function commitChoice(index){
  const {button,rows}=opened, row=rows[index];
  if(!row || row[2]?.disabled)return;
  closeChoice();
  if(button.value===String(row[0]))return;
  updateChoice(button,row[0]);
  button.dispatchEvent(new Event("change",{bubbles:true}));
  // Some controls open an editor and deliberately restore their original value.
  if(button.isConnected)updateChoice(button,button.value);
}
function layoutChoice(){
  if(!opened)return;
  const {button,menu}=opened, r=button.getBoundingClientRect(), pad=8, gap=5;
  if(!button.isConnected || !r.height || r.bottom<0 || r.top>innerHeight){closeChoice(false);return;}
  const above=Math.max(0,r.top-pad-gap), below=Math.max(0,innerHeight-pad-gap-r.bottom);
  menu.style.minWidth=Math.min(r.width,innerWidth-2*pad)+"px";
  menu.style.maxHeight="min(360px, calc(100vh - 16px))";
  const up=below<menu.getBoundingClientRect().height && above>below;
  menu.style.maxHeight=Math.min(360,up?above:below)+"px";
  const box=menu.getBoundingClientRect();
  menu.style.left=Math.max(pad,Math.min(r.left,innerWidth-pad-box.width))+"px";
  menu.style.top=(up?r.top-gap-box.height:r.bottom+gap)+"px";
}
function openChoice(button){
  if(button.matches(":disabled"))return;
  if(opened?.button===button){closeChoice();return;}
  closeChoice(false);
  const rows=JSON.parse(button.dataset.choices), menu=document.createElement("div");
  menu.className="choice-list";menu.id="active-choice-list";menu.tabIndex=-1;
  menu.setAttribute("role","listbox");menu.setAttribute("aria-label",button.getAttribute("aria-label"));
  menu.innerHTML=rows.map(([key,label,meta={}],i)=>`<div role="option" id="choice-option-${i}" data-index="${i}" aria-selected="${String(key)===button.value}" aria-disabled="${!!meta.disabled}">${meta.icon?brandIcon(meta.icon,20):""}<span class="choice-label">${esc(label)}${meta.note?`<small>${esc(meta.note)}</small>`:""}</span><span class="choice-check" aria-hidden="true">${String(key)===button.value?"✓":""}</span></div>`).join("");
  (button.closest("dialog[open]")||document.body).append(menu);
  const observer=new MutationObserver(()=>{if(!button.isConnected)closeChoice(false);});
  opened={button,rows,menu,observer,index:-1};
  observer.observe(document.body,{childList:true,subtree:true});
  button.setAttribute("aria-controls",menu.id);button.setAttribute("aria-expanded","true");
  layoutChoice();
  let first=rows.findIndex(([key,,m])=>String(key)===button.value&&!m?.disabled);
  if(first<0)first=rows.findIndex(row=>!row[2]?.disabled);
  menu.focus({preventScroll:true});markChoice(first);
  menu.onclick=e=>{e.stopPropagation();const opt=e.target.closest("[role=option]");if(opt)commitChoice(Number(opt.dataset.index));};
}
function choiceKeys(e){
  if(!opened){
    const button=e.target?.closest?.(".choice-field");
    if(button && ["ArrowDown","ArrowUp"].includes(e.key)){e.preventDefault();e.stopPropagation();openChoice(button);}
    return;
  }
  if(e.key==="Tab"){closeChoice();return;}
  if(!["ArrowDown","ArrowUp","Home","End","Escape","Enter"," "].includes(e.key))return;
  e.preventDefault();e.stopPropagation();
  if(e.key==="Escape"){closeChoice();return;}
  if(e.key==="Enter"||e.key===" "){commitChoice(opened.index);return;}
  const available=opened.rows.map((row,i)=>row[2]?.disabled?-1:i).filter(i=>i>=0);
  const n=available.indexOf(opened.index),last=available.length-1;
  const next=e.key==="Home"?0:e.key==="End"?last:Math.max(0,Math.min(last,n+(e.key==="ArrowUp"?-1:1)));
  markChoice(available[next]);
}
document.addEventListener("click",e=>{
  const button=e.target?.closest?.(".choice-field");
  if(button){e.stopPropagation();openChoice(button);}
},true);
document.addEventListener("pointerdown",e=>{if(opened&&!opened.menu.contains(e.target)&&!opened.button.contains(e.target))closeChoice(false);},true);
document.addEventListener("keydown",choiceKeys,true);
document.addEventListener("scroll",e=>{if(opened&&!opened.menu.contains(e.target))layoutChoice();},true);
window.addEventListener("resize",layoutChoice);
export { choiceField, updateChoice };
