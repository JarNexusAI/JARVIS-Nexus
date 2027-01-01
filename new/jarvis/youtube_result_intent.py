"""Explicit YouTube search-result selection. Never generates a new query."""
import re
from dataclasses import dataclass

@dataclass(frozen=True)
class ResultRequest:
    kind:str
    selector:object
    play:bool=False
    site_suffix:bool=False
    strict_context:bool=False

_WORDS = ("перв(?:ое|ый|ую|ого)|один|одну|раз",
          "втор(?:ое|ой|ую|ого)|два|две",
          "трет(?:ье|ий|ью|ьего)|три",
          "четв[её]рт(?:ое|ый|ую|ого)|четыре",
          "пят(?:ое|ый|ую|ого)|пять",
          "шест(?:ое|ой|ую|ого)|шесть",
          "седьм(?:ое|ой|ую|ого)|семь",
          "восьм(?:ое|ой|ую|ого)|восемь",
          "девят(?:ое|ый|ую|ого)|девять",
          "десят(?:ое|ый|ую|ого)|десять")
_SUFFIX_ORD=r"[0-9]{1,2}[-\u2010\u2011](?:\u0439|\u0435|\u044f|\u0433\u043e|\u0443\u044e|\u043e\u0433\u043e)"
_ORD_TOKEN=rf"(?:{_SUFFIX_ORD}|\w+)"
# Cardinal plus noun could mean a count, not a result ordinal. No action.
_CARDINAL_NOUN=re.compile(r"(?:\u0432\u043e\u0442\s+)?(?:[0-9]{1,2}|\u043e\u0434\u0438\u043d|\u043e\u0434\u043d\u043e|\u043e\u0434\u043d\u0430|\u0434\u0432\u0430|\u0434\u0432\u0435|\u0442\u0440\u0438|\u0447\u0435\u0442\u044b\u0440\u0435|\u043f\u044f\u0442\u044c|\u0448\u0435\u0441\u0442\u044c|\u0441\u0435\u043c\u044c|\u0432\u043e\u0441\u0435\u043c\u044c|\u0434\u0435\u0432\u044f\u0442\u044c|\u0434\u0435\u0441\u044f\u0442\u044c)\s+(?:\u0432\u0438\u0434\u0435\u043e|\u0440\u043e\u043b\u0438\u043a(?:\u0430|\u043e\u0432)?)[.!?]?",re.I)
def _ordinal(word):
    suffix=re.fullmatch(_SUFFIX_ORD,word,re.I)
    if suffix:return int(re.split(r"[-\u2010\u2011]",word,maxsplit=1)[0])
    if re.fullmatch(r"[0-9]{1,2}",word): return int(word)
    for i,p in enumerate(_WORDS,1):
        if re.fullmatch(p,word,re.I): return i
    return None

# Additional exact ordinal forms; no fuzzy title or numeric count inference.
_LIST_SUFFIX=re.compile(r"\s+(?:из (?:списка|результатов(?: поиска)?|поиска)|в текущем списке)[.!?]?$",re.I)
_MARKED_ORD=re.compile(rf"(?:видео|ролик)\s+(?:под\s+номером\s+|№\s*)({_ORD_TOKEN})[.!?]?",re.I)
_BARE_MARKED=re.compile(rf"(?:видео|ролик)\s+номер\s+({_ORD_TOKEN})[.!?]?",re.I)
_BARE_NOUN_ORD=re.compile(rf"({_ORD_TOKEN})\s+(?:видео|ролик)[.!?]?",re.I)

# Title in a confirmed current results list, not a site-wide search.
# Require one quoted title to disambiguate title words, commands and scope.
_CONTEXT_TITLE_HEAD=re.compile(r"^(?:видео|ролик)\b",re.I)
_CONTEXT_TITLE=re.compile(r'(?:видео|ролик)\s+(?:(?:с|под)\s+названием\s+)?(?:"([^"]+)"|«([^»]+)»|“([^”]+)”|<([^>]+)>)\s*,?',re.I)

