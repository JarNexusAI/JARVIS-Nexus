"""Управление YouTube через DOM активного браузера (Chrome DevTools Protocol).

Компоненты YouTube меняются, поэтому селекторы имеют несколько запасных вариантов.
Модуль не пытается обходить вход, возрастные ограничения, DRM или рекламу с защитой.
"""
from __future__ import annotations

import difflib
import json
import re
import random
import time
import threading
import urllib.parse
import unicodedata
import urllib.request
from typing import Any
from . import apps

RESULTS: list[dict[str, str]] = []
RESULTS_TAB: str | None = None
# Volatile, explicit-search context. No profile/history or page data is stored.
from collections import namedtuple
_SearchProof=namedtuple("_SearchProof","tab query key until peer generation")
def _same_search(ctx):
    from . import browser_bridge,task_cancel
    if not isinstance(ctx,_SearchProof):
        # Legacy callers may only use their existing adapter and cannot mint a new receipt.
        return not task_cancel.owned(task_cancel.generation())
    return (ctx.peer is not None and ctx.peer==browser_bridge.observation_epoch()
            and task_cancel.current(ctx.generation) and task_cancel.admitted())

_DIRECT_SEARCH_CONTEXT = None
_DEICTIC_SEARCH = None  # host-owned one-shot adjacent search receipt
_PENDING_SEARCH_CONTEXT = None
_PENDING_SEARCH_TTL = 60.0
_DIRECT_LIST_CONTEXT = None
_DIRECT_SEARCH_TTL = 300.0
_DIRECT_LIST_TTL = 60.0
# Cooperative STOP for the *next* unsent stage of one direct selection.
# Never hold this lock across a browser request or audio action.
_SELECTION_LOCK=threading.Lock()
_SELECTION_EVENT=None
_CONTEXT_EPOCH=0
_SEARCH_IN_PROGRESS=0


def selection_in_progress():
    with _SELECTION_LOCK:
        return bool(_SEARCH_IN_PROGRESS or (_SELECTION_EVENT is not None and not _SELECTION_EVENT.is_set()))


def cancel_pending_playback():
    global _DIRECT_SEARCH_CONTEXT, _DIRECT_LIST_CONTEXT, _PENDING_SEARCH_CONTEXT, _CONTEXT_EPOCH, _DEICTIC_SEARCH
    with _SELECTION_LOCK:
        # Revoke the old result context, but do not undo a browser operation
        # already sent or claim that the site's automatic playback stopped.
        _DIRECT_SEARCH_CONTEXT=None
        _DEICTIC_SEARCH=None
        _DIRECT_LIST_CONTEXT=None
        _PENDING_SEARCH_CONTEXT=None
        _CONTEXT_EPOCH+=1
        event=_SELECTION_EVENT
        if event is None:return bool(_SEARCH_IN_PROGRESS)
        event.set()
        return True


class _SelectionEvent(threading.Event):
    """Also fence the short interval before STOP reaches YouTube cleanup."""
    def __init__(self):
        from . import task_cancel
        super().__init__();self.admission=task_cancel.generation()
    def is_set(self):
        from . import task_cancel
        return super().is_set() or not task_cancel.current(self.admission) or not task_cancel.admitted()


def _begin_selection(expected_context=None):
    global _SELECTION_EVENT
    with _SELECTION_LOCK:
        if _SELECTION_EVENT is not None:return None
        if expected_context is not None and _DIRECT_SEARCH_CONTEXT is not expected_context:return None
        _SELECTION_EVENT=_SelectionEvent()
        return _SELECTION_EVENT


def _finish_selection(event):
    global _SELECTION_EVENT
    with _SELECTION_LOCK:
        if _SELECTION_EVENT is event:_SELECTION_EVENT=None

_NUMBER_WORDS = {
    "первое": 1, "первый": 1, "первая": 1, "первого": 1, "первую": 1, "один": 1, "одно": 1,
    "второе": 2, "второй": 2, "вторая": 2, "второго": 2, "вторую": 2, "два": 2, "две": 2,
    "третье": 3, "третий": 3, "третья": 3, "три": 3,
    "четвертое": 4, "четвертый": 4, "четвертая": 4, "четыре": 4,
    "пятое": 5, "пятый": 5, "пятая": 5, "пять": 5, "пятого": 5,
    "шестое": 6, "шестой": 6, "шестая": 6, "шесть": 6,
    "седьмое": 7, "седьмой": 7, "седьмая": 7, "семь": 7,
    "восьмое": 8, "восьмой": 8, "восьмая": 8, "восемь": 8,
    "девятое": 9, "девятый": 9, "девятая": 9, "девять": 9,
    "десятое": 10, "десятый": 10, "десятая": 10, "десять": 10,
}


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[\w]+", text.lower().replace("ё", "е")))

VIDEO_FULLSCREEN_PHRASES = ('включи видео в полноэкранном режиме', 'включи видео на весь экран', 'включи видео в полный экран', 'включи видео в полноэкранный режим', 'включи видео полноэкранно', 'включи полный экран видео', 'включи полноэкранный режим видео', 'включи полный экран на видео', 'сделай видео на весь экран', 'сделай видео полноэкранным', 'сделай видео полноэкранным режимом', 'сделай ролик на весь экран', 'сделай ролик полноэкранным', 'разверни видео на весь экран', 'разверни видео на полный экран', 'разверни видео в полный экран', 'разверни ролик на весь экран', 'покажи видео на весь экран', 'покажи ролик на весь экран', 'видео на весь экран', 'ролик на весь экран', 'полноэкранный режим видео', 'полный экран видео', 'весь экран для видео', 'на весь экран видео', 'включи полный экран', 'на весь экран', 'выведи видео на весь экран', 'включи полноэкранный режим', 'переведи видео в полноэкранный режим')
VIDEO_FULLSCREEN_ON_PATTERN = r"^(?:включи\ видео\ в\ полноэкранном\ режиме|включи\ видео\ на\ весь\ экран|включи\ видео\ в\ полный\ экран|включи\ видео\ в\ полноэкранный\ режим|включи\ видео\ полноэкранно|включи\ полный\ экран\ видео|включи\ полноэкранный\ режим\ видео|включи\ полный\ экран\ на\ видео|сделай\ видео\ на\ весь\ экран|сделай\ видео\ полноэкранным|сделай\ видео\ полноэкранным\ режимом|сделай\ ролик\ на\ весь\ экран|сделай\ ролик\ полноэкранным|разверни\ видео\ на\ весь\ экран|разверни\ видео\ на\ полный\ экран|разверни\ видео\ в\ полный\ экран|разверни\ ролик\ на\ весь\ экран|покажи\ видео\ на\ весь\ экран|покажи\ ролик\ на\ весь\ экран|видео\ на\ весь\ экран|ролик\ на\ весь\ экран|полноэкранный\ режим\ видео|полный\ экран\ видео|весь\ экран\ для\ видео|на\ весь\ экран\ видео|включи\ полный\ экран|на\ весь\ экран|выведи\ видео\ на\ весь\ экран|включи\ полноэкранный\ режим|переведи\ видео\ в\ полноэкранный\ режим)$"
VIDEO_FULLSCREEN_ON_RE = re.compile(VIDEO_FULLSCREEN_ON_PATTERN)


def _extract(tab: dict[str, Any], browser_module, attempts: int = 10) -> list[dict[str, str]]:
    script = r"""(()=>{
      const selectors=[
        'ytd-video-renderer a#video-title',
        'ytd-rich-item-renderer a#video-title-link',
        'ytd-compact-video-renderer a#thumbnail',
        'ytd-playlist-video-renderer a#video-title'
      ];
      const seen=new Set(), out=[];
      for(const sel of selectors){
        for(const a of document.querySelectorAll(sel)){
          const href=a.href||a.getAttribute('href')||'';
          const url=new URL(href,location.href);
          if(!url.pathname.startsWith('/watch') || !url.searchParams.get('v') || seen.has(url.href)) continue;
          const box=a.closest('ytd-video-renderer,ytd-rich-item-renderer,ytd-compact-video-renderer,ytd-playlist-video-renderer');
          const title=(a.getAttribute('title')||a.innerText||a.textContent||(box&&box.innerText)||'').trim().split('\n')[0];
          if(!title) continue;
          seen.add(url.href); out.push({title,url:url.href});
          if(out.length>=8) return out;
        }
      }
      return out;
    })()"""
    for _ in range(attempts):
        try:
            rows = browser_module.js(tab, script) or []
            if isinstance(rows, list):
                clean = []
                for row in rows:
                    if isinstance(row, dict) and row.get("title") and row.get("url"):
                        clean.append({"title": str(row["title"]).strip(), "url": str(row["url"])})
                if clean:
                    return clean[:8]
        except Exception:
            pass
        time.sleep(.25)
    return []



def _extract_external_search(query: str, limit: int = 8) -> list[dict[str, str]]:
    """Backup source when YouTube blocks/changes its embedded ytInitialData response."""
    from html.parser import HTMLParser

    class Anchors(HTMLParser):
        def __init__(self):
            super().__init__()
            self.href = None
            self.text = []
            self.rows = []

        def handle_starttag(self, tag, attrs):
            if tag.lower() == "a":
                self.href = dict(attrs).get("href", "")
                self.text = []

        def handle_data(self, data):
            if self.href is not None:
                self.text.append(data)

        def handle_endtag(self, tag):
            if tag.lower() == "a" and self.href is not None:
                self.rows.append((self.href, " ".join(self.text).strip()))
                self.href = None
                self.text = []

    query = str(query)[:180]
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    }
    queries = [
        "https://www.google.com/search?q=" + urllib.parse.quote("site:youtube.com/watch " + query),
        "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote("site:youtube.com/watch " + query),
    ]
    seen: set[str] = set()
    results: list[dict[str, str]] = []
    for search_url in queries:
        try:
            req = urllib.request.Request(search_url, headers=headers)
            with urllib.request.urlopen(req, timeout=5) as response:
                raw = response.read(6 * 1024 * 1024 + 1)
            if len(raw) > 6 * 1024 * 1024:
                raise ValueError("search response exceeds 6 MiB limit")
            html = raw.decode("utf-8", "replace")
            parser = Anchors()
            parser.feed(html)
            for href, title in parser.rows:
                href = urllib.parse.unquote(href.replace("\\u0026", "&").replace("&amp;", "&"))
                parsed = urllib.parse.urlparse(href)
                if parsed.path == "/url":
                    qs = urllib.parse.parse_qs(parsed.query)
                    href = (qs.get("q") or qs.get("uddg") or [href])[0]
                parsed = urllib.parse.urlparse(href)
                host = (parsed.netloc or "").lower()
                video_id = ""
                if (host == "youtube.com" or host.endswith(".youtube.com")) and parsed.path == "/watch":
                    video_id = (urllib.parse.parse_qs(parsed.query).get("v") or [""])[0]
                elif host == "youtu.be" or host.endswith(".youtu.be"):
                    video_id = parsed.path.strip("/").split("/")[0]
                if not video_id or video_id in seen:
                    continue
                seen.add(video_id)
                clean_title = re.sub(r"\s+", " ", title).strip() or "Видео YouTube"
                results.append({"title": clean_title, "url": "https://www.youtube.com/watch?v=" + video_id})
                if len(results) >= limit:
                    return results[:limit]
        except Exception as exc:
            print("YouTube external search fallback:", exc)
    return results[:limit]


