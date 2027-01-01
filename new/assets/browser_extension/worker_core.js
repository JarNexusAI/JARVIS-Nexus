/* JARVIS opt-in paired-window bridge. No debugger, page eval, history, cookies,
 * credentials, arbitrary content-script injection, or command replay. */
(function(root,factory){const core=factory();if(typeof module==='object'&&module.exports)module.exports=core;else root.JarvisBridge=core;})(typeof globalThis!=='undefined'?globalThis:this,function(){
'use strict';
const BASE='http://127.0.0.1:47822',KEY='jarvis.paired-window.v1',ALARM='jarvis.opt-in.poll.v1';
const ID=/^[A-Za-z0-9_-]{1,96}$/,TOKEN=/^[A-Za-z0-9_-]{16,96}$/,CODE=/^[A-Za-z0-9_-]{32}$/;
const MEDIA=new Set(['probe','play','pause','toggle','seek','restart','volume','mute','unmute','speed','subtitles','fullscreen','exitFullscreen','audioTrack','audioMenu','playCenter','resumeProbe','resumeSaved']);
const STATUS=new Set(['ok','unsupported','manual_required','unavailable','unknown','stale']);
const YT=new Set(['youtube.com','www.youtube.com','m.youtube.com']);
const SPN=new Set(['supernatural-spn.com','www.supernatural-spn.com']);
const CDN='player.cdnvideohub.com', LOSTFILM='plplayer.online';
function lostfilmFrame(u,raw){return u.hostname===LOSTFILM&&u.protocol==='https:'&&(!u.port||u.port==='443')&&!u.hash&&!/[\u0000-\u0020\u007f\\]/.test(raw);}
function cdnFrame(u,raw){
 // Only the observed series route shape. No query decoding or source extraction.
 return u.hostname===CDN&&/^https:\/\/player\.cdnvideohub\.com(?::443)?\/s2\/[a-z]\d\.\d{2}\.\d{3}\/[a-z]{5}\/$/.test(raw.split(/[?#]/,1)[0])&&!u.hash;
}
const VK=new Set(['vk.com','vkvideo.ru','www.vkvideo.ru',CDN,LOSTFILM]);
const VK_PERMISSIONS=['webNavigation','scripting'];
const FAIL=(code)=>{const e=new Error(code);e.jarvisCode=code;throw e;};
const isInt=(n)=>Number.isSafeInteger(n)&&n>=0;
const isObject=(o)=>o!==null&&typeof o==='object'&&!Array.isArray(o);
const has=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);
const exact=(o,required,optional=[])=>isObject(o)&&required.every(k=>has(o,k))&&Object.keys(o).every(k=>required.includes(k)||optional.includes(k));
function parsed(raw){if(typeof raw!=='string'||raw.length<1||raw.length>2048||/[\u0000-\u0020]/.test(raw))return null;try{const u=new URL(raw);return (u.protocol==='http:'||u.protocol==='https:')&&!u.username&&!u.password?u:null;}catch(_){return null;}}
const BLANK_ANCHORS=new Set(['about:blank','about:newtab','edge://newtab','edge://newtab/','edge://new-tab-page','edge://new-tab-page/','chrome://newtab','chrome://newtab/','chrome://new-tab-page','chrome://new-tab-page/']);
function safeTarget(raw){if(raw==='about:blank')return true;const u=parsed(raw);if(!u)return false;for(const k of u.searchParams.keys()){if(/token|auth|session|pass|secret|credential|oauth|api.?key|signature/i.test(k))return false;}return true;}
// Only reveal exact top-level URLs with no arbitrary query/fragment. A redacted
// tab cannot be mutated by guessing its URL; explicit identity must still match.
function exposed(raw){if(BLANK_ANCHORS.has(raw))return raw;const u=parsed(raw);if(!u||u.hash)return null;if(!u.search)return raw;if(!YT.has(u.hostname)||u.protocol!=='https:')return null;
 const seen=new Set();for(const [k,v] of u.searchParams){if(seen.has(k))return null;seen.add(k);
  if(k==='v'&&/^[A-Za-z0-9_-]{11}$/.test(v))continue;
  if(k==='list'&&/^[A-Za-z0-9_-]{5,96}$/.test(v))continue;
  if((k==='index'||k==='start')&&/^\d{1,8}$/.test(v))continue;
  if(k==='t'&&/^[0-9hms]{1,16}$/.test(v))continue;
  return null;}
 return raw;}
function mediaUrl(raw){const u=parsed(raw);if(!u||u.protocol!=='https:'||(u.port&&u.port!=='443'))return false;
 if(SPN.has(u.hostname))return /^\/episodes\/\d{1,2}-sezon-\d{1,2}-seri(?:a|ya)(?:-\d+)?\/?$/.test(u.pathname);
 if(!YT.has(u.hostname))return false;
 if(u.pathname==='/watch'){const v=u.searchParams.getAll('v');return v.length===1&&/^[A-Za-z0-9_-]{11}$/.test(v[0]);}
 return /^\/(shorts|live)\/[A-Za-z0-9_-]{11}\/?$/.test(u.pathname);}
// Exact user-requested desktop YouTube result page, not an arbitrary
// browser query or additional media site.
function searchQuery(raw){
 const u=parsed(raw);if(!u||u.protocol!=='https:'||(u.port&&u.port!=='443')||!['youtube.com','www.youtube.com'].includes(u.hostname)||u.pathname!=='/results'||u.hash)return null;
 try{decodeURIComponent(u.search.replace(/\+/g,' '));}catch(_){return null;}const pairs=[...u.searchParams.entries()];if(pairs.length!==1||pairs[0][0]!=='search_query')return null;
 const q=pairs[0][1];return typeof q==='string'&&q.length>0&&q.length<=180&&q===q.trim()&&!/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/.test(q)?q:null;
}
const SEARCH_STATUS=new Set(['not_found','ambiguous','manual_required','unavailable','stale','unknown']);
 function validListResult(r){
  if(!exact(r,['status','rows','limited','confirmable'])||r.status!=='ok'||typeof r.limited!=='boolean'||typeof r.confirmable!=='boolean'||!Array.isArray(r.rows)||r.rows.length<1||r.rows.length>10)return false;
  if(r.rows.some(x=>!exact(x,['title','videoId'])||typeof x.title!=='string'||x.title!==x.title.trim()||x.title.length<1||x.title.length>512||/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/.test(x.title)||typeof x.videoId!=='string'||!/^[A-Za-z0-9_-]{11}$/.test(x.videoId)))return false;
  const duplicate=new Set(r.rows.map(x=>x.videoId)).size!==r.rows.length||new Set(r.rows.map(x=>x.title.normalize('NFC').trim().replace(/\s+/gu,' ').toLowerCase())).size!==r.rows.length;
  return r.confirmable===(!r.limited&&!duplicate);
 }
function providerUrl(raw,hostname=null){const u=parsed(raw);return !!u&&u.protocol==='https:'&&(!u.port||u.port==='443')&&VK.has(u.hostname)&&(!hostname||u.hostname===hostname)&&(u.hostname===CDN?cdnFrame(u,raw):u.hostname===LOSTFILM?lostfilmFrame(u,raw):u.pathname==='/video_ext.php');}
// Only same episode on the two exact HTTPS SPN hosts is an accepted alias.
// Never confuse a redirect to a different episode, login, or an unknown site.
function seriesIdentity(raw){const u=parsed(raw);if(!u||u.protocol!=='https:'||(u.port&&u.port!=='443')||!SPN.has(u.hostname)||u.search||u.hash)return null;
 const m=/^\/episodes\/(\d{1,2})-sezon-(\d{1,2})-seri(?:a|ya)(?:-\d+)?\/?$/.exec(u.pathname);
 if(!m)return null;const season=Number(m[1]),episode=Number(m[2]),counts=[22,22,16,22,22,22,23,23,23,23,23,23,23,20,20];
 return season>=1&&season<=counts.length&&episode>=1&&episode<=counts[season-1]?season+':'+episode:null;
}
function spnPageIdentity(raw){if(typeof raw!=='string'||raw.length>2048||!/^https:\/\/(?:www\.)?supernatural-spn\.com(?::443)?\/episodes(?:\/\d{1,2}-sezon-\d{1,2}-seri(?:a|ya)(?:-\d+)?)?\/?$/.test(raw)||/[\u0000-\u0020\u007f]/.test(raw))return null;
 const u=parsed(raw);if(!u||!SPN.has(u.hostname)||u.search||u.hash)return null;
 return /^\/episodes\/?$/.test(u.pathname)?'root':seriesIdentity(raw);
}
function navigationMatches(target,actual){if(target===actual)return true;const a=seriesIdentity(target),b=seriesIdentity(actual);return (a!==null&&a===b)||(spnPageIdentity(target)==='root'&&spnPageIdentity(actual)==='root');}
function publicTab(tab){return {windowId:tab.windowId,tabId:tab.id,url:exposed(tab.url),active:tab.active===true};}
function validEnvelope(c){return exact(c,['id','op','args','ttlMs'])&&typeof c.id==='string'&&ID.test(c.id)&&typeof c.op==='string'&&isObject(c.args)&&Number.isInteger(c.ttlMs)&&c.ttlMs>0&&c.ttlMs<=120000;}
function viewingUrl(raw){const u=parsed(raw);return !!u&&u.protocol==='https:'&&(!u.port||u.port==='443')&&['youtube.com','www.youtube.com'].includes(u.hostname)&&u.pathname==='/watch'&&!u.hash&&mediaUrl(raw);}
function viewingReply(raw){
 if(!exact(raw,['status'],['proof'])||!['ok','stale','unavailable','stopped'].includes(raw.status))FAIL('INVALID_VIEWING_REPLY');
 if(raw.status!=='ok'){if(has(raw,'proof'))FAIL('INVALID_VIEWING_REPLY');return {status:raw.status};}
 const p=raw.proof;
 if(!exact(p,['player','continuity','sequence','playing','visible','ready','position','rate','played'])||typeof p.player!=='string'||!TOKEN.test(p.player)||typeof p.continuity!=='string'||!TOKEN.test(p.continuity)||!isInt(p.sequence)||!['playing','visible','ready'].every(k=>typeof p[k]==='boolean')||!['position','rate','played'].every(k=>typeof p[k]==='number'&&Number.isFinite(p[k])&&p[k]>=0)||p.rate<.25||p.rate>4||p.position>1e8||p.played>1e8)FAIL('INVALID_VIEWING_REPLY');
 return {status:'ok',proof:p};
}
function validArgs(op,a){
 const anchor=['windowId','tabId','expectedUrl'];let valid=false;
 switch(op){
  case 'current':return exact(a,[]);
  case 'youtubeSelectCurrentOrdinal':
   return exact(a,['windowId','tabId','anchorKey','index'])&&isInt(a.windowId)&&isInt(a.tabId)&&typeof a.anchorKey==='string'&&TOKEN.test(a.anchorKey)&&Number.isSafeInteger(a.index)&&a.index>=1&&a.index<=10;
  case 'youtubeNew':
   return exact(a,['windowId','tabId','anchorKey','url'])&&isInt(a.windowId)&&isInt(a.tabId)
    &&typeof a.anchorKey==='string'&&TOKEN.test(a.anchorKey)&&safeTarget(a.url)
    &&(a.url==='https://www.youtube.com/'||
       (!a.url.includes('#')&&a.url.startsWith('https://www.youtube.com/results?search_query=')&&searchQuery(a.url)!==null));
  case 'spnNew':return exact(a,['windowId','tabId','anchorKey','url'])&&isInt(a.windowId)&&isInt(a.tabId)&&typeof a.anchorKey==='string'&&TOKEN.test(a.anchorKey)&&spnPageIdentity(a.url)!==null;
  case 'spnFind':return exact(a,['windowId','tabId','anchorKey','requireEpisode'])&&isInt(a.windowId)&&isInt(a.tabId)&&typeof a.anchorKey==='string'&&TOKEN.test(a.anchorKey)&&typeof a.requireEpisode==='boolean';
  case 'tabs':return exact(a,['windowId'])&&isInt(a.windowId);
  case 'navigate':case 'new':valid=exact(a,[...anchor,'url'])&&safeTarget(a.url);break;
  case 'activate':case 'close':valid=exact(a,anchor);break;
  case 'spnFocus':valid=exact(a,anchor)&&spnPageIdentity(a.expectedUrl)!==null;break;
  case 'spnEpisodeList':valid=exact(a,anchor)&&!!seriesIdentity(a.expectedUrl);break;
  case 'windowFullscreen':valid=exact(a,[...anchor,'enabled'])&&typeof a.enabled==='boolean';break;
  case 'youtubeSelect':case 'youtubeRemember':valid=exact(a,[...anchor,'query'])&&typeof a.query==='string'&&searchQuery(a.expectedUrl)===a.query;break;
   case 'youtubeListContext':case 'youtubeSelectListed':
    valid=exact(a,op==='youtubeListContext'?[...anchor,'query','contextKey']:[...anchor,'query','contextKey','listKey','index'])&&typeof a.query==='string'&&searchQuery(a.expectedUrl)===a.query
      &&typeof a.contextKey==='string'&&TOKEN.test(a.contextKey)
      &&(op==='youtubeListContext'||typeof a.listKey==='string'&&TOKEN.test(a.listKey)&&Number.isInteger(a.index)&&a.index>=1&&a.index<=10);break;
  case 'youtubeSelectOrdinal':case 'youtubeSelectContext':
   valid=exact(a,[...anchor,'query','contextKey','selectorKind','selector'])&&typeof a.query==='string'&&searchQuery(a.expectedUrl)===a.query
     &&typeof a.contextKey==='string'&&TOKEN.test(a.contextKey)
     &&(a.selectorKind==='ordinal'&&Number.isInteger(a.selector)&&a.selector>=1&&a.selector<=10
       ||op!=='youtubeSelectOrdinal'&&a.selectorKind==='title'&&typeof a.selector==='string'&&a.selector.length>0&&a.selector.length<=512&&a.selector===a.selector.trim()&&!/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/.test(a.selector));break;
  case 'youtubeAttest':valid=exact(a,anchor)&&/^https:\/\/www\.youtube\.com\/watch\?v=[A-Za-z0-9_-]{11}$/.test(a.expectedUrl);break;
  case 'youtubeRevalidate':valid=exact(a,[...anchor,'proofKey'])&&/^https:\/\/www\.youtube\.com\/watch\?v=[A-Za-z0-9_-]{11}$/.test(a.expectedUrl)&&typeof a.proofKey==='string'&&TOKEN.test(a.proofKey);break;
  case 'viewingStart':valid=exact(a,anchor)&&viewingUrl(a.expectedUrl);break;
  case 'viewingProbe':case 'viewingStop':valid=exact(a,[...anchor,'documentId','viewingKey'])&&viewingUrl(a.expectedUrl)&&typeof a.documentId==='string'&&TOKEN.test(a.documentId)&&typeof a.viewingKey==='string'&&TOKEN.test(a.viewingKey);break;
  case 'media':
   valid=exact(a,[...anchor,'action'],['documentId','value'])&&MEDIA.has(a.action);
   if(!valid)return false;
   if(a.action==='probe'||a.action==='resumeProbe'){if(has(a,'value')||(has(a,'documentId')&&(typeof a.documentId!=='string'||!ID.test(a.documentId))))return false;}
   else if(typeof a.documentId!=='string'||!ID.test(a.documentId))return false;
   if(a.action==='seek')valid=typeof a.value==='number'&&Number.isFinite(a.value)&&a.value!==0&&Math.abs(a.value)<=600;
   else if(a.action==='volume')valid=typeof a.value==='number'&&Number.isFinite(a.value)&&a.value>=0&&a.value<=1;
   else if(a.action==='speed')valid=typeof a.value==='number'&&Number.isFinite(a.value)&&a.value>=.5&&a.value<=2;
   else if(a.action==='subtitles')valid=typeof a.value==='boolean';
   else if(a.action==='audioMenu'||a.action==='playCenter'||a.action==='resumeProbe'||a.action==='resumeSaved')valid=!!seriesIdentity(a.expectedUrl)&&!has(a,'value');
   else if(a.action==='audioTrack')valid=!!seriesIdentity(a.expectedUrl)&&typeof a.value==='string'&&(a.value==='next'||/^name:[a-zа-я0-9][a-zа-я0-9 -]{0,63}$/u.test(a.value));
   else valid=!has(a,'value');break;
  default:return false;
 }
 return valid&&isInt(a.windowId)&&isInt(a.tabId)&&typeof a.expectedUrl==="string"&&(['youtubeSelect','youtubeRemember','youtubeSelectOrdinal','youtubeSelectContext','youtubeListContext','youtubeSelectListed'].includes(op)||exposed(a.expectedUrl)===a.expectedUrl);
}
const LABEL_RE=/^[a-zа-я0-9][a-zа-я0-9 -]{0,63}$/u;
const MEDIA_REASON_STATUS={lostfilm_video_missing:'unavailable',lostfilm_play_unconfirmed:'unknown',resume_available:'unavailable',resume_required:'unavailable',resume_unconfirmed:'unknown',embedded_start_unconfirmed:'unknown',embedded_start_available:'unavailable',embedded_start_required:'unavailable',embedded_start_no_control:'unavailable',embedded_start_shadow_unavailable:'unavailable',embedded_start_shadow_wrapper_missing:'unavailable',embedded_start_structure:'unavailable',embedded_start_hidden:'unavailable',embedded_start_occluded:'unavailable',embedded_start_ambiguous:'unavailable',player_missing:'unavailable',player_ambiguous:'unavailable',player_not_ready:'unavailable',ad_active:'unavailable',challenge_unverified:'unavailable',provider_missing:'unavailable',provider_ambiguous:'unavailable',provider_unavailable:'unavailable',provider_permission:'provider_required',autoplay_blocked:'unsupported',fullscreen_blocked:'unsupported',fullscreen_unavailable:'unsupported',audio_unavailable:'unsupported',audio_not_found:'unsupported'};
function mediaResult(reply){if(!exact(reply,['status'],['state','reason'])||!STATUS.has(reply.status))FAIL('INVALID_MEDIA_REPLY');const out={status:reply.status};if(has(reply,'reason')){if(typeof reply.reason!=='string'||!Object.prototype.hasOwnProperty.call(MEDIA_REASON_STATUS,reply.reason)||MEDIA_REASON_STATUS[reply.reason]!==reply.status)FAIL('INVALID_MEDIA_REPLY');out.reason=reply.reason;}
 if(has(reply,'state')){const s=reply.state;const bools=['paused','ended','muted','captions','fullscreen'];const nums=['currentTime','duration','volume','rate'];if(!exact(s,[...bools,...nums,'captionTracks'],['audioSelection','audioControl','startPhase'])||!bools.every(k=>typeof s[k]==='boolean')||!nums.every(k=>s[k]===null||(typeof s[k]==='number'&&Number.isFinite(s[k])&&s[k]>=0))||!isInt(s.captionTracks)||s.captionTracks>1000||(s.volume!==null&&s.volume>1))FAIL('INVALID_MEDIA_REPLY');out.state=Object.assign({},s);if(has(s,'startPhase')&&(reply.status!=='ok'||!['center-watch','center-video','clicked-paused','clicked-playing'].includes(s.startPhase)||s.ended||s.paused!==(s.startPhase!=='clicked-playing')))FAIL('INVALID_MEDIA_REPLY');if(has(s,'audioControl')&&(reply.status!=='ok'||!['chip','chip-ready'].includes(s.audioControl)))FAIL('INVALID_MEDIA_REPLY');if(has(s,'audioSelection')){const a=s.audioSelection;if(reply.status!=='ok'||!exact(a,['mode','before','after','count','label'])||!['tracks','menu'].includes(a.mode)||!isInt(a.count)||a.count<2||a.count>32||!isInt(a.before)||a.before>=a.count||!isInt(a.after)||a.after>=a.count||typeof a.label!=='string'||!LABEL_RE.test(a.label))FAIL('INVALID_MEDIA_REPLY');out.state.audioSelection={...a};}}
 if(reply.status==='ok'&&!out.state)FAIL('INVALID_MEDIA_REPLY');return out;}
function createController(api,options={}){
 const PROTOCOL='jarvis-browser-v2',VERSION=/^(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){1,3}$/;
 function extensionVersion(){try{const value=api.runtime.getManifest().version;return typeof value==='string'&&VERSION.test(value)?value:null;}catch(_){return null;}}
 const fetcher=options.fetch||globalThis.fetch.bind(globalThis),now=options.now||Date.now,delay=options.delay||((ms)=>new Promise(r=>setTimeout(r,ms))),random=options.random||(()=>crypto.randomUUID());
 const auto=options.auto!==false;let connection=null,loading=null,polling=false,pairing=false,dropping=false,pairEpoch=0,timer=null,restoreWindowState=null,last='Не подключено';
 // One short-lived, worker-local proof. Neither the source URL nor a digest
 // of it crosses the bridge or enters session storage.
 let hiddenAnchor=null;
 // One volatile context from an explicit JARVIS search. Never expose unrelated URLs.
  let attention=0;
  let searchContext=null,listSerial=0,watchAttestation=null;
 let viewingPin=null;
 function currentTab(c,tab){
  hiddenAnchor=null;
  const row=publicTab(tab);
  if(row.url===null&&typeof tab.url==='string'&&tab.url&&tab.status==='complete'&&!tab.pendingUrl){
   const key=random();
   if(typeof key==='string'&&TOKEN.test(key)){
    hiddenAnchor={c,id:tab.id,url:tab.url,key,expires:now()+15000,attention};
    row.anchorKey=key;
   }
  }
  return row;
 }
 async function openYoutubeSeparately(c,a,deadline){
  const proof=hiddenAnchor;
  if(proof&&now()>=proof.expires)hiddenAnchor=null;
  if(!proof||proof.c!==c||proof.key!==a.anchorKey||proof.id!==a.tabId
     ||a.windowId!==c.windowId||now()>=proof.expires)FAIL('STALE_TARGET');
  try{
   await tabExact(c,{windowId:a.windowId,tabId:a.tabId,expectedUrl:proof.url},deadline,true);
   if(hiddenAnchor!==proof||now()>=proof.expires)FAIL('STALE_TARGET');
  }finally{if(hiddenAnchor===proof)hiddenAnchor=null;}
  guard(c,deadline);
  const created=await api.tabs.create({windowId:a.windowId,active:true,url:a.url});
  guard(c,deadline);
  if(!created||!isInt(created.id)||created.id===a.tabId||created.windowId!==a.windowId||created.incognito)FAIL('UNKNOWN_RESULT');
  const result=await committed(c,created.id,a.windowId,a.url,deadline);
  if(!result.active)FAIL('UNKNOWN_RESULT');
  return result;
 }
 function spnHost(raw){const u=parsed(raw);return !!u&&SPN.has(u.hostname);}
 async function spnHiddenExact(c,a,deadline,proof){
  if(!proof||hiddenAnchor!==proof||proof.c!==c||proof.key!==a.anchorKey||proof.id!==a.tabId||a.windowId!==c.windowId||now()>=proof.expires)FAIL('STALE_TARGET');
  const tab=await tabExact(c,{windowId:a.windowId,tabId:a.tabId,expectedUrl:proof.url},deadline,true);
  if(hiddenAnchor!==proof||now()>=proof.expires||exposed(tab.url)!==null)FAIL('STALE_TARGET');
  return tab;
 }
 async function openSpnSeparately(c,a,deadline){
  const proof=hiddenAnchor;
  try{
   const tab=await spnHiddenExact(c,a,deadline,proof);if(spnHost(tab.url))FAIL('STALE_TARGET');
   // Recheck absence immediately before tabs.create. A series tab may
   // have appeared after a previous spnFind or while a new key was issued.
   const rows=await api.tabs.query({windowId:a.windowId});guard(c,deadline);
   if(hiddenAnchor!==proof||now()>=proof.expires||!Array.isArray(rows)||rows.length<1||rows.length>128
      ||rows.some(t=>!t||!isInt(t.id)||!isInt(t.index)||t.windowId!==a.windowId||t.incognito===true||typeof t.url!=='string'||!t.url)
      ||new Set(rows.map(t=>t.id)).size!==rows.length)FAIL('STALE_TARGET');
   const active=rows.filter(t=>t.active===true);
   if(active.length!==1||active[0].id!==a.tabId||active[0].url!==proof.url||active[0].status!=='complete'||active[0].pendingUrl)FAIL('STALE_TARGET');
   // Do not create a duplicate when an existing or loading series page
   // (including a redacted URL) needs the user's manual choice.
   if(rows.some(t=>spnHost(t.url)||spnHost(t.pendingUrl)))FAIL('STALE_TARGET');
  }
  finally{if(hiddenAnchor===proof)hiddenAnchor=null;}
  guard(c,deadline);
  const created=await api.tabs.create({windowId:a.windowId,active:true,url:a.url});guard(c,deadline);
  if(!created||!isInt(created.id)||created.id===a.tabId||created.windowId!==a.windowId||created.incognito===true)FAIL('UNKNOWN_RESULT');
  const result=await committed(c,created.id,a.windowId,a.url,deadline);
  if(!result.active||spnPageIdentity(result.url)!==spnPageIdentity(a.url))FAIL('UNKNOWN_RESULT');
  return result;
 }
 async function findSpnSeparately(c,a,deadline){
  const proof=hiddenAnchor;
  async function scan(){
   await spnHiddenExact(c,a,deadline,proof);
   const rows=await api.tabs.query({windowId:a.windowId});guard(c,deadline);
   if(!Array.isArray(rows)||rows.length<1||rows.length>128||rows.some(t=>!t||!isInt(t.id)||!isInt(t.index)||t.windowId!==a.windowId||t.incognito===true)||new Set(rows.map(t=>t.id)).size!==rows.length)FAIL('INVALID_TAB_LIST');
   const active=rows.filter(t=>t.active===true);if(active.length!==1||active[0].id!==a.tabId||active[0].url!==proof.url)FAIL('STALE_TARGET');
   // A private/pending series tab is never selected or presumed absent.
   if(rows.some(t=>typeof t.url!=='string'||!t.url))return {status:'unavailable'};
   if(rows.some(t=>(spnHost(t.url)||spnHost(t.pendingUrl))&&(exposed(t.url)===null||t.status!=='complete'||!!t.pendingUrl)))return {status:'redacted'};
   const hits=rows.filter(t=>{const identity=spnPageIdentity(exposed(t.url));return identity!==null&&(!a.requireEpisode||identity!=='root');});
   if(hits.length>1)return {status:'ambiguous'};if(hits.length===0)return {status:'absent'};
   const target=hits[0];if(target.id===a.tabId||target.active===true)FAIL('STALE_TARGET');
   return {status:'found',id:target.id,url:target.url};
  }
  try{
   const first=await scan(),second=await scan();
   if(first.status!==second.status||first.id!==second.id||first.url!==second.url)FAIL('STALE_TARGET');
   await spnHiddenExact(c,a,deadline,proof);
   if(second.status!=='found')return {status:second.status};
   const target={windowId:a.windowId,tabId:second.id,expectedUrl:second.url};
   await tabExact(c,target,deadline,false);
   await spnHiddenExact(c,a,deadline,proof); // final anchor check before switching
   await tabExact(c,target,deadline,false); // recheck destination immediately before mutation
   if(hiddenAnchor!==proof||now()>=proof.expires)FAIL('STALE_TARGET');
   hiddenAnchor=null;guard(c,deadline);
   const changed=await api.tabs.update(target.tabId,{active:true});guard(c,deadline);
   if(!changed||changed.id!==target.tabId||changed.windowId!==target.windowId||changed.incognito===true)FAIL('UNKNOWN_RESULT');
   const verified=await tabExact(c,target,deadline,true);
   return {status:'found',...publicTab(verified)};
  }finally{if(hiddenAnchor===proof)hiddenAnchor=null;}
 }
 const docs=new Map(),grants=new Map(),startOnly=new WeakSet(),centerOnly=new WeakSet(),playFollowup=new WeakSet(),resumeOnly=new WeakSet();let providerDiscovery=null,providerPin=null,approvedPlayer=null;
 const sessionStore=api.storage.session;
 function validPair(p){return (exact(p,['clientId','session','windowId','expiresAt','seen','version','protocol'])||exact(p,['clientId','session','windowId','expiresAt','seen','version','protocol','native'])&&p.native===true)&&p.version===extensionVersion()&&p.protocol===PROTOCOL&&VERSION.test(p.version)&&TOKEN.test(p.clientId)&&TOKEN.test(p.session)&&isInt(p.windowId)&&Number.isFinite(p.expiresAt)&&p.expiresAt>now()&&Array.isArray(p.seen)&&p.seen.length<=2048&&p.seen.every(i=>typeof i==='string'&&ID.test(i))&&new Set(p.seen).size===p.seen.length;}
 async function request(route,body,timeout=3000){
  if(!['/pair','/poll','/result','/disconnect'].includes(route))FAIL('INVALID_ROUTE');
  const controller=new AbortController(),t=setTimeout(()=>controller.abort(),timeout);
  try{const resp=await fetcher(BASE+route,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),cache:'no-store',credentials:'omit',redirect:'error',referrerPolicy:'no-referrer',signal:controller.signal});
   if(!resp||!resp.ok)FAIL('BRIDGE_UNAVAILABLE');const raw=await resp.text();if(typeof raw!=='string'||raw.length>65536)FAIL('INVALID_RESPONSE');try{return JSON.parse(raw);}catch(_){FAIL('INVALID_RESPONSE');}
  }catch(e){if(e&&e.jarvisCode)throw e;FAIL('BRIDGE_UNAVAILABLE');}finally{clearTimeout(t);}
 }
 async function arm(){if(!auto||!connection)return;try{await api.alarms.create(ALARM,{periodInMinutes:.5});}catch(_){/* timer remains bounded by session expiry */}schedule();}
 // Keep idle/failed work paced; only a confirmed result can accelerate
 // the next long poll. Single poll and session/TTL guards remain unchanged.
 const POLL_IDLE_MS=400,POLL_AFTER_CONFIRMED_MS=50;
 function schedule(ms=POLL_IDLE_MS){if(!auto||!connection||timer!==null)return;timer=setTimeout(()=>{timer=null;void pollOnce();},ms);}
 async function load(){if(loading)return loading;loading=(async()=>{try{const data=await sessionStore.get(KEY);if(validPair(data[KEY])){connection=data[KEY];let w;try{w=await api.windows.get(connection.windowId);}catch(_){}if(!w||w.id!==connection.windowId||w.type!=='normal'||w.incognito){await drop('Связанное окно недоступно',true);return;}last='Подключено к выбранному окну';await arm();}else if(data[KEY])await sessionStore.remove(KEY);}catch(_){connection=null;last='Локальное хранилище недоступно';}})();return loading;}
 function clearProviderProof(){approvedPlayer=null;providerDiscovery=null;providerPin=null;}
 async function revokeProvider(){clearProviderProof();
  if(api.permissions&&api.permissions.remove){for(const hostname of VK){try{await api.permissions.remove({origins:[`https://${hostname}/*`]});}catch(_){}}try{await api.permissions.remove({permissions:VK_PERMISSIONS});}catch(_){}}
 }
 async function drop(message,notify=false,reconnect=true){if(dropping){if(!reconnect)await revokeProvider();return;}dropping=true;const prior=connection;pairEpoch++;connection=null;hiddenAnchor=null;searchContext=null;watchAttestation=null;viewingPin=null;restoreWindowState=null;docs.clear();grants.clear();last=message;try{if(reconnect)clearProviderProof();else await revokeProvider();if(timer!==null){clearTimeout(timer);timer=null;}try{await api.alarms.clear(ALARM);}catch(_){}
  // Clear in-memory authority before any optional network or storage operation.
  try{await sessionStore.set({[KEY]:{revoked:true}});await sessionStore.remove(KEY);}catch(_){}
  if(notify&&prior){try{await request('/disconnect',{clientId:prior.clientId,session:prior.session});}catch(_){}}
 }finally{dropping=false;}
  if(prior&&prior.native===true&&reconnect&&typeof options.onNativeLost==='function'){try{options.onNativeLost();}catch(_){}}
 }
 function guard(c,deadline){if(connection!==c||now()>=deadline||now()>=c.expiresAt)FAIL('STALE_OR_EXPIRED');}
 async function windowExact(c,id,deadline){guard(c,deadline);if(id!==c.windowId)FAIL('WRONG_WINDOW');let w;try{w=await api.windows.get(id);}catch(_){FAIL('WINDOW_UNAVAILABLE');}guard(c,deadline);if(!w||w.id!==id||w.incognito===true||w.type!=='normal')FAIL('WRONG_WINDOW');return w;}
 async function tabExact(c,a,deadline,active){await windowExact(c,a.windowId,deadline);let tab;try{tab=await api.tabs.get(a.tabId);}catch(_){FAIL('TAB_UNAVAILABLE');}guard(c,deadline);
  if(!tab||tab.id!==a.tabId||tab.windowId!==a.windowId||tab.incognito===true||tab.url!==a.expectedUrl||(tab.pendingUrl&&tab.pendingUrl!==tab.url)||tab.status!=='complete'||(active&&tab.active!==true))FAIL('STALE_TARGET');return tab;}
 async function committed(c,tabId,windowId,target,deadline,previous=null){
  let aliasObserved=null;
  while(now()<deadline){guard(c,deadline);let tab;try{tab=await api.tabs.get(tabId);}catch(_){FAIL('UNKNOWN_RESULT');}guard(c,deadline);
   if(!tab||tab.id!==tabId||tab.windowId!==windowId||tab.incognito===true)FAIL('UNKNOWN_RESULT');
   if(tab.status==='complete'&&!tab.pendingUrl){
    if(tab.url===target)return {...publicTab(tab),url:tab.url};
    if(tab.url!==previous&&navigationMatches(target,tab.url)){
     if(aliasObserved===tab.url)return {...publicTab(tab),url:tab.url};
     aliasObserved=tab.url;
    }else{aliasObserved=null;if(tab.url!==previous&&tab.url!=='about:blank'&&tab.url!==undefined)FAIL('NAVIGATION_CHANGED');}
   }else aliasObserved=null;
   await delay(80);
  }FAIL('UNKNOWN_RESULT');
 }
 async function autoPairScope(windowId,selection,focusEpoch){
  if(!selection)return;
  const windows=await api.windows.getAll({populate:false,windowTypes:['normal']});
  if(attention!==focusEpoch||!Array.isArray(windows)||windows.some(w=>w&&w.incognito===true&&w.focused===true))FAIL('WRONG_WINDOW');
  const eligible=windows.filter(w=>w&&w.type==='normal'&&w.incognito===false&&isInt(w.id));
  const focused=eligible.filter(w=>w.focused===true);
  if(selection==='sole'&&eligible.length===1&&eligible[0].id===windowId)return;
  if(selection==='focused'&&eligible.length>1&&focused.length===1&&focused[0].id===windowId)return;
  FAIL('WRONG_WINDOW');
 }
 async function pair(code,windowId,tabId,nativeClient=null,selection=null){await load();if(connection&&now()>=connection.expiresAt)await drop('Срок подключения истёк',true);if(pairing||dropping||connection)FAIL('ALREADY_CONNECTED');if(typeof code!=='string'||!CODE.test(code)||!isInt(windowId)||!isInt(tabId))FAIL('INVALID_PAIRING');pairing=true;const epoch=++pairEpoch,focusEpoch=attention;
  try{const w=await api.windows.get(windowId),t=await api.tabs.get(tabId);if(!w||w.id!==windowId||w.type!=='normal'||w.incognito||!t||t.id!==tabId||t.windowId!==windowId||t.incognito||!t.active||selection&&(w.incognito!==false||t.incognito!==false||selection==='focused'&&w.focused!==true||attention!==focusEpoch))FAIL('WRONG_WINDOW');
   await autoPairScope(windowId,selection,focusEpoch);
   if(epoch!==pairEpoch)FAIL('PAIRING_CANCELLED');const clientId=nativeClient===null?random():nativeClient;if(typeof clientId!=='string'||!TOKEN.test(clientId))FAIL('INVALID_CLIENT');const version=extensionVersion();if(!version||nativeClient!==null&&version!=='1.0.22')FAIL('PAIR_VERSION_UNAVAILABLE');const payload={code,clientId,version,protocol:PROTOCOL};if(nativeClient!==null){payload.windowId=windowId;payload.tabId=tabId;}const r=await request('/pair',payload);if(exact(r,['error','expectedVersion','protocol'])&&r.error==='VERSION_MISMATCH')FAIL('PAIR_VERSION_MISMATCH');if(!exact(r,['session','expiresIn','version','protocol'])||r.version!==version||r.protocol!==PROTOCOL||typeof r.session!=='string'||!TOKEN.test(r.session)||!Number.isInteger(r.expiresIn)||r.expiresIn<1||r.expiresIn>28800)FAIL('INVALID_PAIR_RESPONSE');
   const fresh={clientId,session:r.session,windowId,expiresAt:now()+r.expiresIn*1000,seen:[],version,protocol:PROTOCOL};if(nativeClient!==null)fresh.native=true;
   // Recheck the exact pairing anchor after the remote exchange before enabling.
   try{const t2=await api.tabs.get(tabId),w2=await api.windows.get(windowId);if(epoch!==pairEpoch||!t2||t2.id!==tabId||t2.windowId!==windowId||!t2.active||t2.incognito||!w2||w2.id!==windowId||w2.incognito||w2.type!=='normal'||selection&&(w2.incognito!==false||t2.incognito!==false||selection==='focused'&&w2.focused!==true||attention!==focusEpoch))FAIL('WRONG_WINDOW');await autoPairScope(windowId,selection,focusEpoch);await sessionStore.set({[KEY]:fresh});try{if(epoch!==pairEpoch||selection&&attention!==focusEpoch)FAIL('PAIRING_CANCELLED');await autoPairScope(windowId,selection,focusEpoch);if(epoch!==pairEpoch)FAIL('PAIRING_CANCELLED');}catch(e){const stored=await sessionStore.get(KEY);if(stored[KEY]&&stored[KEY].session===fresh.session)await sessionStore.remove(KEY);throw e;}}
   catch(e){try{await request('/disconnect',{clientId,session:r.session});}catch(_){}throw e;}
   connection=fresh;last='Подключено к выбранному окну';await arm();return state();
  }catch(e){last=e&&e.jarvisCode==='PAIR_VERSION_MISMATCH'?'Версия расширения не совпадает с JARVIS. Обновите расширение и подключитесь снова.':'Подключение не подтверждено';throw e;}finally{pairing=false;}
 }
 async function pairNative(g,selection=null){if(selection!==null&&!['sole','focused'].includes(selection))FAIL('INVALID_PAIRING');if(!exact(g,['ticket','clientId','windowId','tabId'])||typeof g.ticket!=='string'||!CODE.test(g.ticket)||typeof g.clientId!=='string'||!TOKEN.test(g.clientId)||!isInt(g.windowId)||!isInt(g.tabId))FAIL('INVALID_PAIRING');return pair(g.ticket,g.windowId,g.tabId,g.clientId,selection);}
 function state(){const valid=!!connection&&now()<connection.expiresAt;return {connected:valid,windowId:valid?connection.windowId:null,provider:valid&&providerPin&&providerPin.doc?providerPin.hostname:null,version:valid?connection.version:extensionVersion(),protocol:PROTOCOL,message:connection&&!valid?'Срок подключения истёк':last};}
 async function disconnect(){await load();await drop('Не подключено',true,false);return state();}
 async function register(msg,sender){await load();const c=connection;if(!c||!exact(msg,['type','documentKey','url'])||msg.type!=='jarvis.media.register.v1'||!sender||sender.id!==api.runtime.id||typeof sender.documentId!=='string'||!ID.test(sender.documentId)||typeof msg.documentKey!=='string'||!TOKEN.test(msg.documentKey)||sender.url!==msg.url||!sender.tab||sender.tab.windowId!==c.windowId||(sender.documentLifecycle&&sender.documentLifecycle!=='active'))return {ok:false};
  const deadline=Math.min(c.expiresAt,now()+1500);
  if(sender.frameId===0){
   const kind=mediaUrl(msg.url)?'media':searchQuery(msg.url)!==null?'youtube-search':null;
   if(sender.tab.url!==msg.url||!kind)return {ok:false};try{await tabExact(c,{windowId:c.windowId,tabId:sender.tab.id,expectedUrl:msg.url},deadline,true);}catch(_){return {ok:false};}
   if(connection!==c)return {ok:false};
   const previous=docs.get(sender.tab.id)||(viewingPin&&viewingPin.c===c&&viewingPin.tabId===sender.tab.id?viewingPin.doc:null);
   // Re-identifying the exact same top document (for a normal pause/play
   // command) must not revoke a separately authorized read-only observer.
   if(previous&&!previous.provider&&previous.windowId===c.windowId&&previous.documentId===sender.documentId&&previous.documentKey===msg.documentKey&&previous.url===msg.url&&previous.kind===kind){docs.set(sender.tab.id,previous);return {ok:true};}
   if(viewingPin&&viewingPin.tabId===sender.tab.id)viewingPin=null;
   docs.set(sender.tab.id,{tabId:sender.tab.id,windowId:c.windowId,documentId:sender.documentId,documentKey:msg.documentKey,url:msg.url,provider:false,kind});return {ok:true};
  }
  const pin=providerPin;
  if(!pin||sender.tab.id!==pin.tabId||sender.tab.url!==pin.topUrl||sender.frameId!==pin.frameId||sender.documentId!==pin.documentId||msg.url!==pin.frameUrl||!providerUrl(msg.url,pin.hostname))return {ok:false};
  try{await verifyProvider(c,pin,deadline);}catch(_){return {ok:false};}if(connection!==c||providerPin!==pin)return {ok:false};
  pin.doc={tabId:pin.tabId,windowId:pin.windowId,documentId:pin.documentId,documentKey:msg.documentKey,url:msg.url,provider:true,topUrl:pin.topUrl};return {ok:true};
 }
 async function identifyTop(c,a,deadline){
  docs.delete(a.tabId);grants.delete(a.tabId);await tabExact(c,a,deadline,true);guard(c,deadline);
  let result;try{result=await api.tabs.sendMessage(a.tabId,{type:'jarvis.media.identify.v1',expectedUrl:a.expectedUrl},{frameId:0});}catch(_){FAIL('PLAYER_UNAVAILABLE');}
  guard(c,deadline);const doc=docs.get(a.tabId);if(!result||result.status!=='ok'||!doc||doc.url!==a.expectedUrl||doc.kind!==(mediaUrl(a.expectedUrl)?'media':'youtube-search'))FAIL('PLAYER_UNAVAILABLE');return doc;
 }
 async function providerPermission(hostname){return !!(api.permissions&&api.permissions.contains&&await api.permissions.contains({permissions:VK_PERMISSIONS,origins:[`https://${hostname}/*`]}));}
 async function verifyProvider(c,pin,deadline){
  await tabExact(c,{windowId:pin.windowId,tabId:pin.tabId,expectedUrl:pin.topUrl},deadline,true);
  if(!VK.has(pin.hostname)||!(await providerPermission(pin.hostname)))FAIL('PROVIDER_PERMISSION_REQUIRED');guard(c,deadline);
  if(!api.webNavigation||!api.webNavigation.getAllFrames)FAIL('PROVIDER_PERMISSION_REQUIRED');
  const frames=await api.webNavigation.getAllFrames({tabId:pin.tabId});guard(c,deadline);if(!Array.isArray(frames))FAIL('PROVIDER_UNAVAILABLE');
  const tops=frames.filter(f=>f&&f.frameId===0&&f.parentFrameId===-1&&f.url===pin.topUrl&&f.documentId===pin.topDocumentId&&f.documentLifecycle==='active'&&!f.errorOccurred);
  const candidates=frames.filter(f=>f&&f.parentFrameId===0&&f.frameId!==0&&providerUrl(f.url,pin.hostname===LOSTFILM?LOSTFILM:null)&&typeof f.documentId==='string'&&ID.test(f.documentId)&&f.documentLifecycle==='active'&&!f.errorOccurred);
  if([CDN,LOSTFILM].includes(pin.hostname)&&candidates.length===1&&candidates[0].parentDocumentId!==pin.topDocumentId)FAIL('STALE_PROVIDER_DOCUMENT');
  if(tops.length!==1||candidates.length!==1||!providerUrl(candidates[0].url,pin.hostname))FAIL('PROVIDER_AMBIGUOUS_OR_UNAVAILABLE');
  const frame=candidates[0];if(pin.documentId&&(frame.documentId!==pin.documentId||frame.frameId!==pin.frameId||frame.url!==pin.frameUrl))FAIL('STALE_PROVIDER_DOCUMENT');
  // Independently bind the webNavigation frame to the one visible iframe.
  // No provider URL is returned to the desktop bridge or persisted.
  let visible;try{visible=await api.tabs.sendMessage(pin.tabId,{type:'jarvis.media.provider.v1',expectedUrl:pin.topUrl,expectedFrameUrl:frame.url},{documentId:pin.topDocumentId});}catch(_){FAIL('PROVIDER_UNAVAILABLE');}
  guard(c,deadline);await tabExact(c,{windowId:pin.windowId,tabId:pin.tabId,expectedUrl:pin.topUrl},deadline,true);
  if(!exact(visible,['status'],['hostname'])||visible.status!=='ok'||visible.hostname!==pin.hostname)FAIL('PROVIDER_AMBIGUOUS_OR_UNAVAILABLE');
  return frame;
 }
 async function discoverProvider(){await load();const c=connection;if(!c)FAIL('PAIR_REQUIRED');const deadline=Math.min(c.expiresAt,now()+3500);await windowExact(c,c.windowId,deadline);
  const list=await api.tabs.query({windowId:c.windowId,active:true});guard(c,deadline);if(!Array.isArray(list)||list.length!==1)FAIL('AMBIGUOUS_ACTIVE_TAB');const tab=list[0],u=parsed(tab.url);
  if(!u||!SPN.has(u.hostname)||!mediaUrl(tab.url)||exposed(tab.url)!==tab.url)FAIL('OPEN_SPN_EPISODE');
  const a={windowId:c.windowId,tabId:tab.id,expectedUrl:tab.url};const top=await identifyTop(c,a,deadline);await tabExact(c,a,deadline,true);
  const found=await providerInTop(c,a,top,deadline);
  if(found.status!=='ok')FAIL('PROVIDER_AMBIGUOUS_OR_UNAVAILABLE');
  providerDiscovery=discoveryFor(c,a,top,found.hostname);
  return {status:'available',hostname:found.hostname};
 }
 function discoveryFor(c,a,top,hostname){return {windowId:c.windowId,tabId:a.tabId,topUrl:a.expectedUrl,topDocumentId:top.documentId,hostname,expiresAt:Math.min(c.expiresAt,now()+60000)};}
 async function providerInTop(c,a,top,deadline){
  await mediaDocGuard(c,a,top,deadline);
  let reply;try{reply=await api.tabs.sendMessage(a.tabId,{type:'jarvis.media.provider.v1',expectedUrl:a.expectedUrl},{documentId:top.documentId});}catch(_){reply={status:'unavailable'};}
  await mediaDocGuard(c,a,top,deadline);
  if(!exact(reply,['status'],['hostname','reason']))return {status:'unavailable'};
  if(reply.status==='ok'&&VK.has(reply.hostname)&&(![CDN,LOSTFILM].includes(reply.hostname)||seriesIdentity(a.expectedUrl)))return reply;
  return {status:['manual_required','stale'].includes(reply.status)?reply.status:'unavailable',...(['provider_missing','provider_ambiguous','challenge_unverified'].includes(reply.reason)&&reply.status==='unavailable'?{reason:reply.reason}:{})};
 }
 async function enableProvider(hostname,automatic=null,limit=Infinity,readOnlyReattach=false){await load();const c=connection,discovery=providerDiscovery;
  if(!c||!discovery||discovery.hostname!==hostname||!VK.has(hostname)||now()>=discovery.expiresAt){if(!automatic)clearProviderProof();FAIL('PROVIDER_DISCOVERY_EXPIRED');}
  if(automatic&&(approvedPlayer!==automatic||automatic.tabId!==discovery.tabId||automatic.hostname!==hostname))FAIL('STALE_PROVIDER_DOCUMENT');
  const deadline=Math.min(discovery.expiresAt,now()+6000,limit);try{
   const top=docs.get(discovery.tabId);if(!top||top.documentId!==discovery.topDocumentId||top.url!==discovery.topUrl)FAIL('STALE_PROVIDER_DOCUMENT');
   const frame=await verifyProvider(c,discovery,deadline);guard(c,deadline);
   if(providerDiscovery!==discovery||(automatic&&approvedPlayer!==automatic))FAIL('STALE_PROVIDER_DOCUMENT');
   if(!readOnlyReattach&&[CDN,LOSTFILM].includes(hostname)&&automatic&&automatic.topDocumentId===discovery.topDocumentId&&automatic.documentId!==frame.documentId)FAIL('STALE_PROVIDER_DOCUMENT');
   const pin={...discovery,frameId:frame.frameId,documentId:frame.documentId,frameUrl:frame.url,doc:null};providerPin=pin;
   if(!api.scripting||!api.scripting.executeScript)FAIL('PROVIDER_PERMISSION_REQUIRED');
   const injected=await api.scripting.executeScript({target:{tabId:pin.tabId,documentIds:[pin.documentId]},files:['player.js']});guard(c,deadline);
   if(!Array.isArray(injected)||injected.length!==1||injected[0].documentId!==pin.documentId||injected[0].frameId!==pin.frameId)FAIL('PROVIDER_UNAVAILABLE');
   await verifyProvider(c,pin,deadline);guard(c,deadline);
   const reply=await api.tabs.sendMessage(pin.tabId,{type:'jarvis.media.identify.v1',expectedUrl:pin.frameUrl},{documentId:pin.documentId});guard(c,deadline);await verifyProvider(c,pin,deadline);
   if(providerDiscovery!==discovery||(automatic&&approvedPlayer!==automatic)||providerPin!==pin||!reply||reply.status!=='ok'||!pin.doc)FAIL('PROVIDER_UNAVAILABLE');
   let ready;
   if(hostname===LOSTFILM&&!automatic&&!readOnlyReattach){
    const observed=await askMedia(c,{windowId:pin.windowId,tabId:pin.tabId,expectedUrl:pin.topUrl,action:'probe'},pin.doc,deadline);
    ready=observed.status==='ok';
    if(providerPin!==pin||providerDiscovery!==discovery)FAIL('STALE_PROVIDER_DOCUMENT');
   }
   approvedPlayer={tabId:pin.tabId,hostname,topDocumentId:pin.topDocumentId,documentId:pin.documentId};return {status:'connected',hostname,...(ready===undefined?{}:{ready})};
  }catch(e){if(automatic){
    // Reattachment is read-only. Preserve the already explicit, exact-tab
    // grant on transient frame replacement; never request new permission.
    if(connection===c&&approvedPlayer===automatic){providerPin=null;providerDiscovery=null;}
   }else if(connection===c&&providerDiscovery===discovery)clearProviderProof();throw e;}
 }
 async function mediaDocGuard(c,a,doc,deadline){await tabExact(c,a,deadline,true);guard(c,deadline);
  if(doc.provider){const pin=providerPin;if(!pin||pin.doc!==doc||pin.topUrl!==a.expectedUrl)FAIL('STALE_DOCUMENT');await verifyProvider(c,pin,deadline);}
  else if(docs.get(a.tabId)!==doc)FAIL('STALE_DOCUMENT');guard(c,deadline);
 }
 async function askMedia(c,a,doc,deadline){await mediaDocGuard(c,a,doc,deadline);const msg={type:'jarvis.media.v1',action:a.action,expectedUrl:doc.url,documentKey:doc.documentKey,deadlineMs:deadline};
  if(doc.provider){msg.providerPermitted=true;msg.providerParentVerified=true;msg.topEpisodeUrl=a.expectedUrl;}if(has(a,'value'))msg.value=a.action==='subtitles'?(a.value?'on':'off'):a.value;
  guard(c,deadline);let response;try{response=await api.tabs.sendMessage(a.tabId,msg,{documentId:doc.documentId});}catch(_){FAIL('UNKNOWN_MEDIA_RESULT');}
  guard(c,deadline);await mediaDocGuard(c,a,doc,deadline);const result=mediaResult(response);
   const proof=result.state?.audioSelection,control=result.state?.audioControl,phase=result.state?.startPhase;
   if(result.reason==='resume_available'&&(a.action!=='resumeProbe'||!doc.provider||parsed(doc.url)?.hostname!==CDN))FAIL('INVALID_MEDIA_REPLY');
   if(phase&&(!doc.provider||parsed(doc.url)?.hostname!==CDN||
       (a.action==="probe"?!["center-watch","center-video"].includes(phase):
        a.action==="playCenter"?!["clicked-paused","clicked-playing"].includes(phase):
        a.action==="play"?phase!=="clicked-paused":true)))FAIL("INVALID_MEDIA_REPLY");
   if(a.action==="playCenter"&&result.status==="ok"&&!phase)FAIL("INVALID_MEDIA_REPLY");
   if(control&&(!doc.provider||parsed(doc.url)?.hostname!==CDN||
       (a.action==="probe"?control!=="chip":a.action==="audioMenu"?control!=="chip-ready":true)))FAIL("INVALID_MEDIA_REPLY");
   if(a.action==="audioMenu"&&result.status==="ok"&&control!=="chip-ready")FAIL("INVALID_MEDIA_REPLY");
   if(proof&&(a.action!=="audioTrack"||!doc.provider||parsed(doc.url)?.hostname!==CDN||
      (a.value==="next"?proof.after!==(proof.before+1)%proof.count:proof.label!==a.value.slice(5))))FAIL("INVALID_MEDIA_REPLY");
   if(a.action==="audioTrack"&&result.status==="ok"&&!proof)FAIL("INVALID_MEDIA_REPLY");
   return result;
 }
 async function waitForVideo(c,a,doc,deadline,ms){
  const until=Math.min(now()+ms,deadline-700);
  for(;;){
   const result=await askMedia(c,a,doc,deadline);
   if(result.status!=='unavailable'||['embedded_start_required','embedded_start_available','embedded_start_structure','embedded_start_hidden','embedded_start_occluded','embedded_start_ambiguous','resume_required','resume_available'].includes(result.reason)||['player_ambiguous','provider_ambiguous','challenge_unverified'].includes(result.reason)||(result.reason==='ad_active'&&seriesIdentity(a.expectedUrl))||now()>=until)return result;
   await delay(300);
  }
 }
 // A fresh explicit ordinal may refer to the currently displayed result page
 // even if the desktop's previous volatile search receipt is absent/expired.
 // The original query and URL remain inside the worker; only exact selected
 // watch target and status may be returned. No new search or tab is allowed.
 async function selectCurrentOrdinal(c,a,deadline){
  const proof=hiddenAnchor;
  if(!proof||proof.c!==c||proof.id!==a.tabId||proof.key!==a.anchorKey||a.windowId!==c.windowId||
     now()>=proof.expires||proof.attention!==attention)return {status:'stale'};
  const query=searchQuery(proof.url);
  if(query===null){if(hiddenAnchor===proof)hiddenAnchor=null;return {status:'not_found'};}
  const target={windowId:a.windowId,tabId:a.tabId,expectedUrl:proof.url};
  const valid=()=>{guard(c,deadline);return hiddenAnchor===proof&&proof.attention===attention&&now()<proof.expires;};
  let sent=false;
  try{
   await tabExact(c,target,deadline,true);
   if(!valid())return {status:'stale'};
   const doc=await identifyTop(c,target,deadline);
   if(!valid()||doc.kind!=='youtube-search')return {status:'stale'};
   const common={documentKey:doc.documentKey,expectedUrl:proof.url,query,deadlineMs:deadline,selectorKind:'ordinal',selector:a.index};
   // Use the exact live rendered result snapshot twice, and re-read it in
   // the same content document immediately before the single navigation.
   let match;try{match=await api.tabs.sendMessage(a.tabId,{type:'jarvis.youtube.searchCandidate.v1',...common},{documentId:doc.documentId});}catch(_){return {status:'unavailable'};}
   await tabExact(c,target,deadline,true);
   if(!valid()||docs.get(a.tabId)!==doc)return {status:'stale'};
   if(exact(match,['status'])&&SEARCH_STATUS.has(match.status))return {status:match.status};
   if(!exact(match,['status','videoId'])||match.status!=='ok'||typeof match.videoId!=='string'||!/^[A-Za-z0-9_-]{11}$/.test(match.videoId))FAIL('INVALID_SEARCH_REPLY');
   const watch='https://www.youtube.com/watch?v='+match.videoId;
   // Consume authority before sending; any later failure is uncertain, not
   // permission for retry. Tab update during navigation clears old receipts.
   if(!valid())return {status:'stale'};
   hiddenAnchor=null;searchContext=null;sent=true;
   let selection;
   try{selection=await api.tabs.sendMessage(a.tabId,{type:'jarvis.youtube.selectResult.v1',...common,videoId:match.videoId},{documentId:doc.documentId});}catch(_){selection=null;}
   guard(c,deadline);
   if(exact(selection,['status'])&&SEARCH_STATUS.has(selection.status)&&selection.status!=='unknown')return {status:selection.status};
   const verified=await committed(c,a.tabId,a.windowId,watch,deadline,proof.url);
   if(verified.active!==true||verified.url!==watch||proof.attention!==attention)FAIL('UNKNOWN_RESULT');
   return {status:'opened',windowId:verified.windowId,tabId:verified.tabId,url:verified.url,active:true,videoId:match.videoId};
  }catch(e){if(sent)throw e;return {status:'stale'};}
  finally{if(hiddenAnchor===proof)hiddenAnchor=null;}
 }
 async function execute(c,op,a,deadline){guard(c,deadline);if(!validArgs(op,a))FAIL('INVALID_REQUEST');
  if(op==='current'||op==='tabs'){
   const windowId=op==='current'?c.windowId:a.windowId;await windowExact(c,windowId,deadline);const list=await api.tabs.query(op==='current'?{windowId,active:true}:{windowId});guard(c,deadline);
   if(!Array.isArray(list)||list.some(t=>!t||!isInt(t.id)||!isInt(t.index)||t.windowId!==windowId||t.incognito===true))FAIL('INVALID_TAB_LIST');
   if(op==='current'){if(list.length!==1||list[0].active!==true)FAIL('AMBIGUOUS_ACTIVE_TAB');return currentTab(c,list[0]);}
   return {windowId,tabs:list.slice().sort((x,y)=>(x.index-y.index)||(x.id-y.id)).map(publicTab)};
  }
  if(op==='youtubeSelectCurrentOrdinal')return selectCurrentOrdinal(c,a,deadline);
  if(op==='youtubeNew')return openYoutubeSeparately(c,a,deadline);
  if(op==='spnNew')return openSpnSeparately(c,a,deadline);
  if(op==='spnFind')return findSpnSeparately(c,a,deadline);
  const active=op!=='activate'&&op!=='close';
  try{await tabExact(c,a,deadline,active);guard(c,deadline);}catch(e){
   if(['youtubeAttest','youtubeRevalidate'].includes(op))watchAttestation=null;
   const pin=viewingPin;
   if(['viewingProbe','viewingStop'].includes(op)&&pin&&pin.c===c&&pin.windowId===a.windowId&&pin.tabId===a.tabId&&pin.url===a.expectedUrl&&pin.doc.documentId===a.documentId&&pin.key===a.viewingKey)viewingPin=null;
   throw e;
  }
  if(op==='youtubeAttest'||op==='youtubeRevalidate'){
   // Read-only proof, never navigation authority. Consume any prior proof
   // before the asynchronous recheck, including failed revalidations.
   const previous=watchAttestation;watchAttestation=null;
   if(op==='youtubeRevalidate'&&(!previous||previous.c!==c||previous.key!==a.proofKey||previous.tabId!==a.tabId||previous.windowId!==a.windowId||previous.url!==a.expectedUrl||now()>=previous.expires))return {status:'stale'};
   const doc=await identifyTop(c,a,deadline);guard(c,deadline);
   if(doc.kind!=='media'||!TOKEN.test(doc.documentId)||!TOKEN.test(doc.documentKey))return {status:'stale'};
   if(op==='youtubeRevalidate'&&(previous.documentId!==doc.documentId||previous.documentKey!==doc.documentKey))return {status:'stale'};
   let hello;try{hello=await api.tabs.sendMessage(a.tabId,{type:'jarvis.media.hello.v1',expectedUrl:a.expectedUrl},{documentId:doc.documentId});}catch(_){return {status:'stale'};}
   guard(c,deadline);await tabExact(c,a,deadline,true);
   if(docs.get(a.tabId)!==doc||!exact(hello,['documentKey','url'])||hello.documentKey!==doc.documentKey||hello.url!==a.expectedUrl)return {status:'stale'};
   if(op==='youtubeRevalidate'){if(now()>=previous.expires)return {status:'stale'};return {status:'verified'};}
   const proofKey=random();if(typeof proofKey!=='string'||!TOKEN.test(proofKey))FAIL('INVALID_CONTEXT_KEY');
   watchAttestation={c,key:proofKey,tabId:a.tabId,windowId:a.windowId,url:a.expectedUrl,documentId:doc.documentId,documentKey:doc.documentKey,expires:Math.min(c.expiresAt,now()+30000)};
   return {status:'attested',proofKey};
  }
  if(op==='youtubeRemember'){
   searchContext=null;
   // Identify the exact, fully loaded top-level result document before retaining authority.
   const doc=await identifyTop(c,a,deadline);guard(c,deadline);
   if(doc.kind!=='youtube-search')FAIL('STALE_DOCUMENT');
   await tabExact(c,a,deadline,true);
   if(docs.get(a.tabId)!==doc)FAIL('STALE_DOCUMENT');
   const contextKey=random();if(typeof contextKey!=='string'||!TOKEN.test(contextKey))FAIL('INVALID_CONTEXT_KEY');
   searchContext={attention,c,key:contextKey,tabId:a.tabId,windowId:a.windowId,url:a.expectedUrl,query:a.query,
      documentId:doc.documentId,documentKey:doc.documentKey,expires:Math.min(c.expiresAt,now()+300000)};
   return {status:'remembered',contextKey};
  }
   if(op==='youtubeListContext'||op==='youtubeSelectListed'){
    const ctx=searchContext;
    if(!ctx||ctx.c!==c||ctx.key!==a.contextKey||ctx.tabId!==a.tabId||ctx.windowId!==a.windowId||ctx.url!==a.expectedUrl||ctx.query!==a.query||now()>=ctx.expires)return {status:'stale'};
    const existing=ctx.listProof;
    if(op==='youtubeListContext')ctx.listProof=null;
    else if(!existing||existing.key!==a.listKey||now()>=existing.expires||!existing.confirmable||a.index>existing.rows.length)return {status:'stale'};
    const doc=await identifyTop(c,a,deadline);guard(c,deadline);
    if(searchContext!==ctx||ctx.documentId!==doc.documentId||ctx.documentKey!==doc.documentKey||now()>=ctx.expires){searchContext=null;return {status:'stale'};}
    if(doc.kind!=='youtube-search')return {status:'stale'};
    await tabExact(c,a,deadline,true);
    const common={documentKey:doc.documentKey,expectedUrl:a.expectedUrl,query:a.query,deadlineMs:deadline};
    if(op==='youtubeListContext'){
      let listed;try{listed=await api.tabs.sendMessage(a.tabId,{type:'jarvis.youtube.searchList.v1',...common},{documentId:doc.documentId});}
      catch(_){return {status:'unavailable'};}
      guard(c,deadline);await tabExact(c,a,deadline,true);
      if(searchContext!==ctx||docs.get(a.tabId)!==doc||now()>=ctx.expires)return {status:'stale'};
      if(exact(listed,['status'])&&SEARCH_STATUS.has(listed.status))return {status:listed.status};
      if(!validListResult(listed))FAIL('INVALID_SEARCH_LIST_REPLY');
       const entropy=random();if(typeof entropy!=='string'||!TOKEN.test(entropy)||!Number.isSafeInteger(++listSerial))FAIL('INVALID_CONTEXT_KEY');
       const listKey=entropy.slice(0,72)+'-'+listSerial;if(!TOKEN.test(listKey))FAIL('INVALID_CONTEXT_KEY');
      const rows=listed.rows.map(r=>({title:r.title,videoId:r.videoId}));
      ctx.listProof={key:listKey,rows,confirmable:listed.confirmable,expires:Math.min(ctx.expires,now()+60000)};
      // Do not expose video IDs, links, URL parameters or hidden item metadata.
      return {status:'listed',listKey,items:rows.map(r=>r.title),limited:listed.limited,confirmable:listed.confirmable};
    }
    if(ctx.listProof!==existing||now()>=existing.expires)return {status:'stale'};
    const item=existing.rows[a.index-1],target='https://www.youtube.com/watch?v='+item.videoId;
    guard(c,deadline);
    searchContext=null; // one-shot before potentially submitted navigation
    let selection;
    try{selection=await api.tabs.sendMessage(a.tabId,{type:'jarvis.youtube.selectListed.v1',...common,index:a.index,revisionRows:existing.rows,title:item.title,videoId:item.videoId},{documentId:doc.documentId});}
    catch(_){selection=null;}
    guard(c,deadline);
    if(exact(selection,['status'])&&SEARCH_STATUS.has(selection.status)&&selection.status!=='unknown')return {status:selection.status};
    const verified=await committed(c,a.tabId,a.windowId,target,deadline,a.expectedUrl);
    if(verified.active!==true||verified.url!==target)FAIL('UNKNOWN_RESULT');
    return {status:'opened',windowId:verified.windowId,tabId:verified.tabId,url:verified.url,active:true,videoId:item.videoId};
   }
  if(op==='youtubeSelect'||op==='youtubeSelectContext'||op==='youtubeSelectOrdinal'){
   const ordinal=op==='youtubeSelectOrdinal',contextual=ordinal||op==='youtubeSelectContext';
   const ctx=contextual?searchContext:null;
   if(contextual&&(!ctx||ctx.c!==c||ctx.key!==a.contextKey||ctx.tabId!==a.tabId||ctx.windowId!==a.windowId
       ||ctx.url!==a.expectedUrl||ctx.query!==a.query||now()>=ctx.expires))return {status:'stale'};
   const doc=await identifyTop(c,a,deadline);guard(c,deadline);
   if(contextual&&(searchContext!==ctx||ctx.documentId!==doc.documentId||ctx.documentKey!==doc.documentKey||now()>=ctx.expires)){
      searchContext=null;return {status:'stale'};
   }
   if(doc.kind!=='youtube-search')FAIL('STALE_DOCUMENT');
   await tabExact(c,a,deadline,true);
   const common={documentKey:doc.documentKey,expectedUrl:a.expectedUrl,query:a.query,deadlineMs:deadline};
   if(contextual){common.selectorKind=a.selectorKind;common.selector=a.selector;}
   if(ordinal){
    const win=await windowExact(c,a.windowId,deadline);
    if(!win.focused||win.state==='minimized'||ctx.attention!==attention||ctx!==searchContext)return {status:'stale'};
    common.ordinalReceipt=ctx.key;
   }
   let match;try{match=await api.tabs.sendMessage(a.tabId,{type:ordinal?'jarvis.youtube.ordinalCandidate.v1':'jarvis.youtube.searchCandidate.v1',...common},{documentId:doc.documentId});}
   catch(_){return {status:'unavailable'};}
   guard(c,deadline);await tabExact(c,a,deadline,true);
   if(docs.get(a.tabId)!==doc)FAIL('STALE_DOCUMENT');
   if(contextual&&(searchContext!==ctx||now()>=ctx.expires))return {status:'stale'};
   if(exact(match,['status'])&&SEARCH_STATUS.has(match.status))return {status:match.status};
   if(!exact(match,['status','videoId'])||match.status!=='ok'||typeof match.videoId!=='string'||!/^[A-Za-z0-9_-]{11}$/.test(match.videoId))FAIL('INVALID_SEARCH_REPLY');
   // Final typed navigation is performed by the exact old document,
   // which independently re-reads the unique candidate. Never use a
   // later document/tab or retry a possibly sent navigation.
   guard(c,deadline);const target='https://www.youtube.com/watch?v='+match.videoId;
   if(ordinal){
    const win=await windowExact(c,a.windowId,deadline),tab=await tabExact(c,a,deadline,true);
    if(!win.focused||win.state==='minimized'||tab.pendingUrl||ctx.attention!==attention||
       ctx!==searchContext||docs.get(a.tabId)!==doc||now()>=ctx.expires)return {status:'stale'};
   }
   // A potentially submitted selection consumes the context; never replay it.
   if(contextual)searchContext=null;
   let selection;
   try{selection=await api.tabs.sendMessage(a.tabId,{type:ordinal?'jarvis.youtube.ordinalCommit.v1':'jarvis.youtube.selectResult.v1',...common,videoId:match.videoId},{documentId:doc.documentId});}
   catch(_){selection=null;} // document may have navigated; read-only verification below
   guard(c,deadline);
   if(exact(selection,['status'])&&SEARCH_STATUS.has(selection.status)&&selection.status!=='unknown')return {status:selection.status};
   // Only the exact target can establish a confirmed result; lost/sent/
   // malformed acknowledgment alone never implies success.
   const verified=await committed(c,a.tabId,a.windowId,target,deadline,a.expectedUrl);
   if(ordinal && (attention!==ctx.attention || (await windowExact(c,a.windowId,deadline)).focused!==true || attention!==ctx.attention))FAIL('UNKNOWN_RESULT');
   if(verified.active!==true||verified.url!==target)FAIL('UNKNOWN_RESULT');
   return {status:'opened',windowId:verified.windowId,tabId:verified.tabId,url:verified.url,active:true,videoId:match.videoId};
  }
  if(op==='navigate'||op==='new'){
   // Both mutate only an explicitly verified current anchor. No retries if
   // Chrome accepts the request but navigation later redirects or times out.
   const changed=op==='new'?await api.tabs.create({windowId:a.windowId,url:a.url,active:true}):await api.tabs.update(a.tabId,{url:a.url});guard(c,deadline);
   if(!changed||!isInt(changed.id)||changed.windowId!==a.windowId||(op==='navigate'&&changed.id!==a.tabId))FAIL('UNKNOWN_RESULT');
   return committed(c,changed.id,a.windowId,a.url,deadline,op==='navigate'?a.expectedUrl:null);
  }
  if(op==='activate'){
   await api.tabs.update(a.tabId,{active:true});guard(c,deadline);const tab=await tabExact(c,a,deadline,true);return publicTab(tab);
  }
  if(op==='close'){
   await api.tabs.remove(a.tabId);guard(c,deadline);let absent=false;
   try{await api.tabs.get(a.tabId);}catch(e){absent=/No tab with id|Invalid tab ID/i.test(String(e&&e.message||e));}
   guard(c,deadline);if(!absent)FAIL('UNKNOWN_RESULT');invalidate(a.tabId);return {windowId:a.windowId,tabId:a.tabId,closed:true};
  }
  if(op==='spnEpisodeList'){
   // Exact active top episode only; a list action must never navigate or create tabs.
   const top=await identifyTop(c,a,deadline);await mediaDocGuard(c,a,top,deadline);
   if(top.kind!=='media'||top.provider||!seriesIdentity(top.url))FAIL('STALE_DOCUMENT');
   const message={type:'jarvis.spn.episodeList.v1',expectedUrl:a.expectedUrl,documentKey:top.documentKey,deadlineMs:deadline};
   guard(c,deadline);let reply;
   try{reply=await api.tabs.sendMessage(a.tabId,message,{documentId:top.documentId});}
   catch(_){return {status:'unknown'};}
   await mediaDocGuard(c,a,top,deadline);
   // No DOM data, path, or untrusted error detail traverses the bridge.
   if(!exact(reply,['status'])||!['opened','already_open','unavailable','manual_required','unknown','stale'].includes(reply.status))FAIL('INVALID_EPISODE_LIST_REPLY');
   return {status:reply.status};
  }
  if(op==='spnFocus'){
   // Explicit SPN open/start only. Never focus on media probes. The
   // browser's focus state is verified; no always-on-top or size changes.
   let initial=await windowExact(c,a.windowId,deadline);
   await tabExact(c,a,deadline,true);guard(c,deadline);
   if(initial.focused!==true||initial.state==='minimized'){
    const changed=await api.windows.update(a.windowId,{focused:true});guard(c,deadline);
    if(!changed||changed.id!==a.windowId||changed.incognito===true||changed.type!=='normal')FAIL('UNKNOWN_RESULT');
   }
   const verified=await windowExact(c,a.windowId,deadline);
   const tab=await tabExact(c,a,deadline,true);
   const final=await windowExact(c,a.windowId,deadline);guard(c,deadline);
   if(verified.focused!==true||final.focused!==true||verified.state==='minimized'||final.state==='minimized')FAIL('UNKNOWN_RESULT');
   return {...publicTab(tab),focused:true};
  }
  if(op==='windowFullscreen'){
   const initial=await windowExact(c,a.windowId,deadline);await tabExact(c,a,deadline,true);guard(c,deadline);
   if((initial.state==='fullscreen')===a.enabled)return {windowId:a.windowId,enabled:a.enabled};
   if(a.enabled)restoreWindowState=initial.state==='maximized'?'maximized':'normal';
   const w=await api.windows.update(a.windowId,{state:a.enabled?'fullscreen':restoreWindowState||'normal'});guard(c,deadline);if(!w||w.id!==a.windowId)FAIL('UNKNOWN_RESULT');
   const verified=await windowExact(c,a.windowId,deadline);await tabExact(c,a,deadline,true);if((verified.state==='fullscreen')!==a.enabled)FAIL('UNKNOWN_RESULT');if(!a.enabled)restoreWindowState=null;return {windowId:a.windowId,enabled:a.enabled};
  }
  if(['viewingStart','viewingProbe','viewingStop'].includes(op)){
   let pin=viewingPin;
   if(op==='viewingStart'){
    if(pin&&now()<pin.expires)FAIL('VIEWING_ALREADY_ACTIVE');
    const top=await identifyTop(c,a,deadline);await mediaDocGuard(c,a,top,deadline);
    if(top.provider||typeof top.documentId!=='string'||!TOKEN.test(top.documentId))FAIL('UNSUPPORTED_VIEWING_SITE');
    const key=random();if(typeof key!=='string'||!TOKEN.test(key))FAIL('INVALID_VIEWING_KEY');
    pin={c,tabId:a.tabId,windowId:a.windowId,url:a.expectedUrl,doc:top,key,expires:now()+30000};viewingPin=pin;
   }else if(!pin||pin.c!==c||pin.tabId!==a.tabId||pin.windowId!==a.windowId||pin.url!==a.expectedUrl||pin.doc.documentId!==a.documentId||pin.key!==a.viewingKey||now()>=pin.expires)FAIL('STALE_VIEWING_TARGET');
   try{await mediaDocGuard(c,a,pin.doc,deadline);}catch(e){if(viewingPin===pin)viewingPin=null;throw e;}
   if(viewingPin!==pin)FAIL('STALE_VIEWING_TARGET');
   const mode=op==='viewingStart'?'start':op==='viewingProbe'?'probe':'stop';
   let raw;try{raw=await api.tabs.sendMessage(a.tabId,{type:'jarvis.viewing.v1',mode,expectedUrl:pin.url,documentKey:pin.doc.documentKey,viewingKey:pin.key,deadlineMs:deadline},{documentId:pin.doc.documentId});}catch(_){if(viewingPin===pin)viewingPin=null;FAIL('VIEWING_UNAVAILABLE');}
   try{guard(c,deadline);await mediaDocGuard(c,a,pin.doc,deadline);}catch(e){if(viewingPin===pin)viewingPin=null;throw e;}if(viewingPin!==pin)FAIL('STALE_VIEWING_TARGET');
   const out=viewingReply(raw);
   if(out.status==='ok'){pin.expires=now()+30000;if(mode==='stop')FAIL('INVALID_VIEWING_REPLY');}
   else viewingPin=null;
   return {windowId:a.windowId,tabId:a.tabId,url:a.expectedUrl,documentId:pin.doc.documentId,viewingKey:pin.key,...out};
  }
  if(op==='media'){
   if(!mediaUrl(a.expectedUrl))FAIL('UNSUPPORTED_MEDIA_SITE');let doc,result;
   if(a.action==='probe'||a.action==='resumeProbe'){
    const priorGrant=grants.get(a.tabId);if(priorGrant&&resumeOnly.has(priorGrant)){resumeOnly.delete(priorGrant);grants.delete(a.tabId);}
    const top=await identifyTop(c,a,deadline);doc=top;result=await askMedia(c,a,top,deadline);
    const episode=seriesIdentity(a.expectedUrl);
    const approval=approvedPlayer;
    // Only a read-only probe can repair a stale provider document. A
    // mutation tied to an older document is never retargeted or retried.
    if(result.status==='unavailable'&&episode&&!['player_ambiguous','ad_active','challenge_unverified'].includes(result.reason)){
     const recoverable=new Set(['STALE_PROVIDER_DOCUMENT','STALE_DOCUMENT','PROVIDER_AMBIGUOUS_OR_UNAVAILABLE','PROVIDER_UNAVAILABLE','UNKNOWN_MEDIA_RESULT','PROVIDER_PERMISSION_REQUIRED']);
     const eligible=approval&&approval.tabId===a.tabId&&await providerPermission(approval.hostname);
     guard(c,deadline);
     if(eligible&&providerPin&&providerPin.tabId===a.tabId){
      const pin=providerPin;
      if(!pin.doc||pin.topUrl!==a.expectedUrl||pin.topDocumentId!==top.documentId){providerPin=null;}
      else try{
       doc=pin.doc;result=await waitForVideo(c,a,doc,deadline,4200);
      }catch(e){
       if(!recoverable.has(e&&e.jarvisCode))throw e;
       if(providerPin===pin)providerPin=null;
       doc=top;result={status:'unavailable'};
      }
     }
     // Recheck the current top before looking at a child; a challenge that
     // appeared while the iframe was loading must never be bypassed.
     if(result.status==='unavailable'&&doc===top&&!['player_ambiguous','ad_active','challenge_unverified'].includes(result.reason)){
      result=await askMedia(c,a,top,deadline);
      if(result.status==='unavailable'&&!['player_ambiguous','ad_active','challenge_unverified'].includes(result.reason)){
       let found=await providerInTop(c,a,top,deadline);
       if(found.status==='unavailable'&&!['provider_ambiguous','challenge_unverified'].includes(found.reason)){
        result=await waitForVideo(c,a,top,deadline,1800);
        if(result.status==='unavailable'&&!['player_ambiguous','ad_active','challenge_unverified'].includes(result.reason))found=await providerInTop(c,a,top,deadline);
       }
       if(result.status==='unavailable'&&!['player_ambiguous','ad_active','challenge_unverified'].includes(result.reason)){
        if(found.status==='manual_required'||found.status==='stale')result={status:found.status};
        else if(found.status==='unavailable'&&['provider_ambiguous','provider_missing','challenge_unverified'].includes(found.reason))result={status:'unavailable',reason:found.reason};
        else if(found.status==='ok'){
          // Browser-origin consent persists across transport failures, service-worker
          // restart and ordinary episode navigation. It is not a media action grant:
          // independently attest the active top, selected visible provider and exact
          // committed child before adding a fresh document-bound probe receipt.
          if(!(await providerPermission(found.hostname)))result={status:'provider_required',reason:'provider_permission'};
          else try{
           guard(c,deadline);
           const priorApproval=eligible&&approvedPlayer===approval&&found.hostname===approval.hostname?approval:null;
           providerDiscovery=discoveryFor(c,a,top,found.hostname);
           await enableProvider(found.hostname,priorApproval,deadline,true);
          guard(c,deadline);
          const pin=providerPin;
          if(!pin||!pin.doc||pin.topDocumentId!==top.documentId||pin.topUrl!==a.expectedUrl)FAIL('STALE_PROVIDER_DOCUMENT');
          doc=pin.doc;result=await waitForVideo(c,a,doc,deadline,4200);
         }catch(e){
          if(!recoverable.has(e&&e.jarvisCode))throw e;
          doc=top;result=e.jarvisCode==='PROVIDER_PERMISSION_REQUIRED'?{status:'provider_required',reason:'provider_permission'}:{status:'unavailable',reason:e.jarvisCode==='PROVIDER_AMBIGUOUS_OR_UNAVAILABLE'?'provider_ambiguous':'provider_unavailable'};
         }
        }
       }
      }
     }
    }else if(result.status==='unavailable'&&!(episode&&result.reason==='ad_active')&&!['player_ambiguous','challenge_unverified'].includes(result.reason))result=await waitForVideo(c,a,top,deadline,3300);
    if(a.documentId&&a.documentId!==doc.documentId)FAIL('STALE_DOCUMENT');
    if(result.status==='ok'&&a.action==='resumeProbe')FAIL('INVALID_MEDIA_REPLY');
    if(result.status==='ok'){
     resumeOnly.delete(doc);startOnly.delete(doc);playFollowup.delete(doc);centerOnly.delete(doc);
     if(["center-watch","center-video"].includes(result.state?.startPhase))centerOnly.add(doc);
     grants.set(a.tabId,doc);
    }
    else if(a.action==='probe'&&result.status==='unavailable'&&result.reason==='embedded_start_available'&&!result.state
       &&episode&&doc.provider&&providerPin&&providerPin.doc===doc&&providerPin.hostname===CDN){
      // Receipt from exact already-approved CDN child; play only, one use.
      resumeOnly.delete(doc);centerOnly.delete(doc);playFollowup.delete(doc);startOnly.add(doc);grants.set(a.tabId,doc);
    }
    else if(a.action==='resumeProbe'&&result.status==='unavailable'&&result.reason==='resume_available'&&!result.state&&episode&&doc.provider&&providerPin&&providerPin.doc===doc&&providerPin.hostname===CDN){
     startOnly.delete(doc);centerOnly.delete(doc);playFollowup.delete(doc);resumeOnly.add(doc);grants.set(a.tabId,doc);
    }
   }else{doc=grants.get(a.tabId);if(!doc||doc.documentId!==a.documentId||doc.windowId!==a.windowId||(!doc.provider&&doc.url!==a.expectedUrl)||(doc.provider&&doc.topUrl!==a.expectedUrl))FAIL('STALE_DOCUMENT');
    const initial=startOnly.has(doc),follow=playFollowup.has(doc),center=centerOnly.has(doc),resume=resumeOnly.has(doc);
    if(resume){resumeOnly.delete(doc);grants.delete(a.tabId);if(a.action!=='resumeSaved')FAIL('STALE_DOCUMENT');}
    if(a.action==='resumeSaved'&&!resume)FAIL('STALE_DOCUMENT');
    centerOnly.delete(doc);
    if(initial||follow){startOnly.delete(doc);playFollowup.delete(doc);grants.delete(a.tabId);if(a.action!=='play')FAIL('STALE_DOCUMENT');}
    if(a.action==='playCenter'&&(!center||initial||follow))FAIL('STALE_DOCUMENT');
    if(a.action==='playCenter')grants.delete(a.tabId);
    result=await askMedia(c,a,doc,deadline);
    if(a.action==='resumeSaved'&&result.status==='ok'&&(result.state.paused||result.state.ended||!(result.state.currentTime>5)))FAIL('INVALID_MEDIA_REPLY');
    if(result.state?.startPhase==="clicked-paused"){
     if(!(initial&&a.action==="play"||center&&a.action==="playCenter")||follow)FAIL("INVALID_MEDIA_REPLY");
     playFollowup.add(doc);grants.set(a.tabId,doc);
    }
   }
   if(result.status==='stale'||result.status==='unknown')grants.delete(a.tabId);
   // Worker-only typed attestation. Content reply cannot supply providerKind
   // (mediaResult exact schema rejects it). mediaDocGuard just reverified
   // this approved CDN child and its exact parent document.
   if(result.status==='ok'&&result.state&&doc.provider&&providerPin&&providerPin.doc===doc&&providerPin.hostname===CDN)
    result={...result,state:{...result.state,providerKind:"cdnvideohub"}};
   return {windowId:a.windowId,tabId:a.tabId,url:a.expectedUrl,documentId:doc.documentId,...result};
  }
  FAIL('INVALID_REQUEST');
 }
 function invalidate(tabId,change={}){if(watchAttestation&&watchAttestation.tabId===tabId)watchAttestation=null;if(hiddenAnchor&&hiddenAnchor.id===tabId)hiddenAnchor=null;if(searchContext&&searchContext.tabId===tabId)searchContext=null;if(viewingPin&&viewingPin.tabId===tabId)viewingPin=null;docs.delete(tabId);grants.delete(tabId);if(providerDiscovery&&providerDiscovery.tabId===tabId)providerDiscovery=null;if(providerPin&&providerPin.tabId===tabId)providerPin=null;
  // A grant follows navigation between canonical episodes in the same tab,
  // not tab closure or a trip to another site.
  if(approvedPlayer&&approvedPlayer.tabId===tabId&&(change.removed===true||[change.url,change.pendingUrl].some(u=>typeof u==='string'&&!seriesIdentity(u))))approvedPlayer=null;
 }
 async function removedWindow(windowId){await load();if(connection&&connection.windowId===windowId)await drop('Связанное окно закрыто',true);}
 async function pollOnce(){await load();const c=connection;if(!c||polling)return false;if(now()>=c.expiresAt){await drop('Срок подключения истёк',true);return false;}polling=true;let fastAfterResult=false,seriesRead=false;
  try{const response=await request('/poll',{clientId:c.clientId,session:c.session},10500);if(connection!==c)return false;if(!exact(response,['command']))FAIL('INVALID_POLL');const command=response.command;if(command===null)return true;
   if(!validEnvelope(command))FAIL('INVALID_POLL');if(c.seen.includes(command.id)||c.seen.length>=2048)FAIL('REPLAY_OR_LIMIT');
   const deadline=Math.min(c.expiresAt,now()+Math.max(0,command.ttlMs-50));c.seen.push(command.id);
   // Persist the single-use journal before dispatch. If persistence is not
   // confirmed, the command is never performed, even after a worker restart.
   await sessionStore.set({[KEY]:c});
   if(connection!==c){
    // A late write completing after Disconnect must not revive old authority
    // in a restarted service worker. Never remove a newly paired session.
    try{const saved=await sessionStore.get(KEY);if(saved[KEY]&&saved[KEY].session===c.session)await sessionStore.remove(KEY);}catch(_){}
    return false;
   }guard(c,deadline);
   if(!['current','youtubeAttest','youtubeRevalidate'].includes(command.op))watchAttestation=null;let ok=true,result=null,error='';try{result=await execute(c,command.op,command.args,deadline);guard(c,deadline);}catch(e){ok=false;result=null;error=e&&e.jarvisCode||'UNKNOWN_RESULT';}
   if(connection!==c)return false;
   const ack=await request('/result',{clientId:c.clientId,session:c.session,id:command.id,ok,result,error});
   if(!exact(ack,['ok'])||ack.ok!==true)FAIL('RESULT_UNCERTAIN');
   fastAfterResult=connection===c&&ok&&(command.op!=='media'||(result&&result.status==='ok'))&&(command.op!=='youtubeSelect'||(result&&result.status==='opened'));
   // Only re-arm the next long poll early after an acknowledged episode read.
   // Never cache the target, skip a probe or schedule an action here.
   seriesRead=!!(fastAfterResult&&result&&seriesIdentity(result.url)&&
     ((command.op==='current'&&result.active===true)||
      (command.op==='media'&&command.args.action==='probe'&&result.documentId)));
   return ok;
  }catch(_){if(connection===c)await drop('Связь прервана; подключитесь заново',true);return false;}finally{polling=false;schedule(seriesRead?5:fastAfterResult?POLL_AFTER_CONFIRMED_MS:POLL_IDLE_MS);}
 }
 return {attentionChanged(){attention++;},load,pair,pairNative,state,disconnect,register,discoverProvider,enableProvider,pollOnce,invalidate,removedWindow,alarmName:ALARM};
}
return {createController,validArgs,exposed,mediaUrl,publicTab};
});
