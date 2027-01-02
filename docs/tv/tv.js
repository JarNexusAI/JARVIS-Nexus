"use strict";
const $ = id => document.getElementById(id);
const store = "jarvice.tv.webos.v1";
let main, pointer, timeout, helloTimer, ip, stage, lastKey, serial = 0;
const localName = "lgwebostv.local";
const hello = JSON.stringify({type:"hello",id:"hello",payload:{appId:"local.tv.jarvice.web",appName:"Jarvice TV",deviceModel:"Web"}});
let saved, search, match, uuid;
const validHost = host => host === localName || privateIP(host);
try { saved = JSON.parse(localStorage.getItem(store)); } catch {}
if (saved && typeof saved.host === "string" && validHost(saved.host)) {
  if (privateIP(saved.host)) $("host").value = saved.host;
  $("save").checked = true;
} else saved = null;

function privateIP(host) {
  const parts = host.split(".");
  if (parts.length !== 4 || !parts.every(x => /^(0|[1-9][0-9]{0,2})$/.test(x) && Number(x) <= 255)) return false;
  const [a,b] = parts.map(Number);
  return a === 10 || (a === 192 && b === 168) || (a === 172 && b >= 16 && b <= 31);
}
function addressValue() {
  return $("host").value.trim().replace(/,/g, ".");
}
// A shared link can prefill a local address. It must never initiate a connection.
let preset = false;
function applyPreset() {
  const value = new URLSearchParams(location.hash.slice(1)).get("tv");
  if (!value || !privateIP(value)) return;
  if (stage && stage !== "idle") return;
  notice();
  preset = true;
  clearSearch();
  $("host").value = value;
  $("hint").textContent = "Проверьте адрес из ссылки и нажмите «Подключить по IP».";
  $("searchNote").textContent = "Адрес из ссылки · " + value;
  $("searchNote").hidden = false;
  if (saved && saved.host !== value) $("save").checked = false;
  history.replaceState(null, "", location.pathname + location.search);
}
function clearSearch() {
  const current = search;
  search = match = null;
  if (current) {
    clearTimeout(current.timer);
    for (const ws of current.pending) ws.close();
  }
  $("found").hidden = $("searchNote").hidden = true;
  $("result").textContent = "";
}
// A WebSocket error event carries no reason. Let close deliver the TV's policy decision.
function watchClose(ws, report) {
  let handled = false, fallback;
  function finish(event) {
    if (handled) return;
    handled = true;
    clearTimeout(fallback);
    report(event);
  }
  ws.onerror = () => {
    if (!handled) fallback = setTimeout(() => finish({code:1006}), 500);
  };
  ws.onclose = finish;
}
function policyMessage(event) {
  if (event?.code !== 1008) return "";
  if (/invalid[ _-]+origin/i.test(event.reason || "")) {
    return "Телевизор не разрешает управление с этого сайта (1008 · invalid origin). Открытие страницы ТВ не снимает это ограничение. Для этой модели нужен совместимый пульт вне браузера.";
  }
  return "Телевизор закрыл соединение по правилам доступа (1008). Точную причину он не сообщил.";
}
function findTV(rememberedOnly = false) {
  stop();
  const typed = addressValue();
  if (!rememberedOnly && typed && !privateIP(typed)) {
    notice("Проверьте IP или очистите поле для поиска по имени.");
    $("host").focus();
    return;
  }
  const targets = new Set();
  if (!rememberedOnly && typed) targets.add(typed);
  else {
    if (saved) targets.add(saved.host);
    if (!rememberedOnly) targets.add(localName);
  }
  if (!targets.size) return;
  show("search","Проверяем " + [...targets].join(" и ") + "…");
  let opened = false, mismatch = false, policy = "";
  const run = search = {pending:new Set(), timer:null};
  function finish(found) {
    if (search !== run) return;
    clearSearch();
    show("idle");
    if (found) {
      match = found;
      $("result").textContent = found.host;
      $("found").hidden = false;
    } else {
      const hosts = [...targets].join(", ");
      $("searchNote").textContent = policy || (mismatch
        ? "По этому адресу ответил другой телевизор. Сохранённый ключ не отправлен."
        : opened
        ? "Соединение открылось, но webOS не подтвердил устройство. Попробуйте «Подключить по IP»."
        : targets.size === 1 && targets.has(localName)
        ? "Не удалось подключиться по имени LGwebOSTV.local. Введите IP телевизора ниже и нажмите «Подключить по IP»."
        : "Не удалось открыть защищённое соединение с " + hosts + " (порт 3001). До запроса PIN дело не дошло. Проверьте Wi-Fi, адрес ТВ и доступ Safari к локальной сети. Возможна ошибка сертификата.");
      $("searchNote").hidden = false;
      if (!opened && !policy && typed && targets.has(typed)) offerCheck(typed);
    }
  }
  run.timer = setTimeout(() => finish(null), 8500);
  for (const host of targets) {
    let ws;
    try { ws = new WebSocket("wss://" + host + ":3001/"); } catch { continue; }
    run.pending.add(ws);
    const failed = event => {
      if (search !== run || !run.pending.delete(ws)) return;
      policy = policyMessage(event) || policy;
      ws.close();
      if (!run.pending.size) finish(null);
    };
    watchClose(ws, failed);
    ws.onopen = () => { if (search === run && run.pending.has(ws)) { opened = true; ws.send(hello); } };
    ws.onmessage = e => {
      if (search !== run || !run.pending.has(ws)) return;
      let msg;
      try { msg = JSON.parse(e.data); } catch { return failed(); }
      const id = msg?.payload?.deviceUUID;
      if (msg?.type !== "hello" || typeof id !== "string" || !id) return failed();
      if (saved?.host === host && saved.uuid && saved.uuid !== id) { mismatch = true; return failed(); }
      finish({host,uuid:id});
    };
  }
  if (!run.pending.size) finish(null);
}
const returnSlot = "jarvice.tv.retry";
let pendingReturn;
function offerCheck(host) {
  if (!privateIP(host)) return;
  const link = $("visitTV");
  link.href = "https://" + host + ":3001/";
  link.textContent = "Открыть " + host + ":3001";
  link.onclick = event => {
    if (stage !== "idle" || host !== addressValue()) {
      event.preventDefault();
      return;
    }
    pendingReturn = {host, time:Date.now(), remember:$("save").checked};
    try { sessionStorage.setItem(returnSlot,JSON.stringify(pendingReturn)); } catch {}
  };
  $("checkTV").hidden = false;
  $("checkTV").scrollIntoView({block:"nearest"});
}
function retryAfterVisit(event) {
  let attempt = pendingReturn;
  pendingReturn = null;
  try {
    const data = sessionStorage.getItem(returnSlot);
    sessionStorage.removeItem(returnSlot);
    if (!attempt && data) attempt = JSON.parse(data);
  } catch {}
  if (!attempt || preset && !event.persisted || stage !== "idle" ||
      typeof attempt.host !== "string" || !privateIP(attempt.host) ||
      Date.now() - attempt.time > 180000 || Date.now() < attempt.time) return false;
  if (!event.persisted && performance.getEntriesByType("navigation")[0]?.type !== "back_forward") return false;
  $("host").value = attempt.host;
  $("save").checked = !!attempt.remember;
  connect("PIN",null,true);
  return true;
}
function notice(text = "") {
  $("checkTV").hidden = true;
  $("notice").textContent = text;
  $("notice").hidden = !text;
}
function show(next, text = "") {
  stage = next;
  const ready = stage === "ready", idle = stage === "idle";
  document.body.classList.toggle("active", ready);
  document.body.classList.toggle("pair", ["pin","verify","prompt"].includes(stage));
  $("setup").hidden = ready;
  $("remote").hidden = !ready;
  $("discovery").hidden = $("address").hidden = !idle;
  $("forget").hidden = !idle || !saved;
  $("cancel").hidden = idle;
  $("code").hidden = stage !== "pin";
  $("alternate").hidden = stage !== "pin";
  $("progress").hidden = !text;
  $("progress").textContent = text;
  $("title").textContent = idle ? "Подключение к ТВ" : stage === "search" ? "Ищем телевизор" : stage === "pin" ? "Введите PIN" : "Сопряжение";
  $("hint").textContent = idle ? "Включите телевизор webOS и подключите iPhone к той же сети Wi-Fi." :
    stage === "search" ? "Оставьте телевизор включённым и дождитесь ответа." : stage === "pin" ? "Введите цифры с экрана ТВ, включая нули в начале." : "webOS TV · " + ip;
  notice();
}
function forget() {
  clearSearch();
  try { localStorage.removeItem(store); } catch {}
  saved = null;
  $("forget").hidden = true;
  $("save").checked = false;
}
function stop(reason = "") {
  clearSearch();
  clearTimeout(timeout);
  clearTimeout(helloTimer);
  $("picker").close();
  $("pin").value = "";
  lastKey = null;
  const sockets = [main,pointer];
  main = pointer = null;
  for (const socket of sockets) if (socket) socket.close();
  show("idle");
  notice(reason);
  if (reason) $("notice").scrollIntoView({block:"nearest"});
}
function limit(ms, reason) {
  clearTimeout(timeout);
  timeout = setTimeout(() => stop(reason), ms);
}
function send(message) {
  if (!main || main.readyState !== WebSocket.OPEN) return stop("Соединение закрыто. Подключитесь заново.");
  main.send(JSON.stringify(message));
}
function command(uri, payload = {}, id = "cmd" + ++serial) {
  if (stage !== "ready") return;
  notice();
  send({type: id === "volume" ? "subscribe" : "request", id, uri:"ssap://" + uri, payload});
}
const blocked = "Соединение с ТВ не открылось (WSS, порт 3001). Проверьте IP, Wi-Fi и доступ к локальной сети. Браузер также мог отклонить сертификат ТВ. До запроса PIN дело не дошло.";
const expired = "Время ожидания истекло. Нажмите «Подключить» для нового запроса.";
function connect(mode = "PIN", target = null, returned = false) {
  stop();
  uuid = null;
  ip = target ? target.host : addressValue();
  if (!validHost(ip)) {
    notice("Укажите локальный IPv4-адрес телевизора из четырёх чисел, без порта.");
    $("host").focus();
    return;
  }
  if (privateIP(ip)) $("host").value = ip;
  if (!$("save").checked && saved?.host === ip) forget();
  lastKey = saved && saved.host === ip && typeof saved.key === "string" ? saved.key : null;
  show("connecting", returned ? "Повторно проверяем соединение с пультом…" : "Открываем защищённое соединение…");
  function failedToOpen() {
    if (returned) {
      stop("Повторная попытка не удалась. Если вы видели Hello world, адрес ТВ доступен, но Safari не открыл канал управления WSS. Повторно открывать страницу ТВ не нужно.");
    } else {
      stop(blocked);
      offerCheck(ip);
    }
  }
  let ws;
  try { main = ws = new WebSocket("wss://" + ip + ":3001/"); }
  catch { failedToOpen(); return; }
  timeout = setTimeout(failedToOpen,15000);
  function register() {
    if (main !== ws || stage !== "hello") return;
    clearTimeout(helloTimer);
    if ((target?.uuid && target.uuid !== uuid) || (lastKey && saved.uuid && saved.uuid !== uuid)) {
      return stop("Не удалось подтвердить, что это тот же ТВ. Ключ не отправлен. Проверьте адрес или выберите «Забыть телевизор».");
    }
    show("register", lastKey ? "Проверяем сохранённое сопряжение…" : "Запрашиваем доступ у телевизора…");
    const payload = {pairingType:mode, manifest:{manifestVersion:1, permissions:[
      "LAUNCH","CONTROL_AUDIO","CONTROL_POWER","CONTROL_TV_SCREEN","CONTROL_MOUSE_AND_KEYBOARD",
      "READ_INSTALLED_APPS","READ_CURRENT_CHANNEL","READ_TV_CHANNEL_LIST"
    ]}};
    if (lastKey) payload["client-key"] = lastKey;
    send({type:"register",id:"reg",payload});
  }
  ws.onopen = () => {
    if (main !== ws) return;
    show("hello","Соединение открыто. Ожидаем ответ webOS…");
    limit(65000, expired);
    ws.send(hello);
    helloTimer = setTimeout(register, 2000);
  };
  watchClose(ws, event => {
    if (main !== ws) return;
    const reason = policyMessage(event);
    if (reason) return stop(reason);
    if (stage === "connecting") return failedToOpen();
    const step = {
      hello:"Соединение открылось, но ТВ закрыл его до ответа webOS.",
      register:"Связь прервалась после запроса сопряжения.",
      prompt:"Связь прервалась во время ожидания разрешения на ТВ.",
      pin:"Соединение закрылось во время ввода кода.",
      verify:"Связь прервалась при проверке PIN.",
      ready:"Связь с ТВ прервалась. Подключитесь заново."
    }[stage] || "Соединение с телевизором прервалось.";
    stop(step + (event?.code ? " Код WSS " + event.code + "." : ""));
  });
  ws.onmessage = event => {
    if (main !== ws) return;
    let msg;
    try { msg = JSON.parse(event.data); } catch { return; }
    if (!msg || typeof msg !== "object") return;
    const {id,type} = msg, p = msg.payload || {};
    if (stage === "hello" && (type === "hello" || id === "hello")) {
      if (type === "hello" && typeof p.deviceUUID === "string") uuid = p.deviceUUID;
      return register();
    }
    if (type === "error" || p.returnValue === false) {
      if (stage === "ready") {
        if (id === "ptr") navigationLost();
        else if (id !== "volume") notice("Телевизор отклонил команду.");
        return;
      }
      if (lastKey) {
        forget();
        return stop("ТВ не принял сохранённый ключ. Подключитесь ещё раз, чтобы запросить код.");
      }
      return stop(stage === "verify" ? "Код не принят. Подключитесь заново и введите новый PIN." :
        "Телевизор отклонил запрос. Проверьте, разрешено ли управление с мобильных устройств.");
    }
    if (stage !== "ready" && type === "registered") {
      clearTimeout(timeout);
      $("pin").value = "";
      show("ready");
      $("volume").textContent = "Подключено";
      const key = p["client-key"] || lastKey;
      if ($("save").checked && typeof key === "string" && key) {
        try {
          localStorage.setItem(store,JSON.stringify({host:ip,key,uuid}));
          saved = {host:ip,key,uuid};
        } catch { notice("Браузер не сохранил ключ. При следующем запуске потребуется сопряжение."); }
      }
      lastKey = null;
      setKeys(false);
      command("audio/getVolume",{subscribe:true},"volume");
      command("com.webos.service.networkinput/getPointerInputSocket",{},"ptr");
      return;
    }
    if (stage === "register" && id === "reg" && type === "response") {
      if (p.pairingType === "PIN") {
        show("pin");
        $("pin").focus();
      } else if (p.pairingType === "PROMPT") {
        show("prompt","ТВ запросил подтверждение вместо PIN. Выберите «Разрешить» на телевизоре.");
      }
    }
    if (stage !== "ready" || type !== "response") return;
    if (id === "ptr") openPointer(p.socketPath);
    if (id === "apps") listApps(p.launchPoints);
    if (id === "volume") {
      const v = p.volumeStatus || p;
      $("volume").textContent = "Подключено" + (v.mute || v.muted ? " · Без звука" :
        Number.isFinite(v.volume) ? " · Звук " + v.volume : "");
    }
  };
}
function setKeys(enabled) {
  document.querySelectorAll("[data-key]").forEach(button => button.disabled = !enabled);
}
function navigationLost() {
  setKeys(false);
  notice("Кнопки навигации недоступны. Остальные команды можно проверить.");
}
function openPointer(path) {
  try {
    const url = new URL(path);
    if ((url.hostname !== ip && !(ip === localName && privateIP(url.hostname))) || url.username || url.password || url.hash ||
        !["ws:","wss:"].includes(url.protocol) || !["3000","3001"].includes(url.port)) return navigationLost();
    url.hostname = ip;
    url.protocol = "wss:";
    url.port = "3001";
    const ws = new WebSocket(url.href);
    if (pointer) pointer.close();
    pointer = ws;
    ws.onopen = () => { if (pointer === ws) setKeys(true); };
    ws.onerror = ws.onclose = () => { if (pointer === ws) navigationLost(); };
  } catch { navigationLost(); }
}
function listApps(items) {
  const list = $("items");
  list.replaceChildren();
  for (const app of (Array.isArray(items) ? items : [])) {
    if (!app || typeof app.id !== "string" || !app.id) continue;
    const button = document.createElement("button");
    button.textContent = app.title || app.id;
    button.onclick = () => { $("picker").close(); command("system.launcher/launch",{id:app.id}); };
    list.append(button);
  }
  if (list.childElementCount) $("picker").showModal();
  else notice("Телевизор не вернул список приложений.");
}
$("find").onclick = () => findTV();
$("join").onclick = () => { if (match) connect("PIN",match); };
$("address").onsubmit = e => { e.preventDefault(); connect(); };
$("code").onsubmit = e => {
  e.preventDefault();
  const pin = $("pin").value;
  if (stage !== "pin" || !/^[0-9]{1,12}$/.test(pin)) return;
  $("pin").value = "";
  show("verify","Проверяем PIN…");
  send({type:"request",id:"pin",uri:"ssap://pairing/setPin",payload:{pin}});
};
$("alternate").onclick = () => connect("PROMPT",{host:ip,uuid});
$("cancel").onclick = $("disconnect").onclick = () => stop();
$("forget").onclick = () => { forget(); $("host").value = ""; notice(); };
$("help").onclick = $("where").onclick = () => $("info").showModal();
document.querySelectorAll("[data-close]").forEach(b => b.onclick = () => b.closest("dialog").close());
document.querySelectorAll("[data-cmd]").forEach(b => b.onclick = () => command(b.dataset.cmd));
document.querySelectorAll("[data-key]").forEach(b => b.onclick = () => {
  if (stage === "ready" && pointer && pointer.readyState === WebSocket.OPEN)
    pointer.send("type:button\nname:" + b.dataset.key + "\n\n");
});
$("off").onclick = () => { if (confirm("Выключить телевизор?")) command("system/turnOff"); };
$("apps").onclick = () => command("com.webos.applicationManager/listLaunchPoints",{},"apps");
$("host").addEventListener("input", () => { clearSearch(); notice(); });
window.addEventListener("hashchange",applyPreset);
window.addEventListener("pageshow", event => {
  if (!retryAfterVisit(event) && !preset && saved && stage === "idle") findTV(true);
});
window.addEventListener("pagehide",() => stop());
show("idle");
applyPreset();