def _youtube_url(url: str) -> bool:
    """Accept only real HTTPS YouTube hosts, never a URL substring."""
    try:
        u = urllib.parse.urlsplit(str(url))
        return (u.scheme == "https" and not u.username and not u.password
                and u.port in (None, 443) and u.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"})
    except ValueError:
        return False


def _video_id(url: str) -> str | None:
    if not _youtube_url(url):
        return None
    u = urllib.parse.urlsplit(str(url))
    if u.hostname == "youtu.be":
        v = u.path.strip("/") if "/" not in u.path.strip("/") else ""
    elif u.path == "/watch":
        v = (urllib.parse.parse_qs(u.query).get("v") or [""])[0]
    else:
        parts = u.path.strip("/").split("/")
        v = parts[1] if len(parts) == 2 and parts[0] in ("shorts", "live") else ""
    return v if re.fullmatch(r"[A-Za-z0-9_-]{11}", v) else None


# The native helper accepts only these video-scoped, non-account operations.
_NATIVE_PLAYER = frozenset((
    "play", "pause", "toggle_play", "mute", "unmute", "volume_up", "volume_down",
    "volume_set", "seek_forward", "seek_back", "restart", "next", "previous",
    "fullscreen_on", "fullscreen_off", "fullscreen_toggle", "captions_on",
    "captions_off", "captions_toggle", "theater_on", "theater_off", "theater_toggle",
    "miniplayer",
))


def _direct_mode(browser_module):
    return bool(getattr(browser_module,"extension_mode_enabled",lambda:False)())


def _direct_reply(tab,action,value,*,cancel_check=None,cancel_event=None):
    from . import browser_extension_media as media
    mapping={"play":"play","pause":"pause","toggle_play":("play-toggle",""),
             "mute":("mute",""),"unmute":("unmute",""),"volume_up":("volume-up",""),
             "volume_down":("volume-down",""),"speed_up":("speed-up",""),"speed_down":("speed-down",""),
             "speed_normal":("speed-set","1"),"captions_on":("captions-on",""),
             "captions_off":("captions-off",""),"captions_toggle":("captions-toggle",""),
             "fullscreen_on":"fullscreen","fullscreen_off":"fullscreen_off",
             "fullscreen_toggle":("fullscreen-toggle",""),"restart":("restart","")}
    if action in ("seek_forward","seek_back") and type(value) in (int,float):
        command=int(value)*(1 if action=="seek_forward" else -1)
    elif action in ("volume_set","speed_set"):
        command=("volume-set" if action=="volume_set" else "speed-set",str(value))
    else:command=mapping.get(action)
    if command is None:
        return apps.Problem("\u042d\u0442\u0430 \u043a\u043e\u043c\u0430\u043d\u0434\u0430 YouTube \u043f\u043e\u043a\u0430 \u043d\u0435 \u043f\u043e\u0434\u0434\u0435\u0440\u0436\u0438\u0432\u0430\u0435\u0442\u0441\u044f \u0432 \u043f\u0440\u044f\u043c\u043e\u043c \u0440\u0435\u0436\u0438\u043c\u0435.")
    if not _video_id(str(tab.get("url",""))):
        return apps.Problem("\u0421\u043d\u0430\u0447\u0430\u043b\u0430 \u043e\u0442\u043a\u0440\u043e\u0439\u0442\u0435 \u043a\u043e\u043d\u043a\u0440\u0435\u0442\u043d\u043e\u0435 \u0432\u0438\u0434\u0435\u043e YouTube.")
    try:
        if cancel_check is not None and cancel_check():return apps.Problem("Воспроизведение отменено до отправки команды.")
        if cancel_event is not None:
            response=media.control(tab,command,cancel_check=cancel_check,cancel_events=(cancel_event,))
        else:
            response=media.control(tab,command, cancel_check=cancel_check) if cancel_check is not None else media.control(tab,command)
        return "\u0413\u043e\u0442\u043e\u0432\u043e." if response is True else response
    except (RuntimeError,OSError,ValueError) as exc:
        return apps.Problem(str(exc))


def _native_command(tab, action, value, browser_module):
    """Target the captured HWND and exact video ID, not whichever window is now active."""
    expected = str(tab.get("url", ""))
    if not _video_id(expected) or not tab.get("hwnd") or not tab.get("tab_token") or action not in _NATIVE_PLAYER:
        return None
    browser_module.focus(tab)
    # The helper rechecks foreground and video ID before changing the page.
    return browser_module.access(tab["hwnd"], "yt-" + action, expected,
                                 "" if value is None else str(value), tab["tab_token"])


def _native_reply(tab, action, value, browser_module):
    if action not in _NATIVE_PLAYER:
        return apps.Problem("Эта команда YouTube пока недоступна без расширения. Выполните её в самом браузере.")
    if not _video_id(str(tab.get("url", ""))):
        return apps.Problem("Сначала откройте конкретное видео YouTube.")
    status = _native_command(tab, action, value, browser_module)
    if status == "ok":
        return "Готово."
    if status == "sent":
        return apps.Problem("Команда передана плееру. Не удалось подтвердить результат.")
    return apps.Problem("Не удалось безопасно найти или выполнить команду в плеере YouTube. Проверьте активную вкладку и доступность функции.")


def _open_and_play(url: str, browser_module) -> tuple[bool, bool]:
    """Navigate in the JARVIS tab, request playback, then verify the media state."""
    tab = browser_module.open_url(url)
    if not tab:
        return False, False
    if _direct_mode(browser_module):
        if not tab.get("extension") or _video_id(tab.get("url",""))!=_video_id(url):return False,False
        response=_direct_reply(tab,"play",None)
        return True,not isinstance(response,apps.Problem)
    if tab.get("native"):
        expected = _video_id(url)
        token = tab.get("tab_token")
        if not expected or not tab.get("hwnd") or not token:
            return False, False
        deadline = time.monotonic() + 5
        # open_existing returns an explicitly verified local snapshot. Use it
        # only for this first attempt; _native_command still revalidates token,
        # foreground and exact video ID before its guarded native mutation.
        current = tab if tab.get("_navigation_verified") is True and _video_id(tab.get("url","")) == expected else None
        opened = current is not None
        while time.monotonic() < deadline:
            try:
                if current is None:
                    current = browser_module._native_tab(tab["hwnd"])
                if current.get("tab_token") != token:
                    break
                if _video_id(current.get("url","")) == expected:
                    opened = True
                    result = _native_command(current, "play", None, browser_module)
                    if result == "ok":
                        return True, True
                    if result == "sent":
                        break
            except Exception as exc:
                print("YouTube native playback:", exc)
                break
            current = None
            time.sleep(0.25)
        return opened, False
    requested = False
    for _ in range(36):
        try:
            state = browser_module.js(tab, """(()=>{
              const v=[...document.querySelectorAll('video')].sort((a,b)=>(b.clientWidth*b.clientHeight)-(a.clientWidth*a.clientHeight))[0];
              if(!v) return 'loading';
              if(!v.paused && !v.ended && v.readyState>=2) return 'playing';
              if(v.readyState>=2){
                const b=document.querySelector('.ytp-large-play-button,button.ytp-play-button');
                if(b && b.getClientRects().length && (b.getAttribute('aria-label')||'').toLowerCase().match(/play|воспроизвести/)) b.click();
                try { const p=v.play(); if(p && p.catch) p.catch(()=>{}); } catch(e) {}
                return 'play-requested';
              }
              return 'loading';
            })()""")
            if state == "playing":
                return True, True
            if state == "play-requested":
                requested = True
            if requested:
                check = browser_module.js(tab, "(()=>{const v=document.querySelector('video');return v && !v.paused && !v.ended && v.readyState>=2 ? 'playing' : 'waiting'})()")
                if check == "playing":
                    return True, True
        except Exception as exc:
            print("YouTube playback control:", exc)
            break
        time.sleep(0.3)

    # Some YouTube builds reject scripted play() due autoplay policy. A real key
    # event in the already-focused JARVIS tab is the second supported path.
    try:
        browser_module.keys("k")
    except Exception:
        try:
            browser_module.keys("space")
        except Exception:
            pass
    for _ in range(12):
        try:
            playing = browser_module.js(tab, "(()=>{const v=document.querySelector('video');return !!(v && !v.paused && !v.ended && v.readyState>=2)})()")
            if playing:
                return True, True
        except Exception:
            break
        time.sleep(0.25)
    return True, False


def _extract_http(query: str, limit: int = 8) -> list[dict[str, str]]:
    """Получает результаты напрямую из публичной HTML-страницы YouTube, если DOM недоступен."""
    query = str(query)[:180]
    limit = max(1, min(8, int(limit)))
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    })
    with urllib.request.urlopen(req, timeout=7) as response:
        raw = response.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError("YouTube search response exceeds 8 MiB limit")
    html = raw.decode("utf-8", "replace")
    marker = re.search(r'(?:var\s+ytInitialData\s*=|ytInitialData\s*=|\"ytInitialData\"\s*:\s*)', html)
    if not marker:
        return []
    start = html.find("{", marker.end())
    if start < 0:
        return []
    data, _ = json.JSONDecoder().raw_decode(html[start:])
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    def walk(node):
        if isinstance(node, dict):
            renderer = node.get("videoRenderer") or node.get("compactVideoRenderer") or node.get("gridVideoRenderer")
            if isinstance(renderer, dict):
                video_id = renderer.get("videoId")
                title_obj = renderer.get("title") or {}
                title = title_obj.get("simpleText") or ""
                if not title and isinstance(title_obj.get("runs"), list):
                    title = "".join(str(x.get("text", "")) for x in title_obj["runs"] if isinstance(x, dict))
                if video_id and title and video_id not in seen:
                    seen.add(video_id)
                    out.append({"title": title.strip(), "url": "https://www.youtube.com/watch?v=" + video_id})
            for value in node.values():
                if len(out) >= limit:
                    break
                if isinstance(value, (dict, list)):
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                if len(out) >= limit:
                    break
                if isinstance(value, (dict, list)):
                    walk(value)
    walk(data)
    return out[:limit]

def harvest_current(browser_module) -> list[dict[str, str]]:
    global RESULTS, RESULTS_TAB
    if _direct_mode(browser_module):
        RESULTS,RESULTS_TAB=[],None
        return []
    try:
        tab = browser_module.current()
        url = str(tab.get("url", ""))
        if not _youtube_url(url):
            return []
        if tab.get("native"):
            return []
        rows = _extract(tab, browser_module, attempts=4)
        if rows:
            RESULTS = rows
            RESULTS_TAB = tab.get("id")
        return rows
    except Exception:
        return []


def remember_search_context(tab,query,browser_module,*,stopped=lambda:False,expected_epoch=None):
    """Register verified search only if the initiating command still owns context."""
    global _DIRECT_SEARCH_CONTEXT,_DIRECT_LIST_CONTEXT,_PENDING_SEARCH_CONTEXT
    from .task_context import session
    task_ticket=session.ticket()
    with _SELECTION_LOCK:
        epoch=_CONTEXT_EPOCH if expected_epoch is None else expected_epoch
        if stopped() or epoch!=_CONTEXT_EPOCH or not session.valid(task_ticket):return False
        _DIRECT_SEARCH_CONTEXT=None
        _DIRECT_LIST_CONTEXT=None
        _PENDING_SEARCH_CONTEXT=None
    if not tab or not _direct_mode(browser_module):
        return False
    from . import browser_extension_adapter as adapter,browser_bridge
    peer=browser_bridge.observation_epoch()
    remember=getattr(adapter,"remember_youtube_search",None)
    if not callable(remember):return False
    try:
        if stopped():return False
        key=remember(tab,query)
        def revoked():return stopped() or epoch!=_CONTEXT_EPOCH
        if peer is None or browser_bridge.observation_epoch()!=peer or revoked() or not session.confirmed("search",expected=task_ticket,stopped=revoked):return False
        if peer is None or browser_bridge.observation_epoch()!=peer:return False
        if session.valid(task_ticket):
            session.record_search_evidence(tab,query,peer,task_ticket,revoked)
        with _SELECTION_LOCK:
            if revoked() or not session.valid(task_ticket):return False
            _DIRECT_SEARCH_CONTEXT=_SearchProof(dict(tab),query,key,time.monotonic()+_DIRECT_SEARCH_TTL,peer,task_ticket[1])
        return True
    except (RuntimeError,OSError,ValueError):
        # No document proof yet. Retain only an exact, source-owned opening
        # receipt, for a bounded read-only registration retry on explicit follow-up.
        if peer is not None and not stopped():
            try:
                with browser_bridge.bound_peer():
                    if browser_bridge.observation_epoch()!=peer:return False
                    active=adapter.current()
                    if not _pending_matches(tab,query,active):return False
                    with _SELECTION_LOCK:
                        if stopped() or epoch!=_CONTEXT_EPOCH or not session.valid(task_ticket):return False
                        _PENDING_SEARCH_CONTEXT=({k:tab[k] for k in ("extension","active","windowId","tabId","url")},query,peer,epoch,time.monotonic()+_PENDING_SEARCH_TTL)
            except (RuntimeError,OSError,ValueError,TypeError):
                pass
        return False

def _pending_matches(tab,query,active):
    url="https://www.youtube.com/results?search_query="+urllib.parse.quote(query)
    return (type(tab) is dict and type(active) is dict and tab.get("extension") is True
            and active.get("extension") is True and tab.get("active") is True
            and active.get("active") is True and tab.get("url")==url
            and active.get("url") in (None,url)
            and all(type(tab.get(k)) is int and type(active.get(k)) is int and tab[k]==active[k]
                    for k in ("windowId","tabId")))

def _recover_pending_search(browser_module):
    from . import task_cancel
    generation=task_cancel.generation()
    global _DIRECT_SEARCH_CONTEXT,_PENDING_SEARCH_CONTEXT
    if not _direct_mode(browser_module):return None
    with _SELECTION_LOCK:
        pending=_PENDING_SEARCH_CONTEXT
        if pending is None or _DIRECT_SEARCH_CONTEXT is not None:return _DIRECT_SEARCH_CONTEXT
        if pending[3]!=_CONTEXT_EPOCH or time.monotonic()>=pending[4]:
            _PENDING_SEARCH_CONTEXT=None
            return None
    event=_begin_selection()
    if event is None:return None
    from . import browser_extension_adapter as adapter,browser_bridge
    def valid():
        return not event.is_set() and _CONTEXT_EPOCH==pending[3] and _PENDING_SEARCH_CONTEXT is pending and time.monotonic()<pending[4]
    def revoke():
        global _PENDING_SEARCH_CONTEXT
        with _SELECTION_LOCK:
            if _PENDING_SEARCH_CONTEXT is pending:_PENDING_SEARCH_CONTEXT=None
    try:
        with browser_bridge.bound_peer():
            if not valid() or browser_bridge.observation_epoch()!=pending[2]:
                revoke();return None
            if not _pending_matches(pending[0],pending[1],adapter.current()):
                revoke();return None
            if not valid():return None
            # Worker independently proves exact current search URL/query and document.
            key=adapter.remember_youtube_search(pending[0],pending[1])
            if browser_bridge.observation_epoch()!=pending[2]:revoke();return None
            with _SELECTION_LOCK:
                if not valid():return None
                ctx=_SearchProof(pending[0],pending[1],key,time.monotonic()+_DIRECT_SEARCH_TTL,pending[2],generation)
                _DIRECT_SEARCH_CONTEXT=ctx
                _PENDING_SEARCH_CONTEXT=None
                return ctx
    except (RuntimeError,OSError,ValueError,TypeError):
        # A failed retry cannot be distinguished from a redacted same-tab
        # navigation. Revoke rather than re-register if the user later returns.
        revoke()
        return None
    finally:_finish_selection(event)



def _search(query: str, browser_module) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    global _DIRECT_SEARCH_CONTEXT, _DIRECT_LIST_CONTEXT, _PENDING_SEARCH_CONTEXT, _SEARCH_IN_PROGRESS, _CONTEXT_EPOCH
    from . import task_cancel
    admission=task_cancel.generation()
    if not task_cancel.admitted():return None,[]
    with _SELECTION_LOCK:
        _DIRECT_SEARCH_CONTEXT = None
        _DIRECT_LIST_CONTEXT = None
        _PENDING_SEARCH_CONTEXT = None
        _CONTEXT_EPOCH+=1
        epoch=_CONTEXT_EPOCH
    query = str(query).strip()[:180]
    if not query:
        return None, []
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
    tab = None
    direct=_direct_mode(browser_module)
    if direct:
        with _SELECTION_LOCK:
            if epoch!=_CONTEXT_EPOCH:return None,[]
            _SEARCH_IN_PROGRESS+=1
    try:
        try:
            tab = browser_module.open_url(url)
        except Exception as exc:
            if not direct:print("YouTube browser search:", exc)
        if direct:
            global RESULTS,RESULTS_TAB
            RESULTS,RESULTS_TAB=[],None
            stopped=lambda:not task_cancel.current(admission) or not task_cancel.admitted() or epoch!=_CONTEXT_EPOCH
            if stopped():return None,[]
            remember_search_context(tab,query,browser_module,expected_epoch=epoch,stopped=stopped)
            return (None,[]) if stopped() else (tab,[])
    finally:
        if direct:
            with _SELECTION_LOCK:
                _SEARCH_IN_PROGRESS-=1
    rows = [] if (not tab or tab.get("native")) else _extract(tab, browser_module, attempts=10)
    if not rows:
        try:
            rows = _extract_http(query)
        except Exception as exc:
            print("YouTube HTTP fallback:", exc)
            rows = []
    if not rows:
        rows = _extract_external_search(query)
    RESULTS, RESULTS_TAB = rows, tab.get("id") if tab else None
    return tab, rows


