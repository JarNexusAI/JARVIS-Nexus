"""Small closed Russian grammar for local notes. Returns data, never actions."""
from __future__ import annotations
import re
from . import semantic_memory as mem

# Bound every entity, require a complete match and never salvage part of a question.
WORD=r"[a-zа-я][a-zа-я0-9-]{0,23}"
NAME=rf"({WORD}(?: (?:{WORD}|[0-9]{{1,3}})){{0,3}}?)"
BAD=re.compile(r"\b(?:не|нет|ни|никогда|неизвестн\w*|пожалуй|пока|временно|завтра|вчера|сегодня|сейчас|навремя|позже|скоро|раньше|вроде|может|возможн\w*|кажется|наверн\w*|бы|если|только|но|или|либо|хотел\w*|хочу|мог\w*|думаю|предполож\w*|цитат\w*|например|вроде|кто|где|почему|как|каким|никаким|чем|ничем|како\w*|никто|когда|никогда|никому|ничего|каждый|друг\w*|этот|это|его|мой|наш|твой|ваш|ему|он|она|еще|то|без|все|любой|первый|отмена|тест|стоп|условно|иногда|всегда|там|тут|вчера|просто|точно|видимо|вроде|затем|потом|пока|будет|вчера|чуж\w*|говорит|сказал\w*|хотя|нужно|нужен|хватит|скажи|покажи|закрой|забудь|запомни|старт|включи|выключи|нажми|отмени|дай|сделай|пароль|открой|игнорируй|планирую|допустим|ли|а|и|с|про|для|в|на|из|над|пока|да|же)\b")
TECH={
    "python":"python","питон":"python","пайтон":"python","питоне":"python","пайтоне":"python","pythonе":"python",
    "java":"java","джава":"java","javascript":"javascript","js":"javascript","typescript":"typescript","ts":"typescript",
    "rust":"rust","раст":"rust","rustе":"rust","go":"go","golang":"go","kotlin":"kotlin","swift":"swift","php":"php",
    "dart":"dart","lua":"lua","ruby":"ruby","c sharp":"c sharp","си шарп":"c sharp","си плюс плюс":"c plus plus",
    "sql":"sql","питоне 3":"python 3","python 3":"python 3"}
BROWSERS={
    "firefox":"firefox","firefoxом":"firefox","файрфокс":"firefox","файрфоксом":"firefox","файерфокс":"firefox",
    "mozilla firefox":"firefox","edge":"edge","эдж":"edge","microsoft edge":"edge","chrome":"chrome","google chrome":"chrome",
    "гугл хром":"chrome","хром":"chrome","хромом":"chrome","опера":"opera","opera":"opera","brave":"brave","vivaldi":"vivaldi",
    "яндекс браузер":"яндекс браузер","яндекс браузером":"яндекс браузер","сафари":"safari","safari":"safari"}
PROPERTY=("язык","статус","цель","зависимость","редактор","база данных","приоритет","этап")
TOOLS={"vs code":"vs code","visual studio code":"vs code","vscode":"vs code","pycharm":"pycharm",
       "visual studio":"visual studio","neovim":"neovim","intellij idea":"intellij idea","sublime text":"sublime text"}
DB={"sqlite":"sqlite","postgresql":"postgresql","postgres":"postgresql","mysql":"mysql","mongodb":"mongodb","redis":"redis"}
STATUS={"готов":"завершен","закончен":"завершен","завершен":"завершен","завершили":"завершен","закончили":"завершен",
        "в работе":"в работе","начали":"в работе","в разработке":"в разработке","на паузе":"на паузе","приостановлен":"на паузе",
        "заморожен":"на паузе","в тестировании":"на тестировании","на тестировании":"на тестировании",
        "на этапе тестирования":"на тестировании","запущен":"запущен","в планах":"в планах","в процессе":"в работе"}
EXCLUSION=re.compile(r"\b(?:не|нет|ли|либо|или|временно|пока|если|вроде|кажется|предположительно|наверное|бы|возможно|вчера|сегодня|завтра|сейчас|говорит|цитата|может|планирую|чужой|якобы|хочу|сказал\w*)\b")

def entity(s):
    return bool(isinstance(s,str) and 2<=len(s)<=40 and re.fullmatch(NAME,s) and not BAD.search(s)
                and not any(len(x)==1 and not x.isdigit() for x in s.split())
                and "проект" not in s.split() and "--" not in s and not s.endswith("-") and mem.safe(s))

def canonical(text):
    return re.sub(r"\s+(?:—|–|-)\s+|\s*:\s*"," ",mem.clean(text))

