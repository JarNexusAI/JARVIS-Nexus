"""Site-scoped Supernatural episode navigation and HTML5 playback."""
import json
import re
import time
from contextvars import ContextVar
from .paths import data_path
from urllib.parse import urlsplit

from . import browser, apps

BASE = "https://www.supernatural-spn.com/episodes/"
COUNTS = (22,22,16,22,22,22,23,23,23,23,23,23,23,20,20)
NAME = re.compile(r"\b(?:сверх[ъь ]?естественн\w*|supernatural)\b")
_window = None
_volatile_position = None
_DIRECT_GUARD=ContextVar("jarvis_spn_direct_guard",default=None)
_PREFERENCE_START=ContextVar("jarvis_spn_preferred_start",default=False)

class _DirectScopeStopped(RuntimeError):pass

def _check_direct():
    guard=_DIRECT_GUARD.get()
    if guard is not None and guard():raise _DirectScopeStopped("Direct series admission changed")


def episode(url):
    try:
        u = urlsplit(url)
        if u.scheme != "https" or u.hostname not in ("www.supernatural-spn.com","supernatural-spn.com") or u.username or u.password or u.port not in (None,443):
            return None
    except ValueError:
        return None
    if u.path.rstrip("/") == "/episodes":
        return (0,0)
    m = re.fullmatch(r"/episodes/(\d{1,2})-sezon-(\d{1,2})-seri(?:a|ya)(?:-\d+)?/?", u.path)
    return tuple(map(int,m.groups())) if m else None


def step(s,e,delta):
    if not 1 <= s <= len(COUNTS) or not 1 <= e <= COUNTS[s-1]:
        return None
    e += delta
    if e == 0:
        return (s-1,COUNTS[s-2]) if s > 1 else None
    if e > COUNTS[s-1]:
        return (s+1,1) if s < len(COUNTS) else None
    return s,e


def _valid_position(pos):
    return (type(pos) is tuple and len(pos)==2 and all(type(value) is int for value in pos)
            and (pos==(0,0) or step(*pos,0) is not None))


def remember(pos):
    global _volatile_position
    _check_direct()
    if not _valid_position(pos): return False
    # Series memory is ancillary: a locked/full/unavailable store must not
    # stop a separately verified playback command or pretend navigation failed.
    _volatile_position = pos
    try:
        file=data_path("last_series.json")
        tmp=file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"series":"supernatural","season":pos[0],"episode":pos[1]}),"utf8")
        tmp.replace(file)
    except OSError:
        # Keep the confirmed position in this process; old disk bytes may
        # remain stale until a later successful save. Never use it as tab identity.
        return False
    _volatile_position = None
    return True


def recalled():
    if _volatile_position is not None:
        return _volatile_position
    try:
        data=json.loads(data_path("last_series.json").read_text("utf8"))
        if data["series"]!="supernatural":return None
        pos=data["season"],data["episode"]
        return pos if _valid_position(pos) else None
    except (OSError,ValueError,TypeError,KeyError,OverflowError):
        return None


def address(s,e):
    return BASE+("1-sezon-1-seriya-338/" if (s,e)==(1,1) else f"{s}-sezon-{e}-seria/")


def _actual_direct_mode():
    return bool(getattr(browser,"extension_mode_enabled",lambda:False)())

def _direct_mode():
    # A direct command may abort, never fall through to native input midway.
    return _DIRECT_GUARD.get() is not None or _actual_direct_mode()


def _direct_current(tab=None):
    from . import browser_extension_adapter as ext
    _check_direct()
    current=ext.current()
    _check_direct()
    if tab is not None:
        # A hidden address remains hidden; same window/tab is sufficient
        # only to obtain fresh opaque proof from the paired worker. Never
        # use it as a generic URL pin or as a player target.
        if current.get("url") is None or tab.get("url") is None:
            same=ext.same_hidden_current(current,tab)
        else:same=ext.pin(current)==ext.pin(tab)
    else:same=True
    if not same:
        raise ext.ExtensionUnavailable("\u0412\u043a\u043b\u0430\u0434\u043a\u0430 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0430\u0441\u044c; \u043a\u043e\u043c\u0430\u043d\u0434\u0430 \u043e\u0442\u043c\u0435\u043d\u0435\u043d\u0430.")
    return current


def personal_tab(connect=False):
    if _direct_mode():
        return _direct_current()
    hwnd=browser._native_window()
    if not hwnd and connect: hwnd=browser._require_window()
    return browser._native_tab(hwnd) if hwnd else None


def find_series(tab,preferred=None,*,require_episode=False,window_only=False,validated_episode=False):
    """Find an existing series without using old memory as tab identity."""
    def eligible(candidate):
        pos=episode(candidate.get("url","")) if candidate else None
        if validated_episode:
            from . import browser_bridge
            if not candidate or candidate.get("extension") is not True or browser_bridge.spn_page_identity(candidate.get("url"))!=pos or not _valid_position(pos):return False
        return bool(pos and (not require_episode or pos[0]))
    if eligible(tab):
        return tab 
    if _direct_mode():
        from . import browser_extension_adapter as ext
        anchor=_direct_current(tab) if tab is not None else _direct_current()
        if anchor.get("url") is None:
            # Worker-local proof confirms the exact hidden active anchor
            # and unique allowed series tab without publishing its URL.
            _check_direct()
            target=ext.find_spn_from_hidden(anchor,require_episode=require_episode)
            _check_direct()
            return _direct_current(target) if target is not None else None
        hits=[row for row in ext.tabs(anchor) if eligible(row)]
        _check_direct()
        if len(hits)>1:
            raise ext.ExtensionUnavailable("\u041d\u0430\u0439\u0434\u0435\u043d\u043e \u043d\u0435\u0441\u043a\u043e\u043b\u044c\u043a\u043e \u0432\u043a\u043b\u0430\u0434\u043e\u043a \u0441 \u0441\u0435\u0440\u0438\u0430\u043b\u043e\u043c. \u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u043d\u0443\u0436\u043d\u0443\u044e.")
        if not hits:return None
        target=hits[0]
        _check_direct()
        ext.activate(target)
        _check_direct()
        return _direct_current(target)
    if window_only:
        if not tab or not tab.get("hwnd") or browser.configure_user32().GetForegroundWindow()!=tab["hwnd"]:
            raise browser.BrowserUnavailable("Current browser window changed.")
        handles=[tab["hwnd"]]
    else:
        handles=[h for h in dict.fromkeys([_window,tab and tab.get("hwnd")]+browser._browser_windows())
                 if h and browser._personal(h)]
    # Bound read-only discovery across many windows; incomplete inspection is
    # not proof of absence and cannot authorize another tab.
    if len(handles)>8:
        raise browser.BrowserUnavailable("Слишком много окон браузера. Выберите нужную вкладку.")
    deadline=time.monotonic()+6
    matches=[]
    incomplete=False
    for hwnd in handles:
        if time.monotonic()>=deadline:
            incomplete=True
            break
        if not browser._personal(hwnd):
            incomplete=True
            continue
        current=tab if tab and tab.get("hwnd")==hwnd else browser._native_tab(hwnd)
        if not current or not current.get("tab_token"):
            incomplete=True
            continue
        # A selected document with proven URL outranks title-only hits in
        # that same browser window. Never infer a URL from a title.
        if eligible(current):
            matches.append((current,None))
            continue
        titles=browser.access(hwnd,"tab-map-v3",current["tab_token"],timeout=min(1.5,max(.1,deadline-time.monotonic())))
        if not titles:
            incomplete=True
            continue
        for title,binding in titles:
            if NAME.search(title.lower()):
                matches.append((current,(title,binding)))
    if len(matches)>1:
        raise browser.BrowserUnavailable("Найдено несколько вкладок с сериалом. Выберите нужную в браузере.")
    if incomplete:
        raise browser.BrowserUnavailable("Не удалось проверить открытые вкладки. Откройте нужную вкладку в браузере.")
    if not matches:
        return None
    current,title=matches[0]
    if title is None:
        return current
    hwnd=current["hwnd"]
    browser._native_target(current,activate=not window_only,check_url=True)
    selected_token=browser.access(hwnd,"select",title[0],current["tab_token"],title[1])
    if not selected_token:
        # Older helper empty stdout cannot attest selected token.
        raise browser.BrowserUnavailable("Не удалось подтвердить выбранную вкладку. Выберите её вручную.")
    observed=browser._native_tab(hwnd)
    if observed.get("tab_token")!=selected_token or not eligible(observed):
        raise browser.BrowserUnavailable("Выбранная вкладка или её адрес изменились; команда отменена.")
    browser._native_target(observed,check_url=True)
    return observed


