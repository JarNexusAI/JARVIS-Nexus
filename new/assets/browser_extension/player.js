/* JARVIS direct typed media endpoint. One explicit verified provider start, no eval, coordinate clicks,
 * downloads, media bytes or challenge automation. */
(function(root){
'use strict';
const ACTIONS=new Set(['probe','play','pause','toggle','seek','restart','volume','mute','unmute','speed','subtitles','fullscreen','exitFullscreen','audioTrack','audioMenu','playCenter']);
const COUNTS=[22,22,16,22,22,22,23,23,23,23,23,23,23,20,20];
function safeURL(raw){
 if(typeof raw!=='string'||!/^https:\/\/[^/?#@]+(?:[/?#]|$)/i.test(raw))return null;
 try{const u=new URL(raw);return u.protocol==='https:'&&!u.username&&!u.password&&(u.port===''||u.port==='443')?u:null;}catch(_){return null;}
}
function episode(raw){
 const u=safeURL(raw);if(!u||!['supernatural-spn.com','www.supernatural-spn.com'].includes(u.hostname))return null;
 const m=/^\/episodes\/(\d{1,2})-sezon-(\d{1,2})-seri(?:a|ya)(?:-\d+)?\/?$/.exec(u.pathname);
 if(!m)return null;const s=Number(m[1]),e=Number(m[2]);
 return s>=1&&s<=COUNTS.length&&e>=1&&e<=COUNTS[s-1]?s+':'+e:null;
}
function youtube(raw){
 const u=safeURL(raw);if(!u||!['youtube.com','www.youtube.com','m.youtube.com','music.youtube.com'].includes(u.hostname))return false;
 let id=null;if(u.pathname==='/watch'){const ids=u.searchParams.getAll('v');if(ids.length===1)id=ids[0];}
 else {const m=/^\/(?:shorts|live)\/([^/]+)\/?$/.exec(u.pathname);if(m)id=m[1];}
 return typeof id==='string'&&/^[A-Za-z0-9_-]{11}$/.test(id);
}
// Only a desktop YouTube search page for the exact explicit query. This
// is intentionally not a media/playback origin admission.
function searchQuery(raw){
 const u=safeURL(raw);if(!u||!['youtube.com','www.youtube.com'].includes(u.hostname)||u.pathname!=='/results'||u.hash)return null;
 try{decodeURIComponent(u.search.replace(/\+/g,' '));}catch(_){return null;}const pairs=[...u.searchParams.entries()];if(pairs.length!==1||pairs[0][0]!=='search_query')return null;
 const q=pairs[0][1];return typeof q==='string'&&q.length>0&&q.length<=180&&q===q.trim()&&!/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/.test(q)?q:null;
}
function exactTitle(raw){
 if(typeof raw!=='string'||raw.length>512)return null;
 const value=raw.normalize('NFC').trim().replace(/\s+/gu,' ').toLowerCase();
 return value&&!/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/.test(value)?value:null;
}
function organicVideoId(raw,base){
 if(typeof raw!=='string'||!raw||raw.length>2048||/[\u0000-\u0020\u007f\\]/.test(raw)||(!raw.startsWith('/watch?')&&!/^https:\/\/[^/?#@]+\/watch\?/i.test(raw)))return null;
 try{
  const u=safeURL(new URL(raw,base).href);
  if(!u||!['youtube.com','www.youtube.com'].includes(u.hostname)||u.pathname!=='/watch'||u.hash)return null;
  const keys=[...u.searchParams.keys()];
  if(keys.some(k=>!['v','pp','si'].includes(k))||new Set(keys).size!==keys.length)return null;
  const id=u.searchParams.get('v');return typeof id==='string'&&/^[A-Za-z0-9_-]{11}$/.test(id)?id:null;
 }catch(_){return null;}
}
const CDN='player.cdnvideohub.com';
function cdnFrame(u,raw){
 // Only the observed series route shape. No query decoding or source extraction.
 return u.hostname===CDN&&/^https:\/\/player\.cdnvideohub\.com(?::443)?\/s2\/[a-z]\d\.\d{2}\.\d{3}\/[a-z]{5}\/$/.test(raw.split(/[?#]/,1)[0])&&!u.hash;
}
function provider(raw){
 // Validate the provider before checking the explicit grant.
 // No frame access is granted by this URL predicate.

 const u=safeURL(raw);return !!u&&(cdnFrame(u,raw)||(['vk.com','vkvideo.ru','www.vkvideo.ru'].includes(u.hostname)&&u.pathname==='/video_ext.php'));
}
function kindFor(url,topEpisodeUrl,referrer,isTop,providerPermitted,providerParentVerified=false){
 if(isTop)return youtube(url)?'youtube':episode(url)?'series':null;
 if(!providerPermitted||!provider(url)||!episode(topEpisodeUrl))return null;
 const top=safeURL(topEpisodeUrl),ref=safeURL(referrer);
 // Empty referrer is legal with Referrer-Policy: no-referrer, but only
 // a paired worker that independently proved the exact visible direct
 // child/document may attest it. Contradictory nonempty referrers fail.
 return top&&((ref&&ref.origin===top.origin)||(referrer===''&&providerParentVerified===true))?'series-frame':null;
}
function viewingUrl(raw){
 const u=safeURL(raw);return !!u&&['youtube.com','www.youtube.com'].includes(u.hostname)&&u.pathname==='/watch'&&!u.hash&&youtube(raw);
}
// This observer is only created on an explicit typed request. It listens to
// media lifecycle events and known YouTube ad-state changes, not page content.
// Source identity remains local; no media URL/bytes are returned.
function createViewingObserver(env){
 const v=env.video,container=env.container,doc=env.document,loc=env.location,expected=env.expectedUrl;
 const mono=env.mono,random=env.random,wall=env.wall,observe=env.observe;
 const ID=/^[A-Za-z0-9_-]{16,96}$/;
 const token=()=>{const v=random();if(typeof v!=='string'||!ID.test(v))throw new Error('INVALID_VIEW_TOKEN');return v;};
 const player=token();let continuity=token(),sequence=0,played=0,last=null,stopped=false,expiry=wall()+30000,timer=null;
 const src=v.currentSrc;const listeners=[];
 const ads=()=>container.classList.contains('ad-showing')||container.classList.contains('ad-interrupting');
 const valid=()=>!stopped&&wall()<expiry&&loc.href===expected&&doc.hidden!==true&&doc.visibilityState==='visible'&&doc.contains(container)&&container.contains(v)&&v.currentSrc===src&&typeof src==='string'&&src.length>0&&Number.isFinite(v.duration)&&v.duration>0;
 const active=()=>valid()&&!ads()&&v.paused===false&&v.ended===false&&v.seeking===false&&Number.isInteger(v.readyState)&&v.readyState>=3&&Number.isFinite(v.currentTime)&&v.currentTime>=0&&Number.isFinite(v.playbackRate)&&v.playbackRate>=.25&&v.playbackRate<=4;
 function reset(){continuity=token();played=0;last=null;}
 function sample(){
  if(!active()){if(last)reset();return false;}
  const current={t:mono(),p:v.currentTime,r:v.playbackRate};
  if(!Number.isFinite(current.t)||current.t<0){reset();return false;}
  if(last){
   const dt=(current.t-last.t)/1000,dp=current.p-last.p;
   if(current.r!==last.r||dt<0||dt>1.5||dp<0||dp>dt*current.r+.05){reset();}
   else if(dt>0&&dp>0){played+=Math.min(dt,dp/current.r);}
  }
  last=current;return true;
 }
 function listen(target,event,fn){target.addEventListener(event,fn);listeners.push([target,event,fn]);}
 const invalidate=()=>reset();
 const visibility=()=>reset();
 const adClass=/(?:^|\s)(?:ad-showing|ad-interrupting)(?:\s|$)/;
 const watcher=observe(records=>{if(ads()||records.some(r=>typeof r.oldValue==='string'&&adClass.test(r.oldValue)))reset();});
 watcher.observe(container,{attributes:true,attributeFilter:['class'],attributeOldValue:true});
 for(const event of ['seeking','seeked','pause','play','playing','waiting','stalled','ended','ratechange','emptied','loadedmetadata','durationchange','abort','error','loadstart'])listen(v,event,invalidate);
 listen(v,'timeupdate',sample);listen(doc,'visibilitychange',visibility);
 if(env.page)listen(env.page,'pagehide',()=>stop());
 function stop(){if(stopped)return;stopped=true;last=null;watcher.disconnect();for(const [target,event,fn] of listeners)target.removeEventListener(event,fn);if(timer!==null)env.clearTimer(timer);}
 function renew(){expiry=wall()+30000;if(timer!==null)env.clearTimer(timer);timer=env.setTimer(stop,30000);}
 function proof(){
  if(!valid()){stop();return null;}
  renew();const playing=sample();
  if(!Number.isFinite(v.currentTime)||v.currentTime<0||!Number.isFinite(v.playbackRate)||v.playbackRate<.25||v.playbackRate>4){stop();return null;}
  return {player,continuity,sequence:++sequence,playing,visible:true,ready:v.readyState>=3,position:v.currentTime,rate:v.playbackRate,played};
 }
 renew();
 return {proof,stop,player};
}
function createPlayer(env){
 const doc=env.document,loc=env.location,style=env.getComputedStyle;
 const delay=env.delay||((ms)=>new Promise(resolve=>setTimeout(resolve,ms)));
 const key=env.documentKey;
 const now=env.now||(()=>Date.now());
 function visible(e){
  if(!e||!doc.contains(e)||e.hidden)return false;
  try{const r=e.getBoundingClientRect(),s=style(e);return !!r&&r.width>1&&r.height>1&&s.display!=='none'&&s.visibility!=='hidden'&&s.visibility!=='collapse';}catch(_){return false;}
 }
 function mediaVisible(e){
  if(!visible(e))return false;
  try{
   const seen=new Set();let cur=e;
   for(let i=0;cur&&i<128;i++){
    if(seen.has(cur)||!doc.contains(cur)||cur.hidden||cur.inert===true)return false;seen.add(cur);
    const css=style(cur);if(!css||css.display==='none'||css.contentVisibility==='hidden')return false;
    // Unlike visibility (which a child may override), ancestor opacity
    // composes through the whole subtree. A transparent ancestor is absent.
    if(css.opacity!==undefined){const alpha=Number(css.opacity);if(!Number.isFinite(alpha)||alpha<=0)return false;}
    cur=cur.parentElement;
   }
   return !cur;
  }catch(_){return false;}
 }
 function challenge(){
  const controls=doc.querySelectorAll('button,[role="button"],[aria-label],h1,h2,h3');
  if(controls.length>1000)return null;
  for(const n of controls){
   if(visible(n)&&(n.getAttribute('aria-label')==='\u0410\u043d\u0442\u0438\u0431\u043e\u0442'||String(n.textContent||'').trim()==='\u0410\u043d\u0442\u0438\u0431\u043e\u0442'))return true;
  }
  return false;
 }
 function identity(req){
  if(!req||req.documentKey!==key||typeof req.expectedUrl!=='string'||loc.href!==req.expectedUrl||doc.hidden===true)return null;
  return kindFor(loc.href,req.topEpisodeUrl,doc.referrer,env.isTop,req.providerPermitted===true,req.providerParentVerified===true);
 }
 // One pending SPN probe, scoped to this content document and exact media node.
 // Never retain a URL, credentials or a detached video.
 let seriesProbe=null;
 function selection(kind){
  if(kind==='youtube'){
   const roots=[...doc.querySelectorAll('.html5-video-player')].filter(mediaVisible);
   if(roots.length!==1)return {video:null,reason:roots.length?'player_ambiguous':'player_missing'};
   if(roots[0].classList.contains('ad-showing')||roots[0].classList.contains('ad-interrupting'))return {video:null,reason:'ad_active'};
   const vids=[...roots[0].querySelectorAll('video')].filter(mediaVisible);
   return vids.length===1?{video:vids[0]}:{video:null,reason:vids.length?'player_ambiguous':'player_missing'};
  }
  const vids=[...doc.querySelectorAll('video')].filter(mediaVisible);
  if(vids.length===1&&vids[0].closest?.('.ad-showing,.ad-interrupting,[data-ad-active="true"]'))
   return {video:null,reason:'ad_active'};
  return vids.length===1?{video:vids[0]}:{video:null,reason:vids.length?'player_ambiguous':'player_missing'};
 }
 function select(kind){return selection(kind).video;}
 // A read-only candidate receipt for the ordinary provider start control.
 // No guess by coordinates/classes, no anchors/forms, no challenge automation.
 function embeddedStart(){
  try{
   if(challenge()!==false)return {reason:'challenge_unverified'};
   const ads=[...doc.querySelectorAll('.ad-showing,.ad-interrupting,[data-ad-active="true"]')];
   const captcha=[...doc.querySelectorAll('iframe[src*="captcha" i],iframe[title*="captcha" i],[id*="captcha" i],[class*="captcha" i]')];
   if(ads.length>64||captcha.length>64)return {reason:'challenge_unverified'};
   if(ads.some(n=>searchVisible(n)!==false))return {reason:'ad_active'};
   if(captcha.some(n=>searchVisible(n)!==false))return {reason:'challenge_unverified'};
   const controls=[...doc.querySelectorAll('button,[role="button"]')];
   if(controls.length>256)return {reason:'embedded_start_required'};
   const label='\u0421\u043c\u043e\u0442\u0440\u0435\u0442\u044c',candidates=[];
   for(const n of controls){
    const text=String(n.textContent||'').trim(),aria=n.getAttribute('aria-label'),title=n.getAttribute('title');
    if(text!==label&&aria!==label&&title!==label)continue;
    const shown=searchVisible(n);if(shown===false)continue;
    // Read-only UIA evidence identified these stable provider structure tokens:
    // playButton > keyboard-controls > player-wrapper. Ignore generated suffixes.
    const group=n.closest('.keyboard-controls'),wrapper=n.closest('.player-wrapper');
    const exactName=(text===label||aria===label||title===label)
      &&(!text||text===label)&&(aria===null||aria===label)&&(title===null||title===label);
    if(shown!==true||!exactName||!n.classList.contains('playButton')
      ||!group||!wrapper||group===wrapper||group===n||!wrapper.contains(group)||!group.contains(n)
      ||n.tagName!=='BUTTON'&&n.getAttribute('role')!=='button'
      ||n.disabled||String(n.getAttribute('aria-disabled')).toLowerCase()==='true'
      ||n.closest('a,form,[role="link"],[data-ad-active="true"],.ad-showing,.ad-interrupting')
      ||typeof n.click!=='function'||style(n).pointerEvents==='none')return {reason:'embedded_start_required'};
    // Read-only hit test rejects overlays. Mutation uses the exact node,
    // never the sampled point, cursor movement or native input.
    const rect=n.getBoundingClientRect(),hit=doc.elementFromPoint((rect.left+rect.right)/2,(rect.top+rect.bottom)/2);
    if(!hit||!(hit===n||n.contains(hit)))return {reason:'embedded_start_required'};
    candidates.push(n);
   }
   return candidates.length===1?{node:candidates[0]}:{reason:'embedded_start_required'};
  }catch(_){return {reason:'embedded_start_required'};}
 }
 // A unique visible series transport may be lazily loaded (preload=none).
 // Merely reading its source evidence does not fetch media or change state.
 // Only the existing explicitly requested play operation may ask the web
 // player to load it; browser autoplay restrictions remain in force.

 // Exact provider wrapper + paused visible video + read-only center hit.
 // The hit must resolve to the observed Watch button or the video itself.
 function sameWrapper(video,wrapper){
  try{
   if(!wrapper||!doc.contains(wrapper)||!wrapper.contains(video)||!mediaVisible(wrapper))return false;
   const all=Array.from(doc.querySelectorAll(".player-wrapper")).filter(mediaVisible);
   return all.length===1&&all[0]===wrapper;
  }catch(_){return false;}
 }
 function centerCandidate(video){
  try{
   if(!video||video.tagName!=="VIDEO"||video.paused!==true||video.ended||!voiceSafety())return null;
   const wrapper=video.closest(".player-wrapper");
   if(!sameWrapper(video,wrapper)||searchVisible(wrapper)!==true)return null;
   const rect=wrapper.getBoundingClientRect();
   if(![rect.left,rect.right,rect.top,rect.bottom].every(Number.isFinite)||rect.right-rect.left<2||rect.bottom-rect.top<2)return null;
   const hit=doc.elementFromPoint((rect.left+rect.right)/2,(rect.top+rect.bottom)/2);
   if(!hit)return null;
   const watch=embeddedStart().node;
   if(watch&&wrapper.contains(watch)&&(hit===watch||watch.contains(hit)))return {mode:"center-watch",target:watch,wrapper};
   if(hit!==video||searchVisible(video)!==true||typeof video.click!=="function"||
      style(video).pointerEvents==="none"||video.closest('a,form,[role="link"],[data-ad-active="true"],.ad-showing,.ad-interrupting'))return null;
   return {mode:"center-video",target:video,wrapper};
  }catch(_){return null;}
 }
 function sameCenter(a,b){return !!a&&!!b&&a.mode===b.mode&&a.target.deref()===b.target&&a.wrapper.deref()===b.wrapper;}
 function startPhase(video,phase){return {status:"ok",state:{...state(video),startPhase:phase}};}
 function followupStart(video,kind){
  // Fresh video receipt only; not authority to click again.
  seriesProbe={node:new WeakRef(video),kind,until:now()+8000};
  return startPhase(video,"clicked-paused");
 }
 async function clickCenter(req,v,prior,same,fresh){
  const candidate=centerCandidate(v);
  if(!Number.isFinite(req.deadlineMs)||req.providerParentVerified!==true||!sameCenter(prior.center,candidate)||!same()||!fresh()||!voiceSafety())return result("stale");
  if(!sameCenter(prior.center,centerCandidate(v))||!fresh()||!same())return result("stale");
  try{candidate.target.click();}catch(_){return result("unknown",null,"embedded_start_unconfirmed");}
  const until=Math.min(now()+3000,req.deadlineMs);let previous=null;
  for(let i=0;i<=20;i++){
   if(!fresh()||identity(req)!=="series-frame"||!voiceSafety()||!doc.contains(candidate.wrapper))return result("unknown",null,"embedded_start_unconfirmed");
   const after=selection("series-frame"),video=after.video;
   if(after.reason==="ad_active"||after.reason==="player_ambiguous")return result("unknown",null,"embedded_start_unconfirmed");
   if(video&&video.readyState>=1&&transportReady(video,"series-frame")&&!video.ended&&sameWrapper(video,candidate.wrapper)){
    if(video.paused===false)return startPhase(video,"clicked-playing");
    if(video.paused===true&&previous===video)return followupStart(video,"series-frame");
    previous=video.paused===true?video:null;
   }else previous=null;
   if(now()>=until||i===20)break;
   await delay(150);
  }
  return result("unknown",null,"embedded_start_unconfirmed");
 }
 function transportReady(v,kind){
  if(!v||!Number.isInteger(v.readyState)||v.readyState<0)return false;
  if(v.readyState>=1)return true;
  if(kind==='youtube'||v.networkState===3)return false;
  try{return !!(v.currentSrc||v.getAttribute('src')||v.querySelector('source[src]'));}catch(_){return false;}
 }

 // Audio selection is bound to this verified provider document and video.
 function audioLabel(raw){
  if(typeof raw!=="string"||raw.length>96||/[^A-Za-zА-яЁё0-9 -]/u.test(raw))return null;
  const label=raw.toLowerCase().replace(/ё/g,"е").trim().replace(/ +/g," ");
  return /^[a-zа-я0-9][a-zа-я0-9 -]{0,63}$/u.test(label)?label:null;
 }

 // Direct, UIA-observed CDNVideohub structure. No blind click, cursor, or
 // arbitrary menu. Names are a local typed proof and never exposed to chat.
 function voiceName(node){
  try{
   const clean=x=>typeof x==="string"&&x.length<=128&&!/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/u.test(x)?x.trim().replace(/\s+/gu," "):null;
   const text=clean(node.innerText||node.textContent||"");
   const aria=node.getAttribute("aria-label"),name=aria===null?null:clean(aria);
   if(aria!==null&&(!name||text&&name!==text))return null;
   return name||text||null;
  }catch(_){return null;}
 }
 function voiceSafety(){
  try{
   if(challenge()!==false)return false;
   const ads=[...doc.querySelectorAll('.ad-showing,.ad-interrupting,[data-ad-active="true"]')],captchas=[...doc.querySelectorAll('iframe[src*="captcha" i],iframe[title*="captcha" i],[id*="captcha" i],[class*="captcha" i]')];
   return ads.length<=64&&captchas.length<=64&&!ads.some(n=>searchVisible(n)!==false)&&!captchas.some(n=>searchVisible(n)!==false);
  }catch(_){return false;}
 }
 function voiceButton(n,cls,shown=true){
  try{return !!n&&doc.contains(n)&&n.classList.contains(cls)&&(!shown||searchVisible(n)===true)&&
   (n.tagName==="BUTTON"||n.getAttribute("role")==="button")&&!n.disabled&&String(n.getAttribute("aria-disabled")).toLowerCase()!=="true"&&
   !n.closest('a,form,[role="link"],[data-ad-active="true"],.ad-showing,.ad-interrupting')&&typeof n.click==="function"&&(!shown||style(n).pointerEvents!=="none");}catch(_){return false;}
 }
 function voiceHit(n){
  try{const r=n.getBoundingClientRect(),hit=doc.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2);return !!hit&&(hit===n||n.contains(hit));}catch(_){return false;}
 }
 function voiceChip(v,allowHidden=false){
  try{
   const wrappers=Array.from(doc.querySelectorAll(".player-wrapper")).filter(n=>doc.contains(n)&&n.contains(v)&&(allowHidden||mediaVisible(n)));
   if(wrappers.length!==1)return null;
   const wrapper=wrappers[0],all=Array.from(wrapper.querySelectorAll(".chip.chip--voice"));
   if(all.length!==1)return null;
   const node=all[0],group=node.parentElement;
   if(!group||!group.classList.contains("keyboard-controls")||group.parentElement!==wrapper||!voiceButton(node,"chip--voice",!allowHidden))return null;
   const name=voiceName(node),m=name&&/^(\u041c\u043d\u043e\u0433\u043e\u0433\u043e\u043b\u043e\u0441\u044b\u0439)\s*\u00b7\s*([A-Za-z\u0410-\u044f\u0401\u04510-9 -]{1,64})$/u.exec(name);
   if(!m||!audioLabel(m[2]))return null;
   return {mode:"chip",node,group,wrapper,studio:audioLabel(m[2]),voiceType:m[1]};
  }catch(_){return null;}
 }
 function sameChip(a,b,matchStudio=true){return !!a&&!!b&&a.node===b.node&&a.group===b.group&&a.wrapper===b.wrapper&&a.voiceType===b.voiceType&&(!matchStudio||a.studio===b.studio);}
 function voiceMenu(chip){
  try{
   const all=Array.from(chip.group.querySelectorAll(".nav-menu.nav-menu--voices")),visible=all.filter(n=>searchVisible(n)===true);
   if(visible.length!==1||all.some(n=>searchVisible(n)===null))return null;
   const node=visible[0],aria=node.getAttribute("aria-label");
   if(node.parentElement!==chip.group||node.getAttribute("aria-hidden")==="true"||(aria!==null&&aria!=="\u041e\u0437\u0432\u0443\u0447\u043a\u0430"))return null;
   const rows=Array.from(node.querySelectorAll(".nav-vrow"));
   if(rows.length<2||rows.length>32||rows.some(row=>row.parentElement!==node||!voiceButton(row,"nav-vrow")))return null;
   const labels=rows.map(row=>{const name=voiceName(row),suffix=" "+chip.voiceType;return name&&name.endsWith(suffix)?audioLabel(name.slice(0,-suffix.length)):null;});
   if(labels.some(x=>!x)||new Set(labels).size!==labels.length)return null;
   const index=labels.indexOf(chip.studio);if(index<0)return null;
   return {node,rows,labels,index};
  }catch(_){return null;}
 }
 function sameMenu(a,b){return !!a&&!!b&&a.node===b.node&&a.index===b.index&&a.rows.length===b.rows.length&&a.rows.every((x,i)=>x===b.rows[i]&&a.labels[i]===b.labels[i]);}
 async function openVoiceMenu(req,v,prior,same,fresh){
  const old=prior&&prior.audio,chip=voiceChip(v);
  if(!old||old.mode!=="chip"||!chip)return result("unsupported",null,"audio_unavailable");
  if(!sameChip(old,chip)||!same()||!fresh()||!voiceSafety())return result("stale");
  let menu=voiceMenu(chip);
  if(old.menu){if(!sameMenu(old.menu,menu))return result("stale");}
  else if(menu)return result("stale");
  else{
   // Invalid/ambiguous visible menus are not "closed": never toggle them.
   const possible=Array.from(chip.group.querySelectorAll(".nav-menu.nav-menu--voices"));
   if(possible.some(n=>searchVisible(n)!==false))return result("unsupported",null,"audio_unavailable");
   if(!voiceButton(chip.node,"chip--voice")||!voiceHit(chip.node)||!same()||!fresh()||!voiceSafety()||!sameChip(chip,voiceChip(v)))return result("unsupported",null,"audio_unavailable");
   try{chip.node.click();}catch(_){return result("unknown");}
   for(let i=0;i<12;i++){if(!same()||!fresh()||!voiceSafety()||!sameChip(chip,voiceChip(v)))return result("unknown");menu=voiceMenu(chip);if(menu)break;if(i<11)await delay(100);}
  }
  if(!menu||!same()||!fresh()||!voiceSafety()||!sameChip(chip,voiceChip(v))||!sameMenu(menu,voiceMenu(chip)))return result("unknown");
  seriesProbe={node:new WeakRef(v),kind:"series-frame",until:now()+8000,audio:{...chip,menu,ready:true}};
  return {status:"ok",state:{...state(v),audioControl:"chip-ready"}};
 }
 async function selectVoiceRow(req,v,old,same,fresh){
  const chip=voiceChip(v),menu=chip&&voiceMenu(chip);
  if(old.ready!==true||!old.menu||!sameChip(old,chip)||!sameMenu(old.menu,menu)||!same()||!fresh()||!voiceSafety())return result("stale");
  const value=req.value;
  if(typeof value!=="string"||(value!=="next"&&!/^name:[a-z\u0430-\u044f0-9][a-z\u0430-\u044f0-9 -]{0,63}$/u.test(value)))return result("unsupported");
  const index=value==="next"?(menu.index+1)%menu.rows.length:menu.labels.indexOf(value.slice(5));
  if(index<0)return result("unsupported",null,"audio_not_found");
  const selected=menu.labels[index],row=menu.rows[index];
  function proof(){
   if(!fresh()||identity(req)!=="series-frame"||!voiceSafety())return null;
   const after=select("series-frame"),actual=after&&voiceChip(after,true);
   if(!after||!transportReady(after,"series-frame")||!sameChip(chip,actual,false)||actual.studio!==selected)return null;
   return {status:"ok",state:{...state(after),audioSelection:{mode:"menu",before:menu.index,after:index,count:menu.rows.length,label:selected}}};
  }
  if(index===menu.index)return proof()||result("stale");
  if(!voiceButton(row,"nav-vrow")||!voiceHit(row)||!same()||!fresh()||!voiceSafety()||!sameChip(chip,voiceChip(v))||!sameMenu(menu,voiceMenu(chip)))return result("stale");
  try{row.click();}catch(_){return result("unknown");}
  // Real provider selected chip updates after delayed load. No second click.
  for(let i=0;i<40;i++){
   if(!fresh()||identity(req)!=="series-frame"||!voiceSafety()||!doc.contains(chip.node)||!doc.contains(chip.wrapper))return result("unknown");
   const confirmed=proof();if(confirmed)return confirmed;if(i<39)await delay(200);
  }
  return result("unknown");
 }
 function audioSnapshot(v){
  try{
   const chip=voiceChip(v);if(chip)return {...chip,menu:voiceMenu(chip)};
   const list=v.audioTracks;
   if(list&&list.length>1){
    if(!Number.isInteger(list.length)||list.length>32)return null;
    const rows=Array.from(list),labels=rows.map(t=>audioLabel(t.label)),enabled=rows.map(t=>t.enabled);
    if(rows.length!==list.length||labels.some(x=>x===null)||new Set(labels).size!==rows.length||enabled.some(x=>typeof x!=="boolean")||enabled.filter(Boolean).length!==1)return null;
    return {mode:"tracks",node:list,rows,labels,index:enabled.indexOf(true)};
   }
   const menus=doc.querySelectorAll("select");
   if(menus.length>32)return null;
   const names=new Set(["озвучка","аудиодорожка","audio track","voiceover","audio language","язык озвучки"]);
   const hits=Array.from(menus).filter(e=>{
    if(!mediaVisible(e)||e.multiple||e.disabled||e.getAttribute("aria-disabled")==="true")return false;
    const labels=Array.from(e.labels||[]).filter(mediaVisible).map(x=>x.textContent);
    return [e.getAttribute("aria-label"),e.getAttribute("title"),...labels].some(x=>names.has(audioLabel(x)));
   });
   if(hits.length!==1)return null;
   const node=hits[0],rows=Array.from(node.options||[]),labels=rows.map(t=>audioLabel(t.label||t.textContent));
   if(rows.length<2||rows.length>32||labels.some(x=>x===null)||new Set(labels).size!==rows.length||
      rows.some(t=>t.disabled||t.hidden||t.parentElement?.disabled===true)||!Number.isInteger(node.selectedIndex)||
      node.selectedIndex<0||node.selectedIndex>=rows.length)return null;
   const values=rows.map(t=>t.value);
   if(values.some(x=>typeof x!=="string"||x.length>128||!x)||new Set(values).size!==rows.length)return null;
   return {mode:"menu",node,rows,labels,values,index:node.selectedIndex};
  }catch(_){return null;}
 }
 function sameAudio(a,b,matchIndex=true){
  return !!a&&!!b&&a.mode===b.mode&&a.node===b.node&&a.rows.length===b.rows.length&&
   a.rows.every((n,i)=>n===b.rows[i]&&a.labels[i]===b.labels[i]&&(!a.values||a.values[i]===b.values[i]))&&(!matchIndex||a.index===b.index);
 }
 async function changeAudio(req,v,prior,same,fresh){
  const original=prior&&prior.audio;
  if(original?.mode==="chip")return selectVoiceRow(req,v,original,same,fresh);
  const actual=audioSnapshot(v);
  if(!original||!actual)return result("unsupported",null,"audio_unavailable");
  if(!sameAudio(original,actual)||!same()||!fresh())return result("stale");
  const value=req.value;
  if(typeof value!=="string"||(value!=="next"&&!/^name:[a-zа-я0-9][a-zа-я0-9 -]{0,63}$/u.test(value)))return result("unsupported");
  const index=value==="next"?(actual.index+1)%actual.rows.length:actual.labels.indexOf(value.slice(5));
  if(index<0)return result("unsupported",null,"audio_not_found");
  function confirmed(){
   const after=audioSnapshot(v);
   if(!same()||!fresh()||!sameAudio(actual,after,false)||after.index!==index)return null;
   return {status:"ok",state:{...state(v),audioSelection:{mode:after.mode,before:actual.index,after:index,count:after.rows.length,label:after.labels[index]}}};
  }
  if(index===actual.index)return confirmed()||result("stale");
  if(!fresh()||!same()||!sameAudio(actual,audioSnapshot(v)))return result("stale");
  try{
   if(actual.mode==="tracks"){
    actual.rows[index].enabled=true;
    const list=v.audioTracks;
    if(!fresh()||!same()||list!==actual.node||Array.from(list).some((t,i)=>t!==actual.rows[i])||list.length!==actual.rows.length)return result("unknown");
    if(actual.rows[actual.index].enabled===true&&actual.rows[index].enabled===true)actual.rows[actual.index].enabled=false;
   }else{
    actual.node.selectedIndex=index;
    if(!fresh()||!same()||!sameAudio(actual,audioSnapshot(v),false))return result("unknown");
    actual.node.dispatchEvent(new Event("change",{bubbles:true}));
   }
  }catch(_){return result("unknown");}
  if(actual.mode==="menu")await delay(100);
  for(let i=0;i<4;i++){
   if(!same()||!fresh())return result("unknown");
   const proof=confirmed();if(proof)return proof;
   if(i<3)await delay(100);
  }
  return result("unknown");
 }
 function tracks(v){return Array.from(v.textTracks||[]).filter(t=>['captions','subtitles'].includes(t.kind));}
 function state(v){
  const fs=doc.fullscreenElement||null;
  const full=!!fs&&(fs===v||(typeof fs.contains==='function'&&fs.contains(v)));
  function finite(n){return Number.isFinite(n)?n:null;}
  const ts=tracks(v);
  return {paused:!!v.paused,ended:!!v.ended,currentTime:finite(v.currentTime),duration:finite(v.duration),volume:finite(v.volume),muted:!!v.muted,rate:finite(v.playbackRate),captions:ts.some(t=>t.mode==='showing'),captionTracks:ts.length,fullscreen:full};
 }
 function result(status,v,reason){const out=v?{status,state:state(v)}:{status};if(reason)out.reason=reason;return out;}
 function bounds(v,delta,restart){
  if(!Number.isFinite(v.currentTime)||!Number.isFinite(v.duration)||v.duration<=0||!v.seekable||v.seekable.length===0)return null;
  const target=restart?0:Math.max(0,Math.min(v.duration,v.currentTime+delta));
  for(let i=0;i<v.seekable.length;i++){if(target>=v.seekable.start(i)-.05&&target<=v.seekable.end(i)+.05)return target;}
  return null;
 }
 async function handle(req){
  if(!req||!ACTIONS.has(req.action)||typeof req.expectedUrl!=='string'||typeof req.documentKey!=='string')return result('unsupported');
  const fresh=()=>req.deadlineMs===undefined||(Number.isFinite(req.deadlineMs)&&now()<req.deadlineMs);
  if(!fresh())return result('stale');
  const kind=identity(req);if(!kind)return result('stale');
  const bound=kind!=='youtube',prior=seriesProbe;
  if(bound)seriesProbe=null;
  const ch=challenge();if(ch===true)return result('manual_required');if(ch===null)return result('unavailable',null,'challenge_unverified');
  const selected=selection(kind),v=selected.video;
  if(!v&&kind==='series-frame'&&selected.reason==='player_missing'&&new URL(loc.href).hostname===CDN){
   if(req.providerParentVerified!==true||!Number.isFinite(req.deadlineMs))return result('unavailable',null,'embedded_start_required');
   const candidate=embeddedStart(),node=candidate.node;
   if(!node)return result('unavailable',null,candidate.reason);
   if(req.action==='probe'){
    seriesProbe={node:new WeakRef(node),kind:'series-start',topEpisodeUrl:req.topEpisodeUrl,until:now()+8000};
    return result('unavailable',null,'embedded_start_available');
   }
   if(req.action!=='play'||(req.value!==undefined&&req.value!==null&&req.value!=='')||!prior
      ||prior.kind!=='series-start'||prior.topEpisodeUrl!==req.topEpisodeUrl||now()>=prior.until||prior.node.deref()!==node)
    return result('stale');
   const sameStart=()=>fresh()&&identity(req)===kind&&challenge()===false&&selection(kind).reason==='player_missing'&&embeddedStart().node===node;
   if(!sameStart())return result('stale');
   // One click. Ordinary play is allowed only after a fresh paused receipt
   // and independent host STOP check.
   const wrapper=node.closest(".player-wrapper");let pausedVideo=null;
   try{node.click();}catch(_){return result('unknown',null,'embedded_start_unconfirmed');}
   const until=Math.min(now()+3000,req.deadlineMs);
   for(let i=0;i<=20;i++){
    if(!fresh()||identity(req)!==kind||challenge()!==false)return result('unknown',null,'embedded_start_unconfirmed');
    const after=selection(kind),video=after.video,barrier=embeddedStart().reason;
    if(after.reason==='ad_active'||after.reason==='player_ambiguous'||barrier==='ad_active'||barrier==='challenge_unverified')return result('unknown',null,'embedded_start_unconfirmed');
    if(video&&video.readyState>=1&&transportReady(video,kind)&&!video.paused&&!video.ended)
     return result('ok',video);
    if(video&&video.readyState>=1&&transportReady(video,kind)&&video.paused===true&&!video.ended&&sameWrapper(video,wrapper)&&voiceSafety()){
     if(pausedVideo===video)return followupStart(video,kind);
     pausedVideo=video;
    }else pausedVideo=null;
    if(now()>=until||i===20)break;
    await delay(150);
   }
   return result('unknown',null,'embedded_start_unconfirmed');
  }
  if(!v)return result('unavailable',null,selected.reason);if(!transportReady(v,kind))return result('unavailable',null,'player_not_ready');
  if(req.action==='probe'){
   const provider=kind==="series-frame"&&safeURL(loc.href)?.hostname===CDN;
   const audio=provider?audioSnapshot(v):null,center=provider?centerCandidate(v):null;
   if(bound)seriesProbe={node:new WeakRef(v),kind,until:now()+8000,audio,center:center?{mode:center.mode,target:new WeakRef(center.target),wrapper:new WeakRef(center.wrapper)}:null};
   if(audio?.mode==="chip"||center)return {status:"ok",state:{...state(v),...(audio?.mode==="chip"?{audioControl:"chip"}:{}),...(center?{startPhase:center.mode}:{})}};
   return result('ok',v);
  }
  if(bound&&(!prior||prior.kind!==kind||now()>=prior.until||prior.node.deref()!==v))return result('stale');
  let action=req.action,value=req.value,confirm=null,target=null;
  if(action==='toggle')action=v.paused?'play':'pause';
  if(action==='seek'&&(!Number.isFinite(value)||value===0||Math.abs(value)>600))return result('unsupported');
  if(action==='volume'&&(!Number.isFinite(value)||value<0||value>1))return result('unsupported');
  if(action==='speed'&&(!Number.isFinite(value)||value<.5||value>2))return result('unsupported');
  if(action==='subtitles'&&!['on','off','toggle'].includes(value))return result('unsupported');
  if(!['seek','volume','speed','subtitles','audioTrack'].includes(action)&&value!==undefined&&value!==null&&value!=='')return result('unsupported');
  const same=()=>identity(req)===kind&&challenge()===false&&select(kind)===v&&transportReady(v,kind);
  if(!same())return result('stale');
  if(action==='playCenter'){
   if(kind!=="series-frame"||safeURL(loc.href)?.hostname!==CDN||!prior?.center)return result("stale");
   return clickCenter(req,v,prior,same,fresh);
  }
  if(action==='audioTrack'||action==='audioMenu'){if(kind!=='series-frame'||safeURL(loc.href)?.hostname!==CDN)return result('unsupported',null,'audio_unavailable');return action==='audioMenu'?openVoiceMenu(req,v,prior,same,fresh):changeAudio(req,v,prior,same,fresh);}
  let operation;
  switch(action){
   case 'play':if(!v.paused)return result('ok',v);operation=()=>v.play();confirm=()=>!v.paused;break;
   case 'pause':if(v.paused)return result('ok',v);operation=()=>v.pause();confirm=()=>v.paused;break;
   case 'seek':case 'restart':
    target=bounds(v,value,action==='restart');if(target===null)return result('unsupported');
    if(Math.abs(v.currentTime-target)<.05)return result('ok',v);
    operation=()=>{v.currentTime=target;};confirm=()=>Number.isFinite(v.currentTime)&&Math.abs(v.currentTime-target)<=1.25;break;
   case 'volume':operation=()=>{v.volume=value;};confirm=()=>Math.abs(v.volume-value)<.01;break;
   case 'mute':case 'unmute':
    target=action==='mute';operation=()=>{v.muted=target;};confirm=()=>v.muted===target;break;
   case 'speed':operation=()=>{v.playbackRate=value;};confirm=()=>Math.abs(v.playbackRate-value)<.01;break;
   case 'subtitles':{
    const eligible=tracks(v),shown=eligible.filter(t=>t.mode==='showing');
    if(!eligible.length)return result('unsupported');
    target=value==='toggle'?!shown.length:value==='on';
    if(target&&shown.length===1)return result('ok',v);
    if(target&&eligible.length!==1)return result('unsupported');
    if(!target&&!shown.length)return result('ok',v);
    operation=()=>{for(const t of eligible)t.mode=target?'showing':'disabled';};
    confirm=()=>eligible.some(t=>t.mode==='showing')===target;break;
   }
   case 'fullscreen':{
    const fs=doc.fullscreenElement;
    if(fs&&(fs===v||fs.contains(v)))return result('ok',v);
    if(fs||typeof v.requestFullscreen!=='function')return result('unsupported',null,'fullscreen_unavailable');
    operation=()=>v.requestFullscreen();confirm=()=>state(v).fullscreen;break;
   }
   case 'exitFullscreen':
    if(!state(v).fullscreen)return doc.fullscreenElement?result('unsupported'):result('ok',v);
    if(typeof doc.exitFullscreen!=='function')return result('unsupported',null,'fullscreen_unavailable');
    operation=()=>doc.exitFullscreen();confirm=()=>!doc.fullscreenElement;break;
   default:return result('unsupported');
  }
  if(!same())return result('stale');
  let timer;
  try{
   await Promise.race([Promise.resolve().then(()=>{
     if(!fresh()||!same())throw {name:'StaleBeforeMutation'};
     return operation();
   }),new Promise((_,reject)=>{timer=setTimeout(()=>reject({name:'TimeoutError'}),2500);})]);
  }
  catch(error){
   if(error&&error.name==='StaleBeforeMutation')return result('stale');
   if(!same())return result('unknown');
   if(confirm())return result('ok',v);
   if(error&&error.name==='NotAllowedError'){
    const reason=action==='play'?'autoplay_blocked':(action==='fullscreen'||action==='exitFullscreen')?'fullscreen_blocked':null;
    return result('unsupported',null,reason);
   }
   if(error&&error.name==='NotSupportedError')return result('unsupported');
   return result('unknown');
  }finally{if(timer)clearTimeout(timer);}
  for(let i=0;i<4;i++){
   if(!same())return result('unknown');
   if(confirm())return result('ok',v);
   if(i<3)await delay(100);
  }
  return result('unknown');
 }
 function searchIdentity(req){
  return !!req&&env.isTop&&doc.hidden!==true&&req.documentKey===key&&typeof req.expectedUrl==='string'
    &&loc.href===req.expectedUrl&&typeof req.query==='string'&&searchQuery(loc.href)===req.query
    &&Number.isFinite(req.deadlineMs)&&now()<req.deadlineMs;
 }
 // Search-only rendered viewport proof. This is read-only geometry, not
 // click coordinates. Positively hidden/offscreen nodes are excluded;
 // incomplete or contradictory provider/ancestry proof is unavailable.
 function searchVisible(element){
  try{
   const root=doc.documentElement;
   if(!element||!root||!doc.contains(element))return null;
   const width=root.clientWidth,height=root.clientHeight;
   if(!Number.isFinite(width)||!Number.isFinite(height)||width<=1||height<=1)return null;
   const rect=e=>{const r=e.getBoundingClientRect();
    if(!r||![r.left,r.top,r.right,r.bottom].every(Number.isFinite))return null;
    return [r.left,r.top,r.right,r.bottom];};
   let box=rect(element);if(!box)return null;
   const intersect=(r,x,y)=>{if(x){box[0]=Math.max(box[0],r[0]);box[2]=Math.min(box[2],r[2]);}
    if(y){box[1]=Math.max(box[1],r[1]);box[3]=Math.min(box[3],r[3]);}};
   const positive=()=>box[2]-box[0]>1&&box[3]-box[1]>1;
   intersect([0,0,width,height],true,true);
   if(!positive())return false;
   let cur=element,opacity=1;const seen=new Set();
   for(let i=0;i<64&&cur;i++){
    if(seen.has(cur)||!doc.contains(cur))return null;seen.add(cur);
    if(cur.hidden||cur.inert===true||String(cur.getAttribute('aria-hidden')).toLowerCase()==='true')return false;
    const css=style(cur);if(!css||typeof css.display!=='string'||!css.display||typeof css.visibility!=='string'
     ||typeof css.opacity!=='string'||!css.opacity.trim())return null;
    if(css.display==='none'||css.visibility==='hidden'||css.visibility==='collapse'||css.contentVisibility==='hidden')return false;
    if(css.visibility!=='visible')return null;
    const alpha=Number(css.opacity);if(!Number.isFinite(alpha)||alpha<0||alpha>1)return null;
    opacity*=alpha;if(opacity<=0)return false;
    // Positive geometry alone misses content hidden by an ancestor's clipping.
    if(cur!==element&&cur!==root){
     const clips=v=>['hidden','clip','scroll','auto'].includes(v);
     if(typeof css.overflowX!=='string'||typeof css.overflowY!=='string')return null;
     const x=clips(css.overflowX),y=clips(css.overflowY);
     if(x||y){const r=rect(cur);if(!r)return null;intersect(r,x,y);if(!positive())return false;}
    }
    if(cur===root){
     // Browser-native check covers skipped content-visibility:auto and
     // renderer state unavailable from a simple layout rectangle. Optional
     // on older engines; explicit CSS/ancestry proof above is still required.
     if(typeof element.checkVisibility==='function'&&!element.checkVisibility({checkOpacity:true,checkVisibilityCSS:true,opacityProperty:true,visibilityProperty:true,contentVisibilityAuto:true}))return false;
     return true;
    }
    cur=cur.parentElement;
   }
   return null;
  }catch(_){return null;}
 }
  // Separate bounded *read-only* list. Never scroll, click, query hidden
  // titles, expose tracking parameters or synthesize an item outside the viewport.
  function listSnapshot(req){
   if(!searchIdentity(req))return {status:'stale'};
   const blocks=doc.querySelectorAll('tp-yt-paper-dialog[opened],ytd-consent-bump-v2-lightbox,[role="dialog"][aria-modal="true"],iframe[src*="recaptcha"]');
   if(blocks.length>32)return {status:'unavailable'};
   for(const block of blocks){const v=searchVisible(block);if(v===null)return {status:'unavailable'};if(v)return {status:'manual_required'};}
   const roots=doc.querySelectorAll('ytd-search ytd-item-section-renderer #contents > ytd-video-renderer');
   if(!roots.length||roots.length>80)return {status:'unavailable'};
   let limited=false;const rows=[];
   for(const card of roots){
    try{
     if(card.closest('ytd-ad-slot-renderer,ytd-promoted-video-renderer,ytd-promoted-sparkles-web-renderer,ytd-in-feed-ad-layout-renderer,ytd-shelf-renderer,ytd-reel-shelf-renderer,ytd-playlist-renderer,ytd-channel-renderer,[is-ad]'))continue;
     if(searchVisible(card)!==true){limited=true;continue;} // do not read hidden metadata
     const anchors=card.querySelectorAll('a#video-title');
     if(anchors.length!==1||searchVisible(anchors[0])!==true){limited=true;continue;}
     const a=anchors[0],rawTitle=a.getAttribute('title'),rawText=a.textContent;
     const t=exactTitle(rawTitle),x=exactTitle(rawText);
     if((!t&&!x)||(t&&x&&t!==x)){limited=true;continue;}
     const raw=t?rawTitle:rawText;
     if(typeof raw!=='string'||/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/.test(raw)){limited=true;continue;}
     const title=raw.normalize('NFC').trim().replace(/\s+/gu,' ');
     const videoId=organicVideoId(a.getAttribute('href'),loc.href);
     if(!videoId||title.length<1||title.length>512){limited=true;continue;}
     if(rows.length>=10){limited=true;continue;}
     rows.push({title,videoId});
    }catch(_){limited=true;}
   }
   if(!searchIdentity(req))return {status:'stale'};
   if(!rows.length)return {status:'unavailable'};
   const duplicate=new Set(rows.map(r=>r.videoId)).size!==rows.length||new Set(rows.map(r=>exactTitle(r.title))).size!==rows.length;
   return {status:'ok',rows,limited,confirmable:!limited&&!duplicate};
  }
  async function findSearchList(req){
   let old=null;
   for(let i=0;i<5;i++){
    const r=listSnapshot(req);
    if(['stale','manual_required'].includes(r.status))return {status:r.status};
    if(r.status==='ok'){
     const revision=JSON.stringify(r);
     if(revision===old)return r;
     old=revision;
    }else old=null;
    if(i<4)await delay(150);
   }
   return {status:'unavailable'};
  }
  function selectListedResult(req){
   if(!req||!Number.isInteger(req.index)||req.index<1||req.index>10||!Array.isArray(req.revisionRows)||req.revisionRows.length<req.index||req.revisionRows.length>10)return {status:'stale'};
   // The entire bounded visible revision must still be identical. No fallback
   // to current list numbering; no selection from incomplete/duplicate proof.
   const r=listSnapshot(req);
   if(r.status!=='ok')return {status:r.status};
   if(!r.confirmable||r.limited||JSON.stringify(r.rows)!==JSON.stringify(req.revisionRows))return {status:'stale'};
   const item=r.rows[req.index-1];
   if(!item||item.videoId!==req.videoId||item.title!==req.title)return {status:'stale'};
   // Reuse the original exact unique title/ID navigation proof in this same
   // synchronous content-script turn.
   return selectSearchResult({...req,selectorKind:'title',selector:item.title,videoId:item.videoId});
  }
 let ordinalProof=null;
 function ordinalFocused(){return doc.visibilityState==='visible'&&typeof doc.hasFocus==='function'&&doc.hasFocus()===true;}
 function searchSnapshot(req){
  if(req&&req.ordinalReceipt&&!ordinalFocused())return {status:'stale'};
  if(!searchIdentity(req))return {status:'stale'};
  // Legacy v1 matches the query itself. Context selection has one typed value,
  // independently anchored to the original search URL by searchIdentity().
  const numbered=req.selectorKind==='ordinal';
  const hasSelector=req.selectorKind!==undefined||req.selector!==undefined;
  if(hasSelector&&!(numbered&&Number.isInteger(req.selector)&&req.selector>=1&&req.selector<=10
    ||req.selectorKind==='title'&&typeof req.selector==='string'&&req.selector===req.selector.trim()&&!/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/.test(req.selector)))return {status:'unavailable'};
  const query=numbered?null:exactTitle(hasSelector?req.selector:req.query);
  if(!numbered&&!query)return {status:'unavailable'};
  // Structural interstitial/modal detection only: do not inspect account,
  // history, dialog copy, comments or unrelated page content.
  const blocks=doc.querySelectorAll('tp-yt-paper-dialog[opened],ytd-consent-bump-v2-lightbox,[role="dialog"][aria-modal="true"],iframe[src*="recaptcha"]');
  if(blocks.length>32)return {status:'unavailable'};
  for(const block of blocks){const v=searchVisible(block);if(v===null)return {status:'unavailable'};if(v)return {status:'manual_required'};}
  // Standard desktop organic video results only. No shelf/shorts/channel/
  // playlist/ad extraction, scrolling, or network calls.
  const roots=doc.querySelectorAll('ytd-search ytd-item-section-renderer #contents > ytd-video-renderer');
  if(!roots.length||roots.length>80)return {status:'unavailable'};
  let visibleCount=0,hit=null;const ordinalIds=new Set(),revision=[],names=new Set();
  for(const card of roots){
   const shown=searchVisible(card);if(shown===null)return {status:'unavailable'};
   try{
    if(card.closest('ytd-ad-slot-renderer,ytd-promoted-video-renderer,ytd-promoted-sparkles-web-renderer,ytd-in-feed-ad-layout-renderer,ytd-shelf-renderer,ytd-reel-shelf-renderer,ytd-playlist-renderer,ytd-channel-renderer,[is-ad],[aria-hidden="true"]'))continue;
    if(!shown){
     // Never renumber a partial/scrolled list before the requested ordinal.
     if(numbered&&hit===null)return {status:'unavailable'};
     continue;
    }
    visibleCount++;
    const anchors=card.querySelectorAll('a#video-title');if(anchors.length!==1||searchVisible(anchors[0])!==true)return {status:'unavailable'};
    const a=anchors[0],title=exactTitle(a.getAttribute('title')),text=exactTitle(a.textContent);
    if(!title&&!text)return {status:'unavailable'};
    if(numbered){
     if(title&&text&&title!==text)return {status:'unavailable'};
     const id=organicVideoId(a.getAttribute('href'),loc.href);if(!id)return {status:'unavailable'};
     if(ordinalIds.has(id))return {status:'ambiguous'};
     if(req.ordinalReceipt){
      if(names.has(title||text))return {status:'ambiguous'};
      names.add(title||text);revision.push([id,title||text]);
     }
     ordinalIds.add(id);
     if(visibleCount===req.selector)hit=id;
     continue;
    }
    if(title&&text&&title!==text&&(title===query||text===query))return {status:'unavailable'};
    if(title!==query&&text!==query)continue;
    const id=organicVideoId(a.getAttribute('href'),loc.href);if(!id)return {status:'unavailable'};
    // Even repeated cards of the same ID are not an unambiguous single result.
    if(hit!==null)return {status:'ambiguous'};
    hit=id;
   }catch(_){return {status:'unavailable'};}
  }
  if(!searchIdentity(req))return {status:'stale'};
  if(!visibleCount)return {status:'unavailable'};
  return hit===null?{status:'not_found',count:visibleCount}:{status:'ok',videoId:hit,count:visibleCount,revision:req.ordinalReceipt?JSON.stringify(revision):null};
 }
 async function findSearchResult(req){
  // Bounded read-only readiness: two equal observations of a loaded list
  // before permitting selection, with no scrolling or arbitrary page reads.
  let previous=null;
  for(let i=0;i<5;i++){
   const r=searchSnapshot(req);
   if(['stale','manual_required','ambiguous'].includes(r.status))return {status:r.status};
   if(r.status==='ok'||r.status==='not_found'){
    if(previous&&previous.status===r.status&&previous.count===r.count&&previous.videoId===r.videoId&&previous.revision===r.revision){
     if(req.ordinalReceipt&&r.status==='ok'){
      const proof={id:req.ordinalReceipt,revision:r.revision,selector:req.selector};
      ordinalProof=proof;
      setTimeout(()=>{if(ordinalProof===proof)ordinalProof=null;},3000);
     }
     return r.status==='ok'?{status:'ok',videoId:r.videoId}:{status:'not_found'};
    }
    previous=r;
   }else previous=null;
   if(i<4)await delay(150);
  }
  return {status:'unavailable'};
 }
 function selectSearchResult(req){
  if(!req||typeof req.videoId!=='string'||!/^[A-Za-z0-9_-]{11}$/.test(req.videoId))return {status:'stale'};
  // Final synchronous same-document metadata verification. Navigation is
  // pinned to this document, never a later tab with the same URL.
  const r=searchSnapshot(req);
  if(r.status!=='ok')return {status:r.status};
  if(r.videoId!==req.videoId||!searchIdentity(req))return {status:'stale'};
  if(req.ordinalReceipt){
   const proof=ordinalProof;ordinalProof=null;
   if(!proof||proof.id!==req.ordinalReceipt||proof.selector!==req.selector||
      proof.revision!==r.revision||!ordinalFocused())return {status:'stale'};
  }
  if(typeof loc.assign!=='function')return {status:'unavailable'};
  try{loc.assign('https://www.youtube.com/watch?v='+r.videoId);return {status:'sent',videoId:r.videoId};}
  catch(_){return {status:'unknown'};}
 }
 let viewing=null;
 function view(req){
  if(!req||!['start','probe','stop'].includes(req.mode)||typeof req.viewingKey!=='string'||!/^[A-Za-z0-9_-]{16,96}$/.test(req.viewingKey)||req.documentKey!==key||loc.href!==req.expectedUrl||!env.isTop||!viewingUrl(loc.href)||!Number.isFinite(req.deadlineMs)||now()>=req.deadlineMs)return {status:'stale'};
  if(req.mode==='stop'){
   if(!viewing||viewing.key!==req.viewingKey)return {status:'stale'};
   viewing.observer.stop();viewing=null;return {status:'stopped'};
  }
  if(challenge()!==false||doc.hidden===true||doc.visibilityState!=='visible')return {status:'unavailable'};
  const roots=[...doc.querySelectorAll('.html5-video-player')].filter(mediaVisible);
  const videos=roots.length===1?[...roots[0].querySelectorAll('video')].filter(mediaVisible):[];
  const video=videos.length===1?videos[0]:null;
  if(roots.length!==1||!video||!transportReady(video,'youtube')||!env.viewing)return {status:'unavailable'};
  if(req.mode==='start'){
   if(roots[0].classList.contains('ad-showing')||roots[0].classList.contains('ad-interrupting'))return {status:'unavailable'};
   if(viewing)viewing.observer.stop();
   try{viewing={key:req.viewingKey,video,container:roots[0],observer:createViewingObserver({...env.viewing,video,container:roots[0],document:doc,location:loc,expectedUrl:loc.href})};}
   catch(_){viewing=null;return {status:'unavailable'};}
  }else if(!viewing||viewing.key!==req.viewingKey||viewing.video!==video||viewing.container!==roots[0]){if(viewing)viewing.observer.stop();viewing=null;return {status:'stale'};}
  const proof=viewing.observer.proof();
  if(!proof){viewing=null;return {status:'stale'};}
  return {status:'ok',proof};
 }
 // Only the observed open VIDEO-PLAYER > shadow root > DIALOG > IFRAME.
 // No generic shadow traversal, nested hosts, or closed roots.
 function seriesFrameVisible(f,host){
  if(!host)return mediaVisible(f);
  try{
   const root=host.shadowRoot,d=f.parentElement;
   if(!root||root.mode!=='open'||root.host!==host||!mediaVisible(host)||
      !d||d.tagName!=='DIALOG'||d.parentNode!==root||f.getRootNode()!==root||
      !f.isConnected||!d.isConnected||!cdnFrame(safeURL(f.src),f.src))return false;
   for(const el of [d,f]){
    const css=style(el),rect=el.getBoundingClientRect();
    if(el.hidden||el.inert||css.display==='none'||css.visibility!=='visible'||
       css.contentVisibility==='hidden'||!(Number(css.opacity)>0)||
       !(rect.width>1&&rect.height>1))return false;
   }
   return true;
  }catch(_){return false;}
 }
 let discoveredFrame=null;
 function discoverProvider(expectedUrl,expectedFrameUrl){
  if(!env.isTop||loc.href!==expectedUrl||!episode(expectedUrl)||doc.hidden===true)return result('stale');
  const ch=challenge();if(ch===true)return result('manual_required');if(ch===null)return result('unavailable',null,'challenge_unverified');
  const frames=doc.querySelectorAll('iframe');
  if(frames.length>128)return result('unavailable',null,'provider_ambiguous');
  const hits=[...frames].filter(f=>mediaVisible(f)&&provider(f.src));
  const hosts=doc.querySelectorAll('video-player');
  let shadowHost=null;
  if(hosts.length>1)return result('unavailable',null,'provider_ambiguous');
  if(hosts.length===1&&hosts[0].shadowRoot){
   const host=hosts[0],nested=host.shadowRoot.querySelectorAll('iframe');
   if(nested.length>1)return result('unavailable',null,'provider_ambiguous');
   if(nested.length===1&&seriesFrameVisible(nested[0],host)){
    hits.push(nested[0]);shadowHost=host;
   }
  }
  if(hits.length!==1)return result('unavailable',null,hits.length?'provider_ambiguous':'provider_missing');
  const u=safeURL(hits[0].src);
  if(!u||loc.href!==expectedUrl||!seriesFrameVisible(hits[0],shadowHost)||challenge()!==false)return result('stale');
  // Host-only discovery stays available before optional permission. After
  // permission, compare the browser's exact frame URL to this one visible
  // direct iframe; the iframe URL itself never leaves this extension.
  if(expectedFrameUrl!==undefined){const expected=safeURL(expectedFrameUrl);
   if(!expected||!provider(expectedFrameUrl)||expected.href!==u.href)return result('stale');}
  if(u.hostname===CDN){
   if(expectedFrameUrl===undefined)discoveredFrame={node:new WeakRef(hits[0]),host:shadowHost?new WeakRef(shadowHost):null,path:u.pathname};
   else if(!discoveredFrame||(discoveredFrame.host?discoveredFrame.host.deref():null)!==shadowHost||discoveredFrame.node.deref()!==hits[0]||discoveredFrame.path!==u.pathname)return result('stale');
  }
  return {status:'ok',hostname:u.hostname};
 }
 return {handle,view,discoverProvider,findSearchResult,selectSearchResult,findSearchList,selectListedResult,hello(expectedUrl){return loc.href===expectedUrl?{documentKey:key,url:loc.href}:null;}};
}
const exported={createPlayer,createViewingObserver,viewingUrl,kindFor,episode,youtube,provider,searchQuery,exactTitle,organicVideoId};
if(typeof module==='object'&&module.exports)module.exports=exported;
root.JarvisPlayer=exported;
if(typeof chrome!=='undefined'&&chrome.runtime&&chrome.runtime.onMessage&&typeof document!=='undefined'&&!root.__jarvisPlayerInstalledV1){
 Object.defineProperty(root,'__jarvisPlayerInstalledV1',{value:true});
 const key=typeof crypto.randomUUID==='function'?crypto.randomUUID():Array.from(crypto.getRandomValues(new Uint8Array(24))).map(x=>x.toString(16).padStart(2,'0')).join('');
 const player=createPlayer({document,location,getComputedStyle:root.getComputedStyle.bind(root),documentKey:key,isTop:root===root.top,viewing:{mono:()=>performance.now(),random:()=>crypto.randomUUID(),wall:()=>Date.now(),observe:cb=>new MutationObserver(cb),page:root,setTimer:(fn,ms)=>setTimeout(fn,ms),clearTimer:id=>clearTimeout(id)}});
 chrome.runtime.onMessage.addListener((msg,sender,reply)=>{
  if(!sender||sender.id!==chrome.runtime.id||!msg)return false;
  if(msg.type==='jarvis.media.identify.v1'){
   const observed=player.hello(msg.expectedUrl);
   if(!observed){reply({status:'stale'});return false;}
   try{Promise.resolve(chrome.runtime.sendMessage({type:'jarvis.media.register.v1',documentKey:key,url:observed.url}))
        .then(()=>reply({status:'ok'}),()=>reply({status:'unavailable'}));}
   catch(_){reply({status:'unavailable'});}
   return true;
  }
   if(msg.type==='jarvis.youtube.searchList.v1'){player.findSearchList(msg).then(reply,()=>reply({status:'unavailable'}));return true;}
   if(msg.type==='jarvis.youtube.selectListed.v1'){reply(player.selectListedResult(msg));return false;}
  if(msg.type==='jarvis.youtube.ordinalCandidate.v1'||msg.type==='jarvis.youtube.ordinalCommit.v1'){
   if(msg.selectorKind!=='ordinal'||typeof msg.ordinalReceipt!=='string'||!/^[A-Za-z0-9_-]{16,96}$/.test(msg.ordinalReceipt)){reply({status:'stale'});return false;}
   if(msg.type==='jarvis.youtube.ordinalCommit.v1'){reply(player.selectSearchResult(msg));return false;}
   player.findSearchResult(msg).then(reply,()=>reply({status:'unavailable'}));return true;
  }
  if(msg.type==='jarvis.youtube.searchCandidate.v1'){player.findSearchResult(msg).then(reply,()=>reply({status:'unavailable'}));return true;}
  if(msg.type==='jarvis.youtube.selectResult.v1'){reply(player.selectSearchResult(msg));return false;}
  if(msg.type==='jarvis.media.provider.v1'){reply(player.discoverProvider(msg.expectedUrl,msg.expectedFrameUrl));return false;}
  if(msg.type==='jarvis.media.hello.v1'){reply(player.hello(msg.expectedUrl));return false;}
  if(msg.type==='jarvis.viewing.v1'){reply(player.view(msg));return false;}
  if(msg.type!=='jarvis.media.v1')return false;
  if(!Number.isFinite(msg.deadlineMs)||Date.now()>=msg.deadlineMs){reply({status:'stale'});return false;}
  player.handle(msg).then(reply,()=>reply({status:'unknown'}));return true;
 });
 // No unsolicited registration; the paired worker explicitly asks identify.
}
})(typeof globalThis!=='undefined'?globalThis:this);
