"""Direct typed player adapter. Explicit opt-in only; no native input fallback."""
from __future__ import annotations
import math,re,time,threading
from dataclasses import dataclass,field
from jarvis import browser_bridge, browser_extension_adapter as adapter

class MediaUnavailable(RuntimeError):pass

@dataclass(frozen=True,slots=True)
class MediaReceipt:
    """Process-only attested result; no browser URL or peer in UI/log repr."""
    operation:str
    audio_label:str|None
    playing:bool
    provider:str|None
    document_id:str=field(repr=False)
    identity:tuple=field(repr=False)
    peer:object=field(repr=False,compare=False)
    generation:int=field(repr=False)
    issued_at:float=field(repr=False,compare=False)

_receipt_lock=threading.Lock()
_receipt_epoch=object()
_pending_receipt=None

def _take_receipt():
    global _receipt_epoch,_pending_receipt
    with _receipt_lock:
        previous=_pending_receipt
        _pending_receipt=None
        _receipt_epoch=object()
        return previous,_receipt_epoch

def _target_identity(identity):
    return (identity["windowId"],identity["tabId"],identity["expectedUrl"])

def enabled():
    return adapter.enabled()

def _stop(message):
    raise MediaUnavailable(message)

def _validated_state(value):
    if not isinstance(value,dict):_stop("Плеер не подтвердил своё состояние.")
    fields=("paused","ended","muted","captions","fullscreen")
    if any(type(value.get(k)) is not bool for k in fields):_stop("Состояние плеера неполное или некорректное. Проверьте загрузку видео.")
    numeric=("currentTime","duration","volume","rate")
    if any(k not in value for k in numeric):_stop("Состояние плеера неполное или некорректное. Проверьте загрузку видео.")
    if any(value.get(k) is not None and (type(value[k]) not in (int,float) or not math.isfinite(value[k])) for k in numeric):
        _stop("Состояние плеера неполное или некорректное. Проверьте загрузку видео.")
    if type(value.get("captionTracks")) is not int or value["captionTracks"]<0:
        _stop("Состояние плеера неполное или некорректное. Проверьте загрузку видео.")
    if value.get("volume") is not None and not 0<=value["volume"]<=1:_stop("Состояние плеера неполное или некорректное. Проверьте загрузку видео.")
    if any(value[k] is not None and value[k]<0 for k in ("currentTime","duration","rate")):_stop("Состояние плеера неполное или некорректное. Проверьте загрузку видео.")
    if value["currentTime"] is not None and value["duration"] is not None and value["currentTime"]>value["duration"]+2:_stop("Состояние плеера неполное или некорректное. Проверьте загрузку видео.")
    return value

