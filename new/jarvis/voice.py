"""Играет voice/<имя>.wav. Если файла нет, короткий сигнал."""
from . import assistant_name as identity
import glob, os, random, winsound, json, threading, hashlib, time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
import stat
from pathlib import Path
from .paths import data_path
from . import tts_worker, silero_tts

RESOURCE_ROOT = Path(os.environ.get("JARVIS_RESOURCE_DIR", Path(__file__).resolve().parent.parent))
RESOURCE_VOICE = RESOURCE_ROOT / "voice"
# Older installations may keep recorded speech under resources/voice. Search both
# layouts so an update never makes an existing voice bank disappear from playback.
RESOURCE_VOICE_DIRS = [RESOURCE_VOICE, RESOURCE_ROOT / "resources" / "voice",
                       Path(__file__).resolve().parent.parent / "resources" / "voice"]
GENERATED_VOICE = data_path("voice")
GENERATED_VOICE.mkdir(parents=True, exist_ok=True)

def voice_files(pattern):
    found = []
    seen_folders = set()
    for folder in RESOURCE_VOICE_DIRS + [GENERATED_VOICE]:
        # Source installs may list the exact same resource path twice.
        # Retain folder/path order; never cache results across calls.
        folder_key = str(folder)
        if folder_key in seen_folders:
            continue
        seen_folders.add(folder_key)
        for path in glob.glob(str(folder / pattern)):
            if path not in found:
                found.append(path)
    return found

def voice_file(name):
    for folder in RESOURCE_VOICE_DIRS:
        resource = folder / name
        if resource.is_file():
            return resource
    return GENERATED_VOICE / name

# ---------- длинные ответы, которые можно прервать ----------
LONG = 160                       # длиннее — это уже чтение
_stop = threading.Event()
_read_lock = threading.Lock()
_reading_state_lock = threading.Lock()
_reading = None                  # кусок текста, который сейчас звучит
_speech_requests = set()        # current and queued owned cancellation tokens
_speech_owner = threading.local()
_silero_prepare_ticket = None   # explicit, silent and lower priority than speech

def is_reading():
    with _reading_state_lock:
        return _reading is not None

def reading_text():
    with _reading_state_lock:
        return _reading if not _stop.is_set() else None

def speech_snapshot():
    """Atomic active generation for microphone stop recognition."""
    with _reading_state_lock:
        return (_stop, _reading) if _reading is not None and not _stop.is_set() else (None, None)


def stop_speaking(expected_event=None):
    """Cancel only current and already-queued speech; future requests remain independent."""
    with _reading_state_lock:
        if expected_event is not None and (_stop is not expected_event or _stop.is_set() or _reading is None):
            return False
        active = _reading is not None and not _stop.is_set()
        queued = any(not request.is_set() for request in _speech_requests)
        if not active and not queued:
            return False
        for request in _speech_requests:
            request.set()
        _stop.set()
        return True


def reserve_speech(request):
    """Register an owned deferred request before its worker can start."""
    with _reading_state_lock:
        if not request.is_set():
            if _silero_prepare_ticket is not None:_silero_prepare_ticket.event.set()
            _speech_requests.add(request)


def release_speech(request):
    with _reading_state_lock:_speech_requests.discard(request)


@contextmanager
def _speech_session(text, request=None):
    """Register cancellation before waiting for the serialized speech slot."""
    global _reading, _stop
    nested = getattr(_speech_owner, "event", None)
    if nested is not None:
        yield nested
        return
    if request is None:
        request = threading.Event()
    with _reading_state_lock:
        # A user-requested silent preparation never delays actual speech.
        if _silero_prepare_ticket is not None:
            _silero_prepare_ticket.event.set()
        _speech_requests.add(request)
    try:
        with _read_lock:
            # Let a just-accepted wake cue finish before the response. This is
            # bounded and cancellable; the command itself never waits.
            cue_done = globals().get("_wake_cue_done")
            if cue_done is not None and not cue_done.is_set():
                cue_deadline = time.monotonic() + .42
                while not request.is_set() and not cue_done.wait(.01) and time.monotonic() < cue_deadline:
                    pass
            with _reading_state_lock:
                active = not request.is_set()
                if active:
                    _stop = request
                    _reading = str(text).lower().replace("ё", "е")
            if not active:
                yield request
                return
            _speech_owner.event = request
            try:
                yield request
            finally:
                del _speech_owner.event
                with _reading_state_lock:
                    _reading = None
                    _stop = threading.Event()
    finally:
        with _reading_state_lock:
            _speech_requests.discard(request)

def chunks(text, limit=220):
    """Делит статью по предложениям, чтобы начинать читать сразу и быстро останавливаться."""
    parts = []
    for sentence in re.split(r"(?<=[.!?…])\s+", " ".join(text.split())):
        while len(sentence) > limit:
            cut = max(sentence.rfind(", ", 0, limit), sentence.rfind(" ", 0, limit))
            cut = cut if cut > 0 else limit
            parts.append(sentence[:cut + 1].strip())
            sentence = sentence[cut + 1:].strip()
        if parts and len(parts[-1]) + len(sentence) < limit:
            parts[-1] += " " + sentence
        elif sentence:
            parts.append(sentence)
    return parts

def read_long(text, *, request=None, voice_profile=None):
    global _reading
    with _speech_session("", request) as stop_event:
        profile = speech_profile() if voice_profile is None else voice_profile
        if stop_event.is_set() or profile != speech_profile():
            return
        if profile["backend"] == "silero":
            _require_eugene(profile)
            # Only a complete exact fixed app phrase may use a verified asset;
            # never substitute a clip for a dynamic tail or individual chunk.
            from .eugene_assets import verified_static_wav
            try:asset=verified_static_wav(text,profile,resource_root=RESOURCE_ROOT)
            except Exception:asset=None  # invalid/missing asset -> same live Eugene
            if stop_event.is_set() or profile != speech_profile():return
            if asset is not None:
                with _reading_state_lock:_reading=str(text).lower().replace("ё","е")
                if not stop_event.is_set() and profile==speech_profile():play_wav(asset)
                return  # never replay a possibly partially played asset
        folder = None
        quarantine = False
        job = None
        try:
            folder = tempfile.mkdtemp(prefix="jarvis_read_")
            pool = ThreadPoolExecutor(1)
            try:
                def prepare(n, part):
                    tts_worker.check_cancel(stop_event)
                    if profile != speech_profile():
                        raise tts_worker.SpeechCancelled("Speech profile changed")
                    path = os.path.join(folder, f"{n}.wav")
                    if profile["backend"] == "silero":
                        synth(part, path, cancel_event=stop_event, voice_profile=profile)
                    else:
                        synth(part, path, cancel_event=stop_event, voice_profile=profile)
                    tts_worker.check_cancel(stop_event)
                    return path
                # Smaller Silero batches reduce time to first audio on older CPUs.
                parts = chunks(text, limit=80) if profile["backend"] == "silero" else chunks(text)
                job = pool.submit(prepare, 0, parts[0]) if parts else None
                for n, part in enumerate(parts):
                    while not job.done() and not stop_event.wait(.05):
                        pass
                    if stop_event.is_set():
                        break
                    try:
                        path = job.result()
                        tts_worker.check_cancel(stop_event)
                        job = pool.submit(prepare, n+1, parts[n+1]) if n+1 < len(parts) else None
                        with _reading_state_lock:
                            _reading = part.lower().replace("ё", "е")
                        try:
                            if not stop_event.is_set() and profile == speech_profile():
                                play_wav(path)
                        finally:
                            try:
                                os.remove(path)
                            except OSError:
                                pass
                    except tts_worker.SpeechCancelled:
                        break
                    except tts_worker.SpeechProcessUnreaped:
                        quarantine = True
                        break
                    except Exception as exc:
                        print("чтение:", exc)
                        break
            finally:
                pool.shutdown(wait=True, cancel_futures=True)
                # Stop can break the loop before consuming its sole future.
                # Check the finished future before deleting any output it owns.
                if job is not None and not job.cancelled() and job.done():
                    if isinstance(job.exception(), tts_worker.SpeechProcessUnreaped):
                        quarantine = True
        finally:
            if folder is not None and not quarantine:
                try:
                    for path in Path(folder).glob("*.wav"):
                        try:
                            path.unlink()
                        except OSError:
                            pass
                    os.rmdir(folder)
                except OSError:
                    pass
            elif quarantine:
                print("Speech child exit unconfirmed; temporary WAV directory retained.")