def navigate(tab,url,*,current_only=False,foreground_only=False):
    global _window
    if _direct_mode():
        from . import browser_extension_adapter as ext
        actual=_direct_current(tab) if tab is not None else _direct_current()
        from . import action_links
        guard=action_links.episode_guard(actual,_check_direct)
        prior=episode(actual.get("url",""))
        if current_only and not prior:
            raise ext.ExtensionUnavailable("No series in the selected direct browser tab.")
        requested=episode(url)
        if requested is None:
            raise ext.ExtensionUnavailable("Unrecognized series episode address.")
        if prior==requested:return actual
        _check_direct()
        if actual.get("url") is None:
            # Explicit navigation only; current-only media actions reject
            # above. A redacted page can never be navigated or closed.
            result=ext.open_spn_from_hidden(url,actual)
        elif guard is not None:
            if not current_only or not prior:raise _DirectScopeStopped()
            result=ext.open_url(url,new_tab=False,anchor=actual,before_send=guard)
        elif current_only:
            # New bare/current-only route is still cancellable immediately
            # before the existing exact-anchor browser mutation is queued.
            result=ext.open_url(url,new_tab=False,anchor=actual,before_send=_check_direct)
        else:result=ext.open_url(url,new_tab=not bool(prior),anchor=actual)
        _check_direct()
        if episode(result.get("url",""))!=requested:
            raise ext.ExtensionUnavailable("Direct series navigation unconfirmed.")
        if guard is not None:action_links.arrived(result)
        return result
    if (current_only or foreground_only) and not tab:
        raise browser.BrowserUnavailable("Не удалось подтвердить текущую вкладку.")
    hwnd=tab["hwnd"] if tab else browser._require_window()
    actual=browser._native_tab(hwnd)
    if tab and (not actual.get("tab_token") or
            (actual.get("tab_token")==tab.get("tab_token") and tab.get("url") and not actual.get("url"))):
        raise browser.BrowserUnavailable("\u0411\u0440\u0430\u0443\u0437\u0435\u0440 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u043b \u0432\u043a\u043b\u0430\u0434\u043a\u0443 \u0438\u043b\u0438 \u0430\u0434\u0440\u0435\u0441 \u043f\u0435\u0440\u0435\u0434 \u043f\u0435\u0440\u0435\u0445\u043e\u0434\u043e\u043c. \u041f\u043e\u043f\u0440\u043e\u0431\u0443\u0439\u0442\u0435 \u0441\u043d\u043e\u0432\u0430.")
    if tab and (not tab.get("tab_token") or actual.get("tab_token")!=tab["tab_token"]
                or actual.get("url","")!=tab.get("url","")):
        raise browser.BrowserUnavailable("Активная вкладка или её адрес изменились; переход отменён.")
    prior=episode(actual.get("url",""))
    reuse=bool(prior)
    if current_only and not reuse:
        raise browser.BrowserUnavailable("В текущей вкладке нет открытого сериала; переход отменён.")
    browser._native_target(actual,activate=not (current_only or foreground_only),check_url=True)
    if prior and prior==episode(url):
        # Preserve existing playback position, including canonical URL aliases.
        _window=hwnd
        return actual
    if reuse and prior[0] and browser.access(hwnd,"full",actual["url"],actual["tab_token"]) == "":
        browser._native_target(actual,check_url=True)
        browser.shortcut("esc")
        time.sleep(.35)
    result=(browser.open_existing(hwnd,url,not reuse,expected_tab=actual,activate=False)
            if (current_only or foreground_only) else browser.open_existing(hwnd,url,not reuse,expected_tab=actual))
    if episode(result.get("url",""))!=episode(url):
        raise browser.BrowserUnavailable("Не удалось подтвердить переход.")
    _window=hwnd
    return result


def fullscreen(tab,expected,*,current_only=False,desired=True):
    hwnd,token=tab["hwnd"],tab["tab_token"]
    query="full" if desired else "full-exit"
    for _ in range(3):
        point=browser.access(hwnd,query,expected,token,timeout=2.5)
        if point=="":return True
        double=desired and point=="enter"
        if double:point=browser.access(hwnd,"center",expected,token)
        if point and re.fullmatch(r"-?\d+ -?\d+",point):
            actual=browser._native_tab(hwnd)
            if (actual.get("tab_token")!=token or episode(actual.get("url",""))!=episode(expected)
                    or (current_only and actual.get("url","")!=tab.get("url",""))):return False
            x,y=map(int,point.split())
            # An uninterruptible global double click can deliver click #2 to
            # another window. Recheck the exact pinned target before each click.
            for i in range(2 if double else 1):
                if i:
                    time.sleep(.08)
                if browser.configure_user32().GetForegroundWindow()!=hwnd:return False
                try:browser._native_target(actual,check_url=True)
                except browser.BrowserUnavailable:return False
                if browser.configure_user32().GetForegroundWindow()!=hwnd:return False
                browser.pyautogui.click(x,y,clicks=1,interval=.0)
            time.sleep(.5)
            # Confirm up to twice, but never repeat the click itself.
            for _ in range(2):
                if browser.configure_user32().GetForegroundWindow()!=hwnd:return False
                if browser.access(hwnd,query,expected,token,timeout=2.5)=="":return True
                time.sleep(.15)
            return False
        time.sleep(.35)
    return False


def _confirmed_audio_receipt(media,receipt,*,label,tab,generation,peer):
    """Require the typed, exact CDN receipt, not a localized success string."""
    from . import browser_extension_adapter as ext
    pin=ext.pin(tab)
    return (type(receipt) is media.MediaReceipt and receipt.operation=="audioTrack"
            and receipt.provider=="cdnvideohub" and receipt.audio_label==label
            and receipt.generation==generation and receipt.peer==peer
            and type(receipt.issued_at) in (int,float) and 0<=time.monotonic()-receipt.issued_at<=8
            and type(receipt.document_id) is str and bool(receipt.document_id)
            and receipt.identity==(pin["windowId"],pin["tabId"],pin["expectedUrl"]))