_REASONS={
    "lostfilm_video_missing":("unavailable","\u0412 \u043f\u043b\u0435\u0435\u0440\u0435 LostFilm \u043d\u0435 \u043d\u0430\u0439\u0434\u0435\u043d\u043e \u0434\u043e\u0441\u0442\u0443\u043f\u043d\u043e\u0435 \u0432\u0438\u0434\u0435\u043e. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0437\u0430\u0433\u0440\u0443\u0437\u043a\u0443 \u043f\u043b\u0435\u0435\u0440\u0430; \u0435\u0441\u043b\u0438 \u043e\u043d \u0432\u044b\u0434\u0430\u0451\u0442 \u043e\u0448\u0438\u0431\u043a\u0443 404, \u043e\u0431\u043d\u043e\u0432\u0438\u0442\u0435 \u0441\u0435\u0440\u0438\u044e."),
    "lostfilm_play_unconfirmed":("unknown","\u041f\u043b\u0435\u0435\u0440 LostFilm \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u043b \u0434\u0432\u0438\u0436\u0435\u043d\u0438\u0435 \u0432\u0438\u0434\u0435\u043e. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u043f\u043b\u0435\u0435\u0440."),
    "resume_required":("unavailable","\u041f\u043b\u0435\u0435\u0440 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u043b \u043a\u043d\u043e\u043f\u043a\u0443 \u00ab\u041f\u0440\u043e\u0434\u043e\u043b\u0436\u0438\u0442\u044c \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440\u00bb. \u041d\u0438\u0447\u0435\u0433\u043e \u043d\u0435 \u0437\u0430\u043f\u0443\u0449\u0435\u043d\u043e."),
    "resume_unconfirmed":("unknown","\u041d\u0430\u0436\u0430\u043b \u00ab\u041f\u0440\u043e\u0434\u043e\u043b\u0436\u0438\u0442\u044c \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440\u00bb, \u043d\u043e \u0432\u043e\u0441\u043f\u0440\u043e\u0438\u0437\u0432\u0435\u0434\u0435\u043d\u0438\u0435 \u0441 \u0441\u043e\u0445\u0440\u0430\u043d\u0451\u043d\u043d\u043e\u0439 \u043f\u043e\u0437\u0438\u0446\u0438\u0438 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u043f\u043b\u0435\u0435\u0440."),
    "embedded_start_unconfirmed":("unknown","\u041f\u043e\u043f\u044b\u0442\u0430\u043b\u0441\u044f \u043d\u0430\u0436\u0430\u0442\u044c \u00ab\u0421\u043c\u043e\u0442\u0440\u0435\u0442\u044c\u00bb, \u043d\u043e \u043f\u043b\u0435\u0435\u0440 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u043b \u043d\u0430\u0447\u0430\u043b\u043e \u0432\u043e\u0441\u043f\u0440\u043e\u0438\u0437\u0432\u0435\u0434\u0435\u043d\u0438\u044f. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0437\u0430\u0433\u0440\u0443\u0437\u043a\u0443 \u0438\u043b\u0438 \u043d\u0430\u0436\u043c\u0438\u0442\u0435 \u043a\u043d\u043e\u043f\u043a\u0443 \u0432 \u0441\u0430\u043c\u043e\u043c \u043f\u043b\u0435\u0435\u0440\u0435. \u041f\u043e\u0432\u0442\u043e\u0440 \u0430\u0432\u0442\u043e\u043c\u0430\u0442\u0438\u0447\u0435\u0441\u043a\u0438 \u043d\u0435 \u0432\u044b\u043f\u043e\u043b\u043d\u044f\u043b\u0441\u044f."),
    "embedded_start_available":("unavailable","\u0412\u0441\u0442\u0440\u043e\u0435\u043d\u043d\u044b\u0439 \u043f\u043b\u0435\u0435\u0440 \u0435\u0449\u0451 \u043d\u0435 \u0437\u0430\u043f\u0443\u0449\u0435\u043d. \u0421\u043a\u0430\u0436\u0438\u0442\u0435 \u00ab\u0432\u043a\u043b\u044e\u0447\u0438 \u0441\u0435\u0440\u0438\u0430\u043b\u00bb \u0438\u043b\u0438 \u043d\u0430\u0436\u043c\u0438\u0442\u0435 \u00ab\u0421\u043c\u043e\u0442\u0440\u0435\u0442\u044c\u00bb \u0432\u0440\u0443\u0447\u043d\u0443\u044e."),
    "embedded_start_shadow_wrapper_missing":("unavailable","\u0412\u043d\u0443\u0442\u0440\u0435\u043d\u043d\u044f\u044f \u043e\u0431\u043b\u0430\u0441\u0442\u044c VK-\u043f\u043b\u0435\u0435\u0440\u0430 \u043d\u0430\u0439\u0434\u0435\u043d\u0430, \u043d\u043e \u043a\u043e\u043d\u0442\u0435\u0439\u043d\u0435\u0440 \u0443\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u044f \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d. \u041d\u0438\u0447\u0435\u0433\u043e \u043d\u0435 \u043d\u0430\u0436\u0438\u043c\u0430\u043b."),
    "embedded_start_shadow_unavailable":("unavailable","\u041f\u043b\u0435\u0435\u0440 \u043d\u0430\u0439\u0434\u0435\u043d, \u043d\u043e \u0431\u0440\u0430\u0443\u0437\u0435\u0440 \u043f\u043e\u043a\u0430 \u043d\u0435 \u043f\u0440\u0435\u0434\u043e\u0441\u0442\u0430\u0432\u0438\u043b \u0434\u043e\u0441\u0442\u0443\u043f \u043a \u0435\u0433\u043e \u0432\u043d\u0443\u0442\u0440\u0435\u043d\u043d\u0435\u0439 \u043e\u0431\u043b\u0430\u0441\u0442\u0438 \u0443\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u044f. \u041d\u0438\u0447\u0435\u0433\u043e \u043d\u0435 \u043d\u0430\u0436\u0438\u043c\u0430\u043b."),
    "embedded_start_no_control":("unavailable","\u0412 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d\u043d\u043e\u043c \u043f\u043b\u0435\u0435\u0440\u0435 \u043f\u043e\u043a\u0430 \u043d\u0435\u0442 \u043e\u0431\u044b\u0447\u043d\u043e\u0439 \u043a\u043d\u043e\u043f\u043a\u0438 \u0437\u0430\u043f\u0443\u0441\u043a\u0430. \u041f\u0440\u043e\u0432\u0435\u0440\u0438\u043b \u0437\u0430\u0433\u0440\u0443\u0437\u043a\u0443; \u043d\u0438\u0447\u0435\u0433\u043e \u043d\u0435 \u043d\u0430\u0436\u0438\u043c\u0430\u043b."),
    "embedded_start_structure":("unavailable","\u041a\u043d\u043e\u043f\u043a\u0430 \u0437\u0430\u043f\u0443\u0441\u043a\u0430 \u043d\u0430\u0439\u0434\u0435\u043d\u0430, \u043d\u043e \u0435\u0451 \u043f\u0440\u0438\u043d\u0430\u0434\u043b\u0435\u0436\u043d\u043e\u0441\u0442\u044c \u043a \u0435\u0434\u0438\u043d\u0441\u0442\u0432\u0435\u043d\u043d\u043e\u043c\u0443 \u043f\u043b\u0435\u0435\u0440\u0443 \u0438\u043b\u0438 \u0442\u0438\u043f \u0434\u0435\u0439\u0441\u0442\u0432\u0438\u044f \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u044b. \u041d\u0438\u0447\u0435\u0433\u043e \u043d\u0435 \u043d\u0430\u0436\u0438\u043c\u0430\u043b."),
    "embedded_start_hidden":("unavailable","\u041a\u043d\u043e\u043f\u043a\u0430 \u0437\u0430\u043f\u0443\u0441\u043a\u0430 \u0441\u043a\u0440\u044b\u0442\u0430 \u0438\u043b\u0438 \u043d\u0435 \u043f\u043e\u044f\u0432\u0438\u043b\u0430\u0441\u044c \u043f\u043e\u0441\u043b\u0435 \u043f\u0440\u043e\u043a\u0440\u0443\u0442\u043a\u0438 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d\u043d\u043e\u0433\u043e \u043f\u043b\u0435\u0435\u0440\u0430. \u041d\u0438\u0447\u0435\u0433\u043e \u043d\u0435 \u043d\u0430\u0436\u0438\u043c\u0430\u043b."),
    "embedded_start_occluded":("unavailable","\u041a\u043d\u043e\u043f\u043a\u0430 \u0437\u0430\u043f\u0443\u0441\u043a\u0430 \u043f\u043b\u0435\u0435\u0440\u0430 \u043f\u0435\u0440\u0435\u043a\u0440\u044b\u0442\u0430 \u043b\u0438\u0431\u043e \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u0430 \u0434\u043b\u044f \u0431\u0435\u0437\u043e\u043f\u0430\u0441\u043d\u043e\u0433\u043e \u043d\u0430\u0436\u0430\u0442\u0438\u044f. \u041d\u0438\u0447\u0435\u0433\u043e \u043d\u0435 \u043d\u0430\u0436\u0438\u043c\u0430\u043b."),
    "embedded_start_ambiguous":("unavailable","\u041d\u0430\u0439\u0434\u0435\u043d\u043e \u043d\u0435\u0441\u043a\u043e\u043b\u044c\u043a\u043e \u043f\u043e\u0434\u0445\u043e\u0434\u044f\u0449\u0438\u0445 \u043a\u043d\u043e\u043f\u043e\u043a \u0437\u0430\u043f\u0443\u0441\u043a\u0430 \u0438\u043b\u0438 \u043d\u0435\u043e\u0434\u043d\u043e\u0437\u043d\u0430\u0447\u043d\u0430\u044f \u0441\u0442\u0440\u0443\u043a\u0442\u0443\u0440\u0430 \u043f\u043b\u0435\u0435\u0440\u0430. \u041d\u0438\u0447\u0435\u0433\u043e \u043d\u0435 \u043d\u0430\u0436\u0438\u043c\u0430\u043b."),
    "embedded_start_required":("unavailable","Во встроенном плеере пока нет доступного видео. Если видна кнопка «Смотреть», нажмите её вручную. После загрузки повторите команду."),
    "player_missing":("unavailable","На странице не найден видимый видеоплеер. Откройте нужную серию, дождитесь появления плеера и повторите команду."),
    "player_ambiguous":("unavailable","На странице несколько видимых видеоплееров. Оставьте нужный плеер открытым или выберите одну серию; затем повторите команду."),
    "player_not_ready":("unavailable","Плеер найден, но видео ещё не готово. Дождитесь загрузки; при необходимости вручную нажмите Play, затем повторите команду."),
    "ad_active":("unavailable","Сейчас активна реклама. Дождитесь основного видео и повторите команду."),
    "challenge_unverified":("unavailable","Не удалось надёжно проверить состояние страницы. Проверьте, нет ли проверки «Антибот», и повторите команду после её завершения."),
    "provider_missing":("unavailable","\u0414\u043e\u0441\u0442\u0443\u043f\u043d\u044b\u0439 \u0432\u0441\u0442\u0440\u043e\u0435\u043d\u043d\u044b\u0439 \u043f\u043b\u0435\u0435\u0440 \u043d\u0435 \u043d\u0430\u0439\u0434\u0435\u043d. \u041f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u0432\u044b\u0431\u0440\u0430\u043d\u043d\u044b\u0439 LostFilm \u0438 \u0437\u0430\u0433\u0440\u0443\u0437\u043a\u0443 \u043f\u043b\u0435\u0435\u0440\u0430. \u041d\u0438\u0447\u0435\u0433\u043e \u043d\u0435 \u043d\u0430\u0436\u0438\u043c\u0430\u043b."),
    "provider_ambiguous":("unavailable","Видно несколько встроенных плееров или их нельзя однозначно сопоставить. Оставьте один нужный плеер и повторите команду."),
    "provider_unavailable":("unavailable","\u0412\u0441\u0442\u0440\u043e\u0435\u043d\u043d\u044b\u0439 \u043f\u043b\u0435\u0435\u0440 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u043b \u0434\u043e\u0441\u0442\u0443\u043f\u043d\u044b\u0439 \u0434\u043e\u043a\u0443\u043c\u0435\u043d\u0442. \u0415\u0441\u043b\u0438 LostFilm \u043d\u0435 \u0437\u0430\u0433\u0440\u0443\u0437\u0438\u043b\u0441\u044f \u0438\u043b\u0438 \u0432\u044b\u0434\u0430\u0451\u0442 \u043e\u0448\u0438\u0431\u043a\u0443, \u043e\u0442\u043a\u0440\u043e\u0439\u0442\u0435 \u0441\u0435\u0440\u0438\u044e \u0438 \u043f\u0440\u043e\u0432\u0435\u0440\u044c\u0442\u0435 \u043f\u043b\u0435\u0435\u0440 \u0432\u0440\u0443\u0447\u043d\u0443\u044e. \u041d\u0430\u0436\u0430\u0442\u0438\u0435 \u043d\u0435 \u0432\u044b\u043f\u043e\u043b\u043d\u044f\u043b\u043e\u0441\u044c."),
    "provider_permission":("provider_required","Для встроенного плеера нужен отдельный доступ. В меню расширения JARVIS нажмите «Проверить видеоплеер», затем «Разрешить доступ к плееру» и подтвердите запрос браузера. Повторите команду."),
    "autoplay_blocked":("unsupported","Браузер запретил автоматический запуск видео. Один раз вручную нажмите Play в нужном плеере; затем можно управлять им голосом."),
    "fullscreen_blocked":("unsupported","Браузер запретил переход в полноэкранный режим без жеста пользователя. Нажмите кнопку полноэкранного режима на самом плеере. Не повторяю действие автоматически."),
    "audio_unavailable":("unsupported","Плеер не показал однозначный выбор озвучки. Выберите её в меню плеера; ничего не менял."),
    "audio_not_found":("unsupported","Такая озвучка не подтверждена в меню. Назовите её точное название; ничего не менял."),
    "fullscreen_unavailable":("unsupported","Полноэкранный режим недоступен этому плееру или уже открыт другой элемент. Закройте другой полноэкранный режим либо используйте кнопку самого плеера."),
}