_WAKE_ACKS = {
    # Use the existing short affirmative recordings for wake-word acknowledgement.
    # The user prefers the existing short affirmative wake recordings.
    "yes1": "Да, сэр.",
    "yes2": "Да, сэр.",
}
_last_wake_ack = None

def _has_voice_files(pattern):
    """Existence-only bank lookup; preserve glob matching and folder priority."""
    seen_folders = set()
    for folder in RESOURCE_VOICE_DIRS + [GENERATED_VOICE]:
        folder_key = str(folder)
        if folder_key in seen_folders:
            continue
        seen_folders.add(folder_key)
        matches = glob.iglob(str(folder / pattern))
        try:
            if next(matches, None) is not None:
                return True
        finally:
            matches.close()
    return False

def choose_wake_ack():
    """Выбирает одну из уже записанных реплик и избегает повтора подряд."""
    global _last_wake_ack
    available = []
    for key in _WAKE_ACKS:
        if _has_voice_files("x_" + key + "*.wav") or _has_voice_files(key + "*.wav"):
            available.append(key)
    if not available:
        # Keep a natural acknowledgement as a fallback if the affirmative WAVs
        # are missing from a damaged installation.
        if _has_voice_files("x_wake*.wav") or _has_voice_files("wake*.wav"):
            return "wake", "Слушаю вас."
        return "yes1", "Да, сэр."
    candidates = [key for key in available if key != _last_wake_ack] or available
    key = random.choice(candidates)
    _last_wake_ack = key
    return key, _WAKE_ACKS[key]

def say(name, wait=True):
    files = voice_files(name + "*.wav")
    if files:
        play_wav(random.choice(files), wait)
    else:
        winsound.Beep(900 if name != "error" else 300, 120)

import subprocess

def _load_voice_catalog():
    """Loads the versioned phrase bank shipped with the application."""
    for folder in RESOURCE_VOICE_DIRS:
        catalog_path = folder / "voice_catalog.json"
        if catalog_path.is_file():
            try:
                payload = json.loads(catalog_path.read_text(encoding="utf-8"))
                entries = payload.get("phrases", []) if isinstance(payload, dict) else []
                return {str(item["key"]): item for item in entries
                        if isinstance(item, dict) and item.get("key") and item.get("file")}
            except Exception as exc:
                print("[voice] Не удалось прочитать voice_catalog.json:", exc)
                return {}
    return {}

VOICE_CATALOG_BY_KEY = _load_voice_catalog()
REQUIRED_RECORDED_KEYS = frozenset(VOICE_CATALOG_BY_KEY)
_MISSING_RECORDED_WARNINGS = set()
VOICE_CATALOG_PROBLEMS = set()

def _missing_required_recording(key):
    """Stops silent TTS substitution when a catalogued fixed prompt is missing."""
    if key not in REQUIRED_RECORDED_KEYS:
        return False
    if key not in _MISSING_RECORDED_WARNINGS:
        _MISSING_RECORDED_WARNINGS.add(key)
        item = VOICE_CATALOG_BY_KEY.get(key, {})
        print(f"[voice] ОБЯЗАТЕЛЬНАЯ ЗАПИСЬ ОТСУТСТВУЕТ: {key} -> {item.get('file', '?')}")
    try:
        winsound.Beep(420, 120)
    except Exception:
        pass
    return True

def validate_voice_catalog():
    """Checks every catalogued WAV once at startup and reports missing/invalid files."""
    missing, invalid = [], []
    for key, item in VOICE_CATALOG_BY_KEY.items():
        files = voice_files(str(item.get("file", "")))
        if not files:
            missing.append(key)
            continue
        try:
            with wave.open(files[0], "rb") as wav:
                if (wav.getnchannels(), wav.getframerate(), wav.getsampwidth()) != (1, 24000, 2):
                    invalid.append(key)
        except Exception:
            invalid.append(key)
    print(f"[voice] Каталог реплик: {len(VOICE_CATALOG_BY_KEY)}; отсутствуют: {len(missing)}; неверный WAV: {len(invalid)}")
    if missing:
        print("[voice] Нет файлов:", ", ".join(missing))
    if invalid:
        print("[voice] Повреждённые или неподходящие WAV:", ", ".join(invalid))
    global VOICE_CATALOG_PROBLEMS
    VOICE_CATALOG_PROBLEMS = set(missing + invalid)
    return {"total": len(VOICE_CATALOG_BY_KEY), "missing": missing, "invalid": invalid}

def play(key, *, request=None):
    """Play the recorded phrase in a cancellable speech session."""
    text = VOICE_CATALOG_BY_KEY.get(key, {}).get("text", "")
    selected=speech_profile()
    if selected["backend"]=="silero":
        # A requested Eugene voice must never play a legacy recorded phrase.
        # Existing catalog text is the exact fixed source; unknown keys are
        # not guessed (caller can give its normal generic acknowledgement).
        try:_require_eugene(selected)
        except silero_tts.Unavailable as exc:
            print("[voice]",str(exc));return False
        if not text:text=_WAKE_ACKS.get(key,"")
        if not text and key=="cancel":text="Отменено."
        if not text:return False
        try:read_long(text,request=request,voice_profile=selected)
        except (tts_worker.SpeechCancelled,tts_worker.SpeechProcessUnreaped,silero_tts.Unavailable,OSError):return False
        return True
    with _speech_session(text, request) as stop_event:
        if stop_event.is_set() or selected!=speech_profile():
            return True
        return _play_recorded(key)


def _play_recorded(key):
    """Plays a recorded phrase, preferring personal x_<key> overrides."""
    entry = VOICE_CATALOG_BY_KEY.get(key)
    if entry:
        if key in VOICE_CATALOG_PROBLEMS:
            return False
        # Preserve exactly the personal -> packaged -> legacy precedence.
        # Do not scan a lower-priority bank when the selected tier exists.
        files = (voice_files("x_" + key + "*.wav")
                 or voice_files(str(entry.get("file", key + ".wav")))
                 or voice_files(key + "*.wav"))
        if files:
            play_wav(random.choice(files))
            return True
        return False
    if voice_files("x_" + key + "*.wav"):
        say("x_" + key)
        return True
    if voice_files(key + "*.wav"):
        say(key)
        return True
    return False