def _number(value: str) -> int | None:
    value = value.strip().lower()
    if value.isdigit():
        return int(value)
    return _NUMBER_WORDS.get(value)


def _title_key(value):
    return " ".join(unicodedata.normalize("NFC",str(value)).lower().split())


def _list_context_impl(ctx,partial,event):
    """Read-only list, literal title filtering only; never initiate navigation."""
    global _DIRECT_LIST_CONTEXT
    with _SELECTION_LOCK:
        if event.is_set() or _DIRECT_SEARCH_CONTEXT is not ctx:
            return apps.Problem("Поиск вариантов отменён.")
        # If an earlier list was displayed, failed refresh must not expose
        # its old numbering to the ordinary page-ordinal path.
        if _DIRECT_LIST_CONTEXT is not None:
            _DIRECT_LIST_CONTEXT=(ctx,None,(),(),False,time.monotonic()+_DIRECT_LIST_TTL)
    from . import browser_extension_adapter as adapter
    try:
        if not _same_search(ctx):raise RuntimeError("expired")
        status,key,items,limited,confirmable=adapter.list_youtube_context(ctx[0],ctx[1],ctx[2])
        if not _same_search(ctx):raise RuntimeError("expired")
    except (AttributeError,RuntimeError,OSError,ValueError):
        return apps.Problem("Список видимых результатов не подтверждён. Уточните точное название или повторите поиск.")
    if event.is_set():
        return apps.Problem("Поиск вариантов отменён.")
    if status!="listed":
        return apps.Problem({"manual_required":"YouTube требует ручного действия в браузере.",
                             "stale":"Поиск или вкладка изменились. Повторите поиск."}.get(status,"Не удалось подтвердить стабильный список видимых результатов YouTube."))
    words=set(_norm(partial or "").split())
    matches=tuple(i for i,title in enumerate(items,1) if not words or words<=set(_norm(title).split()))
    shown=matches or tuple(range(1,len(items)+1))
    # Exact revision key is worker-local; user sees only title metadata and
    # these specific option numbers, not IDs, URLs or hidden results.
    with _SELECTION_LOCK:
        if event.is_set() or _DIRECT_SEARCH_CONTEXT is not ctx:return apps.Problem("Поиск вариантов отменён.")
        _DIRECT_LIST_CONTEXT=(ctx,key,tuple(items),shown,bool(confirmable and not limited),time.monotonic()+_DIRECT_LIST_TTL)
    lines=["Видимые обычные результаты текущего поиска YouTube (не весь список результатов):"]
    if words and not matches:lines.append("Буквальных совпадений по уточнению нет. Вот подтверждённые видимые варианты:")
    lines.extend(f"{i}. {items[i-1]}" for i in shown)
    if confirmable and not limited:
        lines.append("Чтобы открыть конкретный вариант, скажите «открой вариант N» или назовите его точное название. Ничего не открыто.")
    else:
        lines.append("Список неполный или содержит неоднозначные результаты. Выбор по нему недоступен. Посмотрите нужный ролик в браузере и повторите проверку списка. Ничего не открыто.")
    from .privacy_metadata import private_response
    return private_response("\n".join(lines))


def _show_context_list(browser_module,partial=""):
    ctx=_DIRECT_SEARCH_CONTEXT or _recover_pending_search(browser_module)
    if not _direct_mode(browser_module) or ctx is None or time.monotonic()>=ctx[3]:
        return apps.Problem("Сначала выполните поиск YouTube через JARVIS. Уже открытая вкладка поиска не подтверждена.")
    event=_begin_selection(ctx)
    if event is None:return apps.Problem("Поиск вариантов отменён или уже выполняется.")
    try:return _list_context_impl(ctx,partial,event)
    finally:_finish_selection(event)


def _confirm_list(browser_module,kind,selector,*,start_playback=False):
    """The list is distinct from the original YouTube ordinal numbering."""
    global _DIRECT_LIST_CONTEXT,_DIRECT_SEARCH_CONTEXT
    with _SELECTION_LOCK:
        pending=_DIRECT_LIST_CONTEXT
        ctx=_DIRECT_SEARCH_CONTEXT
        if pending is None:return apps.Problem("Сначала попросите показать варианты текущего поиска YouTube.")
        if (ctx is not pending[0] or not _direct_mode(browser_module) or time.monotonic()>=pending[5]
                or time.monotonic()>=ctx[3]):
            # Keep the expired proof until an explicit new list/search;
            # repeating its number must not become a page ordinal.
            return apps.Problem("Список вариантов истёк или изменился. Попросите показать его снова.")
        if not pending[4]:
            return apps.Problem("Этот список неполный или неоднозначный. Выбор по нему недоступен; повторите проверку видимых вариантов.")
        if kind=="title":
            hits=tuple(i for i in pending[3] if _title_key(pending[2][i-1])==_title_key(selector))
            if len(hits)!=1:return apps.Problem("Назовите точный показанный заголовок или номер из списка.")
            index=hits[0]
        else:index=selector
        if type(index) is not int or index not in pending[3]:
            return apps.Problem("Укажите номер из показанных вариантов.")
    event=_begin_selection(ctx)
    if event is None:return apps.Problem("Выбор варианта отменён или уже выполняется.")
    try:
        with _SELECTION_LOCK:
            if event.is_set() or _DIRECT_SEARCH_CONTEXT is not ctx or _DIRECT_LIST_CONTEXT is not pending:
                return apps.Problem("Список вариантов больше не подтверждён.")
            # Consume before the single potentially submitted mutation.
            _DIRECT_LIST_CONTEXT=None
        from . import browser_extension_adapter as adapter
        try:
            if not _same_search(ctx):raise RuntimeError("expired")
            status,selected=adapter.select_youtube_listed(ctx[0],ctx[1],ctx[2],pending[1],index)
            if not _same_search(ctx):raise RuntimeError("expired")
        except (AttributeError,RuntimeError,OSError,ValueError):
            with _SELECTION_LOCK:
                if not event.is_set() and _DIRECT_SEARCH_CONTEXT is ctx:
                    _DIRECT_SEARCH_CONTEXT=None
                    _DIRECT_LIST_CONTEXT=(ctx,None,(),(),False,time.monotonic()+_DIRECT_LIST_TTL)
            return apps.Problem("Открытие варианта не подтверждено. Проверьте вкладку перед повтором.")
        with _SELECTION_LOCK:
            if _DIRECT_SEARCH_CONTEXT is ctx:
                _DIRECT_SEARCH_CONTEXT=None
                if status!="opened" or not selected:
                    _DIRECT_LIST_CONTEXT=(ctx,None,(),(),False,time.monotonic()+_DIRECT_LIST_TTL)
        if event.is_set():
            return apps.Problem("Видео открыто, воспроизведение отменено." if status=="opened" else "Выбор остановлен; результат отправленной команды не подтверждён.")
        if status!="opened" or not selected:
            return apps.Problem("Результаты изменились или точное совпадение не подтверждено. Повторите поиск; повторной команды не отправлено.")
        return _finish_context_open(selected,start_playback,event)
    finally:_finish_selection(event)


def _finish_context_open(selected,start_playback,event):
    if not selected:return apps.Problem("Открытие видео не подтверждено.")
    from .task_context import session
    session.bind_video(selected,event.is_set)
    if not start_playback:return "Видео из результатов поиска открыто."
    reply=_direct_reply(selected,"play",None,cancel_check=event.is_set,cancel_event=event)
    if event.is_set():
        return apps.Problem("Видео открыто. Команда воспроизведения отменена на границе отправки; проверьте состояние плеера, если действие уже было отправлено.")
    if reply=="Готово." and not isinstance(reply,apps.Problem):
        return "Видео из результатов поиска открыто. Воспроизведение подтверждено."
    return apps.Problem("Видео открыто. Воспроизведение не подтверждено. "+str(reply))


def _context_select(kind,selector,browser_module,*,start_playback=False):
    global _DIRECT_SEARCH_CONTEXT
    # A displayed list has its own numbering and one-shot revision. Never
    # silently interpret an expired/limited option as an ordinary page ordinal.
    if _DIRECT_LIST_CONTEXT is not None:
        return _confirm_list(browser_module,kind,selector,start_playback=start_playback)
    if kind=="ordinal" and (type(selector) is not int or not 1<=selector<=10):
        return apps.Problem("Назовите номер видео от 1 до 10.")
    ctx=_DIRECT_SEARCH_CONTEXT or _recover_pending_search(browser_module)
    if not _direct_mode(browser_module) or not ctx or time.monotonic()>=ctx[3] or not _same_search(ctx):
        _DIRECT_SEARCH_CONTEXT=None
        return apps.Problem("Сначала выполните поиск YouTube через JARVIS. Контекст поиска отсутствует или истёк.")
    event=_begin_selection(ctx)
    if event is None:return apps.Problem("Выбор видео отменён или уже выполняется.")
    try:
        return _context_select_impl(ctx,kind,selector,start_playback,event)
    finally:
        _finish_selection(event)


def _context_select_impl(ctx,kind,selector,start_playback,event):
    global _DIRECT_SEARCH_CONTEXT
    if event.is_set():return apps.Problem("Выбор видео отменён до отправки команды.")
    from . import browser_extension_adapter as adapter, browser_bridge as bridge, task_cancel
    from .task_context import session
    token=session.ticket()
    def check():
        if (event.is_set() or not session.valid(token) or _DIRECT_SEARCH_CONTEXT is not ctx
                or time.monotonic()>=ctx[3] or bridge.observation_epoch()!=peer):
            raise RuntimeError("stale")
    def drop():
        global _DIRECT_SEARCH_CONTEXT
        with _SELECTION_LOCK:
            if _DIRECT_SEARCH_CONTEXT is ctx:_DIRECT_SEARCH_CONTEXT=None
    try:
        import contextlib
        scoped=isinstance(ctx,_SearchProof)
        with (bridge.bound_peer() if scoped else contextlib.nullcontext()):
            peer=bridge.observation_epoch() if scoped else None
            if not _same_search(ctx):raise RuntimeError("unpaired")
            if scoped:check()
            if (scoped and kind=="ordinal" and bridge.supports("youtubeSelectOrdinal")
                    and task_cancel.owned(token[1])):
                status,selected=adapter._select_youtube(ctx[0],ctx[1],"youtubeSelectOrdinal",
                    contextKey=ctx[2],selectorKind="ordinal",selector=selector,before_send=check,cancelled=event)
                check()
                if status=="opened":
                    if (not selected or type(selected) is not dict or selected.get("active") is not True
                            or selected.get("extension") is not True
                            or any(type(selected.get(k)) is not int or selected[k]!=ctx[0][k] for k in ("windowId","tabId"))
                            or not re.fullmatch(r"https://www[.]youtube[.]com/watch[?]v=[A-Za-z0-9_-]{11}",selected.get("url",""))):
                        raise RuntimeError("unconfirmed")
                    result=_finish_ordinal(selected,token,peer,check,selector,play=start_playback,
                        opened="Видео из результатов поиска открыто.",failure="Выбор видео не подтверждён. Повторной команды не отправлял.")
                    drop()
                    return result
            else:
                status,selected=adapter.select_youtube_context(ctx[0],ctx[1],ctx[2],kind,selector)
                if scoped:check()
    except (RuntimeError,OSError,ValueError,TypeError,KeyError):
        drop()
        return apps.Problem("Выбор не подтверждён. Проверьте текущую вкладку. Повторную команду не отправлял.")
    if event.is_set():
        drop()
        return apps.Problem("Видео открыто, дальнейшая команда воспроизведения отменена. Сайт мог начать воспроизведение самостоятельно." if status=="opened" else "Выбор видео остановлен; результат уже отправленной команды не подтверждён.")
    if status!="opened":
        if kind=="title" and status in ("not_found","ambiguous"):
            # Exact selection proved no unique match and sent no navigation.
            # A partial title may only produce verified choices, never a click.
            return _list_context_impl(ctx,selector,event)
        if status not in ("not_found","ambiguous","manual_required"):
            drop()
        return apps.Problem({
            "not_found":"В показанных результатах нет этого видео. Уточните точное название или номер.",
            "ambiguous":"В результатах несколько совпадений или повторов. Уточните выбор.",
            "manual_required":"YouTube требует ручного действия. Выполните его в браузере.",
        }.get(status,"Результаты или вкладка изменились. Повторите поиск YouTube."))
    drop()
    return _finish_context_open(selected,start_playback,event)


def choose(number: int, browser_module) -> str:
    if _direct_mode(browser_module):
        if _DIRECT_LIST_CONTEXT is not None:return _confirm_list(browser_module,"ordinal",number,start_playback=False)
        return _context_select("ordinal",number,browser_module,start_playback=True)
    if not RESULTS:
        harvest_current(browser_module)
    if number < 1 or number > len(RESULTS):
        return apps.Problem("Сначала найдите видео на YouTube. Скажите: «найди на YouTube …», затем выберите номер от одного до восьми.")
    item = RESULTS[number - 1]
    try:
        opened, playing = _open_and_play(item["url"], browser_module)
        if not opened: return apps.Problem("Не удалось подтвердить открытие видео.")
        if not playing: return apps.Problem(f"Открыл видео номер {number}: {item['title']}. Воспроизведение не подтверждено.")
        prefix = "Включаю"
        return f"{prefix} видео номер {number}: {item['title']}."
    except Exception:
        return apps.Problem("Не удалось открыть выбранное видео. Проверьте, что браузер JARVIS доступен.")