# Natural explicitly scoped result selection: "включи в ютубе третье
# видео", "на YouTube видео номер 3". This is never a new search/title.
_SITE_HEAD=re.compile(r"(?:в|на)\s+(?:ютубе?|youtube)\s+(.+)",re.I)
_SITE_RESULT=re.compile(r"\b(?:видео|ролик|номер)\b|№",re.I)

_DEICTIC_OPEN=re.compile(r"открой\s+(?:мне\s+)?там\s+("+_ORD_TOKEN+r")(?:\s+(видео|ролик))?[.!?]?",re.I)
def deictic_index(raw):
    """An explicit action + deictic marker + ordinal, never a count/title."""
    if type(raw) is not str or not 1<=len(raw)<=128 or re.search(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]",raw):return None
    m=_DEICTIC_OPEN.fullmatch(raw.strip())
    if not m:return None
    word=m[1].casefold()
    if not m[2] and not re.fullmatch(r"(?:перв|втор|четверт|четвёрт|пят|шест|седьм|восьм|девят|десят)(?:ое|ый|ой)|трет(?:ье|ий)|(?:[1-9]|10)-[ей]",word):
        return None
    # Cardinals (including bare digits) do not identify an ordinal.
    if word.isdecimal() or word in ("один","одно","одна","раз","два","две","три","четыре","пять","шесть","семь","восемь","девять","десять"):return None
    index=_ordinal(word)
    return index if type(index) is int and 1<=index<=10 else None

def explicit_current_ordinal(raw,request):
    """Fresh live selection only after explicit verb + ordinal + video noun."""
    if not isinstance(raw,str) or request is None or request.kind!="ordinal" or type(request.selector) is not int:
        return False
    # No title/control/compound words. Ordinals accepted by existing parser only;
    # a cardinal number of videos is never a selection.
    m=re.fullmatch(r"(?:открой|включи|запусти|воспроизведи|выбери)\s+(?:пожалуйста\s+)?(.+?)\s+(?:видео|ролик)(?:\s+(?:на|в)\s+(?:youtube|ютубе?))?[.!?]?",raw.strip(),re.I)
    if not m:return False
    word=m[1].casefold()
    return bool(1<=request.selector<=10 and (re.fullmatch(_SUFFIX_ORD,word,re.I) or
                 _ordinal(word)==request.selector and word not in ("один","одна","одно","раз","два","две","три","четыре","пять","шесть","семь","восемь","девять","десять") and not word.isdecimal()))