TEXTS = [(r"не открывали браузер", "browser_closed"), (r"Скажите «да»", "confirm"),
         (r"^Готов к работе\. Слушаю вас", "start"), (r"^Слушаю вас", "wake"), (r"^Да, сэр", "yes1"), (r"^Я здесь", "here"),
         (r"^Переключаю видео", "yt_next"),
         (r"^Выполняю команду YouTube", "yt_action"),
         (r"^Нашёл видео, но", "yt_found_error"), (r"^Давайте! Камень, ножницы или бумага", "rps_start"),
         (r"^Я не расслышал выбор", "rps_repeat"), (r"^Хорошо, игру отменяю", "rps_cancel"),
         (r"^Не смог активировать окно Discord", "discord_focus_error"),
         (r"^Микрофон уже выключен", "mic_already_off"), (r"^Микрофон уже включён", "mic_already_on"),
         (r"^Не нашёл кнопку микрофона в Discord", "mic_button_error"),
         (r"^Не смог подтвердить состояние микрофона в Discord", "mic_state_error"),
         (r"^Демонстрация уже идёт", "share_already_on"),
         (r"^Сам кнопку не нашёл", "share_button_error"),
         (r"^Нажатие выполнено, но Discord не подтвердил", "share_state_error"),
         (r"^Открытых окон браузера не найдено", "browser_none"),
         (r"^В браузере нет открытых вкладок", "no_tab"),
         (r"^Не все окна браузера закрылись", "browser_close_error"),
         (r"^Проводник не открыт", "explorer_none"),
         (r"^Не все окна проводника закрылись", "explorer_close_error"),
         (r"^Таймер поставлен|^Напомню", "timer_set"), (r"таймер сработал", "timer_done"), (r"пора вставать", "wake"),
         (r"системы в норме", "how"), (r"Всегда пожалуйста", "thanks"), (r"^Спокойной ночи", "night"),
         (r"^До свидания", "bye"), (r"^Хорошего дня", "day")]

ACTIONS = [(r"корзин", "bin"), (r"перезагру", "reboot"), (r"выключи (компьютер|комп|пк)", "off"), (r"заблокируй", "lock"),
           (r"выключи игровой", "game_off"), (r"игров\w+ режим|поиграем$", ("game_on", "luck")),
           (r"(выключи|останови).*(демонстрац|трансляц|стрим)", "share_off"), (r"демонстрац|трансляц|стрим|мой экран", "share_on"),
           (r"наушник|заглуш", "deafen"), (r"микрофон|мут|мьют", "mic"), (r"выйди из", "leave"), (r"(зайди|перейди) (в|на) канал", "join"),
           (r"(ответь|прими).*звонок", "call_yes"), (r"(сбрось|отклони) звонок", "call_no"),
           (r"закрой.*вкладк", "tab_close"), (r"вкладк", "tab_open"), (r"загугли|^найди", "search")]

def react(cmd, *, request=None):
    for pattern, keys in ACTIONS:
        if re.search(pattern, cmd):
            key=random.choice(keys) if isinstance(keys, tuple) else keys
            return play(key,request=request) if request is not None else play(key)
    return False

RPS_AUDIO = [
    (r"Вы выбрали камень, я выбрал камень", "rps_01"),
    (r"Вы выбрали камень, я выбрал ножницы", "rps_02"),
    (r"Вы выбрали камень, я выбрал бумагу", "rps_03"),
    (r"Вы выбрали ножницы, я выбрал камень", "rps_04"),
    (r"Вы выбрали ножницы, я выбрал ножницы", "rps_05"),
    (r"Вы выбрали ножницы, я выбрал бумагу", "rps_06"),
    (r"Вы выбрали бумагу, я выбрал камень", "rps_07"),
    (r"Вы выбрали бумагу, я выбрал ножницы", "rps_08"),
    (r"Вы выбрали бумагу, я выбрал бумагу", "rps_09"),
    # The original bank has five generic cancellation takes; use them for the
    # explicit RPS cancellation prompt rather than falling back to synthetic TTS.
    (r"^Хорошо, игру отменяю", "rps_cancel"),
]

def speak_assistant(text, request):
    """A private reply must never enter the permanent voice cache."""
    import tempfile
    with _speech_session(text, request) as stopped:
        if stopped.is_set():return
        if speech_profile()["backend"] == "silero":
            return read_long(str(text))
        with tempfile.TemporaryDirectory(prefix="jarvis-speech-") as root:
            path=Path(root)/"reply.wav"
            synth(text,path,cancel_event=stopped)
            if not stopped.is_set():play_wav(path)


def speak_guidance(text, request):
    """The owner can cancel even before this worker registers with the speech queue."""
    with _speech_session(text, request) as stop_event:
        if not stop_event.is_set():
            try:
                tts(text, cancel_event=stop_event)
            except (tts_worker.SpeechCancelled, tts_worker.SpeechProcessUnreaped, OSError, silero_tts.Unavailable):
                return


def speak(text, *, request=None):
    """Своя запись, а если её нет, голос Windows.

    Чистый числовой результат калькулятора воспроизводится теми же WAV-числами,
    которые используются в остальных голосовых ответах JARVIS.
    """
    if len(str(text)) > LONG:
        return read_long(str(text),request=request) if request is not None else read_long(str(text))
    with _speech_session(text, request) as stop_event:
        if stop_event.is_set():
            return
        try:
            return _speak_short(text, stop_event)
        except tts_worker.SpeechCancelled:
            return
        except tts_worker.SpeechProcessUnreaped:
            print("Speech child exit unconfirmed; temporary WAV retained.")
        except silero_tts.Unavailable as exc:
            print("[voice]", str(exc))


def _speak_short(text, stop_event):
    if speech_profile()["backend"] == "silero":
        return tts(str(text), cancel_event=stop_event)
    person = identity.current
    if str(text).startswith((f"Я {person.display},", f"Здравствуйте! {person.display} ", "Не слушаю. Скажите «")):
        return tts(str(text).replace(person.display, person.alias or person.display, 1), cancel_event=stop_event)
    numeric = re.fullmatch(r"([+-]?)(\d{1,2})", str(text).strip())
    if numeric:
        sign, digits = numeric.groups()
        audio = voice_file("w_%s.wav" % digits)
        if audio.is_file():
            if sign == "-":
                minus = voice_file("w_минус.wav")
                if minus.is_file():
                    play_wav(minus)
            play_wav(audio)
            return
    # In YouTube replies, record the fixed lead-in but keep the variable title,
    # query, and result list audible instead of silently dropping them.
    dynamic_youtube = [
        (r"^Нашёл видео по запросу[.:]?\s*(.*)$", "yt_found"),
        (r"^Включаю видео номер[.:]?\s*(.*)$", "yt_play"),
        (r"^Включаю найденное видео[.:]?\s*(.*)$", "yt_play_title"),
        (r"^Включаю:\s*(.*)$", "yt_play_title"),
        (r"^Не удалось загрузить список видео[.:]?\s*(.*)$", "yt_not_found"),
    ]
    for pattern, key in dynamic_youtube:
        match = re.match(pattern, str(text), re.S)
        if match:
            if play(key):
                tail = match.group(1).strip(" .:—–")
                if tail:
                    tts(tail, cancel_event=stop_event)
                return
            if _missing_required_recording(key):
                return
            break
    for pattern, key in RPS_AUDIO:
        if re.search(pattern, str(text)):
            if play(key):
                return
            if _missing_required_recording(key):
                return
    # Specific recorded system prompts/errors take precedence over broad legacy banks.
    for pattern, key in TEXTS:
        if re.search(pattern, str(text)):
            if play(key):
                return
            if _missing_required_recording(key):
                return
    for n, pattern in enumerate(NEW2, 1):
        if re.search(pattern, text) and play("q%02d" % n):
            return
    for n, pattern in enumerate(NEW, 1):
        if re.search(pattern, text) and play("p%02d" % n):
            return
    if text.startswith("Напоминаю"):
        play("remind")
        text = text.partition(": ")[2]
    # The original bank contains three generic completion clips and two generic
    # error clips. Use them only when no more specific phrase mapping matched.
    if re.match(r"^(?:Выполнено|Успешно|Операция завершена|Команда выполнена)", str(text), re.I):
        generic_done = voice_files("done*.wav")
        if generic_done:
            play_wav(random.choice(generic_done))
            return
    if re.match(r"^(?:Ошибка|Не удалось|Не смог|Не могу|Не получилось|Не найдено|Не найден)", str(text), re.I):
        generic_error = voice_files("error*.wav")
        if generic_error:
            play_wav(random.choice(generic_error))
            return
    if not words(text):
        tts(text, cancel_event=stop_event)
    if text.startswith("Заряд") and int(re.search(r"\d+", text).group()) <= 20:
        play("battery")