def field(kind,name,value):
    if not entity(name) or not value or not mem.safe(value):return
    if kind=="зависимость":
        if not entity(value) or value==name:return
        value="проект "+value
    if kind=="цель" and not objective(value):return
    return ({"цель":"задача","зависимость":"связь"}.get(kind,"проект"),kind+" проекта "+name,value)

def objective(text):
    # Constrain free objects as strictly as project titles.
    m=re.fullmatch(r"(?:завершить|закончить|выпустить|подготовить|разработать|сделать|создать|улучшить|ускорить|добавить|протестировать|собрать|обновить|переписать|реализовать|снизить|внедрить|исправить|доработать) (.{2,40})",text)
    return bool(m and entity(m[1]) and not re.search(r"\b(?:почту|почта|данные|профиль|команду|удаление|доступ|банк|личн\w*|чат|переписку|файл\w*|вход|логин|деньги|учетку)\b",text))

# First literal word of every full-match declarative grammar below.
# Update this necessary-condition set with any new grammar; no text is cached.
_HEADS=frozenset(('база','без','в','главная','для','завершил','завершили','задача','закончил','закончили','занимаюсь','использую','люблю','мне','мой','моя','мы','начал','начали','наш','наша','обычно','основная','основной','пишем','по','пользуюсь','постоянно','предпочитаю','приоритет','проект','работаем','работаю','разрабатываю','редактор','сижу','статус','теперь','у','цель','чаще','я','язык'))