def search_explicit_only(query,browser_module,*,deictic_owner=None,new_tab=False):
    """One bounded explicit search in the attested browser; no HTTP/player fallback."""
    global _DIRECT_SEARCH_CONTEXT,_DIRECT_LIST_CONTEXT,_PENDING_SEARCH_CONTEXT,_SEARCH_IN_PROGRESS,_CONTEXT_EPOCH,RESULTS,RESULTS_TAB,_DEICTIC_SEARCH
    from .core.assistant_capabilities import valid_argument
    from . import browser_extension_adapter as adapter,browser_bridge,task_cancel
    from .task_context import session
    admission=task_cancel.generation()
    search_ticket=session.ticket()
    if type(new_tab) is not bool or new_tab and (not callable(deictic_owner) or not task_cancel.owned(admission)):
        return apps.Problem("Новая вкладка требует прямого запроса.")
    if not task_cancel.admitted() or (deictic_owner is not None and not deictic_owner()):return apps.Problem("Поиск отменён.")
    if not valid_argument("search",query) or not _direct_mode(browser_module):
        return apps.Problem("Уточните запрос и подключите расширение браузера.")
    with _SELECTION_LOCK:
        if _SELECTION_EVENT is not None or _SEARCH_IN_PROGRESS:
            return apps.Problem("Другой поиск YouTube уже выполняется.")
        _CONTEXT_EPOCH+=1
        epoch=_CONTEXT_EPOCH
        _DIRECT_SEARCH_CONTEXT=None
        _DEICTIC_SEARCH=None
        _DIRECT_LIST_CONTEXT=None
        _PENDING_SEARCH_CONTEXT=None
        RESULTS,RESULTS_TAB=[],None
        _SEARCH_IN_PROGRESS+=1
    def stopped():
        # Called while remember_search_context holds the same non-reentrant lock.
        return (epoch!=_CONTEXT_EPOCH or not session.valid(search_ticket) or not task_cancel.current(admission) or not task_cancel.admitted()
                or (deictic_owner is not None and not deictic_owner()))
    try:
        url="https://www.youtube.com/results?search_query="+urllib.parse.quote(query)
        with browser_bridge.bound_peer():
            if stopped():return apps.Problem("Поиск отменён.")
            peer=browser_bridge.observation_epoch()
            if deictic_owner is not None:
                def check():
                    if stopped() or peer is None or browser_bridge.observation_epoch()!=peer:raise RuntimeError("cancelled")
                if new_tab:
                    check()
                    opened=adapter.open_url(url,new_tab=True,before_send=check)
                    check()
                else:opened=adapter.open_url(url,before_send=check)
            else:opened=adapter.open_url(url)
            if stopped():return apps.Problem("Поиск остановлен; открытие страницы могло уже начаться.")
            active=adapter.current()
            if (stopped() or type(opened) is not dict or type(active) is not dict
                    or opened.get("extension") is not True or active.get("extension") is not True
                    or opened.get("active") is not True or active.get("active") is not True
                    or any(type(opened.get(k)) is not int or active.get(k)!=opened[k] for k in ("windowId","tabId"))
                    or opened.get("url")!=url or active.get("url") not in (None,url)
                    or peer is None or browser_bridge.observation_epoch()!=peer or new_tab and active.get("url")!=url):
                return apps.Problem("Открытие поиска не подтверждено. Автоматически не повторяю.")
            remembered=remember_search_context(opened,query,browser_module,stopped=stopped,expected_epoch=epoch)
            if stopped():return apps.Problem("Поиск остановлен; страница могла уже открыться.")
            if (remembered and deictic_owner is not None and peer is not None
                    and browser_bridge.observation_epoch()==peer and session.valid(search_ticket)):
                with _SELECTION_LOCK:
                    ctx=_DIRECT_SEARCH_CONTEXT
                    if (not stopped() and ctx is not None and ctx[1]==query
                            and ctx[0]==opened and browser_bridge.observation_epoch()==peer):
                        _DEICTIC_SEARCH=(ctx,epoch,peer,search_ticket,min(ctx[3],time.monotonic()+120))
            if new_tab and browser_bridge.observation_epoch()!=peer:return apps.Problem("Новая вкладка не подтверждена; не повторяйте автоматически.")
            if new_tab and remembered:return "Поиск YouTube открыт в новой вкладке. Назовите номер или название видео."
            if new_tab and _PENDING_SEARCH_CONTEXT is not None:return "Поиск YouTube открыт в новой вкладке. После загрузки назовите точное название или номер видео."
            if new_tab:return "Поиск YouTube открыт в новой вкладке; выбор результата пока не подтверждён. Выберите видео в браузере."
            if remembered:return "Поиск YouTube открыт. Назовите точный заголовок или номер видео."
            if _PENDING_SEARCH_CONTEXT is not None:return "Поиск YouTube открыт. После загрузки назовите точное название или номер видео."
            return "Поиск YouTube открыт; выбор результата пока не подтверждён. Выберите видео в браузере."
    except (RuntimeError,OSError,ValueError,TypeError,KeyError):
        return apps.Problem("Поиск YouTube не подтверждён. Проверьте связанное окно. Автоматически не повторяю.")
    finally:
        with _SELECTION_LOCK:_SEARCH_IN_PROGRESS-=1


def open_home_new_tab(browser_module,*,owner):
    """Open exactly YouTube home in a confirmed new tab; no fallback or stale context."""
    global _DIRECT_SEARCH_CONTEXT,_DIRECT_LIST_CONTEXT,_PENDING_SEARCH_CONTEXT,_SEARCH_IN_PROGRESS,_CONTEXT_EPOCH,RESULTS,RESULTS_TAB,_DEICTIC_SEARCH
    from . import browser_extension_adapter as adapter,browser_bridge as bridge,task_cancel
    generation=task_cancel.generation()
    failure="Не удалось подтвердить новую вкладку YouTube. Проверьте браузер; автоматически не повторяю."
    if not callable(owner) or not owner() or not task_cancel.owned(generation) or not _direct_mode(browser_module):
        return apps.Problem("Для новой вкладки требуется прямой запрос и подключённое расширение.")
    with _SELECTION_LOCK:
        if _SELECTION_EVENT is not None or _SEARCH_IN_PROGRESS:return apps.Problem("Другой поиск YouTube уже выполняется.")
        _CONTEXT_EPOCH+=1;epoch=_CONTEXT_EPOCH
        _DIRECT_SEARCH_CONTEXT=_DIRECT_LIST_CONTEXT=_PENDING_SEARCH_CONTEXT=_DEICTIC_SEARCH=None
        RESULTS,RESULTS_TAB=[],None
        _SEARCH_IN_PROGRESS+=1
    try:
        url="https://www.youtube.com/"
        with bridge.bound_peer():
            peer=bridge.observation_epoch()
            def check():
                if (peer is None or bridge.observation_epoch()!=peer or not owner()
                        or not task_cancel.owned(generation) or epoch!=_CONTEXT_EPOCH):
                    raise RuntimeError("cancelled")
            check();opened=adapter.open_url(url,new_tab=True,before_send=check);check()
            active=adapter.current();check()
            if (type(opened) is not dict or type(active) is not dict
                    or opened.get("extension") is not True or active.get("extension") is not True
                    or opened.get("active") is not True or active.get("active") is not True
                    or any(type(opened.get(k)) is not int or type(active.get(k)) is not int or active[k]!=opened[k] for k in ("windowId","tabId"))
                    or opened.get("url")!=url or active.get("url")!=url):return apps.Problem(failure)
            return "YouTube открыт в новой вкладке."
    except (RuntimeError,OSError,ValueError,TypeError,KeyError):return apps.Problem(failure)
    finally:
        with _SELECTION_LOCK:_SEARCH_IN_PROGRESS-=1


def search_list(query: str, browser_module) -> str:
    tab, rows = _search(query, browser_module)
    if _direct_mode(browser_module):
        if tab and (_DIRECT_SEARCH_CONTEXT or _PENDING_SEARCH_CONTEXT):
            return "Поиск YouTube открыт. Скажите «открой второе видео» или назовите точное название ролика."
        return "\u041f\u043e\u0438\u0441\u043a YouTube \u043e\u0442\u043a\u0440\u044b\u0442. \u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0440\u043e\u043b\u0438\u043a \u0432 \u0431\u0440\u0430\u0443\u0437\u0435\u0440\u0435." if tab else apps.Problem("Direct YouTube search was not confirmed.")
    if not rows:
        return f"Не удалось загрузить список видео по запросу «{query}». Проверьте соединение и доступность YouTube."
    lines = [f"Нашёл видео по запросу «{query}»:"]
    lines.extend(f"{i}. {item['title']}" for i, item in enumerate(rows[:6], 1))
    lines.append("Чтобы включить ролик, скажите «включи видео номер два» или назовите его номер.")
    return " ".join(lines)


def _explicit_direct_title(text, normalized_title):
    # Preserve punctuation/title characters; normalization only verifies route agreement.
    raw=str(text).strip()
    patterns=(
        r"(включи|запусти|открой|поставь)\s+(?:мне\s+)?(?:на\s+)?(?:ютубе?|youtube)\s+(?:видео\s+|ролик\s+)?(.+)",
        r"(включи|запусти|открой|поставь)\s+(?:видео|ролик)\s+(.+?)\s+(?:на\s+)?(?:ютубе?|youtube)",
        r"(включи|запусти|открой|поставь)\s+(?:видео|ролик)\s+(?:на\s+)?(?:ютубе?|youtube)\s+(.+)",
    )
    for pattern in patterns:
        m=re.fullmatch(pattern,raw,re.I)
        if not m: continue
        title=m.group(2).strip()
        if len(title)>1 and (title[0],title[-1]) in {('"','"'),('«','»'),('“','”')}:
            title=title[1:-1].strip()
        if not title or _norm(title)!=normalized_title:
            continue
        try:
            if len(title.encode("utf-16-le"))>360 or re.search(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]",title):
                return None
        except UnicodeError: return None
        return title,m.group(1).lower()!="открой"
    return None

def play_query(query: str, browser_module, *, select_exact=False, start_playback=True) -> str:
    if _direct_mode(browser_module) and select_exact:
        event=_begin_selection()
        if event is None:return apps.Problem("Выбор видео уже выполняется.")
        try:return _play_query_impl(query,browser_module,select_exact,start_playback,event)
        finally:_finish_selection(event)
    return _play_query_impl(query,browser_module,select_exact,start_playback,None)


def _play_query_impl(query,browser_module,select_exact,start_playback,event):
    global _DIRECT_SEARCH_CONTEXT
    if event is not None and event.is_set():return apps.Problem("Выбор видео отменён.")
    tab, rows = _search(query, browser_module)
    if event is not None and event.is_set():
        _DIRECT_SEARCH_CONTEXT=None
        return apps.Problem("Выбор видео отменён. Поиск мог уже открыться; дальнейшие действия не отправлены.")
    if _direct_mode(browser_module):
        if not tab: return apps.Problem("Не удалось подтвердить вкладку поиска YouTube.")
        if not select_exact: return "Поиск YouTube открыт. Выберите ролик, затем попросите включить его."
        from . import browser_extension_adapter as adapter
        try:
            if event is not None and event.is_set():return apps.Problem("Выбор видео отменён.")
            status,selected=adapter.select_youtube_result(tab,query)
        except (RuntimeError,OSError,ValueError):
            _DIRECT_SEARCH_CONTEXT=None
            return apps.Problem("Выбор видео не подтверждён. Проверьте вкладку YouTube перед повтором команды.")
        if event is not None and event.is_set():
            _DIRECT_SEARCH_CONTEXT=None
            return apps.Problem("Видео открыто, дальнейшая команда воспроизведения отменена. Сайт мог начать воспроизведение самостоятельно." if status=="opened" else "Выбор видео остановлен; результат уже отправленной команды не подтверждён.")
        if status!="opened":
            if status not in ("not_found","ambiguous","manual_required"):_DIRECT_SEARCH_CONTEXT=None
            messages={
                "not_found":"В отображаемых результатах нет точного названия. Выберите ролик вручную.",
                "ambiguous":"Найдено несколько точных совпадений. Выберите нужный ролик вручную.",
                "manual_required":"YouTube требует ручного действия в браузере. Выберите ролик после него.",
                "unsupported":"Эта страница не поддерживает точный выбор видео.",
                "stale":"Вкладка или результаты изменились. Видео не выбрано.",
                "unavailable":"Не удалось проверить текущие результаты. Видео не выбрано.",
                "unknown":"Выбор видео не подтверждён. Проверьте вкладку перед повтором команды.",
            }
            return apps.Problem(messages.get(status,messages["unknown"]))
        _DIRECT_SEARCH_CONTEXT=None
        if not start_playback: return "Видео открыто."
        reply=_direct_reply(selected,"play",None,cancel_check=event.is_set if event is not None else None,cancel_event=event)
        if event is not None and event.is_set():return apps.Problem("Видео открыто. Проверьте плеер после остановки; повторная команда не отправлена.")
        if reply=="Готово." and not isinstance(reply,apps.Problem): return "Видео открыто. Воспроизведение подтверждено."
        return apps.Problem("Видео открыто. Воспроизведение не подтверждено. "+str(reply))
    if not rows:
        return f"Не удалось загрузить список видео по запросу «{query}»."
    # Поиск и запуск первого релевантного результата; список остаётся в памяти для выбора по номеру.
    normalized = _norm(query)
    best = max(rows, key=lambda x: difflib.SequenceMatcher(None, normalized, _norm(x["title"])).ratio())
    try:
        opened, playing = _open_and_play(best["url"], browser_module)
        if not opened: return apps.Problem("Не удалось подтвердить открытие видео.")
        if not playing: return apps.Problem(f"Открыл видео: {best['title']}. Воспроизведение не подтверждено.")
        prefix = "Включаю найденное видео:"
        return f"{prefix} {best['title']}. Чтобы выбрать другой результат, скажите «найди на YouTube {query}» и назовите номер."
    except Exception:
        return apps.Problem("Нашёл видео, но не смог открыть его в браузере JARVIS.")