def _preferred_start(media,tab,stopped,generation,peer):
    from . import spn_audio_preference as pref,task_cancel
    label=pref.load()
    if not label or not task_cancel.owned(generation):
        return media.control(_direct_current(tab),"start",cancel_check=stopped)
    if not callable(getattr(media,"control_with_receipt",None)):
        # Unmerged/stale adapter must not grant authority to preferred audio.
        result=media.control(_direct_current(tab),"start",cancel_check=stopped)
        if stopped():raise _DirectScopeStopped("Direct preferred start stopped")
        return "\u0412\u043e\u0441\u043f\u0440\u043e\u0438\u0437\u0432\u0435\u0434\u0435\u043d\u0438\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e. \u041f\u0440\u0435\u0434\u043f\u043e\u0447\u0438\u0442\u0430\u0435\u043c\u0430\u044f \u043e\u0437\u0432\u0443\u0447\u043a\u0430 \u043d\u0435 \u043f\u0440\u0438\u043c\u0435\u043d\u0435\u043d\u0430; \u043e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u0430\u0434\u0430\u043f\u0442\u0435\u0440." if result else result
    # The actual playback action must succeed first. A failed start is not
    # retried and never selects audio. Second mutation needs the one-use proof.
    result,start=media.control_with_receipt(_direct_current(tab),"start",cancel_check=stopped)
    if stopped():raise _DirectScopeStopped("Direct preferred start stopped")
    unavailable="\u0412\u043e\u0441\u043f\u0440\u043e\u0438\u0437\u0432\u0435\u0434\u0435\u043d\u0438\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e. \u041f\u0440\u0435\u0434\u043f\u043e\u0447\u0438\u0442\u0430\u0435\u043c\u0430\u044f \u043e\u0437\u0432\u0443\u0447\u043a\u0430 \u043d\u0435 \u043f\u0440\u0438\u043c\u0435\u043d\u0435\u043d\u0430: \u043f\u043b\u0435\u0435\u0440 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d."
    if (type(start) is not media.MediaReceipt or start.operation!="play" or start.playing is not True
            or start.generation!=generation or start.peer!=peer):
        return apps.Problem("\u0417\u0430\u043f\u0443\u0441\u043a \u043f\u043b\u0435\u0435\u0440\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d. \u041e\u0437\u0432\u0443\u0447\u043a\u0443 \u043d\u0435 \u043c\u0435\u043d\u044f\u043b.")
    if start.provider!="cdnvideohub":return unavailable
    try:
        if stopped():raise _DirectScopeStopped("Direct preferred start stopped")
        # Fresh active-tab check + adapter's exact single-use player receipt.
        current=_direct_current(tab)
        _,after=media.control_with_receipt(current,("audio-track","name:"+label),required=start,cancel_check=stopped)
        if stopped():raise _DirectScopeStopped("Direct preferred start stopped")
        if _confirmed_audio_receipt(media,after,label=label,tab=current,generation=generation,peer=peer):
            return "\u0412\u043e\u0441\u043f\u0440\u043e\u0438\u0437\u0432\u0435\u0434\u0435\u043d\u0438\u0435 \u0438 \u043f\u0440\u0435\u0434\u043f\u043e\u0447\u0438\u0442\u0430\u0435\u043c\u0430\u044f \u043e\u0437\u0432\u0443\u0447\u043a\u0430 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u044b."
    except _DirectScopeStopped:raise
    except (media.MediaUnavailable,RuntimeError,OSError,ValueError):
        if stopped():raise _DirectScopeStopped("Direct preferred start stopped")
    # The play already succeeded. No retry, fallback, stop, or claim that an
    # uncertain audio selection did not occur; the current stream stays alone.
    return "\u0412\u043e\u0441\u043f\u0440\u043e\u0438\u0437\u0432\u0435\u0434\u0435\u043d\u0438\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e. \u041f\u0440\u0435\u0434\u043f\u043e\u0447\u0438\u0442\u0430\u0435\u043c\u0430\u044f \u043e\u0437\u0432\u0443\u0447\u043a\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0430. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0442\u0435\u043a\u0443\u0449\u0438\u0439 \u0432\u044b\u0431\u043e\u0440; \u043f\u043e\u0432\u0442\u043e\u0440\u043d\u043e \u043d\u0435 \u043f\u0435\u0440\u0435\u043a\u043b\u044e\u0447\u0430\u043b."


def control(tab,action,path,*,current_only=False,start_if_needed=False):
    if _direct_mode():
        from . import browser_extension_media as media
        expected=episode("https://www.supernatural-spn.com"+path)
        if not expected or not expected[0] or episode(tab.get("url",""))!=expected:
            return apps.Problem("Не подтверждена конкретная серия. Откройте нужную серию в активной вкладке и повторите команду.")
        try:
            from . import browser_bridge,task_cancel
            generation=task_cancel.generation()
            with browser_bridge.bound_peer():
                peer=browser_bridge.observation_epoch()
                def stopped():
                    guard=_DIRECT_GUARD.get()
                    return (not task_cancel.admitted() or not task_cancel.current(generation)
                            or not _actual_direct_mode() or peer is None or browser_bridge.observation_epoch()!=peer
                            or (guard is not None and guard()))
                if stopped():raise _DirectScopeStopped("Direct player admission changed")
                if start_if_needed is True and action=="fullscreen":
                    # Only the explicitly named open+fullscreen alias can start
                    # an unopened verified player. Generic fullscreen doesn't play.
                    current=_direct_current(tab)
                    _,_,state=media.probe(current,allow_embedded_start=True)
                    if stopped():raise _DirectScopeStopped("Direct player admission changed")
                    if state is None:
                        media.control(_direct_current(tab),"start",cancel_check=stopped)
                        if stopped():raise _DirectScopeStopped("Direct player admission changed")
                if action=="start" and _PREFERENCE_START.get() is True and task_cancel.owned(generation):
                    return _preferred_start(media,tab,stopped,generation,peer)
                return media.control(_direct_current(tab),action,cancel_check=stopped)
        except _DirectScopeStopped:raise
        except media.MediaUnavailable as exc:
            if action in ("fullscreen","fullscreen_off") and str(exc)==media._UNKNOWN:
                return apps.Problem("Плеер не подтвердил смену режима экрана. Браузер может требовать ручного нажатия. Проверьте режим и при необходимости нажмите кнопку на самом видео. Повторно команду не отправлял.")
            return apps.Problem(str(exc))
        except (RuntimeError,OSError,ValueError):
            return apps.Problem("Не удалось подтвердить активную серию или прямое подключение. Проверьте выбранную вкладку и расширение JARVIS; автоматически не повторяю.")
    hwnd=tab["hwnd"]
    expected="https://www.supernatural-spn.com"+path
    target=episode(expected)
    token=tab.get("tab_token")
    if not target or not target[0] or not token:
        return apps.Problem("Не удалось определить вкладку с нужной серией.")
    browser._native_target(tab,activate=not current_only,check_url=True)
    def full():
        return fullscreen(tab,expected,current_only=True) if current_only else fullscreen(tab,expected)
    if action=="fullscreen_off":
        return True if fullscreen(tab,expected,current_only=current_only,desired=False) else apps.Problem("Не удалось подтвердить выход из полноэкранного режима.")
    if isinstance(action,tuple):
        op,value=action
        status=browser.access(hwnd,"spn-"+op,expected,value,token,timeout=6)
        if status=="ok":return True
        if status=="unsupported":return apps.Problem("Этот элемент управления плеером недоступен или не подтверждён. Действие не выполнено.")
        return apps.Problem("Плеер не подтвердил результат; действие могло выполниться. Проверьте плеер перед повтором.")
    if action=="fullscreen":
        return True if full() else apps.Problem("Кнопка полного экрана недоступна или результат не подтверждён.")
    deadline=time.monotonic()+(25 if action=="start" else 6 if type(action) is int else 4)
    first=True
    while time.monotonic()<deadline:
        # The initial exact foreground token+URL was just verified above;
        # BrowserAccess independently checks both before any player mutation.
        # A retry (only explicit not-ready) must re-read and pin the target again.
        if not first:
            actual=browser._native_tab(hwnd)
            if (actual.get("tab_token")!=token or episode(actual.get("url",""))!=target
                    or (current_only and actual.get("url","")!=tab.get("url",""))):
                return apps.Problem("\u0412\u043a\u043b\u0430\u0434\u043a\u0430 \u0441 \u0441\u0435\u0440\u0438\u0435\u0439 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0430\u0441\u044c \u0438\u043b\u0438 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0430; \u043a\u043e\u043c\u0430\u043d\u0434\u0430 \u043e\u0442\u043c\u0435\u043d\u0435\u043d\u0430.")
            browser._native_target(actual,check_url=True)
        first=False
        status=browser.access(hwnd,str(action),expected,token,timeout=min(6 if type(action) is int else 4,deadline-time.monotonic()))
        if status=="ok":
            if action=="start" and not full():
                return "Серия открыта. Кнопка полного экрана пока недоступна."
            return True
        if status=="unsupported":
            return apps.Problem("Плеер не предоставил подтверждённый регулятор перемотки. Действие не выполнено.")
        if status=="sent":
            return apps.Problem("Команда передана, но результат не подтверждён. Проверьте плеер.")
        if action!="start":break
        # Only the new helper's explicit pre-mutation attestation permits a
        # retry. Empty/unknown/legacy results may have already changed playback.
        if status!="not-ready":
            return apps.Problem("Не удалось подтвердить запуск серии. Действие могло выполниться; проверьте плеер перед повтором.")
        time.sleep(.35)
    return apps.Problem("Не вижу нужную кнопку плеера. Проверьте, загрузилась ли серия, и повторите команду.")


