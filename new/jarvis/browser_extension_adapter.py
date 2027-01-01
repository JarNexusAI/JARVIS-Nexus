"""Strict typed general-browser adapter. Direct mode never falls back."""
import re
import urllib.parse
import unicodedata
from jarvis import browser_bridge
from jarvis.voice import opt


def enabled():
    return opt("browser_extension_mode", False) is True


class ExtensionUnavailable(RuntimeError):
    pass


def _request(op, **args):
    if not enabled():
        raise ExtensionUnavailable("Прямой режим браузера не выбран.")
    if not browser_bridge.connected():
        raise ExtensionUnavailable("Подключите расширение JARVIS в нужном окне браузера через Настройки. Автоматический переход к обычному управлению отключён.")
    # No retry, especially if a mutation has unclear outcome.
    return browser_bridge.request(op, timeout=15, **args)


def _identity(value):
    if type(value) is not int or value < 0:
        raise ExtensionUnavailable("Расширение не подтвердило идентификатор браузера.")
    return value


_BLANK_ANCHORS=frozenset(("about:blank","about:newtab","edge://newtab","edge://newtab/",
    "edge://new-tab-page","edge://new-tab-page/","chrome://newtab","chrome://newtab/",
    "chrome://new-tab-page","chrome://new-tab-page/"))

def _url(value, *, allow_null=False, destination=False):
    if value is None and allow_null:
        return None
    if not isinstance(value, str):
        raise ExtensionUnavailable("Расширение не подтвердило адрес вкладки.")
    if value == "about:blank" or (not destination and value in _BLANK_ANCHORS):
        return value
    try:
        p=urllib.parse.urlsplit(value)
        if (p.scheme not in ("http", "https") or not p.hostname or p.username is not None or p.password is not None
                or (p.port is not None and not 1<=p.port<=65535) or any(ord(c)<=32 or ord(c)==127 for c in value)):
            raise ValueError
    except ValueError:
        raise ExtensionUnavailable("Недоступный или защищённый адрес вкладки.") from None
    return value


def _tab(row):
    if not isinstance(row, dict) or type(row.get("active")) is not bool:
        raise ExtensionUnavailable("Некорректный ответ расширения.")
    wid, tid = _identity(row.get("windowId")), _identity(row.get("tabId"))
    url = _url(row.get("url"), allow_null=True)
    return dict(extension=True,id=str(tid),windowId=wid,tabId=tid,url=url,
                active=row["active"],title=urllib.parse.urlsplit(url).hostname or "Пустая вкладка" if url else "Защищённая вкладка")


def _current_with_proof():
    raw = _request("current")
    tab = _tab(raw)
    if not tab["active"]:
        raise ExtensionUnavailable("Расширение не подтвердило активную вкладку.")
    return tab,raw.get("anchorKey")


def current():
    return _current_with_proof()[0]


def pin(tab):
    if not isinstance(tab, dict) or tab.get("extension") is not True:
        raise ExtensionUnavailable("Вкладка не получена из прямого расширения.")
    return dict(windowId=_identity(tab.get("windowId")),tabId=_identity(tab.get("tabId")),expectedUrl=_url(tab.get("url")))


def tabs(anchor=None):
    anchor = current() if anchor is None else anchor
    wid = _identity(anchor.get("windowId"))
    result = _request("tabs", windowId=wid)
    if not isinstance(result,dict) or _identity(result.get("windowId")) != wid or not isinstance(result.get("tabs"),list):
        raise ExtensionUnavailable("Расширение не подтвердило список вкладок выбранного окна.")
    rows = [_tab(row) for row in result["tabs"]]
    if any(row["windowId"] != wid for row in rows) or len({row["tabId"] for row in rows}) != len(rows):
        raise ExtensionUnavailable("Список вкладок изменился или не подтверждён.")
    return rows