def _youtube_control(text: str, browser_module) -> str | None:
    s = _norm(text)
    actions = {
        "like": r"^(?:(?:поставь|поставить|ставь) )?лайк(?:ни|нуть)?(?: (?:под|на))?(?: (?:это|этим|этому|этот))?(?: (?:видео|ролик|роликом|ролику))?$|^(?:мне нравится это видео|поставь палец вверх)$",
        "unlike": r"^(?:убери|сними|отмени) лайк(?: (?:с|под) (?:этого |этим )?(?:видео|ролика|роликом))?$",
        "dislike": r"^(?:(?:поставь|поставить|ставь) )?дизлайк(?:ни|нуть)?(?: (?:под|на))?(?: (?:это|этим|этому|этот))?(?: (?:видео|ролик|роликом|ролику))?$|^не нравится это видео$",
        "undislike": r"^(?:убери|сними|отмени) дизлайк(?: (?:с|под) (?:этого |этим )?(?:видео|ролика|роликом))?$",
        "subscribe": r"^(?:подпишись|подписаться|подпиши меня)(?: на (?:этот |этого )?(?:канал|автора|блогера|ютубера))?$",
        "unsubscribe": r"^(?:отпишись|отписаться)(?: от (?:этого )?(?:канала|автора|блогера|ютубера))?$",
        "theater_on": r"^(включи театральный режим|театральный режим)$",
        "theater_off": r"^выключи театральный режим$",
        "theater_toggle": r"^переключи театральный режим$",
        "miniplayer": r"^(мини плеер|включи мини плеер|сверни видео в мини плеер)$",
        "comments": r"^(открой комментарии|покажи комментарии|перейди к комментариям)$",
        "skip_ad": r"^(пропусти рекламу|скипни рекламу|пропусти рекламный ролик)$",
        "autoplay_on": r"^(включи автопроигрывание|включи автовоспроизведение)$",
        "autoplay_off": r"^(выключи автопроигрывание|выключи автовоспроизведение)$",
        "autoplay_toggle": r"^переключи автопроигрывание$",
        "home": r"^(главная ютуба|открой главную ютуба|домой на ютубе)$",
        "subscriptions": r"^(открой мои подписки|мои подписки на ютубе)$",
        "watch_later": r"^(смотреть позже|открой смотреть позже)$",
        "next": r"^(следующее видео|следующий ролик|включи следующее видео|следующий ролик на ютубе)$",
        "previous": r"^(предыдущее видео|предыдущий ролик|включи предыдущее видео)$",
        "play": r"^(продолжи|продолжай|возобнови|воспроизведи|сними с паузы)( видео| ролик)?$",
        "pause": r"^(пауза|поставь на паузу|поставь видео на паузу|приостанови видео|останови видео)$",
        "toggle_play": r"^(переключи воспроизведение|пауза или продолжить)$",
        "mute": r"^(выключи звук видео|заглуши видео|без звука видео)$",
        "unmute": r"^(включи звук видео|восстанови звук видео)$",
        "volume_up": r"^(громче видео|увеличь громкость видео|прибавь громкость видео)$",
        "volume_down": r"^(тише видео|уменьши громкость видео|убавь громкость видео)$",
        "restart": r"^(с начала|начни видео сначала|перезапусти видео|сначала видео)$",
        "fullscreen_on": VIDEO_FULLSCREEN_ON_PATTERN,
        "fullscreen_off": r"^(выключи полный экран|выйди из полного экрана|выключи полноэкранный режим видео)$",
        "fullscreen_toggle": r"^(переключи полный экран|полный экран переключи)$",
        "captions_on": r"^(включи субтитры|покажи субтитры)$",
        "captions_off": r"^(выключи субтитры|скрой субтитры)$",
        "captions_toggle": r"^(переключи субтитры)$",
        "loop_on": r"^(зацикли видео|включи повтор видео|повторять видео)$",
        "loop_off": r"^(выключи повтор видео|отключи повтор видео)$",
        "speed_normal": r"^(обычная скорость видео|нормальная скорость видео|сбрось скорость видео)$",
        "speed_up": r"^(увеличь скорость видео|быстрее видео)$",
        "speed_down": r"^(уменьши скорость видео|медленнее видео)$",
        "picture_in_picture": r"^(картинка в картинке|включи картинку в картинке|режим картинка в картинке|плеер поверх окон)$",
        "transcript": r"^(открой расшифровку|покажи расшифровку|открой текст видео)$",
        "description": r"^(разверни описание|покажи описание видео|открой описание видео)$",
        "save_watch_later": r"^(добавь в смотреть позже|сохрани в смотреть позже|сохрани это видео на потом)$",
    }
    action = next((name for name, pattern in actions.items() if re.fullmatch(pattern, s)), None)
    value: float | int | None = None
    if action is None:
        m = re.fullmatch(r"(?:перемотай|прокрути|перейди) (?:видео )?(?:на )?(\d{1,3}) секунд(?:ы)? (вперед|вперёд|назад)", s)
        if m:
            action = "seek_forward" if m.group(2).startswith("вп") else "seek_back"
            value = max(1, min(600, int(m.group(1))))
    if action is None:
        m = re.fullmatch(r"(?:поставь|установи) громкость видео(?: на)? (\d{1,3})(?: процентов?)?", s)
        if m:
            action, value = "volume_set", max(0, min(100, int(m.group(1)))) / 100
    if action is None:
        m = re.fullmatch(r"(?:поставь|установи) скорость видео(?: на)? (\d(?:[.,]\d{1,2})?)", s)
        if m:
            action, value = "speed_set", max(0.25, min(2.0, float(m.group(1).replace(',', '.'))))
    if not action:
        return None
    if action == "picture_in_picture":
        # No verified PiP operation or target-specific readback in this transport.
        return apps.Problem(
            "Я не включал режим «Картинка в картинке». В нужной вкладке выберите "
            "этот пункт в плеере или в меню браузера над видео, если он доступен.")
    try:
        if action in ("home", "subscriptions", "watch_later"):
            targets = {"home": "https://www.youtube.com/", "subscriptions": "https://www.youtube.com/feed/subscriptions",
                       "watch_later": "https://www.youtube.com/playlist?list=WL"}
            if not browser_module.open_url(targets[action]):
                return apps.Problem("Не удалось подтвердить открытие страницы YouTube.")
            return "Открываю YouTube." if action == "home" else ("Открываю ваши подписки." if action == "subscriptions" else "Открываю «Смотреть позже».")

        tab = browser_module.current()
        current_url = str(tab.get("url", ""))
        if not _youtube_url(current_url):
            return apps.Problem("Сначала откройте YouTube в выбранном браузере.")

        if _direct_mode(browser_module):
            if not tab.get("extension"):return apps.Problem("Direct extension tab identity unconfirmed.")
            return _direct_reply(tab,action,value)
        if tab.get("native"):
            return _native_reply(tab, action, value, browser_module)
        if action in ("next", "previous"):
            ok = browser_module.keys("shift", "n" if action == "next" else "p")
            return "Переключаю видео." if ok else "Не удалось переключить видео. Проверьте, что YouTube открыт и активен."
        if action in _ACCOUNT_DONE:
            return _account(tab, action, browser_module)
        # A few YouTube account actions open a menu before choosing the target.
        if action == "save_watch_later":
            opened = browser_module.js(tab, "(()=>{const b=[...document.querySelectorAll('button,[role=button]')].find(x=>/save to playlist|сохранить/i.test((x.getAttribute('aria-label')||x.innerText||'')) && x.getClientRects().length); if(!b)return false;b.click();return true})()")
            if not opened:
                return "Не нашёл кнопку сохранения. Возможно, нужно войти в YouTube."
            time.sleep(0.35)
            saved = browser_module.js(tab, "(()=>{const es=[...document.querySelectorAll('ytd-menu-service-item-renderer,[role=menuitem],tp-yt-paper-item')];const e=es.find(x=>/watch later|смотреть позже/i.test((x.innerText||x.textContent||'')));if(!e)return false;e.click();return true})()")
            return "Добавил видео в «Смотреть позже»." if saved else "Меню сохранения открыто, но пункт «Смотреть позже» не найден. Проверьте вход в аккаунт."

        script = r"""((action,value)=>{
          const visible=e=>e&&e.getClientRects().length>0;
          const all=[...document.querySelectorAll('button,[role=button],a,tp-yt-paper-button,ytd-menu-service-item-renderer')].filter(visible);
          const label=e=>((e.getAttribute('aria-label')||e.getAttribute('title')||e.innerText||e.textContent||'')+'').toLowerCase();
          const click=re=>{const e=all.find(x=>re.test(label(x)));if(e){e.click();return true}return false};
          const v=[...document.querySelectorAll('video')].sort((a,b)=>(b.clientWidth*b.clientHeight)-(a.clientWidth*a.clientHeight))[0];
          const player=document.querySelector('.html5-video-player');
          if(['play','pause','toggle_play','mute','unmute','volume_up','volume_down','volume_set','seek_forward','seek_back','restart','loop_on','loop_off','speed_normal','speed_up','speed_down','speed_set','captions_on','captions_off','captions_toggle','fullscreen_on','fullscreen_off','fullscreen_toggle'].includes(action) && !v) return false;
          if(action==='play'){if(!v.paused)return true;try{const p=v.play();if(p&&p.catch)p.catch(()=>{});return true}catch(e){return false}}
          if(action==='pause'){v.pause();return v.paused}
          if(action==='toggle_play'){if(v.paused){try{const p=v.play();if(p&&p.catch)p.catch(()=>{})}catch(e){return false}}else v.pause();return true}
          if(action==='mute'){v.muted=true;return v.muted}
          if(action==='unmute'){v.muted=false;return !v.muted}
          if(action==='volume_up'){v.volume=Math.min(1,v.volume+0.1);v.muted=false;return v.volume>0}
          if(action==='volume_down'){v.volume=Math.max(0,v.volume-0.1);return true}
          if(action==='volume_set'){v.volume=Math.max(0,Math.min(1,Number(value)));v.muted=false;return Math.abs(v.volume-Number(value))<0.02}
          if(action==='seek_forward'){v.currentTime=Math.min(v.duration||Infinity,v.currentTime+Number(value||10));return true}
          if(action==='seek_back'){v.currentTime=Math.max(0,v.currentTime-Number(value||10));return true}
          if(action==='restart'){v.currentTime=0;try{const p=v.play();if(p&&p.catch)p.catch(()=>{})}catch(e){}return true}
          if(action==='loop_on'){v.loop=true;return v.loop}
          if(action==='loop_off'){v.loop=false;return !v.loop}
          if(action==='speed_normal'){v.playbackRate=1;return v.playbackRate===1}
          if(action==='speed_up'){v.playbackRate=Math.min(2,v.playbackRate+0.25);return true}
          if(action==='speed_down'){v.playbackRate=Math.max(0.25,v.playbackRate-0.25);return true}
          if(action==='speed_set'){v.playbackRate=Math.max(0.25,Math.min(2,Number(value)));return Math.abs(v.playbackRate-Number(value))<0.01}
          if(action.startsWith('captions')){
            const tracks=[...v.textTracks];const active=tracks.some(t=>t.mode==='showing');
            if(action==='captions_on'&&!active || action==='captions_toggle'&&!active){let track=tracks.find(t=>t.kind==='captions'||t.kind==='subtitles')||tracks[0];if(track)track.mode='showing';else {const b=document.querySelector('.ytp-subtitles-button');if(b)b.click();else return false}}
            else if(action==='captions_off'&&active || action==='captions_toggle'&&active){tracks.forEach(t=>t.mode='disabled');const b=document.querySelector('.ytp-subtitles-button[aria-pressed=true]');if(b)b.click()}
            return true;
          }
          if(action.startsWith('fullscreen')){
            const isFull=!!document.fullscreenElement||!!(player&&player.classList.contains('ytp-fullscreen'));
            if(action==='fullscreen_on'&&isFull||action==='fullscreen_off'&&!isFull)return true;
            const b=document.querySelector('.ytp-fullscreen-button');if(b){b.click();return true}
            try{if(action==='fullscreen_off'&&document.exitFullscreen){document.exitFullscreen();return true}if(action!=='fullscreen_off'&&player&&player.requestFullscreen){player.requestFullscreen();return true}}catch(e){}
            return false;
          }
          if(action==='like'){
            const e=all.find(x=>/like this video|мне нравится/i.test(label(x))||x.id==='segmented-like-button');if(!e)return false;if(e.getAttribute('aria-pressed')!=='true')e.click();return true;
          }
          if(action==='dislike'){
            const e=all.find(x=>/dislike this video|не нравится/i.test(label(x))||x.id==='segmented-dislike-button');if(!e)return false;if(e.getAttribute('aria-pressed')!=='true')e.click();return true;
          }
          if(action==='subscribe')return click(/^подписаться|subscribe/i);
          if(action==='unsubscribe')return click(/^отписаться|unsubscribe/i);
          if(action.startsWith('theater')){
            const flexy=document.querySelector('ytd-watch-flexy'),b=document.querySelector('.ytp-size-button');
            let enabled=flexy?(flexy.hasAttribute('theater')||flexy.classList.contains('theater')):null;
            const l=b?label(b):'';if(enabled===null&&/default view|по умолчанию/i.test(l))enabled=true;if(enabled===null&&/theater mode|театральный режим/i.test(l))enabled=false;
            const wanted=action==='theater_on'?true:action==='theater_off'?false:null;
            if(wanted!==null&&enabled===wanted)return true;if(wanted!==null&&enabled===null)return false;
            if(b){b.click();return true}return click(/театральный режим|theater mode|default view|по умолчанию/i);
          }
          if(action==='miniplayer'){if(document.querySelector('.ytp-miniplayer')||document.querySelector('ytd-miniplayer'))return true;const b=document.querySelector('.ytp-miniplayer-button');if(b){b.click();return true}return click(/мини.?плеер|miniplayer/i)}
          if(action==='comments'){const e=document.querySelector('#comments');if(e){e.scrollIntoView({behavior:'smooth'});return true}return false}
          if(action==='skip_ad'){const e=document.querySelector('.ytp-ad-skip-button,.ytp-skip-ad-button,[class*=skip-ad]');if(e&&visible(e)){e.click();return true}return false}
          if(action.startsWith('autoplay')){
            const e=document.querySelector('#autonav-toggle-button,#autoplay-button,#autoplay button,#autoplay tp-yt-paper-toggle-button');if(!e)return false;
            const a=(e.getAttribute('aria-pressed')||e.getAttribute('aria-checked')||'').toLowerCase(),l=label(e);
            let enabled=a==='true'?true:a==='false'?false:null;
            if(enabled===null&&/autoplay is on|автовоспроизведение включено|автопроигрывание включено|turn off autoplay/i.test(l))enabled=true;
            if(enabled===null&&/autoplay is off|автовоспроизведение отключено|автовоспроизведение выключено|автопроигрывание выключено|turn on autoplay/i.test(l))enabled=false;
            const wanted=action==='autoplay_on'?true:action==='autoplay_off'?false:null;
            if(wanted!==null&&enabled===wanted)return true;if(wanted!==null&&enabled===null)return false;e.click();return true;
          }
          if(action==='transcript')return click(/transcript|расшифровка|текст видео/i);
          if(action==='description'){const e=document.querySelector('#description-inline-expander #expand, #description #expand, ytd-text-inline-expander #expand');if(e){e.click();return true}return click(/more|ещё|еще/i)}
          return false;
        })""" + "(" + json.dumps(action) + "," + json.dumps(value) + ")"
        ok = bool(browser_module.js(tab, script))
        if ok:
            success = {
                "play": "Продолжаю воспроизведение.", "pause": "Ставлю видео на паузу.", "toggle_play": "Переключаю воспроизведение.",
                "mute": "Выключаю звук видео.", "unmute": "Включаю звук видео.", "volume_up": "Делаю видео громче.",
                "volume_down": "Делаю видео тише.", "volume_set": "Устанавливаю громкость видео.",
                "seek_forward": "Перематываю вперёд.", "seek_back": "Перематываю назад.", "restart": "Запускаю видео с начала.",
                "loop_on": "Включаю повтор видео.", "loop_off": "Выключаю повтор видео.", "speed_normal": "Возвращаю обычную скорость.",
                "speed_up": "Увеличиваю скорость видео.", "speed_down": "Уменьшаю скорость видео.", "speed_set": "Устанавливаю скорость видео.",
                "captions_on": "Включаю субтитры.", "captions_off": "Выключаю субтитры.", "captions_toggle": "Переключаю субтитры.",
                "fullscreen_on": "Включаю полный экран.", "fullscreen_off": "Выключаю полный экран.", "fullscreen_toggle": "Переключаю полный экран.",
                "transcript": "Открываю расшифровку видео.", "description": "Открываю описание видео.",
            }
            return success.get(action, "Выполняю команду YouTube.")
        return apps.Problem("Не нашёл нужный элемент управления на этой странице YouTube. Возможно, функция недоступна для этого ролика или интерфейс сайта изменился.")
    except Exception as exc:
        print("JARVIS YouTube command:", action, exc)
        unavailable=getattr(browser_module,"BrowserUnavailable",None)
        if isinstance(unavailable,type) and isinstance(exc,unavailable):
            return apps.Problem(str(exc))
        return apps.Problem('Не удалось подтвердить команду YouTube. Проверьте вкладку и состояние плеера перед повтором.')