def _bring_series_forward(tab):
    """Return a truthful partial failure; never re-open or re-focus on error."""
    from . import browser_extension_adapter as ext
    try:
        _check_direct()
        result=ext.focus_spn_window(tab)
        _check_direct()
        if result is True:return None
    except _DirectScopeStopped:raise
    except (RuntimeError,OSError,ValueError):
        pass
    return apps.Problem("Вкладка сериала была открыта, но браузер не подтвердил вывод окна на передний план. Проверьте окно вручную; переход не повторяю. Команду запуска плеера не отправлял.")



def _execute_audio(alias,cancel):
    """Only the active attested SPN episode. No remembered or native fallback."""
    from . import browser_bridge,task_cancel
    if not _actual_direct_mode():
        return apps.Problem("Для смены озвучки нужно подключённое расширение JARVIS.")
    generation=task_cancel.generation()
    try:
        with browser_bridge.bound_peer():
            peer=browser_bridge.observation_epoch()
            def stopped():
                return (not task_cancel.owned(generation) or peer is None or not _actual_direct_mode()
                        or browser_bridge.observation_epoch()!=peer or cancel())
            marker=_DIRECT_GUARD.set(stopped)
            try:
                _check_direct()
                tab=_direct_current()
                pos=episode(tab.get("url","")) if tab else None
                if (not tab or tab.get("extension") is not True or tab.get("active") is not True
                        or not pos or not pos[0] or browser_bridge.spn_page_identity(tab.get("url"))!=pos):
                    return apps.Problem("Выберите активную вкладку с серией Сверхъестественного. Озвучку не менял.")
                result=control(tab,("audio-track",alias.value),urlsplit(tab["url"]).path,current_only=True)
                _check_direct()
                return result
            finally:_DIRECT_GUARD.reset(marker)
    except _DirectScopeStopped:
        return apps.Problem("Команда остановлена; проверьте озвучку в плеере. Повторно ничего не отправлял.")
    except (RuntimeError,OSError,ValueError):
        return apps.Problem("Активная серия не подтверждена; проверьте вкладку и расширение. Повторно не отправлял.")


def _execute_audio_preference(alias,cancel):
    from . import task_cancel,spn_audio_preference as pref
    generation=task_cancel.generation()
    if not task_cancel.owned(generation) or cancel():
        return apps.Problem("\u041a\u043e\u043c\u0430\u043d\u0434\u0430 \u043e\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d\u0430. \u041f\u0440\u0435\u0434\u043f\u043e\u0447\u0442\u0435\u043d\u0438\u0435 \u043d\u0435 \u0438\u0437\u043c\u0435\u043d\u0435\u043d\u043e.")
    if alias.operation=="invalid":
        return apps.Problem("\u041d\u0430\u0437\u043e\u0432\u0438\u0442\u0435 \u043e\u0434\u043d\u0443 \u0442\u043e\u0447\u043d\u0443\u044e \u043e\u0437\u0432\u0443\u0447\u043a\u0443 \u0431\u0435\u0437 \u0434\u0440\u0443\u0433\u0438\u0445 \u043a\u043e\u043c\u0430\u043d\u0434. \u041f\u0440\u0435\u0434\u043f\u043e\u0447\u0442\u0435\u043d\u0438\u0435 \u043d\u0435 \u0438\u0437\u043c\u0435\u043d\u0435\u043d\u043e.")
    if alias.operation=="reset":
        status=pref.write(None,generation=generation,stopped=lambda:cancel() or not task_cancel.owned(generation))
        if status=="stored" and (cancel() or not task_cancel.owned(generation)):
            return "\u041f\u0440\u0435\u0434\u043f\u043e\u0447\u0442\u0435\u043d\u0438\u0435 \u0441\u0431\u0440\u043e\u0448\u0435\u043d\u043e \u0434\u043e \u043e\u0441\u0442\u0430\u043d\u043e\u0432\u043a\u0438."
        if status=="stored":return "\u041f\u0440\u0435\u0434\u043f\u043e\u0447\u0438\u0442\u0430\u0435\u043c\u0430\u044f \u043e\u0437\u0432\u0443\u0447\u043a\u0430 \u0441\u0431\u0440\u043e\u0448\u0435\u043d\u0430. \u0422\u0435\u043a\u0443\u0449\u0438\u0439 \u043f\u043b\u0435\u0435\u0440 \u043d\u0435 \u043c\u0435\u043d\u044f\u043b."
        return apps.Problem("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u0431\u0440\u043e\u0441\u0438\u0442\u044c \u043f\u0440\u0435\u0434\u043f\u043e\u0447\u0442\u0435\u043d\u0438\u0435. \u0422\u0435\u043a\u0443\u0449\u0438\u0439 \u043f\u043b\u0435\u0435\u0440 \u043d\u0435 \u043c\u0435\u043d\u044f\u043b.")
    if alias.operation!="save" or not pref.valid_label(alias.label):
        return apps.Problem("\u041d\u0435\u043a\u043e\u0440\u0440\u0435\u043a\u0442\u043d\u0430\u044f \u043e\u0437\u0432\u0443\u0447\u043a\u0430. \u041f\u0440\u0435\u0434\u043f\u043e\u0447\u0442\u0435\u043d\u0438\u0435 \u043d\u0435 \u0438\u0437\u043c\u0435\u043d\u0435\u043d\u043e.")
    from . import browser_bridge,browser_extension_media as media
    if not _actual_direct_mode() or not callable(getattr(media,"control_with_receipt",None)):
        return apps.Problem("\u0414\u043b\u044f \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u0438\u044f \u043e\u0437\u0432\u0443\u0447\u043a\u0438 \u043d\u0443\u0436\u0435\u043d \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d\u043d\u044b\u0439 \u043f\u043b\u0435\u0435\u0440 \u0438 \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0435 JARVIS.")
    try:
        with browser_bridge.bound_peer():
            peer=browser_bridge.observation_epoch()
            def stopped():
                return (not task_cancel.owned(generation) or peer is None or not _actual_direct_mode()
                        or browser_bridge.observation_epoch()!=peer or cancel())
            marker=_DIRECT_GUARD.set(stopped)
            try:
                _check_direct();tab=_direct_current();pos=episode(tab.get("url","")) if tab else None
                if (not tab or tab.get("extension") is not True or tab.get("active") is not True
                        or not pos or not pos[0] or browser_bridge.spn_page_identity(tab.get("url"))!=pos):
                    return apps.Problem("\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0430\u043a\u0442\u0438\u0432\u043d\u0443\u044e \u0432\u043a\u043b\u0430\u0434\u043a\u0443 \u0441 \u0441\u0435\u0440\u0438\u0435\u0439. \u041f\u0440\u0435\u0434\u043f\u043e\u0447\u0442\u0435\u043d\u0438\u0435 \u043d\u0435 \u0438\u0437\u043c\u0435\u043d\u0435\u043d\u043e.")
                _,receipt=media.control_with_receipt(tab,("audio-track","name:"+alias.label),cancel_check=stopped)
                _check_direct();current=_direct_current(tab);_check_direct()
                if not _confirmed_audio_receipt(media,receipt,label=alias.label,tab=current,generation=generation,peer=peer):
                    return apps.Problem("\u0412\u044b\u0431\u043e\u0440 \u043e\u0437\u0432\u0443\u0447\u043a\u0438 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d. \u041f\u0440\u0435\u0434\u043f\u043e\u0447\u0442\u0435\u043d\u0438\u0435 \u043d\u0435 \u0438\u0437\u043c\u0435\u043d\u0435\u043d\u043e.")
                status=pref.write(receipt.audio_label,generation=generation,stopped=stopped)
                if status=="stored" and stopped():
                    return "\u041f\u0440\u0435\u0434\u043f\u043e\u0447\u0442\u0435\u043d\u0438\u0435 \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u043e \u0434\u043e \u043e\u0441\u0442\u0430\u043d\u043e\u0432\u043a\u0438."
                if status=="stored":
                    return "\u041e\u0437\u0432\u0443\u0447\u043a\u0430 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0430 \u0438 \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u0430 \u043a\u0430\u043a \u043f\u0440\u0435\u0434\u043f\u043e\u0447\u0442\u0438\u0442\u0435\u043b\u044c\u043d\u0430\u044f."
                return apps.Problem("\u041e\u0437\u0432\u0443\u0447\u043a\u0430 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0430, \u043d\u043e \u043f\u0440\u0435\u0434\u043f\u043e\u0447\u0442\u0435\u043d\u0438\u0435 \u043d\u0435 \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u043e.")
            finally:_DIRECT_GUARD.reset(marker)
    except _DirectScopeStopped:
        return apps.Problem("\u041a\u043e\u043c\u0430\u043d\u0434\u0430 \u043e\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d\u0430. \u041f\u0440\u0435\u0434\u043f\u043e\u0447\u0442\u0435\u043d\u0438\u0435 \u043d\u0435 \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u043e; \u043f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u043f\u043b\u0435\u0435\u0440.")
    except (media.MediaUnavailable,RuntimeError,OSError,ValueError):
        return apps.Problem("\u041e\u0437\u0432\u0443\u0447\u043a\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0430. \u041f\u0440\u0435\u0434\u043f\u043e\u0447\u0442\u0435\u043d\u0438\u0435 \u043d\u0435 \u0438\u0437\u043c\u0435\u043d\u0435\u043d\u043e; \u043f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0442\u0435\u043a\u0443\u0449\u0438\u0439 \u043f\u043b\u0435\u0435\u0440.")