def _navigation_matches(target,actual):
    if target==actual:return True
    def series(raw):
        if not isinstance(raw,str):return None
        try:
            u=urllib.parse.urlsplit(raw)
            if (u.scheme!="https" or u.hostname not in {"supernatural-spn.com","www.supernatural-spn.com"}
                    or u.port not in (None,443) or u.username is not None or u.password is not None or u.query or u.fragment):return None
            m=re.fullmatch(r"/episodes/(\d{1,2})-sezon-(\d{1,2})-seri(?:a|ya)(?:-\d+)?/?",u.path)
            if not m:return None
            season,episode=map(int,m.groups());counts=(22,22,16,22,22,22,23,23,23,23,23,23,23,20,20)
            return (season,episode) if 1<=season<=len(counts) and 1<=episode<=counts[season-1] else None
        except ValueError:return None
    a,b=series(target),series(actual)
    return (a is not None and a==b) or (browser_bridge.spn_page_identity(target)==(0,0) and browser_bridge.spn_page_identity(actual)==(0,0))


def _mutated_tab(result, expected, *, new=False, url=None):
    tab = _tab(result)
    same = tab["tabId"] == expected["tabId"]
    if tab["windowId"] != expected["windowId"] or same == new or not tab["active"] or not (_navigation_matches(url,tab["url"]) if url is not None else tab["url"]==expected["expectedUrl"]):
        raise ExtensionUnavailable("Расширение не подтвердило результат. Повторите запрос только после проверки браузера.")
    return tab


def open_url(url, new_tab=False, anchor=None, *, before_send=None):
    url = _url(url,destination=True)
    if anchor is None:
        anchor,key = _current_with_proof()
        if anchor["url"] is None and browser_bridge.youtube_new_destination(url):
            # An undisclosed page must never be navigated, closed, or guessed.
            # Only the worker can recheck its exact identity before tabs.create.
            if not isinstance(key,str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,96}",key):
                raise ExtensionUnavailable("Адрес текущей страницы скрыт. Откройте пустую вкладку (Ctrl+T) в связанном окне или обновите расширение JARVIS до 1.0.5.")
            expected=dict(windowId=anchor["windowId"],tabId=anchor["tabId"])
            try:
                if before_send is not None:before_send()
                result=_request("youtubeNew",**expected,anchorKey=key,url=url)
            except browser_bridge.BridgeError as exc:
                raise ExtensionUnavailable("Новая вкладка YouTube не подтверждена. Проверьте связанное окно перед повтором.") from exc
            return _mutated_tab(result,expected,new=True,url=url)
    expected = pin(anchor)
    if before_send is not None:before_send()
    result = _request("new" if new_tab else "navigate", **expected, url=url)
    return _mutated_tab(result, expected, new=bool(new_tab), url=url)


def same_hidden_current(actual,expected):
    """Routing comparison only; never authority to change a redacted page."""
    try:
        return (type(actual) is dict and type(expected) is dict
                and actual.get("extension") is True and expected.get("extension") is True
                and actual.get("active") is True and expected.get("active") is True
                and "url" in actual and "url" in expected and actual["url"] is None and expected["url"] is None
                and _identity(actual.get("windowId"))==_identity(expected.get("windowId"))
                and _identity(actual.get("tabId"))==_identity(expected.get("tabId")))
    except ExtensionUnavailable:return False


def _spn_hidden_anchor(expected):
    actual,key=_current_with_proof()
    if not same_hidden_current(actual,expected):
        raise ExtensionUnavailable("Активная вкладка изменилась. Ничего не переключаю.")
    if not isinstance(key,str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,96}",key):
        raise ExtensionUnavailable("Активная вкладка скрыта, и её временное подтверждение недоступно. Проверьте обновление расширения или выберите вкладку сериала вручную.")
    return dict(windowId=actual["windowId"],tabId=actual["tabId"],anchorKey=key)


