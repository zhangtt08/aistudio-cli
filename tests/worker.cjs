// Offline integration checks for the real worker with an in-memory Edge adapter.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const { webcrypto } = require("node:crypto");
const worker = path.join(__dirname, "../aistudio_cli/extension/worker.js");
const src = fs.readFileSync(worker, "utf8");
const noop = {addListener() {}};
let tab, owner, receive, active, seq = 0, created = 0, closed = 0;
let normal = true, workspace, request, answer, behavior = "ok", commits = 0;
const chrome = {
  action: {onClicked:noop, setBadgeText:async()=>{}},
  alarms: {onAlarm:noop},
  windows: {getAll: async () => normal ? [{id:1, focused:true}] : []},
  storage: {session:{
    get:async()=>({workspace:structuredClone(workspace)}),
    set:async obj=>{ workspace=structuredClone(obj.workspace); },
    remove:async()=>{workspace=undefined;},
  }},
  runtime:{onMessage:{addListener:f=>receive=f},onStartup:noop,onInstalled:noop,
    getManifest:()=>({version:"test"})},
  scripting:{executeScript:async spec=>{
    if (spec.args) owner = spec.args[0];
    return [{documentId:"doc",result:spec.args ? true : owner}];
  }},
  tabs:{
    onActivated:{addListener:f=>active=f},
    get: async id=>{ if (!tab || tab.id!==id) throw Error("missing");return {...tab}; },
    create:async opt=>{
      assert.equal(opt.active,false);
      assert.equal(opt.windowId,1);
      created++;
      tab={id:++seq,active:false,windowId:1,url:opt.url};
      return {...tab};
    },
    update:async (id,fields)=>{assert.deepEqual(Object.keys(fields),["muted"]);},
    remove:async id=>{assert.equal(tab.id,id);assert.equal(tab.active,false);closed++;tab=null;},
    sendMessage:async(id,msg)=>{
      const sender={url:tab.url,frameId:0,tab:{id},documentId:"doc"};
      const message={kind:"commit",requestId:msg.requestId};
      assert.equal(receive({...message,requestId:"old"},sender,()=>{}),false);
      assert.equal(receive(message,{...sender,documentId:"old"},()=>{}),false);
      if (msg.exec.inspect) return {submitted:false};
      if (!msg.exec.resume) {
        const res=await new Promise(resolve=>receive(message,sender,resolve));
        assert.ok(!res.error);
      }
      if (["timeout","generation_failed","quota","permission_denied","blocked_by_model"].includes(behavior)) return {error:behavior};
      if (behavior==="active") { tab.active=true;active({tabId:id}); }
      if (behavior==="moved") tab.windowId=42;
      if (behavior==="changed") owner="some other document";
      return {bytes:10};
    },
  },
};
const ctx=vm.createContext({chrome,crypto:webcrypto,TextEncoder,importScripts(){},
  setTimeout,clearTimeout,setInterval,clearInterval,
  next:async()=>({job:request}),write:async(kind,body)=>{
    if(kind==="commit") commits++;
    if(kind==="done"||kind==="error") answer=body;
    return {};
  },
});
vm.runInContext(src.replace(/\ntick\(\);\s*$/,"\nclaim=next;send=write;"),ctx);
const job={mode:"image",id:"item",model:"example",verifyLocal:true};
async function run(data,action="ok"){
  request=data;answer=null;behavior=action;
  await vm.runInContext("poll()",ctx);
  assert.ok(answer);
  return answer;
}
(async()=>{
  normal=false;
  assert.equal((await run(job)).error,"edge_window_required");
  normal=true;
  assert.equal((await run({...job,inspect:true})).cleanup,"closed");
  const ack={mode:"verified",id:job.id};
  for(let i=0;i<20;i++){
    assert.equal((await run(job)).awaitingVerification,true);
    assert.ok(tab && workspace.pending);
    assert.equal((await run({...ack,id:"another"})).error,"wrong_pending_id");
    assert.equal((await run(ack)).cleanup,"closed");
    assert.ok(!workspace && !tab);
  }
  assert.equal((await run(job,"timeout")).error,"timeout");
  const original=tab.id;
  assert.equal((await run(job)).error,"pending_job:item");
  assert.equal((await run(ack)).error,"wrong_pending_id");
  await run({...job,resume:true,reuse:true});
  assert.equal(tab.id,original);
  assert.equal((await run(ack)).cleanup,"closed");
  assert.equal(commits,21);
  assert.equal((await run(job,"generation_failed")).error,"generation_failed");
  const failedTab=tab.id;
  assert.ok(workspace.pending);
  assert.equal((await run(job)).error,"pending_job:item");
  assert.ok((await run({...job,resume:true,reuse:true})).awaitingVerification);
  assert.equal(tab.id,failedTab);
  assert.equal((await run(ack)).cleanup,"closed");
  assert.equal(commits,22);
  for (const code of ["quota","permission_denied","blocked_by_model"]) {
    assert.equal((await run(job,code)).error,code);
    assert.ok(!workspace && !tab);
  }
  assert.equal(created,closed);
  for(const action of ["active","moved","changed"]){
    await run(job,action);
    assert.equal((await run(ack)).cleanup,"detached");
    assert.ok(tab);
    tab=null;
  }
  assert.equal((await run({...job,resume:true,reuse:true})).error,"no_saved_tab");
  console.log("PASS 20 sequential jobs, timeout recovery, no window, stale message and user tab protection");
})().catch(e=>{console.error(e);process.exitCode=1;});