def _execute_resume_saved(cancel):
    """Dedicated visible resume action: no play/restart/native fallback."""
    from . import browser_bridge,task_cancel
    if not _actual_direct_mode():
        return apps.Problem("\u0414\u043b\u044f \u043f\u0440\u043e\u0434\u043e\u043b\u0436\u0435\u043d\u0438\u044f \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440\u0430 \u043f\u043e\u0434\u043a\u043b\u044e\u0447\u0438\u0442\u0435 \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0435 JARVIS.")
    generation=task_cancel.generation()
    try:
        with browser_bridge.bound_peer():
            peer=browser_bridge.observation_epoch()
            def stopped():
                return (not task_cancel.owned(generation) or peer is None or not _actual_direct_mode()
                        or browser_bridge.observation_epoch()!=peer or cancel())
            marker=_DIRECT_GUARD.set(stopped)
            try:
                _check_direct();tab=_direct_current()
                pos=browser_bridge.spn_page_identity(tab.get("url","")) if isinstance(tab,dict) else None
                if (not tab or tab.get("extension") is not True or tab.get("active") is not True
                        or not pos or not pos[0] or episode(tab.get("url",""))!=pos):
                    return apps.Problem("\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0430\u043a\u0442\u0438\u0432\u043d\u0443\u044e \u0432\u043a\u043b\u0430\u0434\u043a\u0443 \u0441 \u0441\u0435\u0440\u0438\u0435\u0439. \u041f\u0440\u043e\u0441\u043c\u043e\u0442\u0440 \u043d\u0435 \u0437\u0430\u043f\u0443\u0441\u043a\u0430\u043b.")
                result=control(tab,"resume-saved",urlsplit(tab["url"]).path,current_only=True)
                _check_direct()
                return result
            finally:_DIRECT_GUARD.reset(marker)
    except _DirectScopeStopped:
        return apps.Problem("\u041a\u043e\u043c\u0430\u043d\u0434\u0430 \u043e\u0441\u0442\u0430\u043d\u043e\u0432\u043b\u0435\u043d\u0430. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u043f\u043b\u0435\u0435\u0440; \u043f\u043e\u0432\u0442\u043e\u0440\u043d\u043e \u043d\u0435 \u0437\u0430\u043f\u0443\u0441\u043a\u0430\u043b.")
    except (RuntimeError,OSError,ValueError):
        return apps.Problem("\u041f\u0440\u043e\u0434\u043e\u043b\u0436\u0435\u043d\u0438\u0435 \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0442\u0435\u043a\u0443\u0449\u0438\u0439 \u043f\u043b\u0435\u0435\u0440.")


def _execute_episode_index(cancel):
    """Open the existing season's visible episode list, not a new tab."""
    import threading
    from . import browser_bridge,task_cancel
    from . import browser_extension_adapter as ext
    if not _actual_direct_mode():
        return apps.Problem("Для списка серий нужно подключенное расширение JARVIS.")
    generation=task_cancel.generation()
    if not task_cancel.owned(generation) or cancel():
        return apps.Problem("Команда остановлена. Ничего не открывал.")
    local=threading.Event()
    try:
        with browser_bridge.bound_peer(),task_cancel.bind(local,generation):
            peer=browser_bridge.observation_epoch()
            def stopped():
                return (local.is_set() or not task_cancel.owned(generation) or peer is None or not _actual_direct_mode()
                        or browser_bridge.observation_epoch()!=peer or cancel())
            marker=_DIRECT_GUARD.set(stopped)
            try:
                _check_direct()
                tab=_direct_current()
                pos=browser_bridge.spn_page_identity(tab.get("url")) if isinstance(tab,dict) else None
                if (not isinstance(tab,dict) or tab.get("extension") is not True
                        or tab.get("active") is not True or pos is None):
                    return apps.Problem("Выбери активную вкладку «Сверхъестественное». Ничего не открывал.")
                if pos==(0,0):
                    return "Общий список серий уже открыт."
                target=ext.pin(tab)
                def before_send():
                    if stopped():
                        local.set()
                        raise browser_bridge.BridgeError("Episode list cancelled")
                before_send()
                result=browser_bridge.request("spnEpisodeList",timeout=8,before_send=before_send,cancelled=local,**target)
                _check_direct()
                if type(result) is not dict or set(result)!={"status"}:
                    return apps.Problem("Список серий не подтвержден; проверь текущую вкладку.")
                if result["status"] in ("opened","already_open"):
                    return "Список серий текущего сезона открыт в этой вкладке."
                if result["status"]=="manual_required":
                    return apps.Problem("Сайт требует ручной проверки. Список серий не открывал.")
                if result["status"]=="unavailable":
                    return apps.Problem("Не нашел однозначную видимую кнопку списка серий текущего сезона; новую вкладку не открывал.")
                return apps.Problem("Не удалось подтвердить открытие списка серий; проверь текущую вкладку. Повтора не будет.")
            finally:_DIRECT_GUARD.reset(marker)
    except _DirectScopeStopped:
        return apps.Problem("Команда остановлена; проверь вкладку. Повтора не будет.")
    except (RuntimeError,OSError,ValueError):
        return apps.Problem("Не удалось подтвердить список серий в текущей вкладке. Повтора не будет.")


