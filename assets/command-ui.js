// Command text is inert data. Copy only the review-bound code, never labels,
// output, prompt prefixes, or markup. This helper makes no network requests.
function createCommandCard(command,onPlayEvidence){
 const makeCommandElement=(tag,text)=>{const element=document.createElement(tag);if(text!==undefined)element.textContent=text;return element;};
 const card=makeCommandElement("article"),heading=makeCommandElement("div"),title=makeCommandElement("h4","步骤 "+command.step_number+" · "+command.title),copy=makeCommandElement("button",command.replacements.length?"复制模板":"复制命令");
 card.className="command-card";heading.className="command-heading";copy.type="button";copy.className="command-copy";copy.setAttribute("aria-label","复制："+command.title);heading.append(title,copy);
 const context=makeCommandElement("p","使用位置："+command.execution_context),pre=makeCommandElement("pre"),code=makeCommandElement("code",command.code),status=makeCommandElement("p");
 context.className="command-context";pre.className="command-code";pre.tabIndex=0;code.className="language-"+command.language;pre.append(code);status.className="command-status";status.setAttribute("role","status");status.setAttribute("aria-live","polite");
 card.append(heading,context,pre,status);
 copy.addEventListener("click",async()=>{
  copy.disabled=true;status.textContent="";let copied=false;
  try{
   try{if(typeof navigator!=="undefined"&&navigator.clipboard&&navigator.clipboard.writeText){await navigator.clipboard.writeText(command.code);copied=true;}}catch(error){/* File/offline contexts may disallow the async API. */}
   if(!copied){
    const field=makeCommandElement("textarea");field.value=command.code;field.setAttribute("readonly","");field.setAttribute("aria-label","待复制命令");field.style.position="fixed";field.style.opacity="0";field.style.left="-10000px";
    document.body.append(field);
    try{field.focus();field.select();copied=typeof document.execCommand==="function"&&document.execCommand("copy")===true;}catch(error){copied=false;}finally{field.remove();}
   }
   if(copied){status.textContent="已复制"+(command.replacements.length?"；粘贴后请按下方说明替换参数。":"。");}
   else{status.textContent="浏览器未允许自动复制，请选中上方代码并按 Ctrl+C（Mac：⌘C）。";pre.focus();}
  }finally{copy.disabled=false;}
 });
 if(command.replacements.length){card.append(makeCommandElement("p","这是命令模板，请先替换以下参数再使用。"));const list=makeCommandElement("ul");list.className="command-replacements";command.replacements.forEach(item=>list.append(makeCommandElement("li","替换 "+item.placeholder+"："+item.description)));card.append(list);}
 card.append(makeCommandElement("p","完成后："+command.expected_result));
 const sources=makeCommandElement("div");sources.className="command-sources";
 command.evidence.forEach(item=>{
  const total=Math.floor(item.timestamp_seconds),stamp=String(Math.floor(total/3600)).padStart(2,"0")+":"+String(Math.floor(total/60)%60).padStart(2,"0")+":"+String(total%60).padStart(2,"0"),link=makeCommandElement("a","原画面 "+stamp);
  link.href=item.image.split("/").map(encodeURIComponent).join("/");link.target="_blank";link.rel="noopener noreferrer";sources.append(link);
  if(typeof onPlayEvidence==="function"){const play=makeCommandElement("button","回看 "+stamp);play.type="button";play.addEventListener("click",()=>onPlayEvidence(item.timestamp_seconds));sources.append(play);}
 });
 card.append(sources);return card;
}
