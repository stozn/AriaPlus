// Exercise the actual service worker with a browser API double, without accessing any browser profile.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const event = { addListener() {} };
const script = fs.readFileSync("extension/background.js", "utf8");
async function check({reply, version=require("../extension/manifest.json").version, code=200, complete=false, size=4500000, failed=false}) {
  const calls = [];
  let state = "in_progress";
  const chrome = {
    storage: {local: {get:async()=>({settings:{token:"example"}}), remove:async()=>{}}},
    downloads: {
      onCreated:event, search:async()=>[{state}],
      cancel:async()=>{state="interrupted";calls.push("cancel");},
      erase:async()=>{calls.push("erase");}
    },
    webRequest:{onHeadersReceived:event}, tabs:{onRemoved:event},
    runtime:{onInstalled:event,onMessage:event}, contextMenus:{onClicked:event},
    cookies: {getAll:async()=>{calls.push("unexpected cookie access");return [];}},
    notifications: {create(){}}, action:{setBadgeText(){},setBadgeBackgroundColor(){}}
  };
  const fetch = async (url,opts)=>{
    if(failed) throw new Error("offline");
    if(url.endsWith("/api/status"))
      return {status:200,json:async()=>({version,app:"AriaPlus",ok:true})};
    calls.push("post");
    assert.equal(JSON.parse(opts.body).cookie,"");
    if(complete) state="complete";
    return {status:code,json:async()=>reply};
  };
  const ctx = vm.createContext({chrome,fetch,URL,console,setTimeout(){},clearTimeout(){}});
  vm.runInContext(script,ctx);
  await ctx.handleCreatedDownload({id:42,state,url:"https://example.org/file.zip",filename:"file.zip",totalBytes:size});
  return calls;
}
(async()=>{
  const reply = {ok:true,gid:"12345678"};
  assert.deepEqual(await check({reply}),["post","cancel","erase"]);
  assert.deepEqual(await check({reply:{ok:true}}),["post"]);
  assert.deepEqual(await check({reply:{ok:false},code:503}),["post"]);
  assert.deepEqual(await check({reply,version:""}),[]);
  assert.deepEqual(await check({reply,complete:true}),["post"]);
  assert.deepEqual(await check({reply,size:512}),[]);
  assert.deepEqual(await check({reply,failed:true}),[]);
  console.log("7 extension handoff scenarios passed");
})().catch(e=>{console.error(e);process.exitCode=1;});