_ACCOUNT_DONE = {
    "like": ("Поставил лайк.", "Лайк уже стоит."),
    "unlike": ("Убрал лайк.", "Лайка и не было."),
    "dislike": ("Поставил дизлайк.", "Дизлайк уже стоит."),
    "undislike": ("Убрал дизлайк.", "Дизлайка и не было."),
    "subscribe": ("Подписался на канал.", "Вы уже подписаны на этот канал."),
    "unsubscribe": ("Отписался от канала.", "Вы и так не подписаны на этот канал."),
}

# step: "state" — только узнать положение, "click" — нажать. Кнопки ищутся в блоке самого ролика,
# чтобы не лайкнуть чужой комментарий и не перепутать «нравится» с «не нравится».
_ACCOUNT_JS = r"""((action,step)=>{
  const vis=e=>!!e&&e.getClientRects().length>0;
  const label=e=>((e.getAttribute('aria-label')||'')+' '+(e.innerText||e.textContent||'')+' '+(e.getAttribute('title')||'')).toLowerCase().replace(/ё/g,'е').trim();
  const root=location.pathname.startsWith('/shorts/')
    ? (document.querySelector('ytd-reel-video-renderer[is-active]')||document)
    : (document.querySelector('ytd-watch-metadata')||document.querySelector('yt-page-header-renderer,#page-header,ytd-c4-tabbed-header-renderer')||document);
  const find=sel=>[...root.querySelectorAll(sel)].find(vis);
  if(action.endsWith('like')){
    const down=action.includes('dis'), bad=/не понрав|не нравится|dislike/;
    const button=find(down?'dislike-button-view-model button, #segmented-dislike-button button':'like-button-view-model button, #segmented-like-button button')
      || [...root.querySelectorAll('button')].filter(vis).find(b=>down?bad.test(label(b)):!bad.test(label(b))&&/понрав|нравится|like this/.test(label(b)));
    if(!button) return 'missing';
    const on=button.getAttribute('aria-pressed')==='true';
    if(on===!action.startsWith('un')) return 'done';
    if(step==='click') button.click();
    return 'todo';
  }
  const host=find('#subscribe-button, ytd-subscribe-button-renderer, yt-subscribe-button-view-model, yt-flexible-actions-view-model');
  const button=host&&[...host.querySelectorAll('button')].find(vis);
  if(!button) return 'missing';
  const text=label(button);
  const on=!!(host.querySelector('[subscribed]')||host.matches('[subscribed]'))||/вы подписаны|subscribed|отменить подписку|unsubscribe|текущая настройка|текущие настройки|current setting/.test(text);
  if(!on && !/подписаться|subscribe|оформить подписку/.test(text)) return 'missing';
  if(on===(action==='subscribe')) return 'done';
  if(step==='click') button.click();
  return 'todo';
})"""

# Меню и окно подтверждения при отписке появляются вне блока ролика.
_UNSUBSCRIBE_JS = r"""((selector)=>{
  const e=[...document.querySelectorAll(selector)].find(x=>x.getClientRects().length && /отменить подписку|отписаться|unsubscribe/i.test(x.getAttribute('aria-label')||x.innerText||x.textContent||''));
  if(!e) return false; (e.querySelector('button,tp-yt-paper-item')||e).click(); return true})"""
_UNSUBSCRIBE_STEPS = ("ytd-menu-service-item-renderer, yt-list-item-view-model, tp-yt-paper-listbox [role=menuitem]",
                      "yt-confirm-dialog-renderer #confirm-button, yt-confirm-dialog-renderer button, tp-yt-paper-dialog button")


def _is_youtube(url: str) -> bool:
    host = (urllib.parse.urlsplit(str(url)).hostname or "").lower()
    return host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com")


def _account(tab, action: str, browser_module) -> str:
    """Лайк, дизлайк, подписка: нажать и убедиться, что YouTube это принял."""
    done, already = _ACCOUNT_DONE[action]

    def run(step):
        return browser_module.js(tab, _ACCOUNT_JS + "(" + json.dumps(action) + "," + json.dumps(step) + ")")

    state = run("state")
    for _ in range(12):  # кнопки под роликом появляются не сразу
        if state != "missing":
            break
        time.sleep(.3)
        state = run("state")
    if state == "done":
        return already
    if state != "todo":
        return "Не нашёл нужную кнопку. Откройте страницу ролика на YouTube."
    run("click")
    if action == "unsubscribe":
        for selector in _UNSUBSCRIBE_STEPS:
            for _ in range(8):
                time.sleep(.25)
                if browser_module.js(tab, _UNSUBSCRIBE_JS + "(" + json.dumps(selector) + ")"):
                    break
    for _ in range(12):
        time.sleep(.25)
        if run("state") == "done":
            return done
    return "YouTube не принял нажатие. Скорее всего, в этом браузере не выполнен вход в аккаунт."


# ---------- комментарии ----------

_EDITOR = "ytd-comment-simplebox-renderer #contenteditable-root"

_OPEN_EDITOR_JS = r"""(()=>{
  const vis=e=>!!e&&e.getClientRects().length>0;
  const find=s=>[...document.querySelectorAll(s)].find(vis);
  let editor=find('ytd-comment-simplebox-renderer #contenteditable-root');
  if(!editor){
    const placeholder=find('ytd-comment-simplebox-renderer #placeholder-area, ytd-comment-simplebox-renderer #simplebox-placeholder');
    if(placeholder){placeholder.click();return 'opening'}
    if(location.pathname.startsWith('/shorts/')){
      const b=find('ytd-reel-video-renderer[is-active] #comments-button button'); if(b) b.click();
    } else {
      const block=document.querySelector('ytd-comments, #comments');
      if(block) block.scrollIntoView({block:'start'}); else window.scrollBy(0,700);
    }
    return 'loading';
  }
  editor.scrollIntoView({block:'center'}); editor.focus();
  const range=document.createRange(); range.selectNodeContents(editor);
  const sel=getSelection(); sel.removeAllRanges(); sel.addRange(range);
  return 'ready';
})()"""

_DRAFT_JS = "(()=>{const e=[...document.querySelectorAll('%s')].find(x=>x.getClientRects().length);return e?e.innerText:null})()" % _EDITOR

_BUTTON_JS = r"""((id)=>{
  const e=[...document.querySelectorAll('ytd-comment-simplebox-renderer #'+id)].find(x=>x.getClientRects().length);
  if(!e) return false; const b=e.querySelector('button')||e;
  if(b.disabled||b.getAttribute('aria-disabled')==='true') return false; b.click(); return true})"""


def _same(a, b) -> bool:
    return " ".join(str(a).split()) == " ".join(str(b).split())


def draft_comment(text: str, browser_module):
    """Пишет комментарий в поле, но не отправляет. Возвращает (вкладка или None, сообщение)."""
    if _direct_mode(browser_module):return None,"\u041a\u043e\u043c\u043c\u0435\u043d\u0442\u0430\u0440\u0438\u0438 \u043f\u043e\u043a\u0430 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u044b \u0432 \u043f\u0440\u044f\u043c\u043e\u043c \u0440\u0435\u0436\u0438\u043c\u0435."
    tab = browser_module.current()
    if tab.get("native"):
        return None, "Комментарии недоступны без расширения."
    url = str(tab.get("url", ""))
    path = urllib.parse.urlsplit(url).path
    if not _is_youtube(url) or not (path == "/watch" or path.startswith("/shorts/")):
        return None, "Сначала откройте ролик на YouTube, под которым нужен комментарий."
    state = None
    for _ in range(30):  # комментарии подгружаются после прокрутки
        state = browser_module.js(tab, _OPEN_EDITOR_JS)
        if state == "ready":
            break
        time.sleep(.4)
    if state != "ready":
        return None, "Не нашёл поле комментария. Возможно, комментарии отключены или не выполнен вход в аккаунт."
    browser_module.type_text(tab, text)
    time.sleep(.2)
    if not _same(browser_module.js(tab, _DRAFT_JS), text):
        return None, "Не удалось вписать комментарий в поле. Ничего не отправлено."
    return tab, ""


def submit_comment(draft, text: str, browser_module) -> str:
    """Отправляет черновик, только если на той же вкладке всё ещё тот же ролик и тот же текст."""
    if _direct_mode(browser_module):return "\u041a\u043e\u043c\u043c\u0435\u043d\u0442\u0430\u0440\u0438\u0439 \u043d\u0435 \u043e\u0442\u043f\u0440\u0430\u0432\u043b\u0435\u043d: \u043f\u0440\u044f\u043c\u043e\u0439 \u0440\u0435\u0436\u0438\u043c \u043d\u0435 \u043f\u043e\u0434\u0434\u0435\u0440\u0436\u0438\u0432\u0430\u0435\u0442 \u043f\u0443\u0431\u043b\u0438\u043a\u0430\u0446\u0438\u044e."
    tab = next((t for t in browser_module.tabs() if t["id"] == draft["id"]), None)
    video = lambda u: (urllib.parse.parse_qs(urllib.parse.urlsplit(u).query).get("v"), urllib.parse.urlsplit(u).path)
    if not tab or video(str(tab.get("url", ""))) != video(str(draft.get("url", ""))):
        return "Страница с роликом уже другая, комментарий не отправлен."
    if not _same(browser_module.js(tab, _DRAFT_JS), text):
        return "Текст в поле комментария изменился, поэтому я его не отправил."
    if not browser_module.js(tab, _BUTTON_JS + "('submit-button')"):
        return "Кнопка отправки недоступна. Комментарий остался в поле."
    for _ in range(16):
        time.sleep(.25)
        if not str(browser_module.js(tab, _DRAFT_JS) or "").strip():
            return "Комментарий отправлен."
    return "Нажал «Отправить», но поле не очистилось. Проверьте, появился ли комментарий."


def cancel_comment(draft, browser_module) -> str:
    if _direct_mode(browser_module):return "\u041a\u043e\u043c\u043c\u0435\u043d\u0442\u0430\u0440\u0438\u0439 \u043d\u0435 \u043e\u0442\u043f\u0440\u0430\u0432\u043b\u0435\u043d; \u043f\u043e\u043b\u0435 \u0432 \u0431\u0440\u0430\u0443\u0437\u0435\u0440\u0435 \u043d\u0435 \u043c\u0435\u043d\u044f\u043b\u043e\u0441\u044c."
    try:
        browser_module.js(draft, _BUTTON_JS + "('cancel-button')")
    except Exception as exc:
        print("отмена комментария:", exc)
    return "Отменил. Комментарий не отправлен."


