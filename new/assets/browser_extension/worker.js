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
const offlineFastDelays=[750,1500,3000,5000,8000];
const offlineRetryCodes=new Set(['APP_OFFLINE','BUSY','EXPIRED','BRIDGE_UNAVAILABLE']);
let reconnecting=false,backoff=0,autoSuppressed=false,retryHalted=false,waitingForUniqueWindow=false,windowRetryTimer=null,windowRevision=0,fastRetryTimer=null,offlineFastIndex=0,wrongWindowFastUsed=false,alarmArmed=false;
function cancelWindowTimer(){if(windowRetryTimer!==null){clearTimeout(windowRetryTimer);windowRetryTimer=null;}}
function cancelWindowRetry(){cancelWindowTimer();waitingForUniqueWindow=false;}
function cancelFastRetry(){if(fastRetryTimer!==null){clearTimeout(fastRetryTimer);fastRetryTimer=null;}}
function resetReconnect(){cancelWindowRetry();cancelFastRetry();offlineFastIndex=0;wrongWindowFastUsed=false;backoff=0;nativeFailure=null;}
async function clearReconnectAlarm(){alarmArmed=false;try{await chrome.alarms.clear(reconnectAlarm);}catch(_){}}
function autoAllowed(){return !autoSuppressed&&!retryHalted&&!controller.state().connected;}
function scheduleWindowRetry(){
 if(!autoAllowed()||!waitingForUniqueWindow||windowRetryTimer!==null||fastRetryTimer!==null)return;
 windowRetryTimer=setTimeout(()=>{windowRetryTimer=null;if(autoAllowed()&&waitingForUniqueWindow)void reconnectNative();},500);
}
function windowChanged(){windowRevision++;scheduleWindowRetry();}
// A bounded burst helps after app startup/restart without persisting credentials,
// continuously polling, guessing a window, or replaying an uncertain command.
// Keep one in-memory timer; the first MV3 alarm is independent of fast attempts.
function scheduleFastRetry(kind){
 if(!autoAllowed()||fastRetryTimer!==null||windowRetryTimer!==null)return;
 let delay;
 if(kind==='window'){if(wrongWindowFastUsed)return;wrongWindowFastUsed=true;delay=750;}
 else {if(offlineFastIndex>=offlineFastDelays.length)return;delay=offlineFastDelays[offlineFastIndex++];}
 fastRetryTimer=setTimeout(()=>{fastRetryTimer=null;if(autoAllowed())void reconnectNative();},delay);
}
async function armReconnectAlarm(){
 if(!autoAllowed()||alarmArmed)return;
 alarmArmed=true;
 try{
  // A suspended prior worker may already have created an earlier alarm.
  // Never replace it with a later deadline during a fast retry.
  const existing=typeof chrome.alarms.get==='function'?await chrome.alarms.get(reconnectAlarm):null;
  if(!autoAllowed()){alarmArmed=false;return;}
  if(existing&&existing.name===reconnectAlarm&&Number.isFinite(existing.scheduledTime))return;
  await chrome.alarms.create(reconnectAlarm,{delayInMinutes:[.5,1,2,4][Math.min(backoff,3)]});
  // Explicit disconnect/terminal refusal may have cleared while create awaited.
  if(!autoAllowed())await clearReconnectAlarm();
 }catch(_){alarmArmed=false;}
}
async function reconnectNative(){
 if(reconnecting||autoSuppressed||retryHalted)return;
 reconnecting=true;cancelFastRetry();cancelWindowTimer();const startingRevision=windowRevision;
 try{
  await controller.load();
  if(controller.state().connected){resetReconnect();await clearReconnectAlarm();return;}
  const {selection,...grant}=await nativeAssociation.auto();
  if(!['sole','focused'].includes(selection)||autoSuppressed||windowRevision!==startingRevision)throw Object.assign(new Error('WRONG_WINDOW'),{jarvisNativeCode:'WRONG_WINDOW'});
  await controller.pairNative(grant,selection);
  resetReconnect();await clearReconnectAlarm();
 }catch(e){
  const code=boundedNativeFailure(e);
  if(autoSuppressed){cancelWindowRetry();cancelFastRetry();await clearReconnectAlarm();return;}
  nativeFailure=code;
  // auto() itself revalidates the stored association and exact eligible target.
  // A window failure is retried only on a new window revision, with just one
  // quick retry for the actual WRONG_WINDOW race.
  if(code==='WINDOW_UNAVAILABLE'||code==='WRONG_WINDOW'){
   waitingForUniqueWindow=true;await clearReconnectAlarm();
   if(code==='WRONG_WINDOW')scheduleFastRetry('window');
  }else if(offlineRetryCodes.has(code)){
   waitingForUniqueWindow=false;scheduleFastRetry('offline');await armReconnectAlarm();
  }else{
   // Terminal trust/authorization/unsupported protocol errors never loop,
   // including stale scheduled callbacks from earlier transient failures.
   retryHalted=true;cancelWindowRetry();cancelFastRetry();await clearReconnectAlarm();
  }
 }finally{reconnecting=false;if(waitingForUniqueWindow&&windowRevision!==startingRevision)scheduleWindowRetry();}
}
void reconnectNative();
chrome.runtime.onStartup.addListener(()=>{void reconnectNative();});
chrome.alarms.onAlarm.addListener(a=>{if(a.name===controller.alarmName)void controller.pollOnce().finally(()=>{if(!controller.state().connected)void reconnectNative();});else if(a.name===reconnectAlarm){alarmArmed=false;backoff=Math.min(backoff+1,3);void reconnectNative();}});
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
  autoSuppressed=false;retryHalted=false;resetReconnect();reconnecting=true;
  try{
   await clearReconnectAlarm();
   await controller.load();if(controller.state().connected)return popupState();
   const grant=await nativeAssociation.connect(msg.windowId,msg.tabId,{explicit:true});
   await controller.pairNative(grant);resetReconnect();await clearReconnectAlarm();
   return popupState();
  }catch(e){if(!autoSuppressed){nativeFailure=boundedNativeFailure(e);if(offlineRetryCodes.has(nativeFailure)){scheduleFastRetry('offline');await armReconnectAlarm();}else if(nativeFailure==='WINDOW_UNAVAILABLE'||nativeFailure==='WRONG_WINDOW'){waitingForUniqueWindow=true;if(nativeFailure==='WRONG_WINDOW')scheduleFastRetry('window');}else{retryHalted=true;await clearReconnectAlarm();}}return popupState();}finally{reconnecting=false;}
 };
 else if(msg.type==='jarvis.popup.nativeDisconnect')work=async()=>{
  autoSuppressed=true;resetReconnect();nativeAssociation.clearPending();await clearReconnectAlarm();
  await controller.disconnect();
  const result=await nativeAssociation.revoke(msg.windowId,msg.tabId,{explicit:true});
  return {...controller.state(),nativeRevoked:result.revoked,nativeLocalCleared:result.localCleared};
 };
 else if(msg.type==='jarvis.popup.forgetNative')work=async()=>{
  autoSuppressed=true;resetReconnect();nativeAssociation.clearPending();await clearReconnectAlarm();await controller.disconnect();
  const cleared=await nativeAssociation.forgetLocal({explicit:true});
  return {...controller.state(),nativeLocalCleared:cleared,message:'Локальная связь забыта. Для новой привязки нажмите «Подключить браузер» в JARVIS, затем подключитесь здесь.'};
 };
 else if(msg.type==='jarvis.popup.disconnect')work=async()=>{autoSuppressed=true;resetReconnect();nativeAssociation.clearPending();await clearReconnectAlarm();return controller.disconnect();};
 else if(msg.type==='jarvis.popup.discoverProvider')work=()=>controller.discoverProvider();
 else if(msg.type==='jarvis.popup.enableProvider')work=()=>controller.enableProvider(msg.hostname);
 else return false;
 Promise.resolve().then(work).then(reply,()=>(msg.type==='jarvis.popup.pair'||msg.type==='jarvis.popup.nativeConnect')?reply(controller.state()):reply({connected:false,windowId:null,message:'Подключение не подтверждено. Проверьте код и окно.'}));return true;
});

// No window metadata retained. Any change invalidates a pending compound selection.
chrome.tabs.onActivated.addListener(()=>{controller.attentionChanged();windowChanged();});
chrome.windows.onFocusChanged.addListener(()=>{controller.attentionChanged();windowChanged();});