def find_spn_from_hidden(anchor,*,require_episode=False):
    if type(require_episode) is not bool:raise ExtensionUnavailable("Некорректный режим поиска серии.")
    expected=_spn_hidden_anchor(anchor)
    try:raw=_request("spnFind",**expected,requireEpisode=require_episode)
    except browser_bridge.BridgeError as exc:
        raise ExtensionUnavailable("Не удалось подтвердить поиск вкладки сериала. Проверьте подключение расширения; не повторяю действие автоматически.") from exc
    if type(raw) is not dict:raise ExtensionUnavailable("Расширение не подтвердило поиск вкладки сериала.")
    status=raw.get("status")
    if set(raw)=={"status"}:
        if status=="absent":return None
        if status=="ambiguous":raise ExtensionUnavailable("Найдено несколько вкладок с сериалом. Выберите нужную вручную.")
        if status=="redacted":raise ExtensionUnavailable("Одна из вкладок сериала скрыта или загружается. Выберите её вручную; не открываю дубликат.")
        if status=="unavailable":raise ExtensionUnavailable("Не удалось подтвердить список вкладок. Выберите вкладку сериала вручную.")
    if status!="found" or set(raw)!={"status","windowId","tabId","url","active"}:
        raise ExtensionUnavailable("Расширение не подтвердило выбранную вкладку сериала.")
    tab=_tab(raw);pos=browser_bridge.spn_page_identity(tab["url"])
    if (tab["windowId"]!=expected["windowId"] or tab["tabId"]==expected["tabId"] or not tab["active"]
            or pos is None or (require_episode and pos==(0,0))):
        raise ExtensionUnavailable("Выбранная вкладка сериала не подтверждена. Проверьте браузер перед повтором.")
    return tab


def open_spn_from_hidden(url,anchor):
    if not browser_bridge.spn_new_destination(url):
        raise ExtensionUnavailable("Некорректный адрес сериала для новой вкладки.")
    expected=_spn_hidden_anchor(anchor)
    try:raw=_request("spnNew",**expected,url=url)
    except browser_bridge.BridgeError as exc:
        raise ExtensionUnavailable("Новая вкладка сериала не подтверждена. Проверьте браузер перед повтором.") from exc
    # Only a distinct verified active new tab in the same paired window.
    return _mutated_tab(raw,expected,new=True,url=url)


def focus_spn_window(tab):
    """Explicitly bring the already-verified paired series window forward.

    No input, navigation, fullscreen or topmost change. A failed response
    does not justify retrying the earlier navigation or focus request.
    """
    expected=pin(tab)
    if tab.get("active") is not True or not browser_bridge.spn_new_destination(expected["expectedUrl"]):
        raise ExtensionUnavailable("Не подтверждена активная вкладка сериала для перевода окна на передний план.")
    try:raw=_request("spnFocus",**expected)
    except browser_bridge.BridgeError as exc:
        raise ExtensionUnavailable("Браузер не подтвердил фокус окна.") from exc
    if (type(raw) is not dict or set(raw)!={"windowId","tabId","url","active","focused"}
            or raw.get("focused") is not True):
        raise ExtensionUnavailable("Браузер не подтвердил фокус окна.")
    _mutated_tab(raw,expected)
    return True


def activate(tab):
    expected = pin(tab)
    _mutated_tab(_request("activate", **expected), expected)
    return True


def close(tab):
    expected = pin(tab)
    result = _request("close", **expected)
    if not isinstance(result,dict) or result.get("closed") is not True or _identity(result.get("windowId")) != expected["windowId"] or _identity(result.get("tabId")) != expected["tabId"]:
        raise ExtensionUnavailable("Закрытие вкладки не подтверждено. Проверьте браузер.")
    return True


def fullscreen(state=True, anchor=None):
    expected = pin(current() if anchor is None else anchor)
    result = _request("windowFullscreen", **expected, enabled=bool(state))
    if not isinstance(result,dict) or _identity(result.get("windowId")) != expected["windowId"] or result.get("enabled") is not bool(state):
        raise ExtensionUnavailable("Полноэкранный режим не подтверждён.")
    return True


def _ordered(anchor):
    rows = tabs(anchor)
    if len([row for row in rows if row["active"]]) != 1 or not any(row["active"] and row["tabId"] == anchor["tabId"] for row in rows):
        raise ExtensionUnavailable("Активная вкладка изменилась. Повторите команду.")
    return rows


