/* Classic MV3 service worker, all network restricted to fixed local origin. */
importScripts('native_association.js','worker_core.js');
const controller=JarvisBridge.createController(chrome,{onNativeLost:()=>{if(!autoSuppressed)void reconnectNative();}});
const nativeAssociation=JarvisNativeAssociation.create(chrome);
const reconnectAlarm='jarvis.native.reconnect.v1';
let reconnecting=false,backoff=0,autoSuppressed=false;
async function reconnectNative(){
 if(reconnecting||autoSuppressed)return;
 reconnecting=true;
 try{
  await controller.load();
  if(controller.state().connected){await chrome.alarms.clear(reconnectAlarm);backoff=0;return;}
  const grant=await nativeAssociation.auto();
  await controller.pairNative(grant);
  await chrome.alarms.clear(reconnectAlarm);backoff=0;
 }catch(e){
  const code=e&&(e.jarvisNativeCode||e.message);
  // Never auto-enroll or try another window. Retry offline/busy only.
  if(!autoSuppressed&&['APP_OFFLINE','BUSY','EXPIRED','BRIDGE_UNAVAILABLE'].includes(code)){
   const delay=[0.5,1,2,4][Math.min(backoff++,3)];await chrome.alarms.create(reconnectAlarm,{delayInMinutes:delay});
  }
 }finally{reconnecting=false;}
}
void reconnectNative();
chrome.runtime.onStartup.addListener(()=>{void reconnectNative();});
chrome.alarms.onAlarm.addListener(a=>{if(a.name===controller.alarmName)void controller.pollOnce().finally(()=>{if(!controller.state().connected)void reconnectNative();});else if(a.name===reconnectAlarm)void reconnectNative();});
chrome.tabs.onRemoved.addListener(id=>controller.invalidate(id,{removed:true}));
chrome.tabs.onUpdated.addListener((id,change)=>{if(change.url!==undefined||change.pendingUrl!==undefined||change.status==='loading')controller.invalidate(id,change);});
chrome.windows.onRemoved.addListener(id=>{void controller.removedWindow(id);});
chrome.runtime.onMessage.addListener((msg,sender,reply)=>{
 if(!msg||!sender||sender.id!==chrome.runtime.id)return false;
 if(msg.type==='jarvis.media.register.v1'){
  controller.register(msg,sender).then(reply,()=>reply({ok:false}));return true;
 }
 if(sender.url!==chrome.runtime.getURL('popup.html')||sender.tab)return false;
 let work;
 if(msg.type==='jarvis.popup.state')work=async()=>{await controller.load();return controller.state();};
 else if(msg.type==='jarvis.popup.pair')work=()=>controller.pair(msg.code,msg.windowId,msg.tabId);
 else if(msg.type==='jarvis.popup.nativeConnect')work=async()=>{
  if(reconnecting)return {...controller.state(),message:'Подключение уже проверяется. Повторите через несколько секунд.'};
  autoSuppressed=false;reconnecting=true;
  try{
   await controller.load();if(controller.state().connected)return controller.state();
   const grant=await nativeAssociation.connect(msg.windowId,msg.tabId,{explicit:true});
   await controller.pairNative(grant);await chrome.alarms.clear(reconnectAlarm);backoff=0;
   return controller.state();
  }finally{reconnecting=false;}
 };
 else if(msg.type==='jarvis.popup.nativeDisconnect')work=async()=>{
  autoSuppressed=true;nativeAssociation.clearPending();await chrome.alarms.clear(reconnectAlarm);
  await controller.disconnect();
  const result=await nativeAssociation.revoke(msg.windowId,msg.tabId,{explicit:true});
  return {...controller.state(),nativeRevoked:result.revoked,nativeLocalCleared:result.localCleared};
 };
 else if(msg.type==='jarvis.popup.forgetNative')work=async()=>{
  autoSuppressed=true;nativeAssociation.clearPending();await chrome.alarms.clear(reconnectAlarm);await controller.disconnect();
  const cleared=await nativeAssociation.forgetLocal({explicit:true});
  return {...controller.state(),nativeLocalCleared:cleared,message:'Локальная связь забыта. Для новой привязки нажмите «Подключить браузер» в JARVIS, затем подключитесь здесь.'};
 };
 else if(msg.type==='jarvis.popup.disconnect')work=()=>controller.disconnect();
 else if(msg.type==='jarvis.popup.discoverProvider')work=()=>controller.discoverProvider();
 else if(msg.type==='jarvis.popup.enableProvider')work=()=>controller.enableProvider(msg.hostname);
 else return false;
 Promise.resolve().then(work).then(reply,()=>(msg.type==='jarvis.popup.pair'||msg.type==='jarvis.popup.nativeConnect')?reply(controller.state()):reply({connected:false,windowId:null,message:'Подключение не подтверждено. Проверьте код и окно.'}));return true;
});

// No window metadata retained. Any change invalidates a pending compound selection.
chrome.tabs.onActivated.addListener(()=>controller.attentionChanged());
chrome.windows.onFocusChanged.addListener(()=>controller.attentionChanged());