import re

NEW = ['^Отправил', 'Не смог отправить', '^Добавил', '^Убрал', '^Запомнил', '^Отменил', 'Отменять нечего', 'Выключение отменено', '^Сделаю', '^Готово', '^Перезапускаюсь', 'Рабочие программы запущены', 'Выключаю компьютер через пятнадцать', 'Не смог выключить компьютер', 'Сначала зайдите в голосовой', 'Не нашёл кнопку демонстрации', 'экран 1 я не нашёл', 'не уверен, что демонстрация', 'Демонстрация уже идёт', 'Демонстрация сейчас не идёт', 'Не получилось управлять', 'открыть приложение Discord', 'Проводник не открыт', 'системная или основная папка', '^Не нашёл «', '^Нашлось несколько', '^Диска ', 'Не вижу запущенной программы', '^Не смог открыть:', 'Не нашёл Genshin', '^Открываю сезон', '^Назовите сезон', 'Такой серии нет', 'Не разобрал время', '^Будильник на', 'Заметок нет', 'Не разобрал пример', 'На ноль делить', 'Батареи не вижу', '^Игровой режим открывает', '(?!)', 'папочка идёт спать', '^Открываю программы и сайты', 'Назовите номер сайта', 'Такого номера нет', 'Не вижу результатов']

NEW2 = ['^Наведите мышь на кнопку демонстрации', '^Теперь наведите на вкладку', '^Теперь наведите на первый экран', '^Теперь наведите на кнопку начала', '^Наведите мышь на кнопку остановки', '^Запомнил. Теперь', '^Окно Дискорда потерялось', '^Дискорд перестал быть активным', 'настрой демонстрацию\\.$', 'настрой остановку демонстрации\\.$', '^Не смог открыть Дискорд', '^Текст набран', '^Уйти в сон', '^Очистить корзину', '^Выполнить выключение', '^Перезагрузить\\?', '^Не получилось', 'Не нашёл Opera GX', '^Микрофон не отвечает', '^Выключил прослушивание', '^Снова слушаю', '^Не слушаю', '^Демонстрация экрана показывает', '^По команде «появись»', '^Режим тишины', '^Режим фильма', '^Рабочий режим открывает', '^Режим сна', '^Ночной режим открывает', '^Слово «стоп»', '^Кнопка «Выкл» отключает', '^Я Джарвис', '^Здравствуйте, сэр', '^Программист ложится', 'пошутил про UDP']

import wave, tempfile, copy

PREFS = data_path("prefs.json")


# Serialize in-process read/modify/write; stat identity catches external
# replacement and edits while avoiding repeated JSON parsing on hot reads.
_PREFS_LOCK = threading.RLock()
_PREFS_CACHE = {}
_PREFS_CACHE_ID = object()
_PREFS_CACHE_AT = 0.0
_PREFS_CACHE_TTL = 1.0


def _prefs_identity(path):
    """Distinguish a confirmed missing file from a transient stat failure."""
    try:
        st = path.stat()
        return (str(path), st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size)
    except FileNotFoundError:
        return (str(path), None)
    except OSError:
        return None


def _prefs_data_locked():
    global _PREFS_CACHE, _PREFS_CACHE_ID, _PREFS_CACHE_AT
    before = _prefs_identity(PREFS)
    now = time.monotonic()
    if before is not None and before == _PREFS_CACHE_ID and now - _PREFS_CACHE_AT < _PREFS_CACHE_TTL:
        return _PREFS_CACHE
    for _ in range(3):
        if before is None:
            break
        transient = False
        try:
            data = json.loads(PREFS.read_text("utf-8"))
            if not isinstance(data, dict):
                data = {}
        except FileNotFoundError:
            data = {}
        except OSError:
            data = {}
            transient = True
        except (ValueError, TypeError):
            data = {}
        after = _prefs_identity(PREFS)
        if before == after:
            # A transient read failure must not poison a future valid read.
            if transient:
                _PREFS_CACHE_ID = object()
            else:
                _PREFS_CACHE_ID, _PREFS_CACHE, _PREFS_CACHE_AT = after, data, time.monotonic()
            return data
        before = after
    _PREFS_CACHE_ID = object()
    return {}


def opt(key, default=None):
    with _PREFS_LOCK:
        data = _prefs_data_locked()
        if key not in data:
            return default
        value = data[key]
        return copy.deepcopy(value) if isinstance(value, (dict, list)) else value


def _prefs_write_snapshot():
    """Always load exact current bytes for writes; never trust a warm read cache."""
    before = _prefs_identity(PREFS)
    if before is None:
        return None
    try:
        raw = PREFS.read_bytes()
    except FileNotFoundError:
        raw = None
    except OSError:
        return None
    after = _prefs_identity(PREFS)
    if before != after or ((raw is None) != (len(before) == 2)):
        return None
    if raw is None:
        data = {}
    else:
        # A malformed or non-object external file may contain recoverable
        # user settings. Do not silently replace it with an empty object.
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError, TypeError) as error:
            raise RuntimeError("Preferences are malformed; existing file preserved") from error
        if not isinstance(data, dict):
            raise RuntimeError("Preferences are not an object; existing file preserved")
    return before, raw, data


def _prefs_unchanged(identity, raw):
    if _prefs_identity(PREFS) != identity:
        return False
    try:
        current = PREFS.read_bytes()
    except FileNotFoundError:
        current = None
    except OSError:
        return False
    # Compare bytes as well as metadata: an external editor can preserve size,
    # timestamp and inode. This narrows but cannot eliminate cross-process
    # replacement races between this check and the subsequent atomic replace.
    return current == raw and _prefs_identity(PREFS) == identity