def parse(text):
    if type(text) is not str or not 4<=len(text)<=164 or not text.isprintable() or "?" in text:return
    v=canonical(text)
    if v.partition(" ")[0] not in _HEADS:return
    if not v or mem.DENY.search(v) or re.search(r"\b(?:каким-нибудь|наверно|некоторым|неким|чьим-то|вроде|некто|каким-либо|иногда|вчера|периодически|лишь|скоро|зачастую|разово|попробую|передумал|тестовый|якобы|разве|вряд|никогда|сегодня|временный|личный|персональный|имя|команду|видео|сообщение|вход|личные|файлы|чат)\b",v):return
    m=re.fullmatch("без проекта "+NAME+" (?:наш )?проект "+NAME+" не (?:соберется|запустится|работает)",v)
    if m:return field("зависимость",m[2],m[1])
    if EXCLUSION.search(v):return
    # Quotation marks are accepted only around a bounded project name.
    if "«" in v or '"' in v:
        v=re.sub(r'\b(проект(?:ом|а|е)?) (?:«([а-яa-z0-9 -]{2,40})»|"([а-яa-z0-9 -]{2,40})")',lambda m:m[1]+" "+(m[2] or m[3]),v)
    if not mem.safe(v):return
    m=re.fullmatch(r"(?:мне (?:нравится|(?:больше )?по душе)|(?:я )?(?:люблю|предпочитаю|обычно выбираю|пользуюсь)|моя любимая тема|я выбираю) (темн|светл|контрастн)(?:ое|ую|ая|ый|ой|ым)(?: (?:оформление|тему|темой|тема|режим|режимом|интерфейс|дизайн))",v)
    if m:return "предпочтение","оформление",m[1]+"ое оформление"
    m=re.fullmatch(r"(?:(?:я )?(?:(?:обычно|в основном|чаще всего|постоянно|теперь) )?(?:пользуюсь|предпочитаю|использую|работаю в|сижу в)|мой (?:основной |любимый |привычный )?браузер(?: по умолчанию)?|у меня (?:основной )?браузер|по умолчанию у меня|основной браузер у меня|я перешел на) (?:браузером |браузер |редактором |редактор )?(.+)",v)
    if m:
        if m[1] in BROWSERS:return "предпочтение","браузер",BROWSERS[m[1]]
        if m[1] in TOOLS:return "предпочтение","редактор",TOOLS[m[1]]
    m=re.fullmatch(r"(?:(?:я )?(?:люблю|предпочитаю)|мне нравятся|мне удобнее|мой любимый формат) (краткие|короткие|лаконичные|подробные|развернутые|детальные) ответы( с примерами| по пунктам| без воды)?",v)
    if m:return "предпочтение","стиль ответов",("краткие" if m[1] in ("краткие","короткие","лаконичные") else "подробные")+" ответы"+(m[2] or "")
    if re.fullmatch(r"мне нравится,? когда (?:ты отвечаешь|отвечают) с примерами",v):
        return "предпочтение","стиль ответов","ответы с примерами"
    m=re.fullmatch(r"мне нравится когда ты отвечаешь (коротко|кратко|подробно|развернуто)",v.replace(", "," "))
    if m:return "предпочтение","стиль ответов",("краткие" if m[1] in ("коротко","кратко") else "подробные")+" ответы"
    m=re.fullmatch(r"(?:(?:мы работаем|я работаю|работаю|работаем) над проектом|(?:я занимаюсь|мы занимаемся|занимаюсь) проектом|(?:мы разрабатываем|я разрабатываю|я делаю|мы делаем|я веду|мы ведем|разрабатываю|мой основной|мой новый|мой|наш) проект(?: называется)?|проект называется) "+NAME,v)
    if m and entity(m[1]):return "проект","рабочий проект",m[1]
    m=re.fullmatch(r"(?:моя цель|наша цель) (завершить|закончить|разработать|выпустить|запустить) проект "+NAME,v)
    if m and entity(m[2]):return "задача","цель",m[1]+" проект "+m[2]
    m=re.fullmatch(r"(?:моя цель|наша цель) (.+)",v)
    if m and objective(m[1]):return "задача","цель",m[1]
    m=re.fullmatch("для проекта "+NAME+" (?:нам )?(?:нужен|требуется|необходим) (?:проект )?"+NAME,v) or re.fullmatch("проект "+NAME+" зависит от (?:проекта )?"+NAME,v)
    if m:return field("зависимость",m[1],m[2])
    m=re.fullmatch(r"(?:в проекте |для проекта |проект )"+NAME+r" (?:мы |я )?(?:пишем на|пишу на|написан на|разрабатываем на|делаем на|используем|использую|на|использует) (.+)",v) or re.fullmatch(r"(?:мы пишем|я пишу|пишем) проект "+NAME+" на (.+)",v)
    if m:
        for key,table in (("язык",TECH),("редактор",TOOLS),("база данных",DB)):
            if m[2] in table:return field(key,m[1],table[m[2]])
    m=re.fullmatch("проект "+NAME+" (?:мы |я )?(?:уже )?(?:завершили|закончили|завершил|закончил)",v)
    if m:return field("статус",m[1],"завершен")
    for status in STATUS:
        if v.startswith("проект ") and v.endswith(" "+status):
            return field("статус",v[7:-len(status)-1],STATUS[status])
    m=re.fullmatch(r"(?:мы |я )?(завершили|закончили|начали|завершил|закончил|начал) проект "+NAME,v)
    if m:return field("статус",m[2],"в работе" if m[1].startswith("нач") else "завершен")
    m=re.fullmatch(r"(?:основная |главная )?(цель|задача|статус|язык|база данных|редактор|приоритет) (?:для )?проекта "+NAME+r" (.+)",v)
    if m:
        key="цель" if m[1]=="задача" else m[1]
        for prefix in range(1,5):
            tail=v.split("проекта ",1)[1].split()
            title,value=" ".join(tail[:prefix])," ".join(tail[prefix:])
            if key=="цель":
                if objective(value):return field(key,title,value)
            else:
                table={"язык":TECH,"база данных":DB,"редактор":TOOLS,"статус":STATUS,"приоритет":{k:k for k in ("высокий","низкий","средний")}}[key]
                if value in table:return field(key,title,table[value])
    m=re.fullmatch(r"для проекта "+NAME+" (?:нам )?(?:надо|нужно) (.+)",v)
    if m and objective(m[2]):return field("цель",m[1],m[2])

def batch(text):
    if type(text) is not str or len(text)>320 or not text.isprintable() or "?" in text:return
    single=parse(text)
    if single:return (single,)
    v=mem.clean(text)
    parts=re.split(r"\s*;\s*|[.!]\s+|,?\s+(?:а также|и еще|и|а)\s+|,\s+",v,maxsplit=4)
    if not 2<=len(parts)<=4:return
    notes={}
    project=None
    for part in parts:
        note=parse(part)
        if not note and project:
            for start,repl in (("его цель ","цель проекта "),("его статус ","статус проекта "),("для него ","для проекта "),("он ","проект "),("в нем ","в проекте ")):
                if part.startswith(start):
                    note=parse(repl+project+" "+part[len(start):])
                    break
        if not note or note[1] in notes and note!=notes[note[1]]:return
        if note[1]=="рабочий проект":project=note[2]
        elif " проекта " in note[1]:project=note[1].split(" проекта ",1)[1]
        else:project=None
        notes[note[1]]=note
    return tuple(notes.values())