_STALE="Вкладка, адрес или документ плеера изменились. Откройте нужную серию, дождитесь загрузки и повторите команду."
_MANUAL="На странице требуется проверка «Антибот». Пройдите её вручную в браузере, затем повторите команду. JARVIS не обходит проверку."
_UNKNOWN="Плеер не подтвердил результат команды. Проверьте его текущее состояние перед повтором; автоматически команду не повторяю."

def _bridge_message(exc,action):
    code=getattr(exc,"code",None)
    # Cancellation states are authoritative only from the local queue, not remote error strings.
    if code in ("MEDIA_CANCELLED_BEFORE_CLAIM","MEDIA_CANCELLED_AFTER_CLAIM") and type(exc) is not browser_bridge.MediaAdmissionCancelled:code=None
    if code=="MEDIA_CANCELLED_BEFORE_CLAIM":return "Команда остановлена до отправки. Действие не начато."
    if code=="MEDIA_CANCELLED_AFTER_CLAIM":return "Команда остановлена. Действие могло быть выполнено; повторений не выполняю. Проверьте плеер."
    if code in ("STALE_TARGET","STALE_DOCUMENT","STALE_PROVIDER_DOCUMENT","TAB_UNAVAILABLE","WINDOW_UNAVAILABLE"):
        return _STALE
    if code=="PROVIDER_PERMISSION_REQUIRED":return _REASONS["provider_permission"][1]
    if code=="PROVIDER_AMBIGUOUS_OR_UNAVAILABLE":
        return "Встроенный плеер отсутствует или не подтверждён однозначно. Откройте нужную серию и проверьте доступ к встроенному плееру."
    if code=="PROVIDER_UNAVAILABLE":return _REASONS["provider_unavailable"][1]
    if code=="PLAYER_UNAVAILABLE":
        return "Расширение не подтвердило документ видеоплеера. Дождитесь загрузки страницы и убедитесь, что расширение подключено."
    if code=="UNSUPPORTED_MEDIA_SITE":
        return "Текущая страница не поддерживает прямое управление видеоплеером. Откройте страницу конкретной серии."
    if action=="probe":
        return "Не удалось подтвердить плеер. Проверьте подключение расширения, активную страницу и загрузку видео. Команда управления не отправлена."
    return _UNKNOWN