def setopt(key, value):
    global _PREFS_CACHE_ID, _PREFS_CACHE, _PREFS_CACHE_AT
    with _PREFS_LOCK:
        for _ in range(3):
            snap = _prefs_write_snapshot()
            if snap is None:
                _PREFS_CACHE_ID = object()
                continue
            before, raw, data = snap
            data[key] = value
            encoded = json.dumps(data, ensure_ascii=False, indent=2)
            temp_path = None
            try:
                # Unique sibling temp; close before replace on Windows.
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                        dir=PREFS.parent, prefix="."+PREFS.name+".",
                        suffix=".tmp", delete=False) as stream:
                    temp_path = Path(stream.name)
                    stream.write(encoded)
                if not _prefs_unchanged(before, raw):
                    _PREFS_CACHE_ID = object()
                    continue
                expected = _prefs_identity(temp_path)
                if expected is None:
                    raise RuntimeError("Temporary preferences unavailable")
                temp_path.replace(PREFS)
                actual = _prefs_identity(PREFS)
                if actual is not None and actual[1:] == expected[1:]:
                    # JSON normalize lists/tuples and copy mutable values.
                    _PREFS_CACHE, _PREFS_CACHE_ID, _PREFS_CACHE_AT = json.loads(encoded), actual, time.monotonic()
                else:
                    _PREFS_CACHE_ID = object()
                return
            finally:
                if temp_path is not None:
                    try:
                        temp_path.unlink(missing_ok=True)
                    except OSError:
                        pass
        raise RuntimeError("Preferences changed or were unavailable; retry")


def outputs():
    """Все доступные устройства воспроизведения, независимо от host API."""
    import sounddevice as sd
    names = []
    for device in sd.query_devices():
        if device.get("max_output_channels", 0):
            name = str(device.get("name", "")).strip()
            if name and name not in names:
                names.append(name)
    return names

def duration(path):
    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()

# Visual-only state for tracked synchronous/stoppable WAV playback.
# No audio backend calls, waits or synthesis are performed by this observer.
_playing_lock = threading.Lock()
_playing_count = 0


def is_playing():
    """Whether a tracked playback call is active (not synth or device metering)."""
    with _playing_lock:
        return _playing_count > 0


def _visual_playback_change(delta):
    global _playing_count
    with _playing_lock:
        _playing_count += delta


# Wake cue is intentionally separate from speech and alarm playback. No
# global sounddevice.play/stop or winsound operations; no microphone reset.
_wake_cue_lock = threading.Lock()
_wake_cue_done = threading.Event()
_wake_cue_done.set()


def _wake_cue_samples(rate):
    """A short, rounded glass sound, shared by the output stream and MCI."""
    import numpy as np
    t = np.arange(round(rate * .20), dtype=np.float64) / rate

    def layer(hz, delay, attack, decay):
        u = np.maximum(t - delay, 0.)
        rise = np.sin(.5 * np.pi * np.minimum(1., u / attack)) ** 2
        # A small pitch relaxation softens the strike without an audible sweep.
        phase = 2 * np.pi * hz * (u + .00014 * (1. - np.exp(-u / .023)))
        return rise * np.exp(-u / decay) * np.sin(phase)

    tone = (.177 * layer(392., 0., .017, .085)
            + .094 * layer(587.33, .022, .026, .075)
            + .062 * layer(196., .003, .023, .060)
            + .030 * layer(785., 0., .012, .035))
    tail = np.sin(.5 * np.pi * np.clip((.20 - t) / .070, 0., 1.)) ** 2
    samples = np.rint(32767 * tone * tail).astype("int16")
    if len(samples):
        samples[0] = samples[-1] = 0
    return samples.reshape(-1, 1)


def _wake_cue_can_play(*, initial=False):
    with _reading_state_lock:
        return _reading is None and (not initial or not _speech_requests)


def play_wake_earcon():
    """Schedule one bounded, best-effort cue without blocking recognition."""
    if not _wake_cue_can_play(initial=True) or not _wake_cue_lock.acquire(blocking=False):
        return False
    _wake_cue_done.clear()
    accepted_at = time.monotonic()

    def worker():
        stream = None
        attempted = False
        name = None
        try:
            name = opt("output")
            import sounddevice as sd
            if not _wake_cue_can_play():
                return
            dev = next(i for i, d in enumerate(sd.query_devices())
                       if d["name"] == name and d["max_output_channels"]) if name else None
            rate = int(sd.query_devices(dev, "output")["default_samplerate"])
            samples = _wake_cue_samples(rate)
            done = threading.Event()
            pos = 0

            def callback(outdata, frames, timing, status):
                nonlocal pos
                outdata.fill(0)
                count = min(frames, len(samples) - pos)
                outdata[:count] = samples[pos:pos + count]
                pos += count
                if pos >= len(samples):
                    raise sd.CallbackStop

            stream = sd.OutputStream(samplerate=rate, channels=1, dtype="int16",
                                     device=dev, latency="low", callback=callback,
                                     finished_callback=done.set)
            # A late driver/device initialization must not surprise the user.
            if time.monotonic() - accepted_at > .60 or not _wake_cue_can_play():
                print("Wake cue skipped: delayed or speech active")
                return
            attempted = True
            stream.start()
            print("Wake cue playback started")
            until = time.monotonic() + .30
            while not done.wait(.01):
                if not _wake_cue_can_play() or time.monotonic() >= until:
                    stream.abort()
                    break
                if not stream.active:
                    break
        except Exception:
            # Device-specific output must never be sent to an arbitrary device.
            # Default output may fall back to an owned MCI alias, never global
            # PlaySound. Never replay after any start attempt.
            if not attempted and not name and _wake_cue_can_play() and time.monotonic()-accepted_at < .60:
                try:
                    _play_wake_mci(accepted_at)
                except Exception:
                    print("Wake cue unavailable: fallback failed")
            else:
                print("Wake cue unavailable: selected device or playback failed")
        finally:
            try:
                if stream is not None:
                    stream.close()
            finally:
                _wake_cue_done.set()
                _wake_cue_lock.release()

    try:
        threading.Thread(target=worker, name="JARVIS-wake-cue", daemon=True).start()
    except Exception:
        _wake_cue_done.set()
        _wake_cue_lock.release()
        return False
    return True


def _play_wake_mci(accepted_at):
    """Default-device fallback; unique alias and temp file, never alarm purge."""
    import ctypes, uuid
    alias = "jarvis_wake_" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="jarvis_wake_") as folder:
        path = Path(folder) / "cue.wav"
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(48000)
            w.writeframes(_wake_cue_samples(48000).tobytes())
        send = ctypes.WinDLL("winmm",use_last_error=True).mciSendStringW
        send.argtypes=[ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_uint,ctypes.c_void_p]
        send.restype=ctypes.c_uint
        def command(text):
            if send(text,None,0,None):
                raise OSError("Wake MCI failed")
        command(f'open "{path}" type waveaudio alias {alias}')
        try:
            if time.monotonic()-accepted_at > .60 or not _wake_cue_can_play():
                print("Wake cue skipped: delayed or speech active")
                return
            command(f"play {alias}")
            print("Wake cue playback started (MCI)")
            deadline=time.monotonic()+.22
            while time.monotonic()<deadline and _wake_cue_can_play():
                time.sleep(.01)
            command(f"stop {alias}")
        finally:
            command(f"close {alias}")