def parse(raw):
    if not isinstance(raw,str) or len(raw)>512 or re.search(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]",raw):return None
    index=deictic_index(raw)
    if index is not None:return ResultRequest("deictic_ordinal",index,False,False,True)
    deictic=_DEICTIC_OPEN.fullmatch(raw.strip())
    if deictic and (_ordinal(deictic[1].casefold()) is not None or deictic[1].isdecimal()):
        return ResultRequest("ambiguous_count",None,False,False,True)
    text=raw.strip()
    m=re.fullmatch(r"(открой|включи|запусти|проиграй|покажи|выбери)\s+(?:мне\s+)?(.+)",text,re.I)
    explicit=m is not None
    play=bool(explicit and m[1].lower() in ("включи","запусти","проиграй"))
    body=m[2].strip() if explicit else text
    site_head=_SITE_HEAD.fullmatch(body)
    if site_head:
        body=site_head[1].strip()
    suffix=re.search(r"\s+(?:на|в)\s+(?:ютубе?|youtube)[.!?]?$",body,re.I)
    if suffix:
        if site_head:return None
        body=body[:suffix.start()].strip()
    list_suffix=_LIST_SUFFIX.search(body)
    ordinal_body=body[:list_suffix.start()].strip() if list_suffix else body
    if _CARDINAL_NOUN.fullmatch(ordinal_body):return ResultRequest("ambiguous_count",None,False,bool(suffix),True)
    # A plain site-prefixed query (including "открой в ютубе мармок
    # кс") or a quoted title is not an ordinal request. Require an explicit
    # result noun, number marker or list scope; don't steal existing searches.
    if site_head and not (list_suffix or _SITE_RESULT.search(ordinal_body)):return None
    marked=_MARKED_ORD.fullmatch(ordinal_body)
    if not explicit:
        # Bare explicit numbered/ordinal nouns are selection only, never
        # permission for autoplay. Bare numbers retain existing handling.
        marked=marked or _BARE_MARKED.fullmatch(ordinal_body) or _BARE_NOUN_ORD.fullmatch(ordinal_body)
        if marked and (index:=_ordinal(marked[1])) is not None:
            return ResultRequest("ordinal",index,False,bool(suffix),True)
        return None
    if marked and (index:=_ordinal(marked[1])) is not None:
        return ResultRequest("ordinal",index,play,bool(suffix),True)
    if re.fullmatch(r"(?:это|это видео|этот ролик|вот это видео|вот этот ролик)",body,re.I) and not suffix and not site_head:
        return ResultRequest("sole",None,play)
    for pattern in (rf"(?:\u043d\u043e\u043c\u0435\u0440\s+)?({_ORD_TOKEN})(?:\s+(?:\u0432\u0438\u0434\u0435\u043e|\u0440\u043e\u043b\u0438\u043a))?[.!?]?",
                    rf"(?:\u0432\u0438\u0434\u0435\u043e|\u0440\u043e\u043b\u0438\u043a)\s+(?:\u043d\u043e\u043c\u0435\u0440\s+)?({_ORD_TOKEN})[.!?]?"):
        n=re.fullmatch(pattern,ordinal_body,re.I)
        if n and (index:=_ordinal(n[1])) is not None:
            return ResultRequest("ordinal",index,play,bool(suffix),bool(site_head or list_suffix or re.fullmatch(_SUFFIX_ORD,n[1],re.I)))
    if list_suffix and _CONTEXT_TITLE_HEAD.match(ordinal_body):
        # Exact quoted title from the explicitly named current list; no
        # site-wide/new search authority, including when site suffix exists.
        invalid=ResultRequest("invalid_context_title",None,False,bool(suffix),True)
        quoted_match=_CONTEXT_TITLE.fullmatch(ordinal_body)
        if not quoted_match:return invalid
        literal=next(value for value in quoted_match.groups() if value is not None).strip()
        try:
            if (not literal or len(literal.encode("utf-16-le"))>360
                    or re.search(r'https?://|www\.|["«»“”<>]',literal,re.I)):
                return invalid
        except UnicodeError:return invalid
        return ResultRequest("title",literal,play,bool(suffix),True)
    if site_head:return None
    # The established partial-title display command remains read-only.
    if m[1].lower()=="покажи" and re.match(r"^(?:видео|ролик)\s+(?:с|под|по)\s+названи",body,re.I):return None
    title=re.fullmatch(r"(?:видео|ролик)\s+(?:(?:под|с)\s+названием\s+)?(.+)",body,re.I)
    if not title:return None
    title=title[1].strip()
    if not title or re.search(r"https?://|www\.",title,re.I):return None
    quoted=len(title)>2 and (title[0],title[-1]) in {('"','"'),('«','»'),('“','”'),('<','>')}
    if quoted:
        if title[-1] in title[1:-1] or title[0] in title[1:-1]:return None
        title=title[1:-1].strip()
    elif (re.search(r'\b(?:и|а|затем|потом|или|если|не|без|только|через|когда|после|одновременно|вместо|либо)\b|[;\n"«»“”<>]',title,re.I)
           or re.match(r"^(?:на\s+паузу|на\s+весь\s+экран|на\s+ютубе?|youtube|следующ\w*|предыдущ\w*|друг\w*|люб\w*)\b",title,re.I)):
        return None
    try:
        if not title or len(title.encode("utf-16-le"))>360:return None
    except UnicodeError:return None
    return ResultRequest("title",title,play,bool(suffix))
