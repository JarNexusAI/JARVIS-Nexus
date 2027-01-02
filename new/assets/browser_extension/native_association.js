/* Native association client. Isolated source module; not yet wired to worker or installed.
 * Native port transports only enrollment/authentication, never page contents or actions.
 */
(function(root,factory){const api=factory();if(typeof module==='object'&&module.exports)module.exports=api;else root.JarvisNativeAssociation=api;})(globalThis,()=>{
'use strict';
const ID='jhmoloknafpfdnkfiolbaoclhglogmnk',HOST='com.jarvis.browser_association',VERSION='1.0.16',PACKAGE_VERSION='1.0.23',PROTOCOL='jarvis-native-association-v1';
const KEY='jarvis.browser.association.v1',PROFILE=/^[A-Za-z0-9_-]{32}$/,HEX=/^[a-f0-9]{64}$/,CLIENT=/^[A-Za-z0-9_-]{32,96}$/;
const FAIL=code=>{let e=new Error(code);e.jarvisNativeCode=code;throw e;};
function exact(obj,keys){return !!obj&&typeof obj==='object'&&!Array.isArray(obj)&&Object.keys(obj).length===keys.length&&keys.every(k=>Object.prototype.hasOwnProperty.call(obj,k));}
function positive(v){return Number.isInteger(v)&&v>0&&v<=0x7fffffff;}
function hex(bytes){return Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');}
function bytes(s){if(!HEX.test(s))FAIL('INVALID_CREDENTIAL');return Uint8Array.from(s.match(/../g),x=>parseInt(x,16));}
function equal(a,b){if(typeof a!=='string'||typeof b!=='string'||a.length!==b.length)return false;let v=0;for(let i=0;i<a.length;i++)v|=a.charCodeAt(i)^b.charCodeAt(i);return v===0;}
function validRecord(r){return exact(r,['profile','epoch','key'])&&PROFILE.test(r.profile)&&HEX.test(r.epoch)&&HEX.test(r.key);}
function errorCode(r){if(exact(r,['status','code'])&&r.status==='error'&&['APP_OFFLINE','DENIED','BUSY','EXPIRED','PEER_MISMATCH','NOT_ASSOCIATED','REVOKE_UNCONFIRMED','WINDOW_UNAVAILABLE','PROTOCOL_MISMATCH','NATIVE_FRAME_REJECTED'].includes(r.code))FAIL(r.code);}
async function proof(webcrypto,key,domain,fields){
 if(!['server','client','revoke'].includes(domain)||!fields.every(v=>typeof v==='string'&&/^[A-Za-z0-9_.-]+$/.test(v)))FAIL('INVALID_PROOF_FIELDS');
 const raw=bytes(key);let k;
 try{k=await webcrypto.subtle.importKey('raw',raw,{name:'HMAC',hash:'SHA-256'},false,['sign']);}
 finally{raw.fill(0);}
 return hex(new Uint8Array(await webcrypto.subtle.sign('HMAC',k,new TextEncoder().encode([PROTOCOL,domain,...fields].join('|')))));
}
function create(api,options={}){
 const webcrypto=options.crypto||globalThis.crypto,timeout=options.timeout||30000;
 let busy=false,revision=0,activePort=null;
 function random(n){const a=new Uint8Array(n);webcrypto.getRandomValues(a);return hex(a);}
 function identity(){if(!api.runtime||api.runtime.id!==ID||!api.runtime.getManifest||api.runtime.getManifest().version!==PACKAGE_VERSION)FAIL('PROTOCOL_MISMATCH');}
 async function store(){
  identity();const s=api.storage&&api.storage.local;
  if(!s||typeof s.setAccessLevel!=='function')FAIL('TRUSTED_STORAGE_UNAVAILABLE');
  await s.setAccessLevel({accessLevel:'TRUSTED_CONTEXTS'});return s;
 }
 async function read(s){const rows=await s.get(KEY);if(!rows||typeof rows!=='object')FAIL('TRUSTED_STORAGE_UNAVAILABLE');if(!Object.prototype.hasOwnProperty.call(rows,KEY))return null;const r=rows[KEY];if(!validRecord(r))FAIL('TRUST_CORRUPT');return r;}
 async function windowSelection(){
  const windows=await api.windows.getAll({populate:false,windowTypes:['normal']});
  if(!Array.isArray(windows)||windows.some(w=>w&&w.incognito===true&&w.focused===true))FAIL('WINDOW_UNAVAILABLE');
  const eligible=windows.filter(w=>w&&w.type==='normal'&&w.incognito===false&&positive(w.id));
  if(eligible.length===1)return {windowId:eligible[0].id,selection:'sole'};
  const focused=eligible.filter(w=>w.focused===true);
  if(eligible.length>1&&focused.length===1)return {windowId:focused[0].id,selection:'focused'};
  FAIL('WINDOW_UNAVAILABLE');
 }
 async function target(windowId,tabId,selection=null){
  if(!positive(windowId)||!positive(tabId))FAIL('WINDOW_UNAVAILABLE');
  const w=await api.windows.get(windowId),t=await api.tabs.get(tabId);
  if(!w||w.id!==windowId||w.type!=='normal'||w.incognito!==false||!t||t.id!==tabId||t.windowId!==windowId||t.incognito!==false||t.active!==true)FAIL('WINDOW_UNAVAILABLE');
  if(selection){const again=await windowSelection();if(again.windowId!==windowId||again.selection!==selection||selection==='focused'&&w.focused!==true)FAIL('WINDOW_UNAVAILABLE');}
  return {windowId,tabId};
 }
 async function unique(){
  identity();const chosen=await windowSelection();
  const list=await api.tabs.query({windowId:chosen.windowId,active:true});
  if(!Array.isArray(list)||list.length!==1)FAIL('WINDOW_UNAVAILABLE');
  const targetProof=await target(chosen.windowId,list[0].id,chosen.selection);
  return {...targetProof,selection:chosen.selection};
 }
 function transport(){
  identity();if(!api.runtime.connectNative)FAIL('APP_OFFLINE');
  let port;try{port=api.runtime.connectNative(HOST);}catch(_){FAIL('APP_OFFLINE');}
  let current=null,closed=false;
  function end(code){if(closed)return;closed=true;if(current){const p=current;current=null;clearTimeout(p.timer);p.reject(new Error(code));}try{port.disconnect();}catch(_){}}
  function receive(value){if(closed)return;if(!current){end('UNSOLICITED_NATIVE_REPLY');return;}let p=current;current=null;clearTimeout(p.timer);p.resolve(value);}
  port.onMessage.addListener(receive);port.onDisconnect.addListener(()=>end('APP_OFFLINE'));
  return {
   request(msg){return new Promise((resolve,reject)=>{
    if(closed||current){reject(new Error('BUSY'));return;}
    const t=setTimeout(()=>end('APP_OFFLINE'),timeout);current={resolve,reject,timer:t};
    try{port.postMessage(msg);}catch(_){end('APP_OFFLINE');}
   });},
   close(){end('CLOSED');}
  };
 }
 function guard(owner){if(owner!==revision)FAIL('CANCELLED');}
 function fields(record,cn,sn,client,w,t,purpose){return [record.profile,ID,VERSION,record.epoch,cn,sn,client,String(w),String(t),purpose];}
 function base(op,record,nonce,client,w,t){return {op,profile:record.profile,version:VERSION,protocol:PROTOCOL,nonce,client,window:String(w),tab:String(t)};}
 async function authenticate(port,record,client,w,t,purpose,owner,selection=null){
  const cn=random(32),request={...base('challenge',record,cn,client,w,t),purpose};
  const r=await port.request(request);guard(owner);errorCode(r);
  if(!exact(r,['status','epoch','server_nonce','server_proof'])||r.status!=='challenge'||r.epoch!==record.epoch||!HEX.test(r.server_nonce)||!HEX.test(r.server_proof))FAIL('SERVER_AUTH_FAILED');
  const f=fields(record,cn,r.server_nonce,client,w,t,purpose);
  if(!equal(await proof(webcrypto,record.key,'server',f),r.server_proof))FAIL('SERVER_AUTH_FAILED');
  await target(w,t,selection);guard(owner);
  const domain=purpose==='revoke'?'revoke':'client';
  const cp=await proof(webcrypto,record.key,domain,f);await target(w,t,selection);guard(owner);
  const done=await port.request({...base(purpose==='revoke'?'revoke':'complete',record,r.server_nonce,client,w,t),proof:cp});guard(owner);errorCode(done);
  if(purpose==='revoke'){
    if(!exact(done,['status'])||done.status!=='revoked')FAIL('REVOKE_UNCONFIRMED');
    return null;
  }
  if(!exact(done,['status','ticket'])||done.status!=='bound'||typeof done.ticket!=='string'||!CLIENT.test(done.ticket))FAIL('INVALID_TICKET');
  await target(w,t,selection);guard(owner);
  // Returned only to the private worker integration, never a popup/content response.
  return {ticket:done.ticket,clientId:client,windowId:w,tabId:t};
 }
 async function connect(w,t,{explicit=false,selection=null}={}){
  if(explicit===true&&selection!==null||explicit===false&&!['sole','focused'].includes(selection))FAIL('WINDOW_UNAVAILABLE');
  if(busy)FAIL('BUSY');if(explicit!==true&&explicit!==false)FAIL('INVALID_PERMISSION');busy=true;const owner=++revision;
  let port;
  try{
   const s=await store();let record=await read(s);guard(owner);
   if(!record&&!explicit)FAIL('NOT_ASSOCIATED');
   await target(w,t,selection);guard(owner);
   const client=random(16);
   port=transport();activePort=port;
   if(!record){
    const pending={profile:random(16)};
    const reply=await port.request(base('enroll',pending,random(32),client,w,t));guard(owner);errorCode(reply);
    if(!exact(reply,['status','epoch','credential'])||reply.status!=='enrolled'||!HEX.test(reply.epoch)||!HEX.test(reply.credential))FAIL('DENIED');
    await target(w,t);guard(owner);
    record={profile:pending.profile,epoch:reply.epoch,key:reply.credential};
    // No page/content scripts have access; no sync storage; no transient bearer.
    guard(owner);
    try{await s.set({[KEY]:record});guard(owner);}
    catch(e){
     if(owner!==revision){
      try{const current=await read(s);if(current&&current.profile===record.profile&&current.epoch===record.epoch&&equal(current.key,record.key))await s.remove(KEY);}catch(_){}
     }
     throw e;
    }
    const saved=await read(s);if(!saved||saved.profile!==record.profile||saved.epoch!==record.epoch||!equal(saved.key,record.key))FAIL('TRUSTED_STORAGE_UNAVAILABLE');
   }
   return await authenticate(port,record,client,w,t,'pair',owner,selection);
  }finally{if(port)port.close();if(activePort===port)activePort=null;busy=false;}
 }
 async function auto(){
  if(busy)FAIL('BUSY');const s=await store(),r=await read(s);if(!r)FAIL('NOT_ASSOCIATED');
  const t=await unique();const grant=await connect(t.windowId,t.tabId,{explicit:false,selection:t.selection});return {...grant,selection:t.selection};
 }
 async function revoke(w,t,{explicit=false}={}){
  if(explicit!==true)FAIL('CONFIRM_REQUIRED');
  if(busy){revision++;if(activePort)activePort.close();for(let i=0;i<50&&busy;i++)await new Promise(resolve=>setTimeout(resolve,20));if(busy)FAIL('BUSY');}busy=true;const owner=++revision;let port,s,confirmed=false;
  try{
   s=await store();let record;try{record=await read(s);}catch(_){await s.remove(KEY);return {revoked:false,localCleared:await read(s)===null};}if(!record){confirmed=true;return {revoked:true,localCleared:true};}
   try{await target(w,t);guard(owner);port=transport();await authenticate(port,record,random(16),w,t,'revoke',owner);confirmed=true;}
   catch(_){confirmed=false;}
   // Even offline, discard our credential. Server-side revocation success is
   // reported only when it committed a durable tombstone and returned revoked.
   await s.remove(KEY);const gone=await read(s)===null;if(!gone)FAIL('REVOKE_UNCONFIRMED');
   return {revoked:confirmed,localCleared:gone};
  }finally{if(port)port.close();busy=false;}
 }
 async function forgetLocal({explicit=false}={}){
  if(explicit!==true)FAIL('CONFIRM_REQUIRED');
  revision++;if(activePort)activePort.close();
  for(let i=0;i<50&&busy;i++)await new Promise(resolve=>setTimeout(resolve,20));
  if(busy)FAIL('BUSY');
  busy=true;
  try{const s=await store();await s.remove(KEY);return await read(s)===null;}
  finally{busy=false;}
 }
 return Object.freeze({connect,auto,revoke,forgetLocal,clearPending(){revision++;if(activePort)activePort.close();}});
}
return {create,proof,ID,HOST,VERSION,PACKAGE_VERSION,PROTOCOL,KEY};
});