def _play_owned_sounddevice(path, name, stop_event):
    """Owned PortAudio output only: abort never touches an alarm or microphone."""
    import sounddevice as sd, numpy as np
    dev = next(i for i,d in enumerate(sd.query_devices())
               if d["name"] == name and d["max_output_channels"]) if name else None
    with wave.open(str(path)) as wav:
        rate, channels = wav.getframerate(), wav.getnchannels()
        if wav.getsampwidth() != 2 or rate <= 0 or channels <= 0:
            raise ValueError("Unsupported speech PCM format")
        data = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").reshape(-1, channels)
    if stop_event.is_set() or not len(data):
        return False
    done = threading.Event()
    cursor = 0
    def callback(outdata, frames, timing, status):
        nonlocal cursor
        if stop_event.is_set():
            raise sd.CallbackAbort
        count = min(frames, len(data)-cursor)
        outdata.fill(0)
        outdata[:count] = data[cursor:cursor+count]
        cursor += count
        if cursor >= len(data):
            raise sd.CallbackStop
    stream = sd.OutputStream(samplerate=rate, channels=channels, dtype="int16",
        device=dev, callback=callback, finished_callback=done.set)
    tracked = False
    attempted = False
    try:
        if stop_event.is_set():
            return False
        attempted = True
        stream.start()
        _visual_playback_change(1)
        tracked = True
        while not done.wait(.02):
            if stop_event.is_set():
                stream.abort()
                break
            if not stream.active:
                break
    except Exception:
        if not attempted:
            raise
        # A start or playback failure after an attempt may have emitted audio;
        # close only this owned stream, and do not replay the phrase in MCI.
        try:
            stream.abort()
        except Exception:
            pass
        print("Owned speech stream interrupted.")
        return False
    finally:
        try:
            stream.close()
        except Exception:
            if not attempted:
                raise
        finally:
            if tracked:
                _visual_playback_change(-1)

    return bool(done.is_set() and cursor == len(data) and not stop_event.is_set())


def _play_owned_mci(path, stop_event):
    """Fallback uses a unique owned waveaudio alias, not global PlaySound."""
    import ctypes, uuid
    alias = "jarvis_speech_" + uuid.uuid4().hex
    filename = str(Path(path).resolve())
    if '"' in filename or any(ord(c) < 32 for c in filename):
        raise ValueError("Unsafe speech filename")
    send = ctypes.WinDLL("winmm", use_last_error=True).mciSendStringW
    send.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
    send.restype = ctypes.c_uint
    def command(text):
        code = int(send(text, None, 0, None))
        if code:
            raise OSError(f"MCI speech playback failed ({code})")
    if stop_event.is_set():
        return False
    opened = tracked = False
    try:
        command(f'open "{filename}" type waveaudio alias {alias}')
        opened = True
        if stop_event.is_set():
            return False
        command(f"play {alias}")
        _visual_playback_change(1)
        tracked = True
        completed = not stop_event.wait(duration(path) + .05)
    finally:
        if opened:
            try:
                if tracked and stop_event.is_set():
                    command(f"stop {alias}")
            finally:
                try:
                    command(f"close {alias}")
                finally:
                    if tracked:
                        _visual_playback_change(-1)

    return bool(completed and not stop_event.is_set())


def play_wav(path, wait=True):
    name = opt("output")
    with _reading_state_lock:
        stop_event = _stop if wait and _reading is not None else None
    if stop_event is not None:
        if stop_event.is_set():
            return
        try:
            return _play_owned_sounddevice(path, name, stop_event)
        except Exception as exc:
            if stop_event.is_set():
                return
            print("Speech output fallback:", exc)
            try:
                return _play_owned_mci(path, stop_event)
            except Exception as fallback_error:
                print("Speech playback unavailable:", fallback_error)
                return
    # Non-speech audio keeps existing playback behavior.
    tracked = False
    try:
        try:
            if not name:
                raise ValueError
            import sounddevice as sd, numpy as np
            dev = next(i for i, d in enumerate(sd.query_devices())
                       if d["name"] == name and d["max_output_channels"])
            with wave.open(str(path)) as w:
                data = np.frombuffer(w.readframes(w.getnframes()), np.int16).reshape(-1, w.getnchannels())
                sd.play(data, w.getframerate(), device=dev)
                if wait:
                    _visual_playback_change(1)
                    tracked = True
            if wait:
                sd.wait()
        except Exception:
            if tracked:
                _visual_playback_change(-1)
                tracked = False
            if wait:
                _visual_playback_change(1)
                tracked = True
            winsound.PlaySound(str(path), winsound.SND_FILENAME | (0 if wait else winsound.SND_ASYNC))
    finally:
        if tracked:
            _visual_playback_change(-1)


def words(text):
    """Фраза из записанных слов voice/w_<слово>.wav; False, если какого-то нет."""
    files = []
    for word in re.findall(r"\w+", text.lower().replace("ё", "е")):
        path = voice_file("w_%s.wav" % word)
        # A missing word means the entire phrase uses the existing TTS
        # fallback; never resolve the remaining tokens or play a partial bank.
        if not path.is_file():
            return False
        files.append(path)
    # Recheck the fully available sequence immediately before playback,
    # as before; a concurrent file removal must not yield partial speech.
    if not files or not all(map(Path.is_file, files)):
        return False
    for f in files:
        play_wav(f)
    return True

def _valid_synth_wav(path):
    """Confirm uncompressed PCM data exists, including the last declared frame."""
    try:
        with wave.open(os.fspath(path), "rb") as wav:
            frames = wav.getnframes()
            frame_bytes = wav.getnchannels() * wav.getsampwidth()
            if (wav.getcomptype() != "NONE" or frames <= 0 or frame_bytes <= 0
                    or wav.getframerate() <= 0):
                return False
            wav.setpos(frames - 1)
            return len(wav.readframes(1)) == frame_bytes
    except (OSError, EOFError, wave.Error, ValueError):
        return False


# Ordinary final responses may use ONLY an existing, complete, verified WAV.
# Explicit reading, reminder/alarm playback and wake cues keep their old APIs.
@dataclass(frozen=True, slots=True)
class ReadyReply:
    text: str = field(repr=False)
    profile: tuple[str, str] = field(repr=False)
    source: str
    key: str | None
    path: Path = field(repr=False)
    stamp: tuple = field(repr=False)


def _ready_text(text):
    from .privacy_metadata import is_private_response
    if not isinstance(text,str) or is_private_response(text) or len(text)>2048:
        return None
    value=" ".join(text.split())
    return value if value and len(value)<=2048 and value.isprintable() else None


def _profile_pin(profile):
    return (profile.get("backend"), profile.get("token", ""))


def _ready_stamp(path):
    """Bound and validate an existing local PCM WAV; never mkdir or synthesize."""
    try:
        p=Path(path); before=p.lstat()
        if (not stat.S_ISREG(before.st_mode) or getattr(before,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0x400)
                or not 44<before.st_size<=8*1024*1024):return None
        with wave.open(os.fspath(p),"rb") as wav:
            frames=wav.getnframes(); channels=wav.getnchannels(); rate=wav.getframerate()
            if (wav.getcomptype()!="NONE" or wav.getsampwidth()!=2 or channels not in (1,2)
                    or not 8000<=rate<=48000 or not 0<frames<=rate*120):return None
            wav.setpos(frames-1)
            if len(wav.readframes(1))!=2*channels:return None
        after=p.lstat()
        pin=lambda x:(x.st_dev,x.st_ino,x.st_size,x.st_mtime_ns,x.st_ctime_ns,x.st_mode,getattr(x,"st_file_attributes",0))
        return pin(before) if pin(before)==pin(after) else None
    except (OSError,EOFError,wave.Error,ValueError,TypeError):return None


def _ready_key_text(key):
    value=VOICE_CATALOG_BY_KEY.get(key,{}).get("text", "") or _WAKE_ACKS.get(key, "")
    if not value and key=="cancel":value="\u041e\u0442\u043c\u0435\u043d\u0438\u043b."
    return _ready_text(value)