def _select_fresh_current_ordinal(index,browser_module,*,start_playback):
    """Exact live active search, only for a fresh source-owned explicit ordinal.
    This is neither a replay of prior commands nor an implicit site search.
    """
    global _DIRECT_SEARCH_CONTEXT,_PENDING_SEARCH_CONTEXT,_DEICTIC_SEARCH
    from . import browser_extension_adapter as adapter,browser_bridge as bridge,task_cancel
    from .task_context import session
    missing="В текущей вкладке не подтвержден список результатов YouTube. Откройте результаты поиска и назовите номер видео."
    failure="Не удалось подтвердить открытие результата YouTube. Проверьте текущую вкладку; повторно действие не отправлено."
    generation=task_cancel.generation()
    if not _direct_mode(browser_module) or not task_cancel.owned(generation) or not bridge.supports("youtubeSelectCurrentOrdinal"):
        return apps.Problem(missing)
    ticket=session.ticket()
    with _SELECTION_LOCK:
        if _DIRECT_LIST_CONTEXT is not None or _SELECTION_EVENT is not None or _SEARCH_IN_PROGRESS:
            return apps.Problem(missing)
        epoch=_CONTEXT_EPOCH
    event=_begin_selection()
    if event is None:return apps.Problem(missing)
    try:
        with bridge.bound_peer():
            peer=bridge.observation_epoch()
            def check():
                if (peer is None or bridge.observation_epoch()!=peer or event.is_set()
                        or epoch!=_CONTEXT_EPOCH or not task_cancel.owned(generation) or not session.valid(ticket)
                        or _SEARCH_IN_PROGRESS or _DIRECT_LIST_CONTEXT is not None):
                    raise RuntimeError("stale")
            check()
            # Before any mutation, consume the previous volatile proofs.
            with _SELECTION_LOCK:
                if event.is_set() or epoch!=_CONTEXT_EPOCH or _DIRECT_LIST_CONTEXT is not None or _SEARCH_IN_PROGRESS:
                    return apps.Problem(missing)
                _DIRECT_SEARCH_CONTEXT=_PENDING_SEARCH_CONTEXT=_DEICTIC_SEARCH=None
            status,selected=adapter.select_current_youtube_ordinal(index,before_send=check,cancelled=event)
            check()
            if status!="opened" or not selected:
                return apps.Problem({"not_found":missing,"manual_required":"YouTube требует ручного действия в браузере.",
                                     "ambiguous":"Не удалось однозначно определить видео в видимом списке.",
                                     "unavailable":"Список результатов YouTube пока не подтвержден. Проверьте текущую вкладку."}.get(status,failure))
            return _finish_ordinal(selected,ticket,peer,check,index,play=start_playback,failure=failure,
                opened=f"Видео №{index} из текущих результатов поиска YouTube открыто.")
    except (RuntimeError,OSError,ValueError,TypeError,KeyError):return apps.Problem(failure)
    finally:_finish_selection(event)


def _prepare_expired_search_recheck(ctx):
    """Extend an expired local receipt only by read-only exact old URL proof.

    Do not re-target another query, peer, tab or document. The existing
    pending-search recovery revalidates current window/tab and exact URL
    in the worker before selecting, and refuses on a stale or failed proof.
    """
    global _DIRECT_SEARCH_CONTEXT,_PENDING_SEARCH_CONTEXT
    from . import task_cancel
    if not task_cancel.owned(task_cancel.generation()) or not _same_search(ctx):return
    with _SELECTION_LOCK:
        if (_DIRECT_SEARCH_CONTEXT is not ctx or _PENDING_SEARCH_CONTEXT is not None
                or _DIRECT_LIST_CONTEXT is not None or _SELECTION_EVENT is not None or _SEARCH_IN_PROGRESS
                or time.monotonic()<ctx.until):
            return
        _DIRECT_SEARCH_CONTEXT=None
        _PENDING_SEARCH_CONTEXT=(ctx.tab,ctx.query,ctx.peer,_CONTEXT_EPOCH,time.monotonic()+_PENDING_SEARCH_TTL)


def handle_result_request(request,browser_module,*,recover_current=False):
    if request.kind=="deictic_ordinal":
        return apps.Problem("Уточните контекст: откройте поиск YouTube прямой командой JARVIS и назовите результат. Ничего не открывал.")
    if request.kind=="invalid_context_title":
        return apps.Problem("Назовите точное название видео в кавычках или номер результата текущего списка YouTube. Ничего не открывал.")
    if request.kind=="ambiguous_count":
        return apps.Problem("\u0423\u0442\u043e\u0447\u043d\u0438\u0442\u0435: \u043e\u0442\u043a\u0440\u044b\u0442\u044c \u043e\u0434\u043d\u043e \u0432\u0438\u0434\u0435\u043e \u043f\u043e \u043d\u043e\u043c\u0435\u0440\u0443 \u0438\u043b\u0438 \u043d\u0435\u0441\u043a\u043e\u043b\u044c\u043a\u043e? \u041d\u0430\u0437\u043e\u0432\u0438\u0442\u0435 \u043d\u043e\u043c\u0435\u0440 \u0440\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442\u0430. \u041d\u0438\u0447\u0435\u0433\u043e \u043d\u0435 \u043e\u0442\u043a\u0440\u044b\u0432\u0430\u043b.")
    if getattr(request,"strict_context",False) and not _direct_mode(browser_module):
        if request.kind=="title":
            return apps.Problem("Выбор по названию требует подтверждённого текущего поиска YouTube через расширение JARVIS. Ничего не открывал.")
        return apps.Problem("\u0412\u044b\u0431\u043e\u0440 \u043f\u043e \u043d\u043e\u043c\u0435\u0440\u0443 \u0442\u0440\u0435\u0431\u0443\u0435\u0442 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d\u043d\u043e\u0433\u043e \u043f\u043e\u0438\u0441\u043a\u0430 YouTube \u0447\u0435\u0440\u0435\u0437 \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0435 JARVIS. \u041d\u0438\u0447\u0435\u0433\u043e \u043d\u0435 \u043e\u0442\u043a\u0440\u044b\u0432\u0430\u043b.")
    # The existing explicit site-specific title route retains its new-search
    # behavior only when no session search is present.
    if request.site_suffix and request.kind=="title" and not request.strict_context and _DIRECT_SEARCH_CONTEXT is None and _PENDING_SEARCH_CONTEXT is None and _DIRECT_LIST_CONTEXT is None:
        return None
    if request.kind=="sole":
        pending=_DIRECT_LIST_CONTEXT
        if pending is not None and pending[4] and len(pending[3])==1:
            return _confirm_list(browser_module,"ordinal",pending[3][0],start_playback=request.play)
        return apps.Problem("Какой именно ролик? Назовите точное название или номер результата YouTube.")
    # A displayed list has its own numbering (including expired/limited
    # lists). Never reinterpret that numbering as a live page ordinal.
    if recover_current and request.kind=="ordinal" and _DIRECT_LIST_CONTEXT is None and _direct_mode(browser_module):
        from . import browser_bridge as bridge
        # Preserve the existing receipt's authority/failure semantics whenever
        # it exists. Only an initially absent proof may select live results
        # directly. Never turn a stale peer/tab or a possibly sent operation
        # into authority for another selection in the same utterance.
        with _SELECTION_LOCK:
            ctx,pending=_DIRECT_SEARCH_CONTEXT,_PENDING_SEARCH_CONTEXT
        if ctx is None and pending is None and bridge.supports("youtubeSelectCurrentOrdinal"):
            return _select_fresh_current_ordinal(request.selector,browser_module,start_playback=request.play)
        if isinstance(ctx,_SearchProof) and time.monotonic()>=ctx.until and pending is None:
            _prepare_expired_search_recheck(ctx)
    return _context_select(request.kind,request.selector,browser_module,start_playback=request.play)


def handle(text: str, browser_module, *, raw_text=None, resolve_implicit=None) -> str | None:
    s = _norm(text)
    if not s:
        return None

    from . import youtube_result_intent
    request=youtube_result_intent.parse(raw_text if raw_text is not None else text)
    if request is not None and (request.kind=="ambiguous_count" or getattr(request,"strict_context",False) or _direct_mode(browser_module)):
        answer=handle_result_request(request,browser_module)
        if answer is not None:return answer

    from . import youtube_followup
    followup=youtube_followup.intent(s,raw_text if raw_text is not None else text)
    if followup and (_direct_mode(browser_module) or not youtube_followup.native_legacy(s)):
        # Existing worker does not keep a verified sequence after navigating
        # out of a search result document. A title-free follow-up must never
        # become a new search, random result, repeated click or native fallback.
        if followup=="ambiguous_previous":
            return apps.Problem("\u0423\u0442\u043e\u0447\u043d\u0438\u0442\u0435, \u0447\u0442\u043e \u0432\u0435\u0440\u043d\u0443\u0442\u044c: \u043f\u0440\u0435\u0434\u044b\u0434\u0443\u0449\u0438\u0439 \u0440\u043e\u043b\u0438\u043a, \u043e\u043a\u043d\u043e \u0438\u043b\u0438 \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435? \u041d\u0438\u0447\u0435\u0433\u043e \u043d\u0435 \u043c\u0435\u043d\u044f\u043b.")
        if followup=="other":
            return apps.Problem("Какую именно песню или видео включить? Назовите точное название либо попросите новый поиск на YouTube и выберите результат. Ничего не открывал.")
        return apps.Problem("Не подтверждена очередь роликов для перехода на следующий или предыдущий. Назовите нужное видео либо выполните новый поиск YouTube и выберите результат. Ничего не менял.")

    explicit_list=re.fullmatch(r"(?:покажи|выведи|перечисли) (?:мне )?(?:результаты поиска|список видео|варианты видео|варианты результатов)(?: (?:ютуба|ютуб|youtube|на ютубе))?",s)
    partial_list=re.fullmatch(r"(?:найди|покажи|поищи) (?:мне )?(?:видео|ролик) (?:с названием|по названию|с названием содержащим) (.+)",s)
    explicit_pick=re.fullmatch(r"(открой|включи|запусти|выбери|покажи) (?:вариант|видео из списка|ролик из списка) (?:номер )?([\w]+)|(?:открой|выбери) ([\w]+) из списка",s)
    if explicit_list or partial_list or explicit_pick:
        if not _direct_mode(browser_module):
            return apps.Problem("Список текущих результатов YouTube доступен только в прямом режиме расширения. Новый поиск не выполнялся.")
        if explicit_list:return _show_context_list(browser_module)
        if partial_list:return _show_context_list(browser_module,partial_list.group(1))
        if explicit_pick:
            index=_number(explicit_pick.group(2) or explicit_pick.group(3) or "")
            if index is None:return apps.Problem("Укажите номер из показанных вариантов.")
            return _confirm_list(browser_module,"ordinal",index,start_playback=explicit_pick.group(1) in ("включи","запусти"))

    # A request to open IN YouTube is a search; the user can then select
    # within that verified result document instead of triggering a second search.
    explicit_search=re.fullmatch(r"(?:открой|найди|поищи|покажи) (?:мне )?в (?:ютубе?|youtube) (.+)",s)
    if explicit_search and _direct_mode(browser_module):
        query=explicit_search.group(1)
        if raw_text is not None:
            r=re.fullmatch(r"(?:открой|найди|поищи|покажи)\s+(?:мне\s+)?в\s+(?:ютубе?|youtube)\s+(.+)",str(raw_text).strip(),re.I)
            if r and _norm(r.group(1))==query:
                query=r.group(1).strip()
        return search_list(query,browser_module)

    # Common natural requests for an arbitrary YouTube clip, without a title.
    any_video = re.fullmatch(
        r"(?:включи|запусти|открой|поставь) (?:мне )?(?:(?:какое нибудь|какое то|любое|что нибудь|что то) )?(?:видео|ролик)(?: (?:на )?(?:ютубе?|youtube))?",
        s,
    )
    any_youtube = re.fullmatch(r"(?:включи|запусти|поставь) (?:мне )?(?:что нибудь|что то) (?:на )?(?:ютубе?|youtube)", s)
    if any_video or any_youtube:
        if _direct_mode(browser_module) and (_DIRECT_SEARCH_CONTEXT is not None or _PENDING_SEARCH_CONTEXT is not None):
            return _show_context_list(browser_module)
        _, rows = _search("популярные видео", browser_module)
        if not rows:
            return apps.Problem("Не удалось получить видео с YouTube. Проверьте подключение к интернету.")
        item = random.choice(rows[:min(5, len(rows))])
        try:
            opened, playing = _open_and_play(item["url"], browser_module)
            if not opened: return apps.Problem("Не удалось подтвердить открытие видео.")
            if not playing: return apps.Problem(f"Открыл случайное видео: {item['title']}. Воспроизведение не подтверждено.")
            return "Включаю найденное видео: " + item["title"] + "."
        except Exception:
            return apps.Problem("Нашёл видео, но не смог открыть его в браузере JARVIS.")

    result = _youtube_control(s, browser_module)
    if result is not None:
        return result

    # Выбор по номеру из последнего списка, включая числительные из Vosk/Whisper.
    pick = re.fullmatch(r"(?:(?:включи|запусти|открой|выбери|поставь|покажи|проиграй) )?(?:видео )?(?:номер )?(\d+|первое|первый|первая|первого|первую|один|одно|второе|второй|вторая|второго|вторую|два|две|третье|третий|третья|третьего|третью|три|четвертое|четвертый|четвертого|четыре|пятое|пятый|пятого|пять|шестое|шестой|шестого|шесть|седьмое|седьмой|седьмого|семь|восьмое|восьмой|восьмого|восемь|девятое|девятый|девятого|девять|десятое|десятый|десятого|десять)(?: видео| ролик)?", s)
    if pick:
        n = _number(pick.group(1))
        if n:
            if _direct_mode(browser_module):
                if _DIRECT_LIST_CONTEXT is not None:
                    return _confirm_list(browser_module,"ordinal",n,start_playback=s.startswith(("включи ","запусти ","проиграй ")))
                return _context_select("ordinal",n,browser_module,start_playback=not s.startswith(("открой ","покажи ")))
            return choose(n, browser_module)

    if _direct_mode(browser_module):
        follow=re.fullmatch(r"(открой|включи|запусти|покажи) (?:мне )?(?:видео|ролик) (.+)",s)
        if follow and not re.search(r"\b(?:ютубе?|youtube)\b",follow.group(2)):
            title=follow.group(2)
            if raw_text is not None:
                rr=re.fullmatch(r"(?:открой|включи|запусти|покажи)\s+(?:мне\s+)?(?:видео|ролик)\s+(.+)",str(raw_text).strip(),re.I)
                if rr and _norm(rr.group(1))==title:
                    title=rr.group(1).strip()
                    if len(title)>1 and (title[0],title[-1]) in {('"','"'),('«','»'),('<','>')}: title=title[1:-1].strip()
            return _context_select("title",title,browser_module,start_playback=follow.group(1) in ("включи","запусти"))

    list_match = re.fullmatch(r"(?:найди|поищи|покажи|выведи) (?:мне )?(?:видео |ролики? )?(?:на )?(?:ютубе?|youtube) (.+)", s)
    if not list_match:
        list_match = re.fullmatch(r"(?:найди|поищи|покажи) (?:видео|ролики?) (?:на )?(?:ютубе?|youtube) (.+)", s)
    if list_match:
        return search_list(list_match.group(1), browser_module)

    play_match = re.fullmatch(r"(?:включи|запусти|открой|поставь) (?:мне )?(?:на )?(?:ютубе?|youtube) (?:видео |ролик )?(.+)", s)
    if not play_match:
        play_match = re.fullmatch(r"(?:включи|запусти|открой|поставь) (?:видео|ролик) (.+) (?:на )?(?:ютубе?|youtube)", s)
    if not play_match:
        play_match = re.fullmatch(r"(?:включи|запусти|открой|поставь) (?:видео|ролик) (?:на )?(?:ютубе?|youtube) (.+)", s)
    if play_match:
        if _direct_mode(browser_module):
            exact=_explicit_direct_title(raw_text,play_match.group(1)) if raw_text is not None else None
            if exact: return play_query(exact[0],browser_module,select_exact=True,start_playback=exact[1])
        return play_query(play_match.group(1), browser_module)

    # Короткая естественная команда «включи Мармок КС» — поиск и запуск по названию.
    generic = re.fullmatch(r"(?:включи|запусти|поставь) (.+)", s)
    if generic:
        query = generic.group(1).strip()
        if not re.search(r"\b(микрофон|звук|свет|камеру|режим|wi ?fi|вайфай|субтитры|демонстрац|уведомления|bluetooth|блютуз|компьютер|пк|дискорд|discord|steam|стим|телеграм|telegram|браузер|opera|chrome|edge|таймер|будильник|громкость|звук|папку|файл|программу|сериал|сезон|серия|эпизод|фильм)\b", query):
            if len(query) >= 3:
                # Explicit YouTube commands above retain priority. Give the
                # generic short-title route one chance to resolve an exact app.
                if resolve_implicit is not None:
                    resolved=resolve_implicit(query)
                    if resolved is not None:return resolved
                # Если список результатов уже открыт, сначала пытаемся выбрать
                # ролик по названию из этого списка, не выполняя новый поиск.
                if RESULTS and not _direct_mode(browser_module):
                    normalized = _norm(query)
                    best = max(RESULTS, key=lambda x: difflib.SequenceMatcher(None, normalized, _norm(x["title"])).ratio())
                    ratio = difflib.SequenceMatcher(None, normalized, _norm(best["title"])).ratio()
                    if normalized in _norm(best["title"]) or ratio >= .62:
                        try:
                            opened, playing = _open_and_play(best["url"], browser_module)
                            if not opened: return apps.Problem("Не удалось подтвердить открытие видео.")
                            if not playing: return apps.Problem(f"Открыл найденное видео: {best['title']}. Воспроизведение не подтверждено.")
                            return f"Включаю найденное видео: {best['title']}."
                        except Exception:
                            # A navigation might already have been sent. Never retry on another target.
                            return apps.Problem("Переход не подтверждён. Проверьте вкладку перед повтором.")
                return play_query(query, browser_module)
    return None

