/* Classic MV3 service worker, all network restricted to fixed local origin. */
importScripts('native_association.js','worker_core.js');
const controller=JarvisBridge.createController(chrome,{onNativeLost:()=>{if(!autoSuppressed)void reconnectNative();}});
const nativeAssociation=JarvisNativeAssociation.create(chrome);
const reconnectAlarm='jarvis.native.reconnect.v1';
// Only fixed error enums are ever exposed to our own popup; no payload or raw exception.
const nativeCodes=new Set(['APP_OFFLINE','BUSY','EXPIRED','BRIDGE_UNAVAILABLE','WINDOW_UNAVAILABLE','WRONG_WINDOW','NOT_ASSOCIATED','PEER_MISMATCH','PROTOCOL_MISMATCH','TRUST_CORRUPT','TRUSTED_STORAGE_UNAVAILABLE','SERVER_AUTH_FAILED','DENIED','NATIVE_FRAME_REJECTED','INVALID_TICKET','INVALID_PAIR_RESPONSE','PAIR_VERSION_MISMATCH','PAIR_VERSION_UNAVAILABLE','PAIRING_CANCELLED','ALREADY_CONNECTED','CANCELLED','INVALID_PAIRING']);
let nativeFailure=null;
function boundedNativeFailure(e){const code=e&&(e.jarvisNativeCode||e.jarvisCode||e.message);return nativeCodes.has(code)?code:'NATIVE_UNKNOWN';}
function popupState(){const state=controller.state();return {...state,nativeFailure:state.connected?null:nativeFailure};}
let reconnecting=false,backoff=0,autoSuppressed=false,waitingForUniqueWindow=false,windowRetryTimer=null,windowRevision=0,fastRetryTimer=null,fastRetryUsed=false;
function cancelWindowRetry(){if(windowRetryTimer!==null){clearTimeout(windowRetryTimer);windowRetryTimer=null;}waitingForUniqueWindow=false;}
function scheduleWindowRetry(){
 if(autoSuppressed||!waitingForUniqueWindow||controller.state().connected||windowRetryTimer!==null)return;
 windowRetryTimer=setTimeout(()=>{windowRetryTimer=null;if(!autoSuppressed&&waitingForUniqueWindow&&!controller.state().connected)void reconnectNative();},500);
}
function windowChanged(){windowRevision++;scheduleWindowRetry();}
// One short retry per outage, with a bounded alarm as MV3 suspension fallback.
// Every attempt still uses nativeAssociation.auto(): exact stored credential,
// unique normal window and active tab challenge; never replays an operation.
function cancelFastRetry(){if(fastRetryTimer!==null){clearTimeout(fastRetryTimer);fastRetryTimer=null;}}
function resetReconnect(){cancelWindowRetry();cancelFastRetry();fastRetryUsed=false;backoff=0;nativeFailure=null;}
function scheduleFastRetry(){
 if(autoSuppressed||controller.state().connected||fastRetryUsed||fastRetryTimer!==null)return;
 fastRetryUsed=true;fastRetryTimer=setTimeout(()=>{fastRetryTimer=null;if(!autoSuppressed&&!controller.state().connected)void reconnectNative();},750);
}
async function reconnectNative(){
 if(reconnecting||autoSuppressed)return;
 reconnecting=true;const startingRevision=windowRevision;
 try{
  await controller.load();
  if(controller.state().connected){resetReconnect();await chrome.alarms.clear(reconnectAlarm);return;}
  const {selection,...grant}=await nativeAssociation.auto();
  if(!['sole','focused'].includes(selection)||autoSuppressed||windowRevision!==startingRevision)throw Object.assign(new Error('WRONG_WINDOW'),{jarvisNativeCode:'WRONG_WINDOW'});
  await controller.pairNative(grant,selection);
  resetReconnect();await chrome.alarms.clear(reconnectAlarm);
 }catch(e){
  const code=boundedNativeFailure(e);if(!autoSuppressed)nativeFailure=code;
  // auto() reports this only after validating a stored association. Do not
  // choose a window ourselves: another bounded auto() call repeats unique().
    waitingForUniqueWindow=!autoSuppressed&&['WINDOW_UNAVAILABLE','WRONG_WINDOW'].includes(code);
  // WRONG_WINDOW is returned by the bridge after our native grant, when
  // the exact active tab changes during pairing. It is not an instruction
  // to bind another window; repeat the native unique() check once.
  if(!autoSuppressed&&code==='WRONG_WINDOW')scheduleFastRetry();
  // Never auto-enroll or try another window. Retry offline/busy only.
  if(!autoSuppressed&&['APP_OFFLINE','BUSY','EXPIRED','BRIDGE_UNAVAILABLE'].includes(code)){
   scheduleFastRetry();const delay=[0.5,1,2,4][Math.min(backoff++,3)];await chrome.alarms.create(reconnectAlarm,{delayInMinutes:delay});
  }
 }finally{reconnecting=false;if(waitingForUniqueWindow&&windowRevision!==startingRevision)scheduleWindowRetry();}
}
void reconnectNative();
chrome.runtime.onStartup.addListener(()=>{void reconnectNative();});
chrome.alarms.onAlarm.addListener(a=>{if(a.name===controller.alarmName)void controller.pollOnce().finally(()=>{if(!controller.state().connected)void reconnectNative();});else if(a.name===reconnectAlarm)void reconnectNative();});
chrome.tabs.onRemoved.addListener(id=>controller.invalidate(id,{removed:true}));
chrome.tabs.onUpdated.addListener((id,change)=>{if(change.url!==undefined||change.pendingUrl!==undefined||change.status==='loading')controller.invalidate(id,change);});
chrome.windows.onRemoved.addListener(id=>{void Promise.resolve(controller.removedWindow(id)).finally(windowChanged);});
chrome.runtime.onMessage.addListener((msg,sender,reply)=>{
 if(!msg||!sender||sender.id!==chrome.runtime.id)return false;
 if(msg.type==='jarvis.media.register.v1'){
  controller.register(msg,sender).then(reply,()=>reply({ok:false}));return true;
 }
 if(sender.url!==chrome.runtime.getURL('popup.html')||sender.tab)return false;
 let work;
 if(msg.type==='jarvis.popup.state')work=async()=>{await controller.load();return popupState();};
 else if(msg.type==='jarvis.popup.pair')work=()=>controller.pair(msg.code,msg.windowId,msg.tabId);
 else if(msg.type==='jarvis.popup.nativeConnect')work=async()=>{
  if(reconnecting)return {...popupState(),nativeFailure:'BUSY',message:'Подключение уже проверяется. Повторите через несколько секунд.'};
  autoSuppressed=false;resetReconnect();reconnecting=true;
  try{
   await controller.load();if(controller.state().connected)return popupState();
   const grant=await nativeAssociation.connect(msg.windowId,msg.tabId,{explicit:true});
   await controller.pairNative(grant);resetReconnect();await chrome.alarms.clear(reconnectAlarm);
   return popupState();
  }catch(e){if(!autoSuppressed)nativeFailure=boundedNativeFailure(e);return popupState();}finally{reconnecting=false;}
 };
 else if(msg.type==='jarvis.popup.nativeDisconnect')work=async()=>{
  autoSuppressed=true;resetReconnect();nativeAssociation.clearPending();await chrome.alarms.clear(reconnectAlarm);
  await controller.disconnect();
  const result=await nativeAssociation.revoke(msg.windowId,msg.tabId,{explicit:true});
  return {...controller.state(),nativeRevoked:result.revoked,nativeLocalCleared:result.localCleared};
 };
 else if(msg.type==='jarvis.popup.forgetNative')work=async()=>{
  autoSuppressed=true;resetReconnect();nativeAssociation.clearPending();await chrome.alarms.clear(reconnectAlarm);await controller.disconnect();
  const cleared=await nativeAssociation.forgetLocal({explicit:true});
  return {...controller.state(),nativeLocalCleared:cleared,message:'Локальная связь забыта. Для новой привязки нажмите «Подключить браузер» в JARVIS, затем подключитесь здесь.'};
 };
 else if(msg.type==='jarvis.popup.disconnect')work=async()=>{autoSuppressed=true;resetReconnect();nativeAssociation.clearPending();await chrome.alarms.clear(reconnectAlarm);return controller.disconnect();};
 else if(msg.type==='jarvis.popup.discoverProvider')work=()=>controller.discoverProvider();
 else if(msg.type==='jarvis.popup.enableProvider')work=()=>controller.enableProvider(msg.hostname);
 else return false;
 Promise.resolve().then(work).then(reply,()=>(msg.type==='jarvis.popup.pair'||msg.type==='jarvis.popup.nativeConnect')?reply(controller.state()):reply({connected:false,windowId:null,message:'Подключение не подтверждено. Проверьте код и окно.'}));return true;
});

// No window metadata retained. Any change invalidates a pending compound selection.
chrome.tabs.onActivated.addListener(()=>{controller.attentionChanged();windowChanged();});
chrome.windows.onFocusChanged.addListener(()=>{controller.attentionChanged();windowChanged();});
