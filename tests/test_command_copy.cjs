"use strict";
const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path"),test=require("node:test"),vm=require("node:vm");
const source=fs.readFileSync(path.join(__dirname,"../assets/command-ui.js"),"utf8");

class Element{
 constructor(tag){this.tagName=tag;this.children=[];this.listeners={};this.attributes={};this.style={};this.textContent="";}
 append(...nodes){nodes.forEach(node=>{node.parent=this;this.children.push(node);});}
 setAttribute(name,value){this.attributes[name]=value;}
 addEventListener(name,handler){this.listeners[name]=handler;}
 focus(){this.focused=true;}
 select(){this.selected=true;}
 remove(){this.parent.children=this.parent.children.filter(item=>item!==this);}
 async click(){if(this.listeners.click)return this.listeners.click();}
}
const descendants=element=>[element,...element.children.flatMap(descendants)];
function setup({clipboard="ok",fallback=false,replacements=[]}={}){
 const copied=[],fallbackText=[],body=new Element("body");
 const document={body,createElement:tag=>new Element(tag),execCommand:operation=>{
  assert.equal(operation,"copy");const textarea=body.children.find(node=>node.tagName==="textarea");
  assert.ok(textarea.selected);fallbackText.push(textarea.value);return fallback;
 }};
 const navigator=clipboard==="missing"?{}:{clipboard:{writeText:async text=>{if(clipboard==="reject")throw Error("permission");copied.push(text);}}};
 const context=vm.createContext({document,navigator});vm.runInContext(source,context);
 const command={title:'运行 <b>仅文字</b>',step_number:2,language:"powershell",execution_context:"PowerShell 项目根目录",expected_result:"显示成功结果",
  code:'python "D:\\演示 项目\\main.py" `\n  --label "a&b"\n\t--port 8010\n',replacements,evidence:[{image:"frames/原 图.png",timestamp_seconds:7195}]};
 const playback=[],card=context.createCommandCard(command,seconds=>playback.push(seconds));
 const nodes=descendants(card),copy=nodes.find(node=>node.className==="command-copy"),status=nodes.find(node=>node.className==="command-status");
 return{command,card,copy,status,body,nodes,copied,fallbackText,playback};
}
test("copy contains exact code including quotes, Unicode, indentation and final newline",async()=>{
 const app=setup();await app.copy.click();assert.deepEqual(app.copied,[app.command.code]);
 assert.equal(app.status.textContent,"已复制。");assert.equal(app.copy.disabled,false);
 assert.equal(app.nodes.find(node=>node.tagName==="code").textContent,app.command.code);
 assert.equal(app.nodes.find(node=>node.tagName==="a").href,"frames/%E5%8E%9F%20%E5%9B%BE.png");
 await app.nodes.find(node=>node.tagName==="button"&&node.textContent==="回看 01:59:55").click();assert.deepEqual(app.playback,[7195]);
});
test("denied async clipboard falls back to an exact temporary textarea",async()=>{
 const app=setup({clipboard:"reject",fallback:true});await app.copy.click();
 assert.deepEqual(app.fallbackText,[app.command.code]);assert.equal(app.body.children.length,0);assert.equal(app.status.textContent,"已复制。");
});
test("both clipboard paths failing reports manual copy instead of success",async()=>{
 const app=setup({clipboard:"missing",fallback:false});await app.copy.click();
 assert.match(app.status.textContent,/Ctrl\+C/);assert.doesNotMatch(app.status.textContent,/已复制/);
 assert.equal(app.body.children.length,0);assert.equal(app.copy.disabled,false);
});
test("templates clearly require parameter replacement and still copy exact text",async()=>{
 const app=setup({replacements:[{placeholder:"8010",description:"填写自己的端口"}]});
 assert.equal(app.copy.textContent,"复制模板");
 assert.ok(app.nodes.some(node=>node.textContent==="这是命令模板，请先替换以下参数再使用。"));
 await app.copy.click();assert.deepEqual(app.copied,[app.command.code]);assert.match(app.status.textContent,/替换参数/);
});