def _execute_context_media(alias,cancel,*,series_only=False):
    """Route exact generic media commands to the verified ACTIVE video only."""
    from . import browser_bridge,task_cancel,browser_extension_media as media,youtube
    if alias.action=="invalid":return apps.Problem("\u041f\u0435\u0440\u0435\u043c\u043e\u0442\u043a\u0430 \u0434\u043e\u043b\u0436\u043d\u0430 \u0431\u044b\u0442\u044c \u043e\u0442 1 \u0434\u043e 600 \u0441\u0435\u043a\u0443\u043d\u0434. \u041d\u0438\u0447\u0435\u0433\u043e \u043d\u0435 \u043c\u0435\u043d\u044f\u043b.")
    if not _actual_direct_mode():
        return apps.Problem("Для управления текущим видео подключи расширение JARVIS. YouTube автоматически не открываю.")
    generation=task_cancel.generation()
    try:
        with browser_bridge.bound_peer():
            peer=browser_bridge.observation_epoch()
            def stopped():
                return (not task_cancel.owned(generation) or peer is None or not _actual_direct_mode()
                        or browser_bridge.observation_epoch()!=peer or cancel())
            marker=_DIRECT_GUARD.set(stopped)
            try:
                _check_direct()
                tab=_direct_current()
                if (not isinstance(tab,dict) or tab.get("extension") is not True
                        or tab.get("active") is not True or not isinstance(tab.get("url"),str)):
                    return apps.Problem("Не подтверждён текущий видеоплеер. Выбери нужную вкладку; другой сайт не открываю.")
                pos=browser_bridge.spn_page_identity(tab["url"])
                if pos is not None and pos[0]:
                    # Existing embedded start includes a confirmed Watch button.
                    # Fullscreen may start only on the explicit open-and-full request.
                    action=(alias.action if type(alias.action) is int else {"play":"start","pause":"pause","fullscreen":"fullscreen","start_fullscreen":"fullscreen","exitFullscreen":"fullscreen_off"}.get(alias.action))
                    if action is None:return apps.Problem("\u041d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u0435 \u0441 \u043f\u043b\u0435\u0435\u0440\u043e\u043c.")
                    pref_marker=_PREFERENCE_START.set(alias.action=="play" and (series_only or bool(re.match(r"^(?:\u0432\u043a\u043b\u044e\u0447\u0438|\u0432\u043a\u043b\u044e\u0447\u0438\u0442\u044c|\u0437\u0430\u043f\u0443\u0441\u0442\u0438|\u0437\u0430\u043f\u0443\u0441\u0442\u0438\u0442\u044c|\u0432\u043e\u0441\u043f\u0440\u043e\u0438\u0437\u0432\u0435\u0434\u0438|\u0432\u043e\u0441\u043f\u0440\u043e\u0438\u0437\u0432\u0435\u0441\u0442\u0438) ",alias.normalized))))
                    try:
                        result=control(tab,action,urlsplit(tab["url"]).path,current_only=True,start_if_needed=alias.action=="start_fullscreen")
                    finally:_PREFERENCE_START.reset(pref_marker)
                    _check_direct()
                    return result
                if pos is not None: # SPN index, not a video
                    return apps.Problem("Сначала выбери конкретную серию «Сверхъестественного». YouTube не открываю.")
                # A series-specific literal never acts on YouTube or another site.
                if series_only:return apps.Problem("\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435 \u0430\u043a\u0442\u0438\u0432\u043d\u0443\u044e \u0432\u043a\u043b\u0430\u0434\u043a\u0443 \u0441 \u0441\u0435\u0440\u0438\u0435\u0439. \u041d\u0438\u0447\u0435\u0433\u043e \u043d\u0435 \u043c\u0435\u043d\u044f\u043b.")
                # A verified watch URL, not a YouTube homepage/search or another site.
                if youtube._video_id(tab["url"]) is not None:
                    operation={"play":"play","pause":"pause","fullscreen":"fullscreen","start_fullscreen":"fullscreen","exitFullscreen":"fullscreen_off"}.get(alias.action)
                    if operation is None:return apps.Problem("\u0414\u0435\u0439\u0441\u0442\u0432\u0438\u0435 \u043f\u043b\u0435\u0435\u0440\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e.")
                    result=media.control(_direct_current(tab),operation,cancel_check=stopped)
                    _check_direct()
                    return result
                return apps.Problem("Выбери вкладку с конкретным видео или серией. Другой сайт не открываю.")
            finally:_DIRECT_GUARD.reset(marker)
    except _DirectScopeStopped:
        return apps.Problem("Команда остановлена. Проверь плеер; повтор автоматически не выполняю.")
    except media.MediaUnavailable as exc:
        return apps.Problem(str(exc))
    except (RuntimeError,OSError,ValueError):
        return apps.Problem("Не удалось подтвердить текущий плеер. Проверь расширение и вкладку. Другой сайт не открываю.")