def _ready_bank_paths(key):
    entry=VOICE_CATALOG_BY_KEY.get(key)
    if entry:
        if key in VOICE_CATALOG_PROBLEMS:return ()
        return (voice_files("x_"+key+"*.wav")
                or voice_files(str(entry.get("file",key+".wav")))
                or voice_files(key+"*.wav"))
    return voice_files("x_"+key+"*.wav") or voice_files(key+"*.wav")


def _ready_eugene(text,profile):
    from .eugene_assets import verified_static_wav
    path=verified_static_wav(text,profile,resource_root=RESOURCE_ROOT)
    stamp=_ready_stamp(path) if path is not None else None
    return ReadyReply(text,_profile_pin(profile),"eugene",None,Path(path),stamp) if stamp else None


def _ready_bank(key,text,profile):
    if _ready_key_text(key)!=text:return None
    valid=[]
    for file in _ready_bank_paths(key):
        stamp=_ready_stamp(file)
        if stamp:valid.append((Path(file),stamp))
    if not valid:return None
    path,stamp=random.choice(valid)
    return ReadyReply(text,_profile_pin(profile),"bank",key,path,stamp)


def _ready_cache_path(text):
    # data_path() creates parent directories; absence is a read-only miss here.
    return GENERATED_VOICE.parent/"tts_cache"/(hashlib.sha256(text.encode("utf8")).hexdigest()+".wav")


def prepare_recorded_reply(text, *, private=False):
    """Opaque ready-audio plan or None. No live TTS, no fuzzy/partial match."""
    if private:return None
    text=_ready_text(text)
    if text is None:return None
    try:
        profile=speech_profile()
        if profile["backend"]=="silero":return _ready_eugene(text,profile)
        # Preserve exact catalog priority, not broad legacy prefix matching.
        for key,entry in VOICE_CATALOG_BY_KEY.items():
            if _ready_text(entry.get("text"))==text:
                ready=_ready_bank(key,text,profile)
                if ready:return ready
        # Exact available numeric token, no partial sign/word tails.
        if re.fullmatch(r"\d{1,2}",text):
            path=voice_file("w_"+text+".wav");stamp=_ready_stamp(path)
            if stamp:return ReadyReply(text,_profile_pin(profile),"number",None,Path(path),stamp)
        path=_ready_cache_path(text);stamp=_ready_stamp(path)
        return ReadyReply(text,_profile_pin(profile),"cache",None,path,stamp) if stamp else None
    except Exception:return None


def prepare_recorded_key(key):
    """Trusted fixed acknowledgement key only; missing recording stays text-only."""
    try:
        text=_ready_key_text(key)
        if text is None:return None
        profile=speech_profile()
        return _ready_eugene(text,profile) if profile["backend"]=="silero" else _ready_bank(key,text,profile)
    except Exception:return None


def prepare_recorded_reaction(cmd):
    """Existing native action acknowledgement, but never synthesize a missing key."""
    if not isinstance(cmd,str):return None
    try:
        for pattern,keys in ACTIONS:
            if re.search(pattern,cmd):
                key=random.choice(keys) if isinstance(keys,tuple) else keys
                return prepare_recorded_key(key)
    except Exception:return None
    return None


def _ready_current(plan):
    if (type(plan) is not ReadyReply or type(plan.text) is not str
            or _ready_text(plan.text)!=plan.text or type(plan.stamp) is not tuple or len(plan.stamp)!=7):return False
    try:
        profile=speech_profile()
        if _profile_pin(profile)!=plan.profile:return False
        if plan.source=="eugene":
            from .eugene_assets import verified_static_wav
            if verified_static_wav(plan.text,profile,resource_root=RESOURCE_ROOT)!=plan.path:return False
        elif profile["backend"]!="legacy":return False
        elif plan.source=="bank":
            if _ready_key_text(plan.key)!=plan.text or plan.path not in map(Path,_ready_bank_paths(plan.key)):return False
        elif plan.source=="number":
            if not re.fullmatch(r"\d{1,2}",plan.text) or voice_file("w_"+plan.text+".wav")!=plan.path:return False
        elif plan.source=="cache":
            if _ready_cache_path(plan.text)!=plan.path:return False
        else:return False
        return _ready_stamp(plan.path)==plan.stamp
    except Exception:return False


def play_prepared_reply(plan, *, request=None):
    """Play one complete ready clip. False on miss/failure/STOP; never retry live TTS."""
    if type(plan) is not ReadyReply:return False
    if request is not None and request.is_set():return False
    try:
        with _speech_session(plan.text,request) as stopped:
            if stopped.is_set() or not _ready_current(plan) or stopped.is_set():return False
            name=opt("output")
            if stopped.is_set() or _profile_pin(speech_profile())!=plan.profile:return False
            # The previous owned transport returns False after an attempted
            # start failure; use MCI only on pre-attempt exceptions, never replay.
            try:return bool(_play_owned_sounddevice(plan.path,name,stopped)) and not stopped.is_set()
            except Exception:
                if stopped.is_set() or _profile_pin(speech_profile())!=plan.profile or not _ready_current(plan):return False
                try:return bool(_play_owned_mci(plan.path,stopped)) and not stopped.is_set()
                except Exception:return False
    except Exception:return False


EUGENE_RESELECT="Silero: доступен только Eugene. Выберите Eugene или прежние записи в настройках."


def _require_eugene(profile):
    from .eugene_assets import EUGENE_TOKEN
    if profile.get("token")!=EUGENE_TOKEN:
        raise silero_tts.Unavailable(EUGENE_RESELECT)


def speech_profile():
    return silero_tts.profile(opt(silero_tts.PREF_KEY, None))


class SileroPrepareTicket:
    def __init__(self, profile):
        self.token = profile["token"]
        self.event = threading.Event()
        self.started = False


def begin_silero_prepare():
    """Reserve silent, explicit preparation before starting its background job.
    STOP can cancel even between this reservation and thread start."""
    global _silero_prepare_ticket
    profile = speech_profile()
    if profile["backend"] != "silero":return None
    try:_require_eugene(profile)
    except silero_tts.Unavailable:return None
    with _reading_state_lock:
        if _silero_prepare_ticket is not None or _reading is not None or _speech_requests:
            return None
        ticket = SileroPrepareTicket(profile)
        _silero_prepare_ticket = ticket
        _speech_requests.add(ticket.event)
    return ticket


def _finish_silero_prepare(ticket):
    global _silero_prepare_ticket
    with _reading_state_lock:
        if _silero_prepare_ticket is ticket:
            _speech_requests.discard(ticket.event)
            _silero_prepare_ticket = None


def abandon_silero_prepare(ticket):
    """Only for a job that failed to start; an active job owns its own cleanup."""
    with _reading_state_lock:
        if _silero_prepare_ticket is not ticket or ticket.started:
            return False
        ticket.event.set()
    _finish_silero_prepare(ticket)
    return True


