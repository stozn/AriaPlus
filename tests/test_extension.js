// Run the real service worker against simulated browser APIs, without a browser profile.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const script = fs.readFileSync('extension/background.js', 'utf8');
const event = {addListener(){}};
const sender = {url:'chrome-extension://test/confirm.html', tab:{windowId:57}};
const success = {ok:true, gid:'test-gid'};

async function setup({reply=success, version='1.3.0', offline=false, complete=false, broken=false,
                      size=4500000, pauseError=false, manual=false}={}) {
  const calls = [], cache = {}, messages = {};
  let stored;
  let state = 'in_progress', paused = false;
  const chrome = {
    storage: {
      local:{get:async()=>({settings:{token:'example',bridgeUrl:'old'}}),set:async val=>{stored=val.settings;},remove:async()=>{}},
      session:{
        get:async key=>({[key]:cache[key]}), set:async data=>Object.assign(cache,data),
        remove:async key=>{delete cache[key];}
      }
    },
    downloads: {
      onCreated:event, search:async()=>[{state,paused}],
      pause:async()=>{if(pauseError)throw new Error('finished');calls.push('pause');paused=true;},
      resume:async()=>{calls.push('resume');paused=false;},
      cancel:async()=>{calls.push('cancel');state='interrupted';},
      erase:async()=>{calls.push('erase');}
    },
    windows: {
      create:async info=>{assert.equal(info.url,sender.url); if(broken)throw new Error('blocked');calls.push('prompt');return {id:57};},
      onRemoved:{addListener:fn=>messages.removed=fn},remove:async()=>{}
    },
    webRequest:{onHeadersReceived:event}, tabs:{onRemoved:event},
    runtime:{getURL:s=>'chrome-extension://test/'+s, onInstalled:event,onMessage:{addListener:fn=>messages.receive=fn}},
    contextMenus:{onClicked:{addListener:fn=>messages.context=fn}},
    cookies:{getAll:async()=>{calls.push('unexpected cookie access');return [];}},
    notifications:{create(){}},action:{setBadgeText(){},setBadgeBackgroundColor(){}}
  };
  chrome.runtime.sendNativeMessage=async(host,msg)=>{
    assert.equal(host,'com.stozn.ariaplus');
    if (offline) throw new Error('offline');
    if (msg.action==='status') {
      if (complete) state='complete';
      return {version,app:'AriaPlus',ok:true};
    }
    assert.equal(msg.action,'add');
    if(!manual) assert.equal(msg.size,size);
    const body=msg.task;
    calls.push('post');
    assert.equal(body.cookie,'');
    return typeof reply==='function'?reply(body):reply;
  };
  const ctx=vm.createContext({chrome,URL,console,setTimeout(){},clearTimeout(){}});
  vm.runInContext(script,ctx);
  if(!manual) await ctx.handleCreatedDownload({id:42,state,url:'https://example.org/file.zip',filename:'file.zip',totalBytes:size});
  const send=(msg,from)=>new Promise(resolve=>messages.receive(msg,from ||
    (msg.type==='confirmDownload'?sender:{url:chrome.runtime.getURL('popup.html')}), resolve));
  const init=await send({type:'popupInit'});
  assert.ok(!('token' in init.settings || 'bridgeUrl' in stored));
  assert.equal((await send({type:'getAriaStatus'},{url:'https://example.org'})).ok,false);
  return {calls,cache,messages,send,choose:choice=>send({type:'confirmDownload',choice})};
}

(async()=>{
  let t=await setup();
  assert.deepEqual(t.calls,['pause','prompt']);
  assert.ok((await t.choose('aria')).ok);
  assert.deepEqual(t.calls,['pause','prompt','post','cancel','erase']);
  assert.ok(!(await t.choose('aria')).ok);
  assert.equal(t.calls.filter(c=>c==='post').length,1);
  for(const [choice, action] of [['browser','resume'],['cancel','cancel']]){
    t=await setup();
    await t.choose(choice);
    assert.deepEqual(t.calls,['pause','prompt',action]);
  }
  t=await setup();
  t.messages.removed(57);
  assert.ok(!(await t.choose('aria')).ok);
  assert.deepEqual(t.calls,['pause','prompt']);
  for(const opts of [{reply:{ok:true}}, {reply:{ok:false}}, {version:''}, {offline:true}, {complete:true}]) {
    t=await setup(opts);
    assert.ok(!(await t.choose('aria')).ok);
    assert.ok(!t.calls.includes('cancel') && !t.calls.includes('resume'));
    if (opts.complete || opts.offline || opts.version==='') assert.ok(!t.calls.includes('post'));
  }
  assert.deepEqual((await setup({size:512})).calls,[]);
  assert.deepEqual((await setup({pauseError:true})).calls,[]);
  await assert.rejects(setup({broken:true}));
  t=await setup({manual:true});
  await t.messages.context({linkUrl:'https://example.org/test.zip'},{});
  assert.deepEqual(t.calls,['prompt']);
  await t.choose('cancel');
  assert.deepEqual(t.calls,['prompt']);
  t=await setup({manual:true,reply:body=>body.url.endsWith('bad')?{}:success});
  const pending=await t.send({type:'sendItems',items:[{url:'https://example.org/good'},{url:'https://example.org/bad'}]});
  assert.ok(pending.pending);
  assert.deepEqual(t.calls,['prompt']);
  await Promise.all([t.choose('aria'),t.choose('aria')]);
  assert.deepEqual(t.calls,['prompt','post','post']);
  assert.equal(t.cache['confirm:57'].items.length,1);
  assert.equal(t.cache['confirm:57'].items[0].url,'https://example.org/bad');
  console.log('Extension confirmation, failure recovery, context menu and batch tests passed.');
})().catch(e=>{console.error(e);process.exitCode=1;});