def handle(t, near, *, episode_authorized=False, episode_cancel=None):
    from . import spn_direct_episode
    alias=spn_direct_episode.parse(t)
    if alias is not None:
        # New exact aliases are admitted only by the literal host route;
        # never from a macro/model, fuzzy lookup or indirect command handler.
        if episode_authorized is not True or not callable(episode_cancel):
            return apps.Problem(spn_direct_episode.REFUSED)
        if episode_cancel():return apps.Problem(spn_direct_episode.REFUSED)
        if isinstance(alias,spn_direct_episode.EpisodeAlias) and alias.normalized in spn_direct_episode._FAST_STEP:
            from . import task_cancel
            if not task_cancel.owned(task_cancel.generation()):return apps.Problem(spn_direct_episode.REFUSED)
        if isinstance(alias,spn_direct_episode.AudioPreferenceAlias):return _execute_audio_preference(alias,episode_cancel)
        if isinstance(alias,spn_direct_episode.AudioAlias):return _execute_audio(alias,episode_cancel)
        if isinstance(alias,spn_direct_episode.EpisodeIndexAlias):return _execute_episode_index(episode_cancel)
        if isinstance(alias,spn_direct_episode.ResumeAlias):return _execute_resume_saved(episode_cancel)
        if isinstance(alias,spn_direct_episode.SeriesMediaAlias):return _execute_context_media(alias,episode_cancel,series_only=True)
        if isinstance(alias,spn_direct_episode.ContextMediaAlias):return _execute_context_media(alias,episode_cancel)
        if not _actual_direct_mode():return apps.Problem(spn_direct_episode.DIRECT_REQUIRED)
        t=alias.canonical
    scope=re.search(r" (?:в (?:уже )?открытом браузере|в текущем браузере|(?:в|на) (?:уже )?открытой вкладке|(?:в|на) текущей вкладке)$",t)
    existing_browser_only=bool(scope and "браузере" in scope.group(0))
    existing_tab_only=bool(scope and not existing_browser_only)
    if scope:t=t[:scope.start()]
    named = bool(NAME.search(t))
    words = ' '.join(NAME.sub('',t).replace('ё','е').split())
    if named:words=' '.join(re.sub(r"\bсериал(?:а|е|ом)?\b", "", words).split())
    if named and re.match(r"\b\u043d\u0435\b",words):
        return apps.Problem("\u041d\u0430\u0437\u0432\u0430\u043d\u043d\u043e\u0435 \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u0435 \u0441 \u0441\u0435\u0440\u0438\u0430\u043b\u043e\u043c \u043d\u0435 \u0432\u044b\u043f\u043e\u043b\u043d\u044f\u044e.")

    delta = 0
    action = None
    scoped_player=named or existing_browser_only or existing_tab_only or bool(re.search(r"\b(?:плеер|видео|серия|серию)\b",words))
    if t in ("на весь экран","выйди из полного экрана") and scope is None and _actual_direct_mode():
        action="fullscreen" if t=="на весь экран" else "fullscreen_off"
    elif scoped_player and re.fullmatch(r"(?:выйди|выведи|выйти) из (?:полного экрана|полноэкранного режима)|(?:выключи|отключи|закрой) (?:полный экран|полноэкранный режим)|обычный экран",words):
        action="fullscreen_off"
    elif scoped_player and re.fullmatch(r"(?:переключи|переключить) (?:полный экран|полноэкранный режим)",words):
        action=("fullscreen-toggle","")
    elif scoped_player and re.fullmatch(r"(?:разверни|раскрой|включи|сделай|открой)(?: (?:серию|видео|плеер))? (?:(?:на|во) весь экран|в полный экран|полный экран|полноэкранный режим)",words):
        action="fullscreen"
    elif scoped_player and re.fullmatch(r"(?:переключи (?:паузу|воспроизведение)|пауза или продолжение)",words):
        action=("play-toggle","")
    elif scoped_player and re.fullmatch(r"(?:начни|начать|включи|запусти|перезапусти)(?: (?:серию|видео))? (?:сначала|с начала)|перезапусти серию|(?:перемотай|вернись) в начало|в начало|с начала|сначала",words):
        action=("restart","")
    elif scoped_player and re.fullmatch(r"(?:выключи|отключи|убери) звук|без звука",words):action=("mute","")
    elif scoped_player and re.fullmatch(r"(?:включи|верни|восстанови) звук",words):action=("unmute","")
    elif scoped_player and re.fullmatch(r"(?:громче|прибавь звук|увеличь громкость|прибавь громкость)(?: (?:видео|плеера))?",words):action=("volume-up","")
    elif scoped_player and re.fullmatch(r"(?:тише|убавь звук|уменьши громкость|убавь громкость)(?: (?:видео|плеера))?",words):action=("volume-down","")
    elif scoped_player and (v:=re.fullmatch(r"(?:установи |сделай |поставь )?громкость(?: (?:видео|плеера))? (?:на )?(\d{1,3})(?: ?%| процент(?:а|ов)?)?",words)):
        if not 0<=int(v[1])<=100:return apps.Problem("Громкость плеера должна быть от 0 до 100 процентов.")
        action=("volume-set",str(int(v[1])/100))
    elif scoped_player and re.fullmatch(r"(?:обычная|нормальная) скорость(?: воспроизведения)?",words):action=("speed-set","1")
    elif scoped_player and re.fullmatch(r"(?:ускорь|увеличь скорость(?: воспроизведения)?|быстрее)",words):action=("speed-up","")
    elif scoped_player and re.fullmatch(r"(?:замедли|уменьши скорость(?: воспроизведения)?|медленнее)",words):action=("speed-down","")
    elif scoped_player and (v:=re.fullmatch(r"(?:установи |сделай |поставь )?скорость(?: воспроизведения)? (?:на )?(\d+(?:[.,]\d+)?|полтора|два)(?: ?[xх]| раза?)?",words)):
        speed={"полтора":1.5,"два":2.0}.get(v[1]);speed=float(v[1].replace(",",".")) if speed is None else speed
        if not .25<=speed<=4:return apps.Problem("Скорость должна быть от 0,25 до 4.")
        action=("speed-set",str(speed))
    elif scoped_player and re.fullmatch(r"(?:включи|покажи) субтитры",words):action=("captions-on","")
    elif scoped_player and re.fullmatch(r"(?:выключи|отключи|скрой) субтитры",words):action=("captions-off","")
    elif scoped_player and re.fullmatch(r"(?:переключи )?субтитры",words):action=("captions-toggle","")
    elif re.fullmatch(r"(?:(?:включи|открой|запусти|переключи(?:сь)? на|перейди на) )?(?:следующ|предыдущ|прошл)\w* сери[яю]",words):
        delta = 1 if "следующ" in words else -1
    elif re.fullmatch(r"пауза|(?:поставь|ставь)(?: (?:серию|видео|сериал|его))? на паузу|останови (?:серию|сериал|видео)",words):
        action = "pause"
    elif re.fullmatch(r"(?:продолжи|возобнови|продолжай)(?: серию| просмотр| воспроизведение| сериал| видео)?|сними с паузы",words):
        action = "play"
    elif re.fullmatch(r"включи серию|(?:разверни|включи)(?: серию| видео)? (?:на весь экран|в полный экран|полноэкранный режим)|полный экран",words):
        action = "start" if words=="\u0432\u043a\u043b\u044e\u0447\u0438 \u0441\u0435\u0440\u0438\u044e" else "fullscreen"
    elif m := re.fullmatch(r"(?:(перемотай|отмотай|промотай|прокрути|перейди)(?: серию| видео)? )?(?:(вперед|назад) )?(?:на )?(\d{1,4}|одну|один|две|два|три|четыре|пять|десять|пятнадцать|двадцать|тридцать|шестьдесят) (секунд(?:а|ы|у)?|минут(?:а|ы|у)?)(?: (назад|вперед))?",words):
        numbers={"одну":1,"один":1,"две":2,"два":2,"три":3,"четыре":4,"пять":5,"десять":10,"пятнадцать":15,"двадцать":20,"тридцать":30,"шестьдесят":60}
        amount=int(m[3]) if m[3].isdigit() else numbers[m[3]]
        amount*=60 if m[4].startswith("минут") else 1
        if not 1<=amount<=600:return apps.Problem("Перемотка поддерживает от 1 до 600 секунд (10 минут) за команду.")
        if m[2] and m[5] and m[2]!=m[5]:return apps.Problem("Уточните направление перемотки.")
        action=amount*(-1 if (m[2] or m[5])=="назад" or (not (m[2] or m[5]) and m[1]=="отмотай") else 1)
    elif not (named or re.search(r"\bсери[яюи]\b",words)):
        return None
    # Opening a named series keeps playback unchanged. A separately explicit
    # "turn on" command for an already-open tab/browser starts the player.
    if named and (existing_browser_only or existing_tab_only) and words in ("\u0432\u043a\u043b\u044e\u0447\u0438", "\u0432\u043a\u043b\u044e\u0447\u0438 \u0441\u0435\u0440\u0438\u0430\u043b"):
        action="start"
    if not action and not delta and re.match(r"напиши|найди|загугли|отправь|расскажи|запомни|закрой|удали",words):
        return None
    s,e = near(words,r"сезон\w*"), near(words,r"сери[яюи]")
    if not named and not (action or delta or e): return None
    if named and not action and not delta and not (s or e) and not re.search(r"\b(?:сезон|сер[ия])",words):
        if not re.fullmatch(r"(?:открой|покажи|включи|запусти|смотри|смотреть|поставь)?",words):
            return apps.Problem("Эта команда управления сериалом пока не поддерживается. Попробуйте паузу, продолжение, перемотку, полный экран или смену серии.")
    if not named and e and not action and not delta:
        # A title before the numbers belongs to the general series search.
        prefix = re.sub(r"^(?:открой|включи|запусти|покажи|поставь)(?: мне)? ", "", words)
        if not re.match(r"(?:сезон|сери[яюи]|\d|\w+(?:ый|ий|ой|ую|ая|ья|ью)\b|двадцать )",prefix):
            return None
    if not action and not delta:
        if re.search(r"\b0+(?:-\w+)?\b",words):
            return apps.Problem("Номер сезона и серии начинаются с единицы.")
        if s and e and not step(s,e,0):
            return apps.Problem("Такой серии в этом сезоне нет.")

    if not _actual_direct_mode():
        if alias is not None:return apps.Problem(spn_direct_episode.DIRECT_REQUIRED)
        return _execute_series(words,scope,named,delta,action,s,e,existing_browser_only,existing_tab_only)
    from . import browser_bridge,task_cancel
    generation=task_cancel.generation()
    if not task_cancel.admitted():
        return apps.Problem("Команда остановлена до управления сериалом.")
    try:
        with browser_bridge.bound_peer():
            peer=browser_bridge.observation_epoch()
            def stopped():
                return (not task_cancel.admitted() or not task_cancel.current(generation)
                        or not _actual_direct_mode() or peer is None
                        or browser_bridge.observation_epoch()!=peer
                        or (alias is not None and episode_cancel()))
            marker=_DIRECT_GUARD.set(stopped)
            try:
                _check_direct()
                pref_marker=_PREFERENCE_START.set(isinstance(alias,spn_direct_episode.EpisodeAlias) and task_cancel.owned(generation)
                    and bool(re.match(r"^(?:\u0432\u043a\u043b\u044e\u0447\u0438|\u0437\u0430\u043f\u0443\u0441\u0442\u0438) ",alias.normalized)))
                try:
                    result=(_execute_series(words,scope,named,delta,action,s,e,existing_browser_only,existing_tab_only,episode_alias=alias)
                            if alias is not None else _execute_series(words,scope,named,delta,action,s,e,existing_browser_only,existing_tab_only))
                finally:_PREFERENCE_START.reset(pref_marker)
                _check_direct()
                return result
            finally:_DIRECT_GUARD.reset(marker)
    except _DirectScopeStopped:
        return apps.Problem("Команда остановлена или подключение изменилось. Ранее отправленное действие могло выполниться; проверьте браузер. Повторно ничего не отправлял.")