def prepare_silero(ticket):
    """Warm the exact current local engine using a fixed, never-played phrase."""
    with _reading_state_lock:
        if _silero_prepare_ticket is not ticket or ticket.started:
            return "cancelled"
        ticket.started = True
    selected = {"backend":"silero","token":ticket.token}
    folder = None
    quarantine = False
    try:
        if ticket.event.is_set() or speech_profile() != selected:
            return "cancelled"
        _require_eugene(selected)
        folder = tempfile.mkdtemp(prefix="jarvis_silero_prepare_")
        path = Path(folder) / "prepare.wav"
        synth("Готово.", path, cancel_event=ticket.event, voice_profile=selected)
        tts_worker.check_cancel(ticket.event)
        if speech_profile() != selected:
            return "cancelled"
        if not _valid_synth_wav(path):
            return "unavailable"
        return "ready"
    except tts_worker.SpeechCancelled:
        return "cancelled"
    except tts_worker.SpeechProcessUnreaped:
        quarantine = True
        return "unavailable"
    except (OSError, RuntimeError):
        return "unavailable"
    finally:
        if folder is not None and not quarantine:
            try:
                (Path(folder)/"prepare.wav").unlink(missing_ok=True)
                os.rmdir(folder)
            except OSError:
                pass
        elif quarantine:
            print("Speech child exit unconfirmed; temporary WAV directory retained.")
        _finish_silero_prepare(ticket)


def set_speech_profile(value):
    chosen = silero_tts.profile(value)
    if chosen["backend"] == "silero":_require_eugene(chosen)
    setopt(silero_tts.PREF_KEY, chosen)
    if speech_profile() != chosen:
        raise RuntimeError("Speech profile was not confirmed")
    stop_speaking()
    return chosen


def synth(text, path, *, cancel_event=None, voice_profile=None):
    """Use lazy persistent SAPI, then one-shot native and PowerShell fallbacks."""
    path = Path(path)
    if cancel_event is not None:
        tts_worker.check_cancel(cancel_event)
    selected = speech_profile() if voice_profile is None else voice_profile
    if selected["backend"] == "silero":
        _require_eugene(selected)
        return silero_tts.synthesize(RESOURCE_ROOT, str(text), path, selected["token"], _valid_synth_wav, cancel_event)
    env = dict(os.environ, JT=str(text), JW=str(path))
    helper = RESOURCE_ROOT / "SpeechSynth.exe"
    backend = os.environ.get("JARVIS_TTS_BACKEND", "").strip().lower()
    if backend != "powershell" and helper.is_file():
        if backend != "native":
            if cancel_event is None:
                valid = tts_worker.synthesize(helper,text,path,_valid_synth_wav)
            else:
                valid = tts_worker.synthesize(helper,text,path,_valid_synth_wav,cancel_event)
            if valid:
                return
        if cancel_event is not None:
            tts_worker.check_cancel(cancel_event)
        # Worker failure has closed and reaped the original process before
        # fallback may touch the requested output.
        if path.is_file() and not _valid_synth_wav(path):
            try:
                path.unlink()
            except OSError:
                pass
        try:
            if cancel_event is None:
                subprocess.run([str(helper)], env=env, creationflags=0x08000000,
                               timeout=40, check=True, capture_output=True)
            else:
                tts_worker.run_cancellable([str(helper)],env,cancel_event)
            if _valid_synth_wav(path):
                return
        except (OSError, subprocess.SubprocessError):
            pass
        if cancel_event is not None:
            tts_worker.check_cancel(cancel_event)
        # Remove only malformed output from this request before retrying.
        if path.is_file() and not _valid_synth_wav(path):
            try:
                path.unlink()
            except OSError:
                pass
    argv=["powershell", "-NoProfile", "-Command",
        "Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.SetOutputToWaveFile($env:JW); $s.Speak($env:JT); $s.Dispose()"]
    if cancel_event is None:
        subprocess.run(argv,env=env,creationflags=0x08000000,timeout=40,check=True)
    else:
        tts_worker.run_cancellable(argv,env,cancel_event)
    if not _valid_synth_wav(path):
        raise RuntimeError("Windows Speech returned an invalid or empty PCM WAV")


_TTS_CACHE_LOCK = threading.RLock()
_TTS_CACHE_LIMIT = 80

def _tts_cache_dir():
    folder = data_path("tts_cache/.cache-root").parent
    folder.mkdir(parents=True, exist_ok=True)
    return folder

def _prune_tts_cache(folder, keep):
    try:
        files = [p for p in folder.glob("*.wav") if p != keep and not p.name.endswith(".tmp.wav")]
        excess = max(0, len(files) + 1 - _TTS_CACHE_LIMIT)
        if excess:
            files.sort(key=lambda p: p.stat().st_mtime)
        for path in files[:excess]:
            try:
                path.unlink()
            except OSError:
                pass
    except OSError:
        pass

def tts(text, *, cancel_event=None):
    """Synthesize a phrase once and reuse the WAV to avoid starting the speech backend on repeats."""
    text = " ".join(str(text).split()).strip()
    if not text:
        return
    if cancel_event is not None:
        tts_worker.check_cancel(cancel_event)
    profile = speech_profile()
    if profile["backend"] == "silero":
        return read_long(text, request=cancel_event, voice_profile=profile)
    folder = _tts_cache_dir()
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    target = folder / (digest + ".wav")
    with _TTS_CACHE_LOCK:
        if cancel_event is not None:
            tts_worker.check_cancel(cancel_event)
        if not _valid_synth_wav(target):
            temp = folder / (digest + f".{os.getpid()}.{threading.get_ident()}.tmp.wav")
            started = time.perf_counter()
            quarantine = False
            try:
                if cancel_event is None:
                    synth(text, str(temp), voice_profile=profile)
                else:
                    synth(text, str(temp), cancel_event=cancel_event, voice_profile=profile)
                    tts_worker.check_cancel(cancel_event)
                if not _valid_synth_wav(temp):
                    raise RuntimeError("Windows Speech не создал корректный WAV")
                os.replace(temp, target)
            except BaseException as exc:
                quarantine = cancel_event is not None and isinstance(exc, tts_worker.SpeechProcessUnreaped)
                raise
            finally:
                if not quarantine:
                    try:
                        temp.unlink(missing_ok=True)
                    except OSError:
                        pass
            try:
                from .performance import record_latency
                record_latency("tts_synthesis", (time.perf_counter() - started) * 1000, target.is_file())
            except Exception:
                pass
        try:
            os.utime(target, None)
        except OSError:
            pass
        _prune_tts_cache(folder, target)
    if cancel_event is not None:
        tts_worker.check_cancel(cancel_event)
    if profile == speech_profile():
        play_wav(target)


def numbers():
    """Файлы для чисел цифрами (voice/w_25.wav) из записанных слов."""
    ones = "ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать".split()
    tens = "двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто".split()
    def say(n):
        return [ones[n]] if n < 20 else [tens[n // 10 - 2]] + ([ones[n % 10]] if n % 10 else [])
    todo = {str(n): say(n) for n in range(100)}
    todo.update({"0%d" % n: ["ноль", ones[n]] for n in range(10)})
    for name, parts in todo.items():
        path = GENERATED_VOICE / ("w_%s.wav" % name)
        files = [voice_file("w_%s.wav" % p) for p in parts]
        if voice_file("w_%s.wav" % name).is_file() or not all(map(Path.is_file, files)):
            continue
        frames = []
        for f in files:
            with wave.open(str(f)) as w:
                params = w.getparams()
                frames.append(w.readframes(w.getnframes()))
        with wave.open(str(path), "wb") as w:
            w.setparams(params)
            w.writeframes(b"".join(frames))

numbers()

# Fail visibly at startup instead of silently substituting Windows TTS for fixed prompts.
VOICE_CATALOG_VALIDATION = validate_voice_catalog()
