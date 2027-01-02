"use strict";
const $ = id => document.getElementById(id);
const store = "jarvice.tv.webos.v1";
let main, pointer, timeout, helloTimer, ip, stage, lastKey, serial = 0;
let saved;
try { saved = JSON.parse(localStorage.getItem(store)); } catch {}
if (saved && typeof saved.host === "string" && privateIP(saved.host)) {
  $("host").value = saved.host;
  $("save").checked = true;
} else saved = null;

function privateIP(host) {
  const parts = host.split(".");
  if (parts.length !== 4 || !parts.every(x => /^(0|[1-9][0-9]{0,2})$/.test(x) && Number(x) <= 255)) return false;
  const [a,b] = parts.map(Number);
  return a === 10 || (a === 192 && b === 168) || (a === 172 && b >= 16 && b <= 31);
}
function notice(text = "") {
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
  $("address").hidden = !idle;
  $("forget").hidden = !idle || !saved;
  $("cancel").hidden = idle;
  $("code").hidden = stage !== "pin";
  $("alternate").hidden = stage !== "pin";
  $("progress").hidden = !text;
  $("progress").textContent = text;
  $("title").textContent = idle ? "Подключение к ТВ" : stage === "pin" ? "Введите PIN" : "Сопряжение";
  $("hint").textContent = idle ? "Включите телевизор webOS и подключите iPhone к той же сети Wi-Fi." :
    stage === "pin" ? "Введите цифры с экрана ТВ, включая нули в начале." : "webOS TV · " + ip;
  notice();
}
function forget() {
  try { localStorage.removeItem(store); } catch {}
  saved = null;
  $("forget").hidden = true;
  $("save").checked = false;
}
function stop(reason = "") {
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
function connect(mode = "PIN") {
  stop();
  ip = $("host").value.trim().replace(/,/g, ".");
  if (!privateIP(ip)) {
    notice("Укажите локальный IPv4-адрес телевизора из четырёх чисел, без порта.");
    $("host").focus();
    return;
  }
  $("host").value = ip;
  if (!$("save").checked) forget();
  lastKey = saved && saved.host === ip && typeof saved.key === "string" ? saved.key : null;
  show("connecting", "Открываем защищённое соединение…");
  let ws;
  try { main = ws = new WebSocket("wss://" + ip + ":3001/"); }
  catch { stop(blocked); return; }
  limit(15000, blocked);
  function register() {
    if (main !== ws || stage !== "hello") return;
    clearTimeout(helloTimer);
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
    send({type:"hello",id:"hello",payload:{appId:"local.tv.jarvice.web",appName:"Jarvice TV",deviceModel:"Web"}});
    helloTimer = setTimeout(register, 2000);
  };
  ws.onerror = ws.onclose = () => {
    if (main !== ws) return;
    if (stage === "connecting") stop(blocked);
    else if (stage === "ready") stop("Связь с ТВ прервалась. Подключитесь заново.");
    else stop("Соединение открылось, но прервалось до завершения сопряжения. Повторите подключение.");
  };
  ws.onmessage = event => {
    if (main !== ws) return;
    let msg;
    try { msg = JSON.parse(event.data); } catch { return; }
    if (!msg || typeof msg !== "object") return;
    const {id,type} = msg, p = msg.payload || {};
    if (stage === "hello" && (type === "hello" || id === "hello")) return register();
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
          localStorage.setItem(store,JSON.stringify({host:ip,key}));
          saved = {host:ip,key};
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
    if (url.hostname !== ip || url.username || url.password || url.hash ||
        !["ws:","wss:"].includes(url.protocol) || !["3000","3001"].includes(url.port)) return navigationLost();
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
$("address").onsubmit = e => { e.preventDefault(); connect(); };
$("code").onsubmit = e => {
  e.preventDefault();
  const pin = $("pin").value;
  if (stage !== "pin" || !/^[0-9]{1,12}$/.test(pin)) return;
  $("pin").value = "";
  show("verify","Проверяем PIN…");
  send({type:"request",id:"pin",uri:"ssap://pairing/setPin",payload:{pin}});
};
$("alternate").onclick = () => connect("PROMPT");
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
window.addEventListener("pagehide",() => stop());
show("idle");