def go(n):
    if type(n) is not int or (n < 1 and n != -1):
        return False
    anchor = current()
    rows = _ordered(anchor)
    if not rows or n > len(rows):
        return False
    return activate(rows[n-1 if n != -1 else -1])


def cycle(step):
    anchor = current()
    rows = _ordered(anchor)
    if len(rows)<2:
        return False
    pos=next(i for i,row in enumerate(rows) if row["active"])
    return activate(rows[(pos+step)%len(rows)])


def unsupported():
    raise ExtensionUnavailable("Эта команда пока не поддерживается прямым расширением. Можно явно выбрать обычный режим браузера в настройках.")


def keys(*keys):
    names = tuple(str(k).lower() for k in keys)
    if names in (("ctrl","t"),("control","t")):
        return bool(open_url("about:blank",new_tab=True))
    if names in (("ctrl","w"),("control","w")):
        return close(current())
    if names in (("ctrl","tab"),("control","tab")):
        return cycle(1)
    if names in (("ctrl","shift","tab"),("control","shift","tab")):
        return cycle(-1)
    return unsupported()


def tab_command(t, number):
    if re.search(r"(какие|список|перечисли).*вкладк",t):
        rows=tabs()
        return f"Открыто вкладок: {len(rows)}. " + ". ".join(row["title"] for row in rows[:10])
    if re.search(r"нов\w+ вкладк",t):
        return bool(open_url("about:blank",new_tab=True))
    if re.search(r"следующ\w+ вкладк",t):
        return cycle(1)
    if re.search(r"предыдущ\w+ вкладк",t):
        return cycle(-1)
    if re.search(r"(верни|восстанови|открой).*закрыт",t):
        return unsupported()
    if "вкладк" in t:
        closing=bool(re.match(r"(закрой|выключи|убери)\b",t))
        if closing and re.search(r"\b(все|остальные|другие)\b",t):
            return unsupported()
        anchor=current()
        name=" ".join(re.sub(r"\b(открой|закрой|выключи|убери|перейди|переключись|переключи|покажи|на|в|во|к|с|мне|эту|текущую|активную|вкладк\w*)\b"," ",t).split())
        if not name:
            return close(anchor) if closing else False
        rows=_ordered(anchor)
        n=-1 if "последн" in name else number(name) if len(name.split())<=2 else None
        if type(n) is int:
            if not rows or (n!=-1 and not 1<=n<=len(rows)): return False
            target=rows[-1 if n==-1 else n-1]
        else:
            hits=[row for row in rows if row["url"] and name.casefold() in row["title"].casefold()]
            if len(hits)!=1:return "Уточните домен или номер вкладки."
            target=hits[0]
        return close(target) if closing else activate(target)
    return unsupported()