def _execute_series(words,scope,named,delta,action,s,e,existing_browser_only,existing_tab_only,*,episode_alias=None):
    # Bring the verified window forward only when an opening/start was
    # explicitly requested; ordinary playback actions and probes stay quiet.
    # Explicit open/play of the next/previous episode also asks for foreground.
    # Bare next/previous remains navigation-only, without stealing focus.
    focus_delta=bool(delta and re.match(r"^(?:открой|включи|запусти)(?: |$)",words))
    front_request=bool(_direct_mode() and (focus_delta or (named or s or e) and not delta)
                       and re.match(r"^(?:открой|запусти|включи|поставь|начать|начни|продолжи|смотри)(?: |$)",words))
    explicit = named or bool(delta) or bool(e) or bool(re.search(r"\b(?:сери[\u044f\u044e\u0438]|сериал\w*)\b",words))
    current_only=bool(episode_alias is not None and episode_alias.active_only) or bool(existing_tab_only and "текущей" in scope.group(0))
    current_browser_only=bool(existing_browser_only and "текущем" in scope.group(0))
    foreground_only=current_only or current_browser_only
    if _direct_mode():
        tab=_direct_current()
    elif foreground_only:
        # Current means foreground, never a cached or sole background window.
        user=browser.configure_user32()
        hwnd=user.GetForegroundWindow()
        tab=browser._native_tab(hwnd) if hwnd and browser._personal(hwnd) else None
        if (not tab or tab.get("hwnd")!=hwnd or not tab.get("tab_token") or user.GetForegroundWindow()!=hwnd):
            return apps.Problem("Не удалось подтвердить текущую вкладку браузера.")
    else:
        tab=personal_tab(False)
    pos=episode(tab.get("url","")) if tab else None
    if (not named and scope is None and words in ("на весь экран","выйди из полного экрана")
            and action in ("fullscreen","fullscreen_off")):
        # Never use saved position, background discovery, browser fullscreen or legacy keys.
        from . import browser_bridge
        if (not _direct_mode() or not pos or not _valid_position(pos) or not pos[0]
                or tab.get("extension") is not True or tab.get("active") is not True
                or browser_bridge.spn_page_identity(tab.get("url"))!=pos):
            return apps.Problem("Выберите активную вкладку с серией. Режим экрана не менял.")
    if episode_alias is not None and pos:
        from . import browser_bridge
        if (browser_bridge.spn_page_identity(tab.get("url"))!=pos or not _valid_position(pos)
                or tab.get("extension") is not True or tab.get("active") is not True):
            return apps.Problem("Адрес активного эпизода не содержит допустимого сезона и номера серии. Ничего не менял.")
    # The exact start command should surface an already-active, verified
    # episode. Do not extend foreground permission to a found background tab.
    # The named fullscreen alias is an explicit foreground request, never a
    # browser-wide fullscreen fallback. Focus only the verified episode.
    if episode_alias is not None and action=="fullscreen":
        front_request=True
    if _direct_mode() and action=="start" and words=="включи серию" and pos and pos[0]:
        front_request=True
    if current_only and explicit and (not pos or ((action or delta) and not pos[0])):
        return apps.Problem("В текущей вкладке нет нужной страницы сериала. Выберите вкладку с серией.")
    if action and not explicit and not (pos and pos[0]):
        # Unqualified media commands belong to active media (e.g. YouTube),
        # never a remembered series on an unrelated background tab.
        return None
    if not current_only and (explicit or existing_browser_only or existing_tab_only) and (not pos or ((action or delta) and not pos[0])):
        if episode_alias is not None:
            existing=find_series(tab,require_episode=True,window_only=current_browser_only,validated_episode=True)
        else:
            existing=(find_series(tab,require_episode=bool(action or delta),window_only=True)
                      if current_browser_only else find_series(tab,require_episode=bool(action or delta)))
        if existing:
            tab=existing
            pos=episode(tab.get("url",""))
    if episode_alias is not None:
        from . import browser_bridge
        if (not pos or not pos[0] or not _valid_position(pos) or not tab
                or tab.get("extension") is not True or tab.get("active") is not True
                or browser_bridge.spn_page_identity(tab.get("url"))!=pos):
            return apps.Problem("Не подтверждён активный эпизод Сверхъестественного. Выберите нужную вкладку; ничего не менял.")
    saved=None if episode_alias is not None else recalled()
    if existing_browser_only and not tab:
        return apps.Problem("Не удалось однозначно определить уже открытый браузер. Выберите окно; новый браузер не запускался.")
    if (existing_tab_only or (existing_browser_only and not named)) and not pos:
        return apps.Problem("Не найдена открытая вкладка с сериалом. Новая вкладка не открывалась.")
    # A named explicit play verb refers to the already verified open episode.
    # Plain "open" retains navigation-only behavior; no guessed episode.
    if (_direct_mode() and named and not (action or delta or s or e)
            and pos and pos[0] and words in ("включи", "запусти", "поставь")):
        action="start"
    if action or delta:
        if not pos or not pos[0]:
            if action=="play" and named and not (existing_browser_only or existing_tab_only) and saved and saved[0]:
                # Explicit named resume may reopen its saved position; never
                # use memory as a current pause/seek/next target.
                tab=navigate(tab,address(*saved))
                if front_request:
                    partial=_bring_series_forward(tab)
                    if partial is not None:return partial
                result=control(tab,"start",urlsplit(tab["url"]).path)
                if result and not isinstance(result,apps.Problem) and _volatile_position is not None:
                    remember(saved)
                return result
            if explicit:
                return apps.Problem("Не вижу открытую серию. Назовите сезон и серию или выберите вкладку в браузере.")
            return None
        if action:
            if front_request and (action in ("play","start") or (episode_alias is not None and action=="fullscreen")):
                partial=_bring_series_forward(tab)
                if partial is not None:return partial
            if episode_alias is not None and action=="fullscreen":
                result=control(tab,action,urlsplit(tab["url"]).path,current_only=foreground_only,start_if_needed=True)
            else:
                result=(control(tab,action,urlsplit(tab["url"]).path,current_only=True)
                        if foreground_only else control(tab,action,urlsplit(tab["url"]).path))
            if result and not isinstance(result,apps.Problem) and (pos!=saved or _volatile_position is not None):remember(pos)
            return result
        target=step(*pos,delta)
        if not target:
            return apps.Problem("Это последняя серия." if delta>0 else "Это первая серия.")
        s,e=target
    elif not pos and not named and not saved:
        return None
    context=pos if pos and pos[0] else saved
    if not s and not e:
        if re.search(r"\b(?:сезон|сери[яюи])",words):return apps.Problem("Уточните номер сезона и серии.")
        if pos:
            if _direct_mode():_direct_current(tab)
            else:browser._native_target(tab,activate=not foreground_only,check_url=True)
            if pos[0] and (pos!=saved or _volatile_position is not None):remember(pos)
            if front_request:
                partial=_bring_series_forward(tab)
                if partial is not None:return partial
            return "Уже открытая вкладка с сериалом активирована."
        tab=(navigate(tab,BASE,foreground_only=True) if current_browser_only else navigate(tab,BASE))
        if not saved:remember((0,0))
        if front_request:
            partial=_bring_series_forward(tab)
            if partial is not None:return partial
        return True
    s=s or (context and context[0])
    if not s or not e:return apps.Problem("Назовите сезон и серию.")
    if not step(s,e,0):return apps.Problem("Такой серии в этом сезоне нет.")
    url=address(s,e)
    tab=(navigate(tab,url,current_only=True) if current_only else
         navigate(tab,url,foreground_only=True) if current_browser_only else navigate(tab,url))
    if episode_alias is not None:
        from . import browser_bridge
        if (tab.get("extension") is not True or tab.get("active") is not True
                or browser_bridge.spn_page_identity(tab.get("url"))!=(s,e)):
            return apps.Problem("Переход был запрошен, но точный адрес новой серии не подтверждён. Воспроизведение не запускал; проверьте вкладку.")
    remember((s,e))
    if front_request:
        partial=_bring_series_forward(tab)
        if partial is not None:return partial
    if _direct_mode() and not re.match(r"^(?:\u0432\u043a\u043b\u044e\u0447\u0438|\u0437\u0430\u043f\u0443\u0441\u0442\u0438)(?: |$)",words):
        return "\u0421\u0435\u0440\u0438\u044f \u043e\u0442\u043a\u0440\u044b\u0442\u0430. \u0414\u043b\u044f \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440\u0430 \u0441\u043a\u0430\u0436\u0438\u0442\u0435: \u0432\u043a\u043b\u044e\u0447\u0438 \u0441\u0435\u0440\u0438\u044e."
    result=(control(tab,"start",urlsplit(tab["url"]).path,current_only=True)
            if foreground_only else control(tab,"start",urlsplit(tab["url"]).path))
    if _direct_mode() and isinstance(result,apps.Problem):
        return apps.Problem("\u0421\u0435\u0440\u0438\u044f \u043e\u0442\u043a\u0440\u044b\u0442\u0430. "+str(result))
    return result