def _result(raw,identity,document_id=None,*,allow_embedded_start=False,allow_resume_probe=False):
    if not isinstance(raw,dict):_stop(_UNKNOWN)
    if (type(raw.get("tabId")) is not int or type(raw.get("windowId")) is not int
            or raw["tabId"]!=identity["tabId"] or raw["windowId"]!=identity["windowId"]
            or raw.get("url")!=identity["expectedUrl"]):
        _stop(_STALE)
    doc=raw.get("documentId")
    if not isinstance(doc,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",doc) or document_id is not None and doc!=document_id:
        _stop(_STALE)
    status=raw.get("status")
    reason=raw.get("reason")
    if status=="manual_required":_stop(_MANUAL)
    if status=="stale":_stop(_STALE)
    if (allow_embedded_start is True and document_id is None and status=="unavailable"
            and reason=="embedded_start_available" and "state" not in raw):
        episode=browser_bridge.spn_page_identity(identity["expectedUrl"])
        if episode not in (None,(0,0)):
            return doc,None
    if (allow_resume_probe is True and document_id is None and status=="unavailable"
            and reason=="resume_available" and "state" not in raw):
        episode=browser_bridge.spn_page_identity(identity["expectedUrl"])
        if episode not in (None,(0,0)):return doc,None
    # Reason codes are fixed and validated against status. Unknown or raw
    # strings never surface; old extensions with no reason retain safe text.
    if type(reason) is str and reason in _REASONS and _REASONS[reason][0]==status:
        _stop(_REASONS[reason][1])
    if status=="unsupported":
        _stop("Плеер не поддерживает действие или браузер его запретил. Используйте кнопку самого плеера; автоматически не повторяю.")
    if status=="provider_required":_stop(_REASONS["provider_permission"][1])
    if status=="unavailable":
        _stop("Не удалось однозначно подтвердить готовый видеоплеер. Дождитесь загрузки нужной серии, проверьте Play и доступ к встроенному плееру.")
    if status!="ok":_stop(_UNKNOWN)
    state=_validated_state(raw.get("state"))
    if "providerKind" in state:
        pos=browser_bridge.spn_page_identity(identity.get("expectedUrl"))
        if state["providerKind"]!="cdnvideohub" or not pos or not pos[0]:_stop(_UNKNOWN)
    return doc,state

def _request(identity,action,document_id=None,value=None,*,before_send=None,cancelled=None,allow_embedded_start=False,allow_resume_probe=False):
    if not enabled() or not browser_bridge.connected():
        _stop("\u041f\u0440\u044f\u043c\u043e\u0439 \u0440\u0435\u0436\u0438\u043c \u043d\u0435 \u043f\u043e\u0434\u043a\u043b\u044e\u0447\u0451\u043d. \u041f\u043e\u0434\u043a\u043b\u044e\u0447\u0438\u0442\u0435 \u0440\u0430\u0441\u0448\u0438\u0440\u0435\u043d\u0438\u0435; \u0430\u0432\u0442\u043e\u043c\u0430\u0442\u0438\u0447\u0435\u0441\u043a\u0438\u0439 \u043f\u0435\u0440\u0435\u0445\u043e\u0434 \u043a \u043a\u043b\u0438\u043a\u0430\u043c \u043e\u0442\u043a\u043b\u044e\u0447\u0451\u043d.")
    args={**identity,"action":action}
    if document_id is not None:args["documentId"]=document_id
    if value is not None:args["value"]=value
    try:
        if before_send is not None or cancelled is not None:
            raw=browser_bridge.request("media",timeout=10,before_send=before_send,cancelled=cancelled,**args)
        else:raw=browser_bridge.request("media",timeout=10,**args)
    except (browser_bridge.BridgeError,RuntimeError,OSError,ValueError) as exc:
        _stop(_bridge_message(exc,action))
    return _result(raw,identity,document_id,allow_embedded_start=allow_embedded_start is True and action=="probe",allow_resume_probe=allow_resume_probe is True and action=="resumeProbe")

def _request_guarded(identity,action,document_id,value=None,*,cancel_check,cancel_events=()):
    """Exact media mutation only. Capture global STOP and source-owner Events.

    The full caller guard runs before admission, never on the polling worker.
    The worker sees only the captured Event flags and the existing typed target.
    No retry/rollback claim is made after a worker claims an operation.
    """
    from . import task_cancel
    if (action=="probe" or not callable(cancel_check) or type(cancel_events) is not tuple
            or len(cancel_events)>2 or len({id(event) for event in cancel_events})!=len(cancel_events)
            or not all(isinstance(event,threading.Event) for event in cancel_events)):
        _stop("Проигрыватель: нет подтверждённого контекста команды.")
    generation=task_cancel.generation()
    local=threading.Event()
    events=(local,*cancel_events)
    with task_cancel.bind(local,generation):
        def before_send():
            try:
                stopped=(not task_cancel.admitted() or not task_cancel.current(generation)
                         or any(threading.Event.is_set(event) for event in events) or bool(cancel_check()))
            except Exception:stopped=True
            if stopped:
                local.set()
                raise browser_bridge.MediaAdmissionCancelled()
        try:before_send()
        except browser_bridge.BridgeError as exc:_stop(_bridge_message(exc,action))
        reply=_request(identity,action,document_id,value,before_send=before_send,cancelled=events)
        # A STOP after claim/receipt cannot be reported as a confirmed success.
        try:before_send()
        except browser_bridge.BridgeError:
            _stop(_bridge_message(browser_bridge.MediaAdmissionCancelled(claimed=True),action))
        return reply


def probe(tab,*,allow_embedded_start=False):
    if not enabled():_stop("Прямой режим не выбран. Включите режим расширения JARVIS в настройках.")
    identity=adapter.pin(tab)
    if not tab.get("active"):_stop("Выберите активную вкладку нужной серии в подключённом окне браузера.")
    doc,state=(_request(identity,"probe",allow_embedded_start=True) if allow_embedded_start is True else _request(identity,"probe"))
    return identity,doc,state

def control(tab,action,*,cancel_check=None,cancel_events=()):
    """Bind probe and one typed action to one authenticated peer and admission."""
    from . import task_cancel
    # Any ordinary intervening media command invalidates an unused preferred
    # audio follow-up receipt. Existing public result contract is unchanged.
    _take_receipt()
    generation=task_cancel.generation()
    def initially_stopped():
        return (not task_cancel.admitted() or not task_cancel.current(generation)
                or (cancel_check is not None and cancel_check()))
    if initially_stopped():_stop("Команда отменена до управления плеером.")
    with browser_bridge.bound_peer():
        peer=browser_bridge.observation_epoch()
        def stopped():
            return (initially_stopped() or peer is None or not enabled()
                    or browser_bridge.observation_epoch()!=peer)
        if stopped():_stop("Подключение или команда изменились. Управление не отправлено.")
        return _control_bound(tab,action,cancel_check=stopped,cancel_events=cancel_events)

def control_with_receipt(tab,action,*,required=None,cancel_check,cancel_events=()):
    """Explicit host-owned SPN start/audio result with one-use follow-up pin.

    No generic media, model or text is accepted as authority. The optional
    receipt can only be consumed once for audio after a confirmed play on
    the exact active episode, authenticated peer and provider document.
    """
    global _pending_receipt
    from . import task_cancel
    previous,epoch=_take_receipt()
    generation=task_cancel.generation()
    is_start=type(action) is str and action in ("play","start")
    is_audio=(type(action) is tuple and len(action)==2 and action[0]=="audio-track" and type(action[1]) is str)
    if not (is_start or is_audio) or not callable(cancel_check) or not task_cancel.owned(generation):
        _stop(_UNKNOWN)
    if required is not None and (required is not previous or type(required) is not MediaReceipt or not is_audio
                                or required.operation!="play" or not required.playing or required.provider!="cdnvideohub" or required.generation!=generation
                                or time.monotonic()-required.issued_at>15):
        _stop(_STALE)
    with browser_bridge.bound_peer():
        peer=browser_bridge.observation_epoch()
        def stopped():
            return (_receipt_epoch is not epoch or not task_cancel.owned(generation) or peer is None or not enabled()
                    or browser_bridge.observation_epoch()!=peer or bool(cancel_check()))
        if stopped():_stop(_UNKNOWN)
        identity=adapter.pin(tab);target=_target_identity(identity)
        pos=browser_bridge.spn_page_identity(identity["expectedUrl"])
        if not pos or not pos[0] or tab.get("active") is not True:_stop(_STALE)
        if required is not None and (required.peer!=peer or required.identity!=target):_stop(_STALE)
        captured=[]
        def observe(pinned,doc,op,after):
            if stopped() or _target_identity(pinned)!=target or type(doc) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",doc):return
            provider="cdnvideohub" if after.get("providerKind")=="cdnvideohub" else None
            if op=="audioTrack" and provider!="cdnvideohub":return
            label=after["audioSelection"]["label"] if op=="audioTrack" else None
            captured.append(MediaReceipt(op,label,after["paused"] is False and after["ended"] is False,provider,doc,target,peer,generation,time.monotonic()))
        result=_control_bound(tab,action,cancel_check=stopped,cancel_events=cancel_events,
                              _required_document=required.document_id if required is not None else None,
                              _required_target=target,_required_provider="cdnvideohub" if is_audio else None,_observe=observe)
        if stopped() or len(captured)!=1:_stop(_UNKNOWN)
        receipt=captured[0]
        if required is not None and receipt.document_id!=required.document_id:_stop(_STALE)
        with _receipt_lock:
            if _receipt_epoch is not epoch:_stop(_UNKNOWN)
            if receipt.operation=="play":_pending_receipt=receipt
        return result,receipt


def _control_bound(tab,action,*,cancel_check=None,cancel_events=(),_required_document=None,_required_target=None,_required_provider=None,_observe=None):
    """Translate one existing SPN/native semantic action into typed DOM command.
    Probe is read-only; each requested mutation is attempted at most once.
    Caller may convert MediaUnavailable to apps.Problem; no raw-input fallback.
    """
    if cancel_check is None and (type(cancel_events) is not tuple or cancel_events):
        _stop("Invalid partial media admission")
    if cancel_check is not None and cancel_check():_stop("Команда плееру отменена до отправки.")
    if action=="resume-saved":
        from . import task_cancel,action_links
        generation=task_cancel.generation()
        if not task_cancel.owned(generation) or not callable(cancel_check) or cancel_check():_stop(_UNKNOWN)
        identity=adapter.pin(tab);episode=browser_bridge.spn_page_identity(identity["expectedUrl"])
        if not episode or not episode[0] or tab.get("active") is not True:_stop(_STALE)
        doc,empty=_request(identity,"resumeProbe",allow_resume_probe=True)
        if empty is not None or not action_links.matches(identity,doc) or cancel_check():_stop(_UNKNOWN)
        _,after=_request_guarded(identity,"resumeSaved",doc,cancel_check=cancel_check,cancel_events=cancel_events)
        if (cancel_check() or after.get("providerKind")!="cdnvideohub" or after["paused"] is not False or after["ended"] is not False
                or after.get("currentTime") is None or after["currentTime"]<=5):_stop(_REASONS["resume_unconfirmed"][1])
        action_links.observed(identity,doc,"play")
        return "\u041f\u0440\u043e\u0434\u043e\u043b\u0436\u0435\u043d\u0438\u0435 \u043f\u0440\u043e\u0441\u043c\u043e\u0442\u0440\u0430 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e."
    can_start=action in ("play","start") and callable(cancel_check)
    identity,doc,state=probe(tab,allow_embedded_start=True) if can_start else probe(tab)
    from . import action_links
    if not action_links.matches(identity,doc):_stop(_UNKNOWN)
    if _required_target is not None and _target_identity(identity)!=_required_target:_stop(_STALE)
    if _required_document is not None and doc!=_required_document:_stop(_STALE)
    if _required_provider is not None and (state or {}).get("providerKind")!=_required_provider:_stop(_STALE)
    if state is None and not can_start:_stop(_UNKNOWN)
    value=None
    if type(action) is int:
        if not 1<=abs(action)<=600:_stop("Перемотка выходит за допустимый диапазон.")
        op,value="seek",action
    elif action in ("play","pause","fullscreen"):
        op=action
    elif action=="fullscreen_off":op="exitFullscreen"
    elif action=="start":op="play"
    elif isinstance(action,tuple) and len(action)==2:
        name,raw=action
        mapping={"restart":"restart","play-toggle":"toggle","mute":"mute","unmute":"unmute",
                 "volume-set":"volume","speed-set":"speed","captions-on":"subtitles",
                 "captions-off":"subtitles","captions-toggle":"subtitles"}
        if name=="audio-track":
            pos=browser_bridge.spn_page_identity(identity.get("expectedUrl"))
            if (not pos or not pos[0] or type(raw) is not str
                    or (raw!="next" and not re.fullmatch(r"name:[a-zа-я0-9][a-zа-я0-9 -]{0,63}",raw))):
                _stop(_REASONS["audio_unavailable"][1])
            op,value="audioTrack",raw
            if state.get("audioControl")=="chip":
                # Separate acknowledgement provides host STOP gate between
                # opening the observed menu and selecting a row.
                if not callable(cancel_check) or cancel_check():_stop(_REASONS["audio_unavailable"][1])
                _,menu=_request_guarded(identity,"audioMenu",doc,cancel_check=cancel_check,cancel_events=cancel_events)
                if cancel_check() or menu.get("audioControl")!="chip-ready":_stop(_UNKNOWN)
        elif name=="fullscreen-toggle":op="exitFullscreen" if state["fullscreen"] else "fullscreen"
        elif name in ("volume-up","volume-down","speed-up","speed-down"):
            op="volume" if name.startswith("volume") else "speed"
            prior=state.get("volume" if op=="volume" else "rate")
            if prior is None:_stop("Плеер не передал текущее состояние.")
            value=max(0,min(1,prior+(.1 if name.endswith("up") else -.1))) if op=="volume" else max(.5,min(2,prior+(.25 if name.endswith("up") else -.25)))
        elif name in mapping:
            op=mapping[name]
            if op in ("volume","speed"):
                try:value=float(raw)
                except (TypeError,ValueError,OverflowError):_stop("Некорректное значение для плеера.")
            elif op=="subtitles":
                if name=="captions-toggle":value=not state["captions"]
                else:value=name=="captions-on"
        else:_stop("Это действие не поддерживается прямым управлением плеером.")
    else:_stop("Это действие не поддерживается прямым управлением плеером.")
    if op=="volume" and (type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=1):_stop("Громкость выходит за допустимый диапазон.")
    if op=="speed" and (type(value) not in (int,float) or not math.isfinite(value) or not .5<=value<=2):_stop("Поддерживается скорость воспроизведения от 0,5 до 2.")
    if op=="seek" and not state["paused"] and (state.get("rate") is None or state["rate"]<=0):
        _stop("Плеер не подтвердил скорость воспроизведения. Перемотку не отправляю.")
    if op in ("seek","restart") and (state.get("currentTime") is None or state.get("duration") is None or state["duration"]<=0):
        _stop("Плеер не подтвердил длительность видео. Перемотку не отправляю.")
    if cancel_check is not None and cancel_check():_stop("Команда плееру отменена до отправки.")
    center=(state or {}).get("startPhase")
    if can_start and center in ("center-watch","center-video"):
        pos=browser_bridge.spn_page_identity(identity.get("expectedUrl"))
        if not pos or not pos[0] or state.get("paused") is not True or state.get("ended") is not False:_stop(_UNKNOWN)
        _,centered=_request_guarded(identity,"playCenter",doc,cancel_check=cancel_check,cancel_events=cancel_events)
        if cancel_check():_stop(_UNKNOWN)
        phase=centered.get("startPhase")
        if phase=="clicked-playing" and centered.get("paused") is False and centered.get("ended") is False:
            action_links.observed(identity,doc,"play")
            if _observe is not None:_observe(identity,doc,"play",centered)
            return ("Воспроизведение подтверждено. Полный экран можно включить отдельно." if action=="start" else True)
        if phase!="clicked-paused" or centered.get("paused") is not True or centered.get("ended") is not False:_stop(_UNKNOWN)
        state=centered
        if cancel_check():_stop(_UNKNOWN)
    before_mutation=time.monotonic()
    if cancel_check is None:
        _,after=_request(identity,op,doc,value)
    else:
        _,after=_request_guarded(identity,op,doc,value,cancel_check=cancel_check,cancel_events=cancel_events)
    if cancel_check is not None and cancel_check():_stop("Команда остановлена. Действие могло быть отправлено; результат не подтверждаю. Проверьте плеер.")
    if after.get("startPhase")=="clicked-paused":
        # Existing no-video Watch click revealed a fresh paused transport.
        pos=browser_bridge.spn_page_identity(identity.get("expectedUrl"))
        if not can_start or state is not None or not pos or not pos[0] or after.get("paused") is not True or after.get("ended") is not False or cancel_check():_stop(_UNKNOWN)
        _,after=_request_guarded(identity,"play",doc,cancel_check=cancel_check,cancel_events=cancel_events)
        if cancel_check() or after.get("startPhase") is not None:_stop(_UNKNOWN)
    elapsed=max(0,time.monotonic()-before_mutation)
    # The endpoint confirms direct DOM state after mutation, and we also
    # verify absolute values/boolean states here before claiming success.
    ok=True
    if op=="play":ok=after["paused"] is False and after["ended"] is False
    elif op=="pause":ok=after["paused"] is True
    elif op=="toggle":ok=after["paused"]!=state["paused"] and (after["paused"] is True or after["ended"] is False)
    elif op=="fullscreen":ok=after["fullscreen"] is True
    elif op=="exitFullscreen":ok=after["fullscreen"] is False
    elif op=="mute":ok=after["muted"] is True
    elif op=="unmute":ok=after["muted"] is False
    elif op=="volume":ok=after.get("volume") is not None and abs(after["volume"]-value)<.01
    elif op=="speed":ok=after.get("rate") is not None and abs(after["rate"]-value)<.01
    elif op=="subtitles":ok=after["captions"] is value
    elif op=="audioTrack":
        receipt=after.get("audioSelection")
        ok=type(receipt) is dict and set(receipt)=={"mode","before","after","count","label"}
        if ok:
            before,selected,count,label=(receipt[k] for k in ("before","after","count","label"))
            ok=(receipt["mode"] in ("menu","tracks") and all(type(v) is int for v in (before,selected,count))
                and 2<=count<=32 and 0<=before<count and 0<=selected<count and type(label) is str
                and bool(re.fullmatch(r"[a-zа-я0-9][a-zа-я0-9 -]{0,63}",label))
                and (selected==(before+1)%count if value=="next" else label==value[5:]))
    elif op=="restart":ok=after.get("currentTime") is not None and 0<=after["currentTime"]<=2
    elif op=="seek":
        prior,duration,actual=state.get("currentTime"),state.get("duration"),after.get("currentTime")
        ok=prior is not None and duration is not None and duration>0 and actual is not None
        if ok:
            target=max(0,min(duration,prior+value));delta=target-prior
            # A moving player may advance naturally while the bridge replies.
            # Require displacement beyond every plausible natural-forward
            # movement (rate × elapsed), not just proximity to the target.
            natural=0 if state["paused"] else elapsed*state["rate"]
            travel=actual-prior
            threshold=min(.25,abs(delta)*.25)
            if abs(delta)<.05:
                directional=abs(actual-target)<=.5  # already at the boundary
            elif delta>0:
                directional=travel>min(duration-prior,natural)+threshold
            else:
                directional=travel<-threshold
            ok=directional and target-1.5<=actual<=min(duration,target+natural+1.5)
    if cancel_check is not None and cancel_check():_stop("Команда остановлена; результат не подтверждаю. Проверьте плеер.")
    if not ok:_stop("Результат не подтверждён. Проверьте текущее состояние плеера перед повтором.")
    action_links.observed(identity,doc,op)
    if _observe is not None and op in ("play","audioTrack"):_observe(identity,doc,op,after)
    if op=="audioTrack":
        if after["audioSelection"]["mode"]=="menu":
            return "Выбор озвучки в меню плеера подтверждён."
        return "Выбор аудиодорожки подтверждён."
    if action=="start":
        # Explicit start uses the direct transport; browser fullscreen requires
        # a separate user-authorized command and may be gesture-restricted.
        return "\u0412\u043e\u0441\u043f\u0440\u043e\u0438\u0437\u0432\u0435\u0434\u0435\u043d\u0438\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u043e. \u041f\u043e\u043b\u043d\u044b\u0439 \u044d\u043a\u0440\u0430\u043d \u043c\u043e\u0436\u043d\u043e \u0432\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u043e\u0442\u0434\u0435\u043b\u044c\u043d\u043e."
    return True