def remember_youtube_search(tab,query):
    """Get a short-lived worker-local proof of the exact active search document."""
    if not isinstance(tab,dict) or tab.get("active") is not True:
        raise ExtensionUnavailable("Вкладка поиска YouTube не активна.")
    args=dict(pin(tab),query=query)
    browser_bridge.validate_command("youtubeRemember",args)
    result=_request("youtubeRemember",**args)
    if (not isinstance(result,dict) or set(result)!={"status","contextKey"} or result["status"]!="remembered"
            or not isinstance(result["contextKey"],str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,96}",result["contextKey"])):
        raise ExtensionUnavailable("Контекст поиска YouTube не подтверждён.")
    return result["contextKey"]


def list_youtube_context(tab,query,context_key):
    """Read-only bounded visible organic titles; no IDs/URLs exposed."""
    if not isinstance(tab,dict) or tab.get("active") is not True:
        raise ExtensionUnavailable("Вкладка поиска YouTube не активна.")
    args=dict(pin(tab),query=query,contextKey=context_key)
    browser_bridge.validate_command("youtubeListContext",args)
    result=_request("youtubeListContext",**args)
    if not isinstance(result,dict):
        raise ExtensionUnavailable("Список YouTube не подтверждён.")
    status=result.get("status")
    if status in ("not_found","ambiguous","manual_required","stale","unsupported","unavailable","unknown") and set(result)=={"status"}:
        return status,None,(),True,False
    if (status!="listed" or set(result)!={"status","listKey","items","limited","confirmable"}
            or not isinstance(result["listKey"],str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,96}",result["listKey"])
            or not isinstance(result["items"],list) or not 1<=len(result["items"])<=10
            or type(result["limited"]) is not bool or type(result["confirmable"]) is not bool
            or (result["limited"] and result["confirmable"])):
        raise ExtensionUnavailable("Список YouTube не подтверждён.")
    try:
        for item in result["items"]:
            if (not isinstance(item,str) or not item or item!=item.strip() or len(item.encode("utf-16-le"))>1024
                    or re.search(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]",item)):
                raise ValueError
    except (UnicodeError,ValueError):
        raise ExtensionUnavailable("Список YouTube содержит непроверенные данные.")
    normalized=[unicodedata.normalize("NFC",x).lower() for x in result["items"]]
    if result["confirmable"] and len(set(normalized))!=len(normalized):
        raise ExtensionUnavailable("Список содержит неоднозначные названия.")
    return status,result["listKey"],tuple(result["items"]),result["limited"],result["confirmable"]


def select_current_youtube_ordinal(index,*,before_send,cancelled):
    """Fresh current DOM selection; query and original URL stay worker-local."""
    if type(index) is not int or not 1<=index<=10 or not callable(before_send) or cancelled is None:
        raise ExtensionUnavailable("Invalid current ordinal admission")
    before_send()
    tab,key=_current_with_proof()
    before_send()
    if tab.get("url") is not None or not isinstance(key,str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,96}",key):
        return "not_found",None
    args=dict(windowId=tab["windowId"],tabId=tab["tabId"],anchorKey=key,index=index)
    browser_bridge.validate_command("youtubeSelectCurrentOrdinal",args)
    result=_request("youtubeSelectCurrentOrdinal",before_send=before_send,cancelled=cancelled,**args)
    if not isinstance(result,dict):raise ExtensionUnavailable("Invalid selection reply")
    status=result.get("status")
    if status in ("not_found","ambiguous","manual_required","stale","unsupported","unavailable","unknown") and set(result)=={"status"}:
        return status,None
    if status=="opened" and set(result)=={"status","windowId","tabId","url","active","videoId"}:
        vid=result.get("videoId")
        if (type(result["windowId"]) is int and type(result["tabId"]) is int and result["windowId"]==tab["windowId"]
                and result["tabId"]==tab["tabId"] and result["active"] is True and isinstance(vid,str)
                and re.fullmatch(r"[A-Za-z0-9_-]{11}",vid) and result["url"]=="https://www.youtube.com/watch?v="+vid):
            return status,_tab(result)
    raise ExtensionUnavailable("Invalid current ordinal result")


def select_youtube_listed(tab,query,context_key,list_key,index):
    """Only the explicit index of the exact worker-pinned list revision."""
    return _select_youtube(tab,query,"youtubeSelectListed",contextKey=context_key,listKey=list_key,index=index)


def select_youtube_context(tab,query,context_key,kind,selector):
    """Resolve one explicit ordinal/exact title in the remembered live search."""
    return _select_youtube(tab,query,"youtubeSelectContext",contextKey=context_key,selectorKind=kind,selector=selector)


def select_youtube_result(tab, query):
    """Select only a unique live exact title; original v1 path."""
    return _select_youtube(tab,query,"youtubeSelect")


def _select_youtube(tab,query,op,*,before_send=None,cancelled=None,**fields):
    if not isinstance(tab,dict) or tab.get("active") is not True:
        raise ExtensionUnavailable("Вкладка поиска YouTube не активна.")
    anchor=pin(tab)
    args=dict(anchor,query=query,**fields)
    browser_bridge.validate_command(op,args)
    if op=="youtubeSelectOrdinal":
        if not callable(before_send) or cancelled is None:raise ExtensionUnavailable("Ordinal admission missing")
        before_send()
        result=_request(op,before_send=before_send,cancelled=cancelled,**args)
    else:
        if before_send is not None or cancelled is not None:raise ExtensionUnavailable("Unexpected selection admission")
        result=_request(op,**args)
    if not isinstance(result,dict):
        raise ExtensionUnavailable("Результат выбора не подтверждён.")
    status=result.get("status")
    if status in ("not_found","ambiguous","manual_required","stale","unsupported","unavailable","unknown"):
        if set(result)=={"status"}:
            return status,None
    if status=="opened" and set(result)=={"status","windowId","tabId","url","active","videoId"}:
        vid=result.get("videoId")
        if (type(result["windowId"]) is int and type(result["tabId"]) is int
                and result["windowId"]==anchor["windowId"] and result["tabId"]==anchor["tabId"]
                and result["active"] is True and isinstance(vid,str) and re.fullmatch(r"[A-Za-z0-9_-]{11}",vid)
                and result["url"]=="https://www.youtube.com/watch?v="+vid):
            return status,_tab(result)
    raise ExtensionUnavailable("Результат выбора не подтверждён. Проверьте вкладку, прежде чем повторить команду.")


class _WatchProof:
    """Process-local, one-use read-only attestation. Never expose its key."""
    __slots__=("_key","_anchor","_epoch","_generation","_expires","_lock")
    def __init__(self,key,anchor,epoch,generation,expires):
        import threading
        self._key=key;self._anchor=anchor;self._epoch=epoch;self._generation=generation;self._expires=expires
        self._lock=threading.Lock()
    def _take(self):
        with self._lock:
            key=self._key;self._key=None
            return key,self._anchor,self._epoch,self._generation,self._expires


def _watch_current(epoch,generation,expires):
    import time
    from jarvis import task_cancel
    return (epoch is not None and time.monotonic()<expires and enabled()
            and task_cancel.admitted() and task_cancel.current(generation)
            and browser_bridge.supports("youtubeAttest") and browser_bridge.observation_epoch()==epoch)


def attest_youtube_watch(tab):
    """Read-only worker-local proof for a canonical active watch document."""
    import time
    from jarvis import task_cancel
    if type(tab) is not dict or tab.get("active") is not True:
        return None
    args=pin(tab)
    browser_bridge.validate_command("youtubeAttest",args)
    generation=task_cancel.generation();expires=time.monotonic()+25
    if not enabled() or not task_cancel.admitted() or not browser_bridge.supports("youtubeAttest"):return None
    with browser_bridge.bound_peer():
        epoch=browser_bridge.observation_epoch()
        if not _watch_current(epoch,generation,expires):return None
        raw=_request("youtubeAttest",**args)
        if not _watch_current(epoch,generation,expires):return None
        if type(raw) is dict and raw=={"status":"stale"}:return None
        if (type(raw) is not dict or set(raw)!={"status","proofKey"} or raw["status"]!="attested"
                or not isinstance(raw["proofKey"],str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,96}",raw["proofKey"])):
            raise ExtensionUnavailable("Unconfirmed YouTube attestation")
        return _WatchProof(raw["proofKey"],args,epoch,generation,expires)


def revalidate_youtube_watch(tab,proof):
    """Read-only one-use evidence; STOP, peer replacement and expiry discard it."""
    if type(proof) is not _WatchProof:return False
    key,expected,epoch,generation,expires=proof._take()
    if key is None or type(tab) is not dict or tab.get("active") is not True:return False
    args=pin(tab)
    if args!=expected or not _watch_current(epoch,generation,expires):return False
    with browser_bridge.bound_peer():
        if not _watch_current(epoch,generation,expires):return False
        fields=dict(args,proofKey=key)
        browser_bridge.validate_command("youtubeRevalidate",fields)
        raw=_request("youtubeRevalidate",**fields)
        if not _watch_current(epoch,generation,expires):return False
        if raw=={"status":"stale"}:return False
        if raw=={"status":"verified"}:return True
        raise ExtensionUnavailable("Unconfirmed YouTube document")