def adjacent_result_available():
    """Only a direct, unconsumed adjacent search. Lists keep their own ordinals."""
    with _SELECTION_LOCK:
        return (_DEICTIC_SEARCH is not None and _DIRECT_LIST_CONTEXT is None
                and _PENDING_SEARCH_CONTEXT is None)

def _finish_ordinal(tab,ticket,peer,check,index,*,play,opened,failure):
    """The only new play edge. Use the exact receipt just produced by this selection."""
    from . import task_cancel
    from .task_context import session
    verified,live=_retain_watch(tab,ticket,peer,check,index)
    if not verified:return apps.Problem(failure)
    check()
    if not play:return opened
    if live is None:
        return apps.Problem(opened+" Плеер не подтверждён. Команду воспроизведения не отправлял.")
    def revoked():
        try:check()
        except (KeyError,ValueError,TypeError,OSError,RuntimeError):return True
        return not task_cancel.owned(ticket[1]) or not session.valid(ticket)
    with session.lock:
        if (revoked() or session.player is not live or session.peer!=peer or session.ordinal!=index
                or live.target.site!="youtube" or not live.target.document_id
                or (live.target.window_id,live.target.tab_id,live.target.url)!=(tab["windowId"],tab["tabId"],tab["url"])):
            return apps.Problem(opened+" Привязка к плееру утрачена. Команду воспроизведения не отправлял.")
    # MediaSession.execute probes again, avoids a redundant play on autoplay,
    # and checks both paused=False and ended=False on the same document.
    reply=session._media("play",expected=ticket,expected_player=live,stopped=revoked)
    if revoked() or not reply.ok:
        return apps.Problem(opened+" Воспроизведение не подтверждено. Повторную команду не отправлял.")
    return opened+" Воспроизведение подтверждено."

def _retain_watch(tab,ticket,peer,check,index):
    """Keep worker attest/revalidate adjacent. A page need not have a ready player."""
    from . import browser_extension_adapter as adapter,task_cancel
    from .task_context import session
    check()
    live=None
    if task_cancel.owned(ticket[1]):
        live=session.probe_selection(tab,ticket,peer,check)
    check()
    proof=adapter.attest_youtube_watch(tab)
    check()
    if not proof or adapter.revalidate_youtube_watch(tab,proof) is not True:return False,None
    check()
    if live is not None and not session.publish_selection(live,ticket,peer,check,index):return False,None
    return True,live


def search_then_ordinal(query,index,owner,*,play=False):
    """Only from direct host admission. No shared list or deferred replay."""
    global _CONTEXT_EPOCH,_DIRECT_SEARCH_CONTEXT,_DIRECT_LIST_CONTEXT,_PENDING_SEARCH_CONTEXT,RESULTS,RESULTS_TAB
    from . import browser_extension_adapter as adapter,browser_bridge as bridge
    from .core.assistant_capabilities import valid_argument
    if type(index) is not int or not 1<=index<=10 or not valid_argument("search",query) or not owner():
        return apps.Problem("Поиск отменён.")
    with _SELECTION_LOCK:
        if _SELECTION_EVENT is not None or _SEARCH_IN_PROGRESS:return apps.Problem("Другой выбор YouTube ещё выполняется.")
    from .task_context import session
    current_ticket=session.ticket()
    event=_begin_selection()
    if event is None:return apps.Problem("Выбор YouTube занят.")
    try:
        with _SELECTION_LOCK:
            if event.is_set() or _SEARCH_IN_PROGRESS:return apps.Problem("Поиск отменён.")
            _CONTEXT_EPOCH+=1
            epoch=_CONTEXT_EPOCH
            _DIRECT_SEARCH_CONTEXT=_DIRECT_LIST_CONTEXT=_PENDING_SEARCH_CONTEXT=None
            RESULTS,RESULTS_TAB=[],None
        failure="Подключение YouTube не подтверждено."
        if not adapter.enabled() or not bridge.supports("youtubeSelectOrdinal"):
            return apps.Problem("Для поиска с выбором нужно подключить расширение JARVIS 1.0.16. Поиск не запускал.")
        failure="Шаг 1. Открытие поиска не подтверждено. Шаг 2 не отправлял."
        until=time.monotonic()+35
        with bridge.bound_peer():
            peer=bridge.observation_epoch()
            def check():
                if (not peer or event.is_set() or not owner() or not session.valid(current_ticket) or epoch!=_CONTEXT_EPOCH
                        or time.monotonic()>=until or bridge.observation_epoch()!=peer
                        or not bridge.supports("youtubeSelectOrdinal") or event.is_set()):
                    raise RuntimeError("stale")
            check()
            url="https://www.youtube.com/results?search_query="+urllib.parse.quote(query)
            opened=adapter.open_url(url,new_tab=True,before_send=check)
            check()
            def exact(tab,target):
                return (type(tab) is dict and tab.get("active") is True and tab.get("extension") is True
                        and all(type(tab.get(k)) is int and tab[k]==opened[k] for k in ("windowId","tabId"))
                        and tab.get("url")==target)
            if not exact(opened,url):return apps.Problem(failure)
            key=adapter.remember_youtube_search(opened,query)
            check()
            failure="Шаг 1. Поиск открыт. Шаг 2. Выбор отменён до отправки."
            if not session.confirmed("search",expected=current_ticket,stopped=event.is_set):return apps.Problem(failure)
            session.record_search_evidence(opened,query,peer,current_ticket,event.is_set)
            check()
            current=adapter.current()
            if current.get("url") not in (None,url) or not exact(current,current.get("url")):return apps.Problem(failure)
            check()
            failure="Шаг 1. Поиск открыт. Шаг 2. Открытие видео не подтверждено. Не повторяю."
            status,tab=adapter._select_youtube(opened,query,"youtubeSelectOrdinal",before_send=check,cancelled=event,contextKey=key,selectorKind="ordinal",selector=index)
            check()
            if status!="opened":
                if status=="manual_required":return apps.Problem("Поиск открыт. YouTube требует ручного действия.")
                if status in ("stale","unavailable","ambiguous","not_found"):
                    return apps.Problem("Поиск открыт. Не удалось подтвердить результат №"+str(index)+" в активной выдаче. Проверьте фокус окна и видимые результаты.")
                return apps.Problem(failure)
            if not exact(tab,tab["url"]) or not re.fullmatch(r"https://www[.]youtube[.]com/watch[?]v=[A-Za-z0-9_-]{11}",tab["url"]):
                return apps.Problem(failure)
            return _finish_ordinal(tab,current_ticket,peer,check,index,play=play,failure=failure,
                opened=f"Шаг 1. Поиск YouTube открыт. Шаг 2. Открыто видео №{index} из обычных результатов поиска.")
    except (RuntimeError,OSError,ValueError,TypeError,KeyError):
        return apps.Problem(failure)
    finally:
        _finish_selection(event)

def revoke_deictic_search(generation,ticket):
    """A new admitted direct utterance invalidates only the older receipt."""
    global _DEICTIC_SEARCH
    from . import task_cancel
    with _SELECTION_LOCK:
        if task_cancel.current(generation) and task_cancel.admitted() and (ticket is None or not ticket.is_set()):
            _DEICTIC_SEARCH=None


def select_deictic_ordinal(index,owner,*,play=False):
    """Only a fresh adjacent explicit search in the exact selected document.
    Never consult pending search, displayed lists, or older search histories.
    """
    global _DEICTIC_SEARCH,_DIRECT_SEARCH_CONTEXT
    from . import browser_extension_adapter as adapter,browser_bridge as bridge,task_cancel
    from .task_context import session
    missing="Сначала откройте поиск YouTube по запросу и сразу назовите нужный результат. Ничего не открывал."
    failure="Не удалось подтвердить открытие результата YouTube. Проверьте вкладку; повтор не отправлен."
    if type(index) is not int or not 1<=index<=10 or not owner():return apps.Problem(missing)
    current_ticket=session.ticket()
    with _SELECTION_LOCK:
        receipt=_DEICTIC_SEARCH
        _DEICTIC_SEARCH=None
        if receipt is None:return apps.Problem(missing)
        ctx,epoch,peer,search_ticket,until=receipt
        if (_DIRECT_SEARCH_CONTEXT is not ctx or _DIRECT_LIST_CONTEXT is not None or _PENDING_SEARCH_CONTEXT is not None
                or _SELECTION_EVENT is not None or _SEARCH_IN_PROGRESS or epoch!=_CONTEXT_EPOCH
                or time.monotonic()>=until or current_ticket!=(search_ticket[0]+1,search_ticket[1])
                or not task_cancel.current(search_ticket[1]) or not owner()):
            return apps.Problem(missing)
    event=_begin_selection(ctx)
    if event is None:return apps.Problem(missing)
    try:
        def check():
            if (event.is_set() or not owner() or epoch!=_CONTEXT_EPOCH or _DIRECT_SEARCH_CONTEXT is not ctx
                    or _DIRECT_LIST_CONTEXT is not None or _PENDING_SEARCH_CONTEXT is not None
                    or time.monotonic()>=until or not session.valid(current_ticket)
                    or bridge.observation_epoch()!=peer or not bridge.supports("youtubeSelectOrdinal")):
                raise RuntimeError("stale")
        if not adapter.enabled():return apps.Problem(missing)
        with bridge.bound_peer():
            check()
            tab,query,key,_=ctx[:4]
            active=adapter.current()
            if (type(active) is not dict or active.get("extension") is not True or active.get("active") is not True
                    or any(type(active.get(k)) is not int or active[k]!=tab[k] for k in ("windowId","tabId"))
                    or active.get("url") not in (None,tab["url"])):
                return apps.Problem(missing)
            check()
            status,selected=adapter._select_youtube(tab,query,"youtubeSelectOrdinal",contextKey=key,selectorKind="ordinal",selector=index,before_send=check,cancelled=event)
            check()
            if status!="opened":return apps.Problem(failure)
            if (type(selected) is not dict or selected.get("extension") is not True or selected.get("active") is not True
                    or any(type(selected.get(k)) is not int or selected[k]!=tab[k] for k in ("windowId","tabId"))
                    or not re.fullmatch(r"https://www[.]youtube[.]com/watch[?]v=[A-Za-z0-9_-]{11}",selected.get("url",""))):
                return apps.Problem(failure)
            return _finish_ordinal(selected,current_ticket,peer,check,index,play=play,failure=failure,
                opened=f"Открыто видео №{index} из текущих результатов поиска YouTube.")
    except (RuntimeError,OSError,ValueError,TypeError,KeyError):
        return apps.Problem(failure)
    finally:
        with _SELECTION_LOCK:
            if _DIRECT_SEARCH_CONTEXT is ctx:_DIRECT_SEARCH_CONTEXT=None
        _finish_selection(event)
