import difflib, json, os, re, sys, threading, time, traceback
from pathlib import Path

_startup_started=time.perf_counter()
_window_ready=False
FROZEN = bool(getattr(sys, "frozen", False))
STEAM_MODE = ("--steam" in sys.argv or os.environ.get("JARVIS_STEAM_MODE") == "1")
if STEAM_MODE:
    os.environ["JARVIS_STEAM_MODE"] = "1"
if FROZEN and os.name == "nt" and not STEAM_MODE:
    # Историческое поведение JARVIS: после запуска EXE программа живёт в
    # %LOCALAPPDATA%\Jarvis, а не в Downloads и не во временном _MEIPASS.
    from jarvis.bootstrap import install_or_update
    install_dir = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Jarvis"
    bundle_dir = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    try:
        relaunched = install_or_update(Path(sys.executable), bundle_dir, install_dir, sys.argv[1:], launch=True)
    except Exception as exc:
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, "Не удалось установить JARVIS в\n" + str(install_dir) + "\n\n" + str(exc), "JARVIS — ошибка установки", 16)
        except Exception:
            pass
        raise SystemExit(1)
    if relaunched:
        raise SystemExit(0)
    APP_DIR = install_dir
    BUNDLE_DIR = install_dir / "resources"
else:
    APP_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))

if STEAM_MODE:
    # Steam installs the complete one-folder app into its depot; never run the
    # consumer bootstrapper or download the speech model after installation.
    os.environ["JARVIS_BUNDLED_MODEL_DIR"] = str(BUNDLE_DIR / "models")

# Модули голоса используют эту переменную, чтобы отличать комплектные WAV
# от пользовательских записей и не смешивать два набора файлов.
os.environ["JARVIS_RESOURCE_DIR"] = str(BUNDLE_DIR)
# Do not enter the runtime until this process owns the selected profile.
# This is after any frozen bootstrap handoff, before logging or service imports.
from jarvis.profile_owner import require_profile
try:
    from jarvis.paths import data_path
    _profile_owner_handle = require_profile(data_path("."))
except (Exception, SystemExit) as failure:
    code = 73 if isinstance(failure, SystemExit) and failure.code == 73 else 74
    if not any(re.fullmatch(r"--ready=[0-9a-f]{32}", arg) for arg in sys.argv[1:]):
        message = ("Профиль JARVIS занят. Проверьте значок в трее." if code == 73
                   else "Не удалось проверить доступ к профилю JARVIS. Запуск остановлен.")
        try:
            if os.name == "nt":
                import ctypes
                ctypes.windll.user32.MessageBoxW(0, message, "JARVIS", 48)
            else:
                print(message, file=sys.stderr)
        except Exception:
            pass
    raise SystemExit(code)
os.chdir(APP_DIR)
sys.stdout = sys.stderr = open(data_path("jarvis.log"), "a", encoding="utf-8", buffering=1)
def fatal(kind, error, tb):
    traceback.print_exception(kind, error, tb)
    if os.environ.get("JARVIS_UI_AUTO_RETRY")=="1" and not _window_ready:return
    import ctypes
    ctypes.windll.user32.MessageBoxW(0, f"{kind.__name__}: {error}\nПодробности: {data_path('jarvis.log')}", "JARVIS", 16)
sys.excepthook = fatal
try:
    import PIL.ImageTk
except ImportError:
    if FROZEN:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, "В сборку JARVIS не включена библиотека Pillow. Пересоберите приложение.", "JARVIS — ошибка комплектации", 16)
        raise SystemExit(1)
    import subprocess
    if subprocess.run([sys.executable, "-m", "pip", "install", "pillow"], stdout=sys.stdout, stderr=sys.stdout).returncode:
        raise SystemExit(1)
from jarvis import apps, browser, commands, custom, diag, voice, workflows, action_center
from jarvis import diagnostics as diagnostics_module
from jarvis.listener import Listener, microphones, STOP_WORDS
from jarvis.performance import record_latency
from jarvis.missed_count import MissedCountCache, read_lines as _read_missed_lines
from jarvis.onboarding import merge_profile, migrate_legacy_profile
from jarvis.core import ActionDefinition, ParameterSpec, create_runtime

# Shared JARVIS Core. Existing modules are exposed as adapters, and command
# execution is routed through the Core ActionExecutor below.
try:
    CORE = create_runtime(modules={
        "commands": commands, "workflows": workflows, "voice": voice,
        "browser": browser, "custom": custom, "diagnostics": diag,
    })
    diagnostics_module.set_core_runtime(CORE)
    print("JARVIS Core initialized:", CORE.health())
except Exception as _core_error:
    CORE = None
    print("JARVIS Core initialization failed; legacy runtime remains active:", _core_error)


from jarvis import assistant_name as identity, window_intent, watchlist
cfg = json.loads((BUNDLE_DIR / "config.json").read_text("utf-8"))


def _register_core_actions():
    """Register stable adapters for the existing command/workflow engines."""
    if CORE is None:
        return
    registry = CORE.services.get("actions")

    def run_command(text, cfg, recovered_from=None):
        if recovered_from is not None:
            # Recheck at the actual Core worker boundary; no alias expansion
            # even if an alias appears after the original admission.
            if commands.pending is not None or not _native_recovery_matches(text,recovered_from):
                return apps.Problem(_NATIVE_RECOVERY_REFUSED)
            return commands.run(text,cfg,allow_aliases=False)
        return commands.run(text, cfg)

    def run_custom(steps, cfg, stop_on_pending=False, *, stop_event):
        effective_stop = active_workflow_stop if active_workflow_stop is not None else stop_event
        return custom.run(steps, cfg, stop_event=effective_stop, stop_on_pending=stop_on_pending)

    def run_workflow(workflow, *, stop_event):
        effective_stop = active_workflow_stop if active_workflow_stop is not None else stop_event
        execution = workflows.execute(
            workflow, lambda text: _run_workflow_step(text, effective_stop),
            stop_event=effective_stop,
            status_callback=lambda node_id, state: _workflow_status(workflow, node_id, state),
            notify_callback=_workflow_notify,
            pending_check=_workflow_pending,
            parallel_action_runner=_parallel_workflow_launch,
            parallel_prepare=apps.installed,
        )
        workflows.save_run_checkpoint(workflow, execution.checkpoint)
        return {"ok": bool(execution.ok), "message": str(execution.message),
                "checkpoint": execution.checkpoint or {}}

    definitions = (
        ActionDefinition(
            id="legacy.command.run", title="Выполнить команду JARVIS",
            handler=run_command,
            parameters={"text": ParameterSpec("string"), "cfg": ParameterSpec("object"),
                        "recovered_from": ParameterSpec("string",required=False)},
            risk="low", timeout_seconds=180,
            description="Совместимый адаптер существующего диспетчера команд.", source="jarvis.commands",
        ),
        ActionDefinition(
            id="custom.command.run", title="Выполнить пользовательскую команду",
            handler=run_custom,
            parameters={"steps": ParameterSpec("array"), "cfg": ParameterSpec("object"),
                        "stop_on_pending": ParameterSpec("boolean", required=False)},
            risk="low", timeout_seconds=600, supports_cancel=True,
            description="Запуск шагов конструктора через общий исполнитель Core.", source="jarvis.custom",
        ),
        ActionDefinition(
            id="workflow.execute", title="Выполнить сценарий",
            handler=run_workflow,
            parameters={"workflow": ParameterSpec("object")},
            risk="low", timeout_seconds=1800, supports_cancel=True,
            description="Запуск графа сценария через общий исполнитель Core.", source="jarvis.workflows",
        ),
    )
    for definition in definitions:
        registry.register(definition, replace=True)
    CORE.publish("app.actions.registered", {"action_ids": [item.id for item in definitions]})


def _core_execute(action_id, arguments):
    """Execute an action through Core and translate its result to the legacy UI contract."""
    if CORE is None:
        raise RuntimeError("JARVIS Core недоступен")
    from jarvis import task_cancel
    if not task_cancel.admitted():return commands.ConfirmationCancelled("Остановлено до запуска действия.")
    outcome = CORE.services.get("executor").execute(action_id, arguments)
    if outcome.status.value == "needs_approval":
        return apps.Problem(outcome.message or "Действие требует подтверждения.")
    if not outcome.success:
        if outcome.error_code == "action_failed":
            if outcome.message and outcome.message != "Действие вернуло отрицательный результат.":
                return apps.Problem(outcome.message)
            return False
        return apps.Problem(outcome.message or "Core не смог выполнить действие.")
    data = outcome.data or {}
    value = data.get("value") if "value" in data else data
    if isinstance(value, dict) and value.get("ok") is False:
        return apps.Problem(value.get("message") or "Сценарий завершился с ошибкой.")
    return value


_register_core_actions()
from jarvis.core.assistant_plan import PlanExecutor
plan_executor = PlanExecutor(CORE.services) if CORE else None
MISSED, SETTINGS = data_path("unanswered.txt"), data_path("settings.json")
MISSED_LOCK = threading.Lock()
MAX_MISSED_COMMANDS = 2000
_MISSED_COUNT = MissedCountCache()
try:
    if SETTINGS.exists() and SETTINGS.stat().st_size > 1_000_000:
        raise ValueError("settings file exceeds 1 MB")
    settings = json.loads(SETTINGS.read_text("utf-8")) if SETTINGS.exists() else {}
    if not isinstance(settings, dict):
        settings = {}
except (OSError, ValueError, TypeError):
    settings = {}
# Explicit isolated public QA only: no device enumeration or listener.
# Ordinary launches retain the exact original microphone startup.
_PUBLIC_SMOKE_NO_MIC = all(os.environ.get(key)=="1" for key in (
    "JARVIS_QT_SMOKE","JARVIS_SMOKE_SILENT","JARVIS_PUBLIC_SMOKE_NO_MIC"))
if _PUBLIC_SMOKE_NO_MIC:
    mics={}
else:
    try:
        mics = microphones()
    except Exception:
        traceback.print_exc()
        mics = {}
mic = settings.get("mic") if settings.get("mic") in mics else next(iter(mics), "")
ear, test_until, load_error = None, 0, "ещё загружаются"
diagnostics_module.set_recognition_provider(lambda: getattr(globals().get("ear"), "backend", None))

def missed():
    """Read only the bounded tail of the private unanswered-command log."""
    try:
        if not MISSED.is_file():
            return []
        return _read_missed_lines(MISSED, MAX_MISSED_COMMANDS)
    except OSError as exc:
        print("unanswered log read:", exc)
        return []

def count():
    try:
        value = _MISSED_COUNT.count(MISSED, MAX_MISSED_COMMANDS)
    except OSError as exc:
        print("unanswered log count:", exc)
        value = 0
    ui.missed(value)

def show(text, active=False, state="ok"):
    ui.status(text, active, state)
    count()

def answer(text):
    ui.say("jarvis", text)

_settings_lock=threading.RLock()
identity.current = identity.load(settings, cfg["wake_words"])

def _settings_edit_snapshot():
    """Read current disk settings without silently erasing a malformed file."""
    try:
        raw=SETTINGS.read_bytes()
    except FileNotFoundError:
        return dict(settings),None
    if len(raw)>1_000_000:raise ValueError("Settings file is too large")
    try:disk=json.loads(raw.decode("utf-8"))
    except (UnicodeError,ValueError) as exc:raise ValueError("Settings file is malformed; original preserved") from exc
    if not isinstance(disk,dict):raise ValueError("Settings file must contain an object; original preserved")
    return {**settings,**disk},raw

def _commit_settings(merged,expected):
    import tempfile
    SETTINGS.parent.mkdir(parents=True,exist_ok=True)
    temp=None
    try:
        with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",newline="\n",prefix=SETTINGS.name+".",suffix=".tmp",dir=SETTINGS.parent,delete=False) as stream:
            temp=Path(stream.name);json.dump(merged,stream,ensure_ascii=False,indent=2);stream.flush();os.fsync(stream.fileno())
        try:current=SETTINGS.read_bytes()
        except FileNotFoundError:current=None
        if current!=expected:raise ValueError("Settings changed outside JARVIS; reload before saving")
        os.replace(temp,SETTINGS)
    finally:
        if temp is not None:
            try:temp.unlink(missing_ok=True)
            except OSError:pass
    # Do not change the live profile if serialization, fsync or replacement failed.
    settings.clear();settings.update(merged)

def save(key,value):
    with _settings_lock:
        merged,raw=_settings_edit_snapshot();merged[key]=value
        _commit_settings(merged,raw)

def save_profile(profile):
    """Atomically persists the local no-password onboarding profile and progress."""
    if not isinstance(profile,dict):return
    with _settings_lock:
        current,raw=_settings_edit_snapshot()
        merged = merge_profile(current,profile)
        person = identity.current
        if "assistant_name" in profile:
            name = identity.validate(profile["assistant_name"])
            alias = profile.get("assistant_alias",person.alias if name==person.display else "")
            person = identity.make(name,alias,cfg["wake_words"])
            merged.update(person.data(),assistant_alias=person.alias)
        _commit_settings(merged,raw)
        identity.current = person

# Existing installations are migrated only to the previous wizard version.
# Work on a fresh disk snapshot, never the live settings object. If a local
# profile was deleted, changed, malformed or became unwritable, defer this
# optional migration without resurrecting or overwriting it.
def _migrate_startup_profile():
    # A blank/new profile needs no automatic migration.
    if not settings.get("user_name"):
        return False
    try:
        with _settings_lock:
            _snapshot, raw = _settings_edit_snapshot()
            if raw is None:
                return False
            # _settings_edit_snapshot merges in-memory defaults for ordinary
            # user edits. Migration must use only the exact current disk
            # object; otherwise externally removed fields could be restored.
            current = json.loads(raw.decode("utf-8"))
            if not isinstance(current, dict):
                return False
            proposed = dict(current)
            if not migrate_legacy_profile(proposed, voice.opt("theme", "classic")):
                return False
            _commit_settings(merge_profile(current, proposed), raw)
            return True
    except Exception as exc:
        # Do not abort launch or disclose names/paths/content in a log.
        print("JARVIS profile migration deferred:", type(exc).__name__)
        return False


_migrate_startup_profile()

def set_name(name):
    global _voice_capture_named
    save("user_name", name)
    _voice_capture_named=bool(name)
    forget()
    answer(f"Здравствуйте, {name}!")

def set_off(off):
    """Кнопка «Выкл»: микрофон игнорируется, пока не нажмут «Вкл»."""
    global _voice_capture_off
    _voice_capture_off=bool(off)
    _clear_voice_onset_scope()
    if off and getattr(ui,"local_dialog",None):
        ui.local_dialog.cancel()
    commands.pending = None
    set_follow(0)
    ui.listen_until = 0
    forget()
    answer("Выключил прослушивание." if off else "Снова слушаю.")

def set_mic(name):
    global mic
    save("mic", name)
    mic = name
    _clear_voice_onset_scope()
    if ear:
        ear.restart = True
    show("Микрофон: " + name)


def export():
    lines = missed()
    if not lines:
        answer("Фраз без ответа нет")
        return show("Фраз без ответа нет")
    folder = Path.home() / "Downloads"
    folder.mkdir(exist_ok=True)
    target = folder / time.strftime("jarvis_bez_otveta_%Y-%m-%d_%H-%M-%S.txt")
    target.write_text("\n".join(lines), "utf-8-sig")
    MISSED.unlink()  # очищаем только после успешного сохранения
    answer(f"Сохранено в «Загрузки»: {target.name}")
    show("Сохранено")

def fail(cmd):
    global last_failure
    clean = re.sub(r"\s+", " ", str(cmd)).strip()[:240]
    # Keep the local learning log useful without writing likely secrets or message text to disk.
    sensitive = (
        re.search(r"\b(парол|код подтверждени|одноразов|секрет|токен|напиши|отправь|номер карты|банковск|паспорт|адрес проживания)\b", clean, re.I)
        or re.search(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", clean, re.I)
        or re.search(r"(?<!\d)(?:\+?\d[\d ()-]{8,}\d)(?!\d)", clean)
        or re.search(r"(?<!\d)\d{13,19}(?!\d)", clean)
    )
    if clean and not sensitive:
        with MISSED_LOCK:
            current = missed()
            if clean not in current:
                current.append(clean)
                temp = MISSED.with_suffix(MISSED.suffix + ".tmp")
                with temp.open("w", encoding="utf-8", newline="\n") as stream:
                    stream.write("\n".join(current[-MAX_MISSED_COMMANDS:]) + "\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, MISSED)
    suggestion = commands.extended.suggestion_for_command(clean, cfg)
    if suggestion:
        last_failure = f"Не удалось выполнить «{clean}». Возможно, вы имели в виду «{suggestion}». Проверьте, установлена ли программа или доступен ли сайт."
    else:
        last_failure = f"Не удалось выполнить «{clean}». Проверьте наличие программы, доступность пути, разрешения и подключение к интернету, если команда связана с сайтом."
    ui.log(cmd, False)
    answer(last_failure)
    show("Не получилось")
    from jarvis.privacy_metadata import private_response_command
    try:
        _,hidden=action_center.history_command_text(cmd)
        private_failure=bool(sensitive or hidden or private_response_command(cmd))
    except Exception:private_failure=True
    if not private_failure:
        _present_native_reply(last_failure,key="no_tab" if "вкладк" in cmd else None)


def split_wake(text):
    return identity.current.split(text)


def set_assistant_name(name, alias=""):
    global command_admission_epoch
    updated = identity.make(name, alias, cfg["wake_words"])
    # A rename may not race an admitted action, or silently consume an
    # outstanding confirmation/reminder clarification. Retry after finishing it.
    if not busy.acquire(blocking=False):
        raise ValueError("Дождитесь завершения текущей команды.")
    try:
        if commands.pending is not None:
            raise ValueError("Завершите или отмените текущее уточнение.")
        with _settings_lock:
            merged, raw = _settings_edit_snapshot()
            merged.update(updated.data(), assistant_alias=updated.alias)
            _commit_settings(merged, raw)
            if updated != identity.current:
                identity.current = updated
                command_admission_epoch += 1
                set_follow(0)
                forget()
        return identity.current
    finally:
        busy.release()


def hints():
    person = identity.current
    names = [person.display, *(w for w in person.forms if w != identity.plain(person.display)),
             "стоп", "отмена", "выполни план", "дальше я сам", "что можно сделать в этом окне",
             "покажи вторую кнопку", "нет первую", "нажми её", "Геншин Импакт", "Террария", "Сверхъестественное", "OpenVPN", "Opera GX", "YouTube", "Discord", "Steam", "Telegram", "Мармок КС", "Мармок", "Counter-Strike", "CS2",
             "громкость приложения", "дубликаты файлов", "повторяющееся напоминание", "покажи мониторы",
             "скриншот второго монитора", "поиск по компьютеру", "статистика активности", "непрочитанные сообщения Discord",
             "диагностика компьютера", "отключи уведомления", "автоматизация событий"]
    try:
        # Feed bounded user-defined trigger phrases to TinyASR without
        # allowing a large alias library to overwhelm the recognizer prompt.
        names.extend(workflows.recognition_hints())
        from jarvis import command_aliases
        names.extend(command_aliases.recognition_hints())
    except Exception as exc:
        print("custom recognition hints:", exc)
    return ", ".join(names)

# простые команды выполняются сразу, без большой модели
SIMPLE = re.compile(
    r"(?:"
    r"(?:открой|запусти|покажи|разверни|восстанови) (?:мне |свой |мой )?(?:браузер|браузер джарвиса?|браузер джарвиса)"
    r"|(?:открой|запусти) (?:ютуб|youtube|стим|steam|дискорд|discord|гугл|google|телеграм|telegram)"
    r"|пауза|продолжи|продолжай|громче|тише|сверни все|скрой все|скрой все окна|на рабочий стол|покажи рабочий стол|сверни все окна|верни окна|восстанови окна|на весь экран|выключи звук|следующее видео"
    r"|поставь .* на паузу|останови (?:видео|фильм|сериал|просмотр|проигрывание)|воспроизведи|сними с паузы|"
    r"|(?:поставь|установи) будильник через .+|(?:напомни|таймер) через .+|"
    r"(?:напомни(?: мне)?|(?:поставь|установи|создай|добавь) (?:мне )?напоминание)(?: .*)?|(?:отмени|удали) (?:последнее )?напоминание(?: .*)?|"
    r"следующ(?:ая серия|ий эпизод|ее видео|ий ролик)|предыдущ(?:ая серия|ий эпизод)|"
    r"разверни (?:плеер|видео|фильм)|сделай .*на весь экран|выйди из полноэкранного режима|пропусти (?:заставку|интро|вступление)|"
    r"(?:включи|выключи|покажи|скрой) субтитры|(?:выключи|включи) звук в видео|"
    r"перемотай .* секунд|промотай .* секунд|поставь скорость .*"
    r"|включи (?!звук|микрофон|камеру|свет|режим|демонстрац|субтитры|wifi|wi-fi).+"
    r"|(?:найди|поищи|покажи) (?:мне )?(?:видео |ролики? )?(?:на )?(?:ютубе?|youtube) .+"
    r"|выбери (?:видео )?(?:номер )?[а-я0-9]+(?: видео| ролик)?"
    r"|.*(?:ай.?пи|айпишник|\bip\b).*"
    r"|создай (?:новую )?папку.*|создай в .* папку.*"
    r"|сколько дней до.*|сколько дней осталось до.*|(?:посчитай|вычисли|калькулятор|сколько будет|рассчитай).*"
    r"|(?:\d+(?:[.,]\d+)?|ноль|один|одна|одно|два|две|три|четыре|пять|семь|сяемь|съямь|сэмь|сем|шесть|шес|шисть|восемь|девять|десять|одиннадцать|двенадцать|тринадцать|четырнадцать|пятнадцать|шестнадцать|семнадцать|восемнадцать|девятнадцать|двадцать|тридцать|сорок|пятьдесят|шестьдесят|семьдесят|восемьдесят|девяносто|сто)\s*(?:плюс|минус|умножить(?: на)?|разделить(?: на)?|поделить(?: на)?|вычесть|отнять|[+*/%^-])\s*(?:\d+(?:[.,]\d+)?|ноль|один|одна|одно|два|две|три|четыре|пять|семь|сяемь|съямь|сэмь|сем|шесть|шес|шисть|восемь|девять|десять|одиннадцать|двенадцать|тринадцать|четырнадцать|пятнадцать|шестнадцать|семнадцать|восемнадцать|девятнадцать|двадцать|тридцать|сорок|пятьдесят|шестьдесят|семьдесят|восемьдесят|девяносто|сто)"
    r"|(?:загадай|скажи) (?:мне )?загадку|(?:скажи|произнеси) (?:мне )?тост|расскажи (?:мне )?(?:интересный )?факт|удиви меня|подскажи (?:мне )?ответ"
    r"|вернись|верни полный экран|покажи полное окно|разверни окно джарвиса?"
    r"|скройся|скройся в трей|уберись в трей|спрячься|сверни джарвиса? в трей|убери окно джарвиса?"
    r"|(?:закрой|закрыть) .*(?:проводник\w*|все папки).*"
    r"|(?:(?:поставь|убери|сними) )?(?:диз)?лайк.*|(?:диз)?лайкни.*|(?:подпишись|отпишись).*|(?:скопируй|копируй|дай) (?:мне )?(?:эту )?(?:ссылку|адрес).*"
    r"|(?:включи|выключи|отключи) (?:режим )?(?:бета|бетта|бету|бетту)(?:[ -](?:режим|версию))?|бета[ -]режим"
    r"|следующая серия|следующий эпизод|предыдущая серия|пропусти заставку|режим фильма|режим тишины|рабочий режим|режим сна"
    r"|(?:поставь|установи) будильник .*|будильник (?:на|в) .*|разбуди меня (?:на|в) .*|(?:выключи|останови|отмени) будильник|отложи будильник(?: на .*)?|(?:какой|покажи|проверь) будильник"
    r"|(?:отмени|удали|выключи|останови) (?:мой )?будильник (?:в|на) .+|(?:отмени|удали|выключи|останови) все (?:мои )?будильники"
    r"|.*режим.*(?:выключи|выключить|выруби|отключи|отключить|деактивируй|выйди|покинь)|"
    r"(?:выключи|выключить|выруби|отключи|отключить|деактивируй) .*режим.*"
    r"|(?:(?:включи|выключи|отключи|убери) )?(?:темную|тёмную|темная|тёмная|светлую|светлая) тему|"
    r"(?:(?:включи|выключи|отключи) )?(?:темный|тёмный|светлый) режим|переключи тему|сменить тему|поменяй тему|измени тему"
    r")"
)

def show_words(text):
    """Что услышано, в чат. Повторное распознавание той же фразы заменяет первое."""
    if text:
        text = commands.fix_names(text.strip(" .!?,"))
        ui.say("user", text[:1].upper() + text[1:])

CANCEL = re.compile(r"(да |а |нет )?((стоп ?)+|ничего|отмена|отмени|отбой|забудь|неважно|не важно|не надо|проехали|хватит|все|спасибо не надо)( не надо)?")
MINI = re.compile(r"(появись|появиться|появится|появить|появис|покажись|покажи себя|мини ?(окно|режим|приложение|версия|версию)|перейди в мини ?режим)( в мини\w*( версии| окне)?)?")
SHOW = re.compile(r"(откройся|развернись|открой (себя|джарвиса?|интерфейс))")
HIDE_JARVIS = re.compile(r"(?:скройся|скройся в трей|скройся в панель|уберись в трей|спрячься|свернись в трей|сверни джарвиса? в трей|убери окно джарвиса?|скрой окно джарвиса?|закрой интерфейс джарвиса?)")
RETURN_FULL = re.compile(r"(вернись|вернись назад|вернись обратно|вернись в полный размер|вернись в полный экран|вернись в полноэкранный режим|вернись в обычное окно|вернись в основное окно|верни обычный вид|верни полный экран|верни полный режим|вернись в (полный|полноразмерный|полноэкранный|обычный|большой|основной) режим|вернись из мини ?(окна|режима)|верни (полный|полноэкранный|обычный|большой|полноразмерный|основной|нормальный) (режим|экран|размер|вид|интерфейс|окно)|покажи (полное|полноэкранное|большое|обычное|главное|основное|нормальное) окно|открой (полное|большое|обычное|основное) окно|разверни (джарвиса?|интерфейс|окно|окно джарвиса?)|развернись обратно|выйди из мини ?(окна|режима)|закрой мини ?режим|полная версия|большое окно|покажи главный экран|открой главный экран|покажи полный экран|вернись на главный экран|увеличь окно джарвиса?|увеличь интерфейс|сделай окно большим|верни большой экран|обычное окно|обычный интерфейс|максимизируй окно|восстанови окно|перейди в полный режим|перейди в полноразмерный режим|верни полноразмерное окно|верни основное окно|верни нормальное окно|покажи полную версию|верни большое окно|разверни приложение|покажи весь интерфейс|покажи основное окно|открой полный экран)")

FAST_TAB = re.compile(r"(открой|закрой) (перв|втор|трет|четверт|пят|последн)\w+ вкладку|(следующая|предыдущая|новая) вкладка|закрой вкладку|назад|обнови страницу|(пролистай|прокрути) (вниз|вверх)")

deaf, last = False, ""
active_command = ""
last_failure = ""
follow_until = 0.0
# Visual-only receipts, not command authorization or a wake-word recognizer.
_voice_onset_wake=None
_voice_onset_follow=None
# Pure immutable owner/token publication for the audio callback. The callback
# never accesses a QObject or calls a Qt method.
_voice_dialog_capture=None
_voice_dialog_publish_lock=threading.Lock()
_voice_capture_named=False
_voice_capture_off=False
def publish_voice_dialog(owner,token,previous=None,*,control=None):
    global _voice_dialog_capture
    # Writers serialize publication; the callback only reads the immutable
    # tuple, without waiting on this lock.
    with _voice_dialog_publish_lock:
        old=_voice_dialog_capture
        if previous is None or (old is not None and old[0] is owner and old[1] is previous):
            _voice_dialog_capture=(owner,token,control)
STOP_READING = re.compile(rf"(?:(?:{'|'.join(STOP_WORDS)}) ?)+(?:читать)?|(?:перестань|хватит|прекрати) читать")

def _voice_onset_receipt(deadline,person,*,generation=None,epoch=None):
    try:
        from jarvis import task_cancel
        if deadline<=time.time() or not task_cancel.admitted():return None
        generation=task_cancel.generation() if generation is None else generation
        epoch=command_admission_epoch if epoch is None else epoch
        if not task_cancel.current(generation) or epoch!=command_admission_epoch or person is not identity.current:return None
        return (object(),deadline,person,generation,epoch,mic)
    except Exception:return None

def _clear_voice_onset_scope():
    global _voice_onset_wake,_voice_onset_follow
    _voice_onset_wake=_voice_onset_follow=None

def _voice_onset_scope(waiting):
    # Called on existing consumer or meter only. Never from audio callback.
    from jarvis import task_cancel
    try:
        if (not ui or ui.off or not ui.name or deaf or busy.locked() or time.time()<test_until
                or getattr(ui,"_shutting_down",False) or voice.speech_snapshot()[0] is not None
                or voice.is_playing()):return None
        dialog=getattr(ui,"local_dialog",None)
        if getattr(dialog,"busy",False) or getattr(dialog,"running",False) or getattr(dialog,"speaking",False):return None
        now=time.time()
        for receipt,deadline in ((_voice_onset_follow,follow_until),(_voice_onset_wake,waiting)):
            if (receipt is not None and receipt[1]==deadline and now<deadline
                    and receipt[2] is identity.current and task_cancel.current(receipt[3])
                    and receipt[4]==command_admission_epoch and receipt[5]==mic
                    and (receipt is not _voice_onset_wake or getattr(ui,"_wake_follow_identity",None) is receipt[2])):
                return receipt
    except Exception:pass
    return None

def set_follow(seconds=0):
    """Открывает короткое окно для явного ответа на подтверждение."""
    global follow_until,_voice_onset_follow
    follow_until = time.time() + seconds if seconds else 0.0
    _voice_onset_follow=_voice_onset_receipt(follow_until,identity.current) if seconds else None
    if ui:
        ui.listen_until = follow_until
    return follow_until

def forget():
    if ear:
        ear.clear()

def ask(expected_person=None, *, capture_guard=None):
    global _voice_onset_wake
    from jarvis import task_cancel
    generation=task_cancel.generation();epoch=command_admission_epoch
    _voice_onset_wake=None
    person = identity.current if expected_person is None else expected_person
    if person is not identity.current or (capture_guard is not None and not capture_guard()):
        return 0
    prompt = "Слушаю вас."
    show(prompt, True)
    if capture_guard is not None and not capture_guard():return 0
    answer(prompt)
    deadline = time.time() + 10
    if person is not identity.current or (capture_guard is not None and not capture_guard()):
        return 0
    # The audio loop keeps this deadline locally. Bind it to the exact identity
    # so changing the call word cannot reuse the previous listening window.
    ui._wake_follow_identity = person
    _voice_onset_wake=_voice_onset_receipt(deadline,person,generation=generation,epoch=epoch)
    own_receipt=_voice_onset_wake
    if capture_guard is not None and (own_receipt is None or not capture_guard()):
        if _voice_onset_wake is own_receipt:_voice_onset_wake=None
        return 0
    ui.listen_until = deadline
    if capture_guard is not None and not capture_guard():
        if _voice_onset_wake is own_receipt:_voice_onset_wake=None
        return 0
    voice.play_wake_earcon()
    if capture_guard is not None and not capture_guard():
        if _voice_onset_wake is own_receipt:_voice_onset_wake=None
        return 0
    return deadline if person is identity.current else 0


def can_ask_qwen():
    # Admission is independent of command execution. Never consume confirmation text.
    return (not busy.locked() and commands.pending is None and active_workflow_stop is None
            and time.time() >= follow_until and not commands.RPS_ACTIVE)


def reserved_command(text):
    from jarvis.core.mixed_plan_intent import classify as mixed_classify
    if mixed_classify(text).status!="not_ours":return True
    from jarvis import scoped_filename
    if scoped_filename.route_request(text):return True
    if watchlist.is_request(text):return True
    from jarvis import freefall_observation,freefall_uia
    if freefall_observation.is_request(text) or freefall_uia.is_request(text):return True
    from jarvis import command_aliases,deferred_actions,conditional_reminders,viewing_reminders
    if deferred_actions.is_request(text) or conditional_reminders.is_request(text) or viewing_reminders.is_request(text):return True
    if window_intent.intent(text) or commands.is_rps_start(text):
        return True
    if workflows.find_trigger(text) or custom.has_exact_phrase(text) or command_aliases.resolve(text):
        return True
    from jarvis import schedule_command,youtube_search_intent
    if schedule_command.is_request(text):return True
    if youtube_search_intent.is_request(text):return False
    from jarvis import conversation
    if conversation.context_intent(text):
        return True
    from jarvis.core.assistant_plan import split, constrained, action_like, compound_hint
    # The exact user-defined workflow/alias/guide routes above keep priority.
    # Broad legacy SIMPLE or fuzzy macro matches must never execute a fragment
    # of a conditional, excluded or otherwise compound user request.
    if ((constrained(text) and action_like(text)) or len(split(text))>1 or compound_hint(text)):
        return custom.has_exact_phrase(text)
    return bool(SIMPLE.fullmatch(text) or FAST_TAB.fullmatch(text) or MINI.fullmatch(text)
                or SHOW.fullmatch(text) or RETURN_FULL.fullmatch(text) or HIDE_JARVIS.fullmatch(text))


def run_assistant_plan(steps,cancel_event,progress,control=None,*,auto=False):
    global command_admission_epoch
    from jarvis import assistant_policy, task_cancel
    if control is None:
        # Independently trusted legacy callers still bind at entry.
        admission = task_cancel.generation()
    else:
        from jarvis.core.task_steering import TaskControl
        if type(control) is not TaskControl or not control.accepts(steps,cancel_event):return ()
        admission = control.admission
    if not task_cancel.current(admission) or cancel_event.is_set():return ()
    if not plan_executor or not busy.acquire(blocking=False):return ()
    try:
        # This gateway is used only by the AI dialog. Separately approved
        # scheduling and legacy command routes retain their own permission paths.
        with _settings_lock:
            options=settings.get("assistant_options",{})
            current=assistant_policy.mode(options)
            allowed=assistant_policy.scopes(options)
            if not assistant_policy.admit(current,steps,auto,allowed):return ()
            if auto and (control is None or not control.accepts(steps,cancel_event)):return ()
        if (commands.pending is not None or active_workflow_stop is not None
                or commands.RPS_ACTIVE or time.time()<follow_until or cancel_event.is_set()):
            return ()
        with task_cancel.bind(cancel_event, admission):
            if cancel_event.is_set() or not task_cancel.current(admission):return ()
            command_admission_epoch+=1
            from jarvis import volume_restore
            volume_restore.session.stop()
            if cancel_event.is_set() or not task_cancel.current(admission):return ()
            from jarvis import conversation
            if not conversation.begin_plan():return ()
            if control is None:return plan_executor.run(steps,cancel_event,progress,ai_scopes=allowed)
            return plan_executor.run(steps,cancel_event,progress,control,ai_scopes=allowed)
    finally:
        busy.release()


def stop_window():
    from jarvis import task_cancel, task_context
    task_cancel.cancel()
    _clear_voice_onset_scope()
    task_context.session.stop()
    workflow = globals().get("active_workflow_stop")
    if workflow is not None:
        workflow.set()
    watchlist.stop()
    # Signal owned Core tasks only; no native process kill or rollback is claimed.
    core_stopped=False
    try:
        core=globals().get("CORE")
        if core is not None:
            core_stopped=bool(core.services.get("tasks").cancel_all())
    except (AttributeError,KeyError,TypeError):
        pass
    from jarvis import conversation, volume_restore
    volume_restore.session.stop()
    conversation.reset()
    cancel_youtube=getattr(getattr(commands,"youtube",None),"cancel_pending_playback",None)
    youtube_stopped=bool(cancel_youtube()) if callable(cancel_youtube) else False
    from jarvis import freefall_observation,freefall_uia
    observation_stopped=freefall_observation.cancel_existing()
    calculator_stopped=freefall_uia.cancel_existing()
    dialog = getattr(ui, "local_dialog", None)
    if dialog:
        dialog.cancel()
    guide = getattr(ui, "window_guide", None)
    if guide:
        guide.stop()
    return bool(youtube_stopped or observation_stopped or calculator_stopped or core_stopped)


def window_ticket():
    guide = getattr(ui, "window_guide", None)
    return guide.ticket() if guide else None


def legacy_choice_blocked(cmd):
    """Prevent an unquoted alternative from reaching legacy fuzzy dispatch."""
    from jarvis.core.assistant_plan import unquoted_choice, legacy_choice_data
    from jarvis import command_aliases
    if not unquoted_choice(cmd):return False
    if workflows.find_trigger(cmd) or custom.has_exact_phrase(cmd) or command_aliases.resolve(cmd):
        return False
    return not legacy_choice_data(cmd)


def _reject_legacy_choice(cmd):
    if not legacy_choice_blocked(cmd):return False
    set_follow(0)
    answer("Уточните один вариант. Ничего не выполнено.")
    show("Нужен один вариант")
    return True


def legacy_plan_blocked(cmd, raw=None):
    """Do not partially execute a typed chain/condition on the direct route."""
    from jarvis.core.assistant_plan import literal_steps, normalize, match, _clean_part, _outside_quotes, _STEAM_ABSENT_OPEN, _compound_media_match, _segments
    from jarvis.core.app_conditions import parse_prefix, PROCESS_ALIASES
    from jarvis.core import instant_commands
    from jarvis import command_aliases, reminder_command, deferred_actions, conditional_reminders, viewing_reminders, youtube_search_intent, schedule_command
    # These exact established routes already own their own semantics.
    if workflows.find_trigger(cmd) or custom.has_exact_phrase(cmd) or command_aliases.resolve(cmd):
        return False
    from jarvis.core.mixed_plan_intent import classify as mixed_classify
    if any(mixed_classify(v).status!="not_ours" for v in (cmd,raw)):return True
    if any(f(cmd) for f in (watchlist.is_request, reminder_command.command_body, deferred_actions.is_request, conditional_reminders.is_request, viewing_reminders.is_request)):
        return False
    candidates=(raw,cmd) if isinstance(raw,str) and raw!=cmd else (cmd,)
    if youtube_search_intent.is_request(candidates[0]):return youtube_search_intent.query(candidates[0]) is None
    if any(youtube_search_intent.is_request(text) for text in candidates[1:]):return True
    from jarvis import youtube_result_intent
    if youtube_result_intent.parse(candidates[0]) is not None:return False
    for text in candidates:
        if any(f(text) for f in (watchlist.is_request, reminder_command.command_body, deferred_actions.is_request, conditional_reminders.is_request, viewing_reminders.is_request)):
            return False
    for text in candidates:
        if not isinstance(text,str) or not 1<=len(text)<=800:return False
        if instant_commands.typed_only(text):return True
        parts=_segments(text)
        if len(parts)>1 and any(instant_commands.match(part,compound=True) or instant_commands.typed_only(part) for part,_ in parts):return True
        typed=literal_steps(text)
        if typed and (len(typed)>1 or typed[0].condition is not None):return True
        clean=_clean_part(normalize(text))
        if parse_prefix(clean) is not None:return True
        outside=_outside_quotes(clean)
        if outside is None:continue
        # Exact existing app predicate even when ASR omits its comma. This
        # only refuses direct execution, never treats omission as approval.
        names="|".join(map(re.escape,PROCESS_ALIASES))
        if re.fullmatch(rf"если (?:{names}) (?:не )?(?:запущен|работает)(?:, ?| )(?:то )?.+",outside):return True
        # Unknown predicate with one exact recognized action is still a
        # conditional action request, not search/message/reminder content.
        m=re.fullmatch(r"если .+?[,;] ?(?:то )?(.+)",outside) or re.fullmatch(r"(.+?)(?:, ?| )(?:только )?если .+",outside)
        if m:
            body=_clean_part(clean[m.start(1):m.end(1)])
            step=match(body) or _compound_media_match(body)
            if (step and step.op not in ("search","youtube")) or _STEAM_ABSENT_OPEN.fullmatch(body):return True
    return False


_NATIVE_RECOVERY_REFUSED="Уточните команду: она совпадает с сохранённым действием или уже недоступна. Ничего не выполнено."


def _native_recovery_collision(text):
    from jarvis import command_aliases
    return bool(workflows.find_trigger(text) or custom.has_exact_phrase(text) or command_aliases.resolve(text))


def _native_recovery_matches(text,original):
    from jarvis import native_single_intent
    return (type(original) is str and native_single_intent.recover(original)==text
            and not _native_recovery_collision(text))



def _mixed_policy():
    from jarvis import assistant_policy
    with _settings_lock:
        config=settings.get("assistant_options",{})
        if type(config) is not dict:return None
        mode=config.get("plan_policy",assistant_policy.CONFIRM)
        allowed=assistant_policy.scopes(config)
        # Native per-request reminder approval; never grant an AI schedule
        # scope or auto-admit in Reads mode. Observation never mutates.
        if mode not in (assistant_policy.CONFIRM,assistant_policy.READS) or "read" not in allowed:return None
        return mode,allowed


def _mixed_owned_source(source,ticket,generation):
    from jarvis import task_cancel
    return (type(source) is str and source in ("voice","chat") and busy.locked() and task_cancel.owned(generation)
            and (ticket is None or type(ticket) is threading.Event and not ticket.is_set()))


def _mixed_direct(source,ticket,generation):
    if not (_mixed_owned_source(source,ticket,generation) and ui is not None
            and not getattr(ui,"_shutting_down",False)
            and (source!="voice" or not getattr(ui,"off",False))
            and getattr(ui,"_private_text_dialog",None) is None):return False
    vision=getattr(ui,"_vision_mode",None)
    dialog=getattr(ui,"local_dialog",None)
    return (not getattr(vision,"active",False) and not getattr(dialog,"pending",None)
            and not getattr(dialog,"running",False) and not commands.RPS_ACTIVE)



def _mixed_visible(row=None):
    """Only call on the Qt thread; exact preview must use actual visible chat."""
    try:
        surface=getattr(ui,"mixed_preview_visible",None)
        return bool(callable(surface) and surface(row))
    except (AttributeError,RuntimeError):
        return False


def _mixed_visibility_probe(row=None):
    """Bounded GUI-thread observation; never access widgets from the worker."""
    done=threading.Event();late=threading.Event();visible=[False]
    def sample():
        try:
            if not late.is_set():visible[0]=_mixed_visible(row)
        finally:
            done.set()
    try:ui.post(sample)
    except (AttributeError,RuntimeError):return False
    if not done.wait(.6):
        late.set()
        return False
    return visible[0]


def _mixed_pending_token():
    from jarvis.mixed_plan_runtime import Pending
    token=commands.pending
    return token if type(token) is tuple and len(token)==2 and type(token[0]) is Pending else None


def _mixed_local_reply(message,guard):
    from jarvis.qt_qwen import DialogText
    # Guarded Qt display stays in memory. Do not use speak or journal.
    ui.say("jarvis",DialogText(message),guard=guard)


def _mixed_host_dispatch(cmd,started,source,ticket,*,raw=None):
    """True consumes/refuses a native mixed intent; no generic callback."""
    from jarvis import task_cancel,mixed_plan_runtime as mixed
    from jarvis.core.mixed_plan_intent import classify
    generation=task_cancel.generation()
    token=_mixed_pending_token()
    if token is not None:
        # An indirect/stale caller cannot even consume this dedicated token.
        if not _mixed_owned_source(source,ticket,generation):return True
        pending=token[0]
        # Preserve urgent native alarm cancellation/snooze. The existing
        # pending dispatcher consumes the sentinel without invoking it and
        # executes only the established urgent-alarm branch.
        if (type(raw) is str and commands.pending_reply_kind(raw)=="urgent_alarm"
                and commands.pending_reply_kind(cmd)=="urgent_alarm"
                and not _native_recovery_collision(raw) and not _native_recovery_collision(cmd)
                and commands.pending is token and _mixed_owned_source(source,ticket,generation)):
            execute(cmd,started,source,_busy_held=True)
            return True
        if not _mixed_direct(source,ticket,generation):return True
        if (type(raw) is str and not _native_recovery_collision(raw) and not _native_recovery_collision(cmd)
                and commands.pending_reply_kind(raw)=="accept"):
            execute(raw,started,source,_busy_held=True,_mixed_receipt=(token,ticket))
        else:
            if commands.pending is token:commands.pending=None
            set_follow(0)
            _mixed_local_reply("План отменён; ничего не запущено.",lambda:task_cancel.current(generation))
        return True
    parsed=classify(raw if type(raw) is str else cmd)
    if parsed.status=="not_ours":
        if type(raw) is str and classify(cmd).status!="not_ours":parsed=classify(cmd)
        else:return False
    if _native_recovery_collision(cmd) or (type(raw) is str and _native_recovery_collision(raw)):return False
    if not _mixed_direct(source,ticket,generation):return True
    if commands.pending is not None or active_workflow_stop is not None:
        _mixed_local_reply("Сначала завершите предыдущий запрос. Ничего не запущено.",lambda:task_cancel.current(generation))
        return True
    policy=_mixed_policy()
    if policy is None:
        _mixed_local_reply("Текущий режим или разрешения запрещают этот план. Ничего не запущено.",lambda:task_cancel.current(generation))
        return True
    if parsed.status!="supported" or type(raw) is not str:
        _mixed_local_reply("Уточните две полные команды и текст в кавычках. Ничего не запущено.",lambda:task_cancel.current(generation))
        return True
    if not _mixed_visibility_probe():
        _mixed_local_reply("\u041e\u0442\u043a\u0440\u043e\u0439\u0442\u0435 Jar \u043d\u0430 \u0433\u043b\u0430\u0432\u043d\u043e\u043c \u044d\u043a\u0440\u0430\u043d\u0435 \u0438 \u043f\u043e\u0432\u0442\u043e\u0440\u0438\u0442\u0435 \u0437\u0430\u043f\u0440\u043e\u0441 \u0434\u043b\u044f \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0438\u044f.",lambda:task_cancel.current(generation))
        return True
    if not _mixed_direct(source,ticket,generation) or commands.pending is not None or active_workflow_stop is not None:return True
    if _mixed_policy()!=policy:return True
    from datetime import datetime
    prepared=mixed.prepare(raw,datetime.now())
    if prepared is None:
        _mixed_local_reply("Уточните время и текст напоминания без лишних пробелов. Ничего не запущено.",lambda:task_cancel.current(generation))
        return True
    pending=mixed.Pending(prepared,generation,command_admission_epoch,identity.current,policy,ticket,time.monotonic()+25,threading.Event())
    if not _mixed_direct(source,ticket,generation) or commands.pending is not None or active_workflow_stop is not None:return True
    prompt=commands.confirm("Подтвердите составной план",pending)
    token=commands.pending
    if token is None or _mixed_pending_token() is not token or token[0] is not pending:return True
    def preview_current():
        return (commands.pending is token and task_cancel.current(generation)
                and command_admission_epoch==pending.epoch and identity.current is pending.identity
                and _mixed_policy()==pending.policy and time.monotonic()<pending.expires
                and (pending.ticket is None or not pending.ticket.is_set())
                and not getattr(ui,"_shutting_down",False)
                and getattr(ui,"_private_text_dialog",None) is None)
    if not preview_current():
        if commands.pending is token:commands.pending=None
        return True
    set_follow(20)
    if not preview_current():
        if commands.pending is token:commands.pending=None
        return True
    from jarvis.qt_qwen import DialogText
    row=DialogText(mixed.preview(prepared)+"\n"+prompt)
    pending.preview_row.append(row)
    def visible_preview():return preview_current() and _mixed_visible()
    def displayed():
        # Native chat populates asynchronously. One extra GUI event turn lets
        # its actual layout settle; do not arm on a hidden legacy transcript.
        def prove():
            if visible_preview() and _mixed_visible(row):
                pending.displayed.set()
                return
            # An unseen/clipped preview is not approval and must not leave a
            # stale private prompt or a misleading active confirmation.
            notify=preview_current()
            if commands.pending is token:
                commands.pending=None
                set_follow(0)
            ui.discard_mixed_preview(row, notify=notify)
        ui.post(prove)
    ui.say("jarvis",row,guard=visible_preview,on_display=displayed,mixed_preview=True)
    return True


def _mixed_host_execute(cmd,source,receipt):
    """Only an exact active native pending token and real adjacent approval."""
    global active_workflow_stop
    from jarvis import task_cancel,mixed_plan_runtime as mixed
    if type(receipt) is not tuple or len(receipt)!=2:return 0
    token,ticket=receipt
    if token is not _mixed_pending_token() or token is None:return 0
    pending=token[0];generation=task_cancel.generation()
    if not _mixed_direct(source,ticket,generation):return 0
    def valid_approval():
        return (_mixed_direct(source,ticket,generation) and commands.pending is token
                and type(cmd) is str and commands.pending_reply_kind(cmd)=="accept"
                and not _native_recovery_collision(cmd) and pending.displayed.is_set()
                and len(pending.preview_row)==1
                and pending.generation==generation and command_admission_epoch==pending.epoch+1
                and identity.current is pending.identity and _mixed_policy()==pending.policy
                and time.monotonic()<pending.expires
                and (pending.ticket is None or not pending.ticket.is_set())
                and active_workflow_stop is None)
    valid=valid_approval() and _mixed_visibility_probe(pending.preview_row[0]) and valid_approval()
    if commands.pending is not token:return 0
    # Single-use consumption before any effect, even if approval is invalid.
    commands.pending=None
    set_follow(0)
    if not valid:
        _mixed_local_reply("План устарел или не подтверждён; ничего не запущено.",lambda:task_cancel.current(generation))
        return 0
    stop=threading.Event()
    active_workflow_stop=stop
    epoch=command_admission_epoch
    def owner():
        return (active_workflow_stop is stop and not stop.is_set()
                and _mixed_direct(source,ticket,generation) and pending.generation==generation
                and command_admission_epoch==epoch and epoch==pending.epoch+1
                and identity.current is pending.identity and _mixed_policy()==pending.policy
                and commands.pending is None and (pending.ticket is None or not pending.ticket.is_set()))
    def manager():
        from jarvis import one_shot_reminders
        return one_shot_reminders.manager()
    try:
        from datetime import datetime
        result=mixed.run(pending.prepared,owner,datetime.now,manager)
        # Do not adopt a newer epoch/generation after STOP or another task.
        # A confirmed pre-STOP save is retained; late display is suppressed.
        _mixed_local_reply(mixed.display(result),lambda:command_admission_epoch==epoch
                           and task_cancel.current(generation) and identity.current is pending.identity)
    finally:
        if active_workflow_stop is stop:active_workflow_stop=None
    return 0


def _project_status_dispatch(cmd,source,ticket,raw):
    """Dedicated typed correction; canonical text never grants authority."""
    from jarvis import semantic_memory as memory, project_status_correction as project
    from jarvis import task_cancel,automatic_memory as auto
    if not (memory.project_correction_reserved(raw) or memory.project_correction_reserved(cmd)):return False
    generation=task_cancel.generation()
    if not _mixed_direct(source,ticket,generation):return True
    stamp=auto.ticket();epoch=command_admission_epoch;owner_identity=identity.current
    def boundary():
        # This guard also runs on the Qt thread, where worker ContextVars are not bound.
        return (task_cancel.current(generation) and command_admission_epoch==epoch
                and identity.current is owner_identity and (ticket is None or not ticket.is_set())
                and not getattr(ui,"_shutting_down",False)
                and getattr(ui,"_private_text_dialog",None) is None
                and (source!="voice" or not getattr(ui,"off",False)))
    def send(message,expected,*,needs_pending_clear=False):
        from jarvis.privacy_metadata import private_response
        from jarvis.qt_qwen import DialogText
        def guard():
            return (boundary() and auto.ticket()==expected and
                    (not needs_pending_clear or commands.pending is None))
        if guard():ui.say("jarvis",private_response(DialogText(message)),guard=guard)
    if not boundary() or not _mixed_direct(source,ticket,generation):return True
    set_follow(0)
    if commands.pending is not None or active_workflow_stop is not None:
        send("Сначала завершите текущее действие. Память не изменена.",stamp)
        return True
    if _native_recovery_collision(cmd) or type(raw) is str and _native_recovery_collision(raw):
        send("Запрос совпал с сохранённой командой. Уточните действие. Память не изменена.",stamp)
        return True
    correction=project.parse(raw)
    if correction is None:
        send("Уточните проект, новый и прежний статус. Память не изменена.",stamp)
        return True
    revoked=False
    def stopped():
        nonlocal revoked
        if not revoked:
            revoked=(not boundary() or not _mixed_direct(source,ticket,generation)
                     or commands.pending is not None or active_workflow_stop is not None
                     or _native_recovery_collision(cmd) or _native_recovery_collision(raw))
        return revoked
    if stopped() or auto.ticket()!=stamp:return True
    message,reply_stamp=memory.correct_project_status(raw,correction,stamp,generation,source=source,stopped=stopped)
    if message!=memory.STOP and not stopped():send(message,reply_stamp,needs_pending_clear=True)
    return True


def _youtube_new_tab_dispatch(cmd,source,ticket,raw):
    """Only raw explicit direct requests may create a new YouTube tab."""
    from jarvis import youtube_search_intent as intent,task_cancel,youtube
    if not (intent.new_tab_reserved(raw) or intent.new_tab_reserved(cmd)):return False
    if _native_recovery_collision(cmd) or type(raw) is str and _native_recovery_collision(raw):return False
    generation=task_cancel.generation();epoch=command_admission_epoch;identity_owner=identity.current
    if not _mixed_direct(source,ticket,generation):return True
    def owner():
        return (_mixed_direct(source,ticket,generation) and command_admission_epoch==epoch
                and identity.current is identity_owner and commands.pending is None
                and active_workflow_stop is None and not _native_recovery_collision(cmd)
                and type(raw) is str and not _native_recovery_collision(raw))
    set_follow(0)
    if commands.pending is not None or active_workflow_stop is not None:
        answer("Сначала завершите текущее действие. Новая вкладка не открыта.")
        return True
    if not owner():return True
    from jarvis import background_activity
    with background_activity.scope(source) as activity:
        activity.set("youtube")
        result=intent.perform_new_tab(raw,commands.browser,youtube,apps.Problem,owner=owner)
        if owner():
            activity.set("result")
            answer(result)
    return True


def dispatch_admitted(cmd, started, source, ticket, watch_request=None, *, raw=None):
    from jarvis import task_cancel,youtube,youtube_result_intent,youtube_search_intent as yt_intent
    playback=yt_intent.playback_request(raw)
    if source in ("chat","voice") and task_cancel.admitted() and (ticket is None or not ticket.is_set()):
        # Some direct fast routes never call conversation.begin; adjacency
        # must still be revoked by every genuine intervening user request.
        if (watch_request is not None or (youtube_result_intent.deictic_index(raw) is None
                and not (playback is not None and playback.query is None))
                or _native_recovery_collision(cmd) or _native_recovery_collision(raw)):
            youtube.revoke_deictic_search(task_cancel.generation(),ticket)
    if _mixed_host_dispatch(cmd,started,source,ticket,raw=raw):return
    if _project_status_dispatch(cmd,source,ticket,raw):return
    if _youtube_new_tab_dispatch(cmd,source,ticket,raw):return
    if watch_request is not None:
        if commands.pending is not None:
            answer("Сначала завершите или отмените ожидающее подтверждение. Список просмотра не изменён.")
            return
        request,watch_ticket=watch_request
        set_follow(0)
        answer(watchlist.service().handle(request,watch_ticket))
        return
    from jarvis import conversation, volume_restore, task_memory_history, task_cancel
    from jarvis import semantic_memory
    original=raw if isinstance(raw,str) else cmd
    from jarvis import youtube_search_intent as yt_intent
    if yt_intent.ambiguous_ordinal_request(raw) and not (_native_recovery_collision(cmd) or _native_recovery_collision(raw)):
        if source not in ("chat","voice") or not task_cancel.admitted() or ticket is not None and ticket.is_set():return
        if commands.pending is not None:
            answer("Сначала завершите или отмените предыдущее подтверждение. Пока ничего не открываю.")
            return
        answer("Уточните номер одного видео: например, второе видео. Пока ничего не открываю.")
        return
    pair=yt_intent.host_pair(raw)
    if playback is not None:
        # Never steal numbered lists, a fresh current-tab selection or a pending search.
        if not playback.there and playback.query is None and not youtube.adjacent_result_available():
            pair=None
        elif (not task_cancel.owned(task_cancel.generation()) or source not in ("chat","voice")
              or ticket is not None and ticket.is_set()):return
    if pair and not (_native_recovery_collision(cmd) or _native_recovery_collision(raw)):
        if source not in ("chat","voice") or not task_cancel.admitted():return
        if commands.pending is not None:
            answer("Сначала завершите или отмените ожидающее подтверждение. Поиск не запускал.")
            return
        if ticket is not None and ticket.is_set():return
        set_follow(0)
        execute(raw,started,source,_busy_held=True,_yt_pair=(pair,ticket,task_cancel.generation()))
        return
    from jarvis import action_links, task_context
    link_epoch,link_identity=command_admission_epoch,identity.current
    def link_closed():
        return (ui.off or getattr(ui,"_shutting_down",False) or getattr(ui,"_private_text_dialog",None) is not None
                or command_admission_epoch!=link_epoch or identity.current is not link_identity
                or active_workflow_stop is not None)
    def linked_episode(alias):
        from jarvis import spn_direct_episode
        if link_closed() or commands.pending is not None:return
        parsed=spn_direct_episode.parse(alias)
        if not isinstance(parsed,spn_direct_episode.EpisodeAlias) or not parsed.active_only:return
        execute(alias,started,source,_busy_held=True,_spn_episode=parsed,
                _spn_ticket=ticket,_spn_epoch=task_cancel.generation())
    def linked_final(text,delivery_current):
        # Only the direct action_links exact successful projection arrives here.
        # Its original chat answer is already queued; no speech/plan retry.
        from jarvis.privacy_metadata import is_private_response,private_response_command
        try:
            generation=task_cancel.generation()
            if (link_closed() or commands.pending is not None or source not in ("chat","voice")
                    or not task_cancel.owned(generation) or not delivery_current()
                    or is_private_response(text) or type(text) is not str
                    or any(action_center.history_command_text(s)[1] or private_response_command(s)
                           for s in (raw,cmd) if isinstance(s,str))):return
            request=native_speech.scoped_request()
            if request is None:return
            _native_reply_bubble(text,request,generation,link_epoch,False,
                                 background_only=True,delivery_guard=delivery_current)
        except Exception:pass
    if action_links.dispatch(raw,cmd,source,ticket,session=task_context.session,
            collision=_native_recovery_collision,pending=lambda:commands.pending is not None,
            closed=link_closed,step=linked_episode,
            answer=answer,final_feedback=linked_final):
        set_follow(0)
        return
    from jarvis import spn_direct_episode
    episode_alias=spn_direct_episode.parse(original)
    if episode_alias is not None or spn_direct_episode.parse(cmd) is not None:
        # One exact user-addressed alias only; no fuzzy custom, plan,
        # background/remembered target or indirect command recursion.
        if source not in ("voice","chat") or not task_cancel.admitted() or ticket is not None and ticket.is_set():return
        serial=task_cancel.generation()
        def current():
            return (task_cancel.admitted() and task_cancel.current(serial)
                    and (ticket is None or not ticket.is_set())
                    and not getattr(ui,"_shutting_down",False)
                    and getattr(ui,"_private_text_dialog",None) is None)
        if not current():return
        set_follow(0)
        if commands.pending is not None:
            answer("Сначала завершите или отмените текущее подтверждение. Ничего не менял.");return
        if type(raw) is not str or episode_alias is None:
            answer(spn_direct_episode.REFUSED);return
        if _native_recovery_collision(cmd) or _native_recovery_collision(original):
            answer(spn_direct_episode.COLLISION);return
        if not current():return
        execute(episode_alias.normalized,started,source,_busy_held=True,
                _spn_episode=episode_alias,_spn_ticket=ticket,_spn_epoch=serial)
        return
    from jarvis import scoped_filename
    scoped=scoped_filename.request(original)
    if scoped_filename.route_request(original) or scoped_filename.route_request(cmd):
        # User-issued literal local read only, before model, workflow, alias,
        # ordinary journal, memory, TTS and any fuzzy command dispatch.
        if source not in ("voice","chat") or not task_cancel.admitted() or ticket is not None and ticket.is_set():return
        from jarvis.privacy_metadata import private_response
        from jarvis.qt_qwen import DialogText
        epoch=task_cancel.generation()
        def valid_boundary():
            return (task_cancel.current(epoch) and task_cancel.admitted()
                    and (ticket is None or not ticket.is_set())
                    and not getattr(ui,"_shutting_down",False)
                    and getattr(ui,"_private_text_dialog",None) is None)
        def valid_read():
            return valid_boundary() and commands.pending is None
        if not valid_boundary():return
        set_follow(0)
        if commands.pending is not None:
            message="Сначала завершите или отмените текущее подтверждение. Поиск не выполнялся."
        elif type(raw) is not str or scoped is None:
            message=scoped_filename.INVALID
        elif _native_recovery_collision(cmd) or _native_recovery_collision(original):
            message="Эта фраза совпадает с сохранённой командой. Уточните название файла или явно запустите сохранённую команду. Поиск не выполнялся."
        else:
            message=scoped_filename.answer(scoped,cancelled=lambda:not valid_read())
            if not valid_read():return
        if not valid_boundary():return
        # Guarded Qt display does not persist the result. DialogText prevents
        # TTS/native result handling; no result may enter model history.
        ui.say("jarvis",private_response(DialogText(message)),guard=valid_boundary if commands.pending is not None else valid_read)
        return
    from jarvis import automatic_memory as auto
    stamp=auto.ticket()
    audio_request=auto.audio_request(original)
    if (audio_request or auto.audio_request(cmd)) and not (_native_recovery_collision(cmd) or _native_recovery_collision(original)):
        from jarvis.privacy_metadata import private_response
        def audio_stopped():
            return (link_closed() or not task_cancel.owned(stamp[1]) or stamp!=auto.ticket() or ui.off
                    or getattr(ui,"_shutting_down",False) or (ticket is not None and ticket.is_set()))
        if source not in ("voice","chat") or audio_stopped():return
        set_follow(0)
        if commands.pending is not None or not audio_request or audio_request!=auto.audio_request(cmd):
            answer(private_response("Уточните предпочтение отдельной фразой после завершения текущей команды. Память не изменена."))
            return
        response=auto.audio_answer(audio_request,stamp,lambda:audio_stopped() or commands.pending is not None)
        if response and not audio_stopped() and commands.pending is None:answer(private_response(response))
        return
    from jarvis import browser_preference_correction as browser_correction
    correction=browser_correction.parse(original)
    canonical_correction=browser_correction.parse(cmd) if correction is None else correction
    if correction is not None or canonical_correction is not None:
        # Explicit old+new memory correction. Exact user workflows, aliases
        # and custom phrases retain their existing priority.
        if not (_native_recovery_collision(cmd) or _native_recovery_collision(original)):
            if source not in ("voice","chat") or not task_cancel.admitted() or ticket is not None and ticket.is_set():return
            from jarvis.privacy_metadata import private_response
            from jarvis.qt_qwen import DialogText
            epoch=task_cancel.generation()
            def correction_boundary():
                return (task_cancel.current(epoch) and task_cancel.admitted()
                        and (ticket is None or not ticket.is_set())
                        and not getattr(ui,"_shutting_down",False)
                        and getattr(ui,"_private_text_dialog",None) is None)
            if not correction_boundary():return
            set_follow(0)
            if commands.pending is not None:
                ui.say("jarvis",private_response(DialogText("Сначала завершите или отмените текущее подтверждение. Память не изменялась.")),guard=correction_boundary)
                return
            if correction is None:
                category=canonical_correction.label
                ui.say("jarvis",private_response(DialogText(f"Укажите полностью прежний и новый {category}. Память не изменялась.")),guard=correction_boundary)
                return
            preference_key=browser_correction.preference_key(correction)
            category_genitive="браузера" if preference_key=="browser" else "редактора"
            prefs=getattr(getattr(ui,"local_dialog",None),"prefs",None)
            if isinstance(prefs,dict) and prefs.get(preference_key):
                ui.say("jarvis",private_response(DialogText(f"Задано отдельное ручное предпочтение {category_genitive}. Ни его, ни автоматическую память не менял.")),guard=correction_boundary)
                return
            def correction_stopped():
                latest_prefs=getattr(getattr(ui,"local_dialog",None),"prefs",None)
                return (not correction_boundary() or commands.pending is not None
                        or isinstance(latest_prefs,dict) and bool(latest_prefs.get(preference_key)))
            if correction_stopped() or stamp!=auto.ticket():return
            message,reply_stamp=semantic_memory.correct_browser(correction,stamp,epoch,stopped=correction_stopped)
            def correction_reply():
                return (message!=semantic_memory.STOP and not correction_stopped()
                        and auto.ticket()==reply_stamp)
            if not correction_reply():return
            ui.say("jarvis",private_response(DialogText(message)),guard=correction_reply)
            return
    from jarvis import preference_recall
    recall_request=preference_recall.request(original)
    recall_reserved=preference_recall.reservation(cmd) or preference_recall.reservation(original)
    if recall_request is not None or recall_reserved is not None:
        # Closed preference questions must not fall into stale automatic-only
        # answers, a generic action, model conversation, speech or journal.
        if not (_native_recovery_collision(cmd) or _native_recovery_collision(original)):
            if source not in ("voice","chat") or not task_cancel.admitted() or ticket is not None and ticket.is_set():return
            from jarvis.privacy_metadata import private_response
            from jarvis.qt_qwen import DialogText
            epoch=task_cancel.generation()
            def recall_boundary():
                return (task_cancel.current(epoch) and task_cancel.admitted() and stamp==auto.ticket()
                        and (ticket is None or not ticket.is_set()) and not getattr(ui,"_shutting_down",False)
                        and getattr(ui,"_private_text_dialog",None) is None)
            if not recall_boundary():return
            set_follow(0)
            if commands.pending is not None:
                ui.say("jarvis",private_response(DialogText("Сначала завершите или отмените текущее подтверждение. Память не изменялась.")),guard=recall_boundary)
                return
            if recall_request is None:
                ui.say("jarvis",private_response(DialogText("Уточните запрос о сохранённом предпочтении. Память не изменялась.")),guard=recall_boundary)
                return
            def current_manual():
                return preference_recall.manual_snapshot(recall_request,getattr(getattr(ui,"local_dialog",None),"prefs",None))
            manual=current_manual();revoked=False
            def recall_stopped():
                nonlocal revoked
                if not revoked:revoked=not recall_boundary() or commands.pending is not None or current_manual()!=manual
                return revoked
            if recall_stopped():return
            evidence=preference_recall.read(recall_request,stamp,stopped=recall_stopped)
            if evidence.state=="cancelled" or recall_stopped():return
            message=preference_recall.describe(recall_request,manual,evidence)
            ui.say("jarvis",private_response(DialogText(message)),guard=lambda:not recall_stopped())
            return
    if (recall_reserved is None and recall_request is None and correction is None and canonical_correction is None and source in ("voice","chat") and commands.pending is None and task_cancel.admitted()
            and (ticket is None or not ticket.is_set())):
        prefs=getattr(getattr(globals().get("ui"),"local_dialog",None),"prefs",None)
        note=auto.filtered(original,prefs)
        question=auto.query(semantic_memory.clean(original)) if isinstance(original,str) and len(original)<=128 else None
        if note or question:
            from jarvis.privacy_metadata import private_response
            try:text=auto.remember(note,stamp) if note else semantic_memory.run("что помнишь",question,stamp[1])
            except Exception:text=""
            if not task_cancel.admitted() or ticket is not None and ticket.is_set():return
            if text and text not in (semantic_memory.OFF,semantic_memory.ERROR,semantic_memory.STOP,"Подходящих заметок нет."):
                set_follow(0)
                answer(private_response(text))
                return
    if recall_reserved is None and recall_request is None and correction is None and canonical_correction is None and semantic_memory.request(original):
        epoch=task_cancel.generation()
        if source not in ("voice","chat") or not task_cancel.admitted() or ticket is not None and ticket.is_set():return
        from jarvis.privacy_metadata import private_response
        set_follow(0)
        if commands.pending is not None:
            answer(private_response("Сначала завершите ожидающее подтверждение. Память не изменена."))
            return
        try:message=semantic_memory.execute(original,epoch)
        except Exception:message="Не удалось проверить состояние локальной памяти."
        if task_cancel.current(epoch) and task_cancel.admitted() and (ticket is None or not ticket.is_set()):
            answer(private_response(message))
        return
    history_op=task_memory_history.intent(raw if isinstance(raw,str) else cmd)
    if history_op is not None:
        if source not in ("voice","chat") or not task_cancel.admitted() or ticket is not None and ticket.is_set():return
        if commands.pending is not None:
            answer("Сначала завершите или отмените ожидающее подтверждение. Память задач не изменена.")
            return
        from jarvis.privacy_metadata import private_response
        set_follow(0)
        message=task_memory_history.service().handle(history_op)
        if task_cancel.admitted() and (ticket is None or not ticket.is_set()):answer(private_response(message))
        return
    if (ticket is not None and ticket.is_set() and
            (window_intent.intent(cmd) or conversation.context_intent(cmd) or conversation.tracks_app(cmd))):
        return
    if commands.pending is None and conversation.context_intent(cmd)=="task_status":
        from jarvis import task_context
        from jarvis.privacy_metadata import private_response
        generation=task_context.session.ticket()
        set_follow(0)
        contextual=conversation.perform(cmd)
        if task_cancel.admitted() and (ticket is None or not ticket.is_set()) and generation==task_context.session.ticket():
            answer(private_response(contextual.message))
        return
    if conversation.app_receipt_request(original) or conversation.app_receipt_request(cmd):
        # One exact, user-addressed historical read of already-attested
        # local window metadata. Do not admit an action, run a model or
        # refresh either context; user-defined exact commands retain priority.
        from jarvis import command_aliases
        if not (workflows.find_trigger(cmd) or custom.has_exact_phrase(cmd) or command_aliases.resolve(cmd)
                or workflows.find_trigger(original) or custom.has_exact_phrase(original) or command_aliases.resolve(original)):
            if source not in ("voice","chat") or not task_cancel.admitted() or ticket is not None and ticket.is_set():return
            from jarvis.privacy_metadata import private_response
            from jarvis.qt_qwen import DialogText
            serial=task_cancel.generation()
            def valid_boundary():
                return (task_cancel.current(serial) and task_cancel.admitted()
                        and (ticket is None or not ticket.is_set())
                        and not getattr(ui,"_shutting_down",False)
                        and getattr(ui,"_private_text_dialog",None) is None)
            if not valid_boundary():return
            set_follow(0)
            if commands.pending is not None:
                ui.say("jarvis",private_response(DialogText("Сначала завершите или отмените текущее подтверждение. Контекст не изменён.")),guard=valid_boundary)
                return
            if not conversation.app_receipt_request(original):
                ui.say("jarvis",private_response(DialogText("Уточните запрос о последнем подтверждённом окне. Ничего не открывал.")),guard=valid_boundary)
                return
            generation,receipt,message=conversation.read_app_receipt()
            def valid_app_read():
                return (valid_boundary() and commands.pending is None
                        and conversation.valid_app_receipt(generation,receipt))
            if not valid_app_read():return
            ui.say("jarvis",private_response(DialogText(message)),guard=valid_app_read)
            return
    from jarvis import task_context
    media_request=task_context.direct_media_request(original)
    normalized_media_request=(task_context.direct_media_reservation(cmd) or task_context.direct_media_reservation(original)) if media_request is None else media_request
    if media_request is not None or normalized_media_request is not None:
        # The exact ambiguous music phrase cannot fall through to the generic
        # system-volume handler. The explicitly scoped video read is private.
        if not (_native_recovery_collision(cmd) or _native_recovery_collision(original)):
            if source not in ("voice","chat") or not task_cancel.admitted() or ticket is not None and ticket.is_set():return
            from jarvis.privacy_metadata import private_response
            from jarvis.qt_qwen import DialogText
            session=task_context.session
            epoch=session.ticket()
            def media_boundary():
                return (task_cancel.admitted() and (ticket is None or not ticket.is_set())
                        and epoch==session.ticket() and not getattr(ui,"_shutting_down",False)
                        and getattr(ui,"_private_text_dialog",None) is None)
            if not media_boundary():return
            set_follow(0)
            if commands.pending is not None:
                no_change="Предыдущий ролик не открывал." if normalized_media_request=="media_previous_return" else "Громкость не изменялась."
                ui.say("jarvis",private_response(DialogText("Сначала завершите или отмените текущее подтверждение. "+no_change)),guard=media_boundary)
                return
            revoked=False
            def media_stopped():
                nonlocal revoked
                if not revoked:revoked=not media_boundary() or commands.pending is not None
                return revoked
            if media_request is None or media_request=="media_volume_clarify":
                message=("Уточните запрос о предыдущем ролике. Ничего не открывал." if normalized_media_request=="media_previous_return"
                         else task_context.media_volume_clarification(original))
                if not media_stopped():ui.say("jarvis",private_response(DialogText(message)),guard=lambda:not media_stopped())
                return
            if media_stopped():return
            prior_return=media_request=="media_previous_return"
            result=session.verify_watch(epoch,stopped=media_stopped,previous=prior_return,volume=not prior_return,return_previous=prior_return)
            def valid_media_reply():
                if media_stopped():return False
                if not result.ok:return True
                receipt=getattr(result,"receipt",None)
                return session.valid_previous_return_receipt(receipt) if prior_return else session.valid_media_volume_receipt(receipt)
            if not valid_media_reply():return
            message=("Предыдущий ролик не открывал. "+result.message) if prior_return and not result.ok else result.message
            ui.say("jarvis",private_response(DialogText(message)),guard=valid_media_reply)
            return
    if commands.pending is None and conversation.context_intent(cmd) in ("watch_verify","previous_verify"):
        # Exact explicit read-only route. User-defined exact commands retain
        # their existing priority, and workflows/model steps cannot invoke it.
        from jarvis import task_context, command_aliases
        if not (workflows.find_trigger(cmd) or custom.has_exact_phrase(cmd) or command_aliases.resolve(cmd)):
            if source not in ("voice","chat") or not task_cancel.admitted() or ticket is not None and ticket.is_set():return
            from jarvis.privacy_metadata import private_response
            from jarvis.qt_qwen import DialogText
            session=task_context.session
            generation=session.ticket()
            set_follow(0)
            def valid_watch_read():
                return (task_cancel.admitted() and (ticket is None or not ticket.is_set())
                        and generation==session.ticket())
            if not valid_watch_read():return
            contextual=session.verify_watch(generation,stopped=lambda:not valid_watch_read(),
                                             previous=conversation.context_intent(cmd)=="previous_verify")
            if not valid_watch_read():return
            ui.say("jarvis",private_response(DialogText(contextual.message)),
                   guard=lambda:valid_watch_read() and not getattr(ui,"_shutting_down",False))
            return
    if commands.pending is None and conversation.context_intent(cmd)=="task_result":
        # Exact read-only receipt: no native/browser action, journal, speech,
        # model or volume undo scope. Recheck generation when Qt renders.
        from jarvis.core import task_memory
        from jarvis.privacy_metadata import private_response
        set_follow(0)
        generation,receipt,message=task_memory.session.read()
        def valid_receipt():
            return ((ticket is None or not ticket.is_set()) and
                    task_memory.session.valid_read(generation,receipt))
        if not valid_receipt():return
        from jarvis.qt_qwen import DialogText
        ui.say("jarvis",private_response(DialogText(message)),
               guard=lambda:valid_receipt() and not getattr(ui,"_shutting_down",False))
        return
    # The shared router recognizes a small source-owned set of explicit
    # polite native requests. Revalidate the ORIGINAL complete phrase before
    # canonicalizing; custom/alias and both original/canonical plan guards
    # retain priority. No model-generated text reaches this path.
    if commands.pending is None and source in ("voice","chat"):
        from jarvis import native_single_intent,command_aliases
        original=raw if isinstance(raw,str) else cmd
        direct=native_single_intent.recover(original)
        if direct is not None and ticket is not None and ticket.is_set():return
        if direct is not None and not (_native_recovery_collision(cmd) or _native_recovery_collision(original)):
            if (not _native_recovery_matches(direct,original) or legacy_plan_blocked(cmd,raw)
                    or legacy_plan_blocked(direct,direct) or _reject_legacy_choice(direct)):
                set_follow(0)
                answer(_NATIVE_RECOVERY_REFUSED)
                return
            # Bypass later canonical workflow/context/custom dispatch; the
            # explicit recovered marker is validated again by execute and Core.
            with volume_restore.session.command_scope(direct,eligible=True):
                execute(direct,started,source,_busy_held=True,_recovered_native=original,_recovered_ticket=ticket)
            return
    native_schedule=False
    if commands.pending is None and source in ("voice","chat"):
        from jarvis import schedule_command,command_aliases
        if schedule_command.is_request(raw if isinstance(raw,str) else cmd) and not (
                workflows.find_trigger(cmd) or custom.has_exact_phrase(cmd) or command_aliases.resolve(cmd)):
            native_schedule=True
            schedule_batch=schedule_command.parse_batch(raw if isinstance(raw,str) else cmd)
            if schedule_batch is not None:
                if ticket is not None and ticket.is_set():return
                with volume_restore.session.command_scope(cmd,eligible=True):
                    execute(cmd,started,source,_busy_held=True,_schedule_batch=schedule_batch,_schedule_ticket=ticket)
                return
    if commands.pending is None and _reject_legacy_choice(cmd):return
    if commands.pending is None and legacy_plan_blocked(cmd,raw):
        set_follow(0)
        answer("Условия и цепочки команд требуют подтверждения плана в режиме «Авто». Переключитесь на него и повторите запрос. Ничего не выполнено.")
        return
    if commands.pending is None:
        from jarvis import youtube_search_intent,youtube_result_intent,command_aliases
        if (isinstance(raw,str) and (youtube_search_intent.query(raw) is not None or youtube_result_intent.parse(raw) is not None)
                and not (workflows.find_trigger(cmd) or custom.has_exact_phrase(cmd) or command_aliases.resolve(cmd))):
            cmd=raw.strip()  # retain user-supplied spelling/case, not custom.clean output
    if commands.pending is None and conversation.context_intent(cmd)=="clarify_back":
        from jarvis import command_aliases
        if not (workflows.find_trigger(cmd) or custom.has_exact_phrase(cmd) or command_aliases.resolve(cmd)):
            # Clarify before volume_restore.command_scope can erase an
            # existing undo record. No native or legacy action is admitted.
            set_follow(0)
            contextual=conversation.perform(cmd)
            answer(contextual.message if contextual else conversation.verified_context.BACK_CLARIFY)
            return
    if commands.pending is None and window_intent.route(ui, cmd, ticket, source):
        volume_restore.session.stop()
        return
    with volume_restore.session.command_scope(cmd,eligible=source in ("voice","chat") and commands.pending is None):
        if native_schedule:
            execute(cmd,started,source,_busy_held=True,_schedule_native=True)
        else:
            execute(cmd, started, source, _busy_held=True)


def cancel(cmd):
    """«Стоп»: прекращает follow-up and closes any pending confirmation journal entry."""
    stop_window()
    pending_action = action_center.pending_id()
    commands.pending = None
    if pending_action:
        try:
            action_center.finish(pending_action, "cancelled", "Пользователь отменил ожидающее подтверждение.")
        except Exception as journal_error:
            print("JARVIS pending journal update failed:", journal_error)
    set_follow(0)
    show_words(cmd)
    voice.play("cancel")
    forget()
    ui.listen_until = 0
    answer("Хорошо, не слушаю запрос")
    show("Отменено")
    return 0

def handle(audio, waiting_until, *, capture_receipt=None, waiting_receipt=None):
    global deaf, last, command_admission_epoch
    if ui.off or not ui.name:  # выключен кнопкой или ещё не прошли регистрацию
        return 0
    # Пока выполняется команда/озвучивается ответ, новый звук не запускает
    # вторую команду. После завершения снова ожидаем wake-word «Джарвис».
    from jarvis import task_cancel
    recognition_ear = ear
    if capture_receipt is not None:
        if not recognition_ear.capture_current(capture_receipt):return 0
        admission,recognition_epoch,recognition_person,recognition_mic,dialog_capture,captured_busy=capture_receipt[1]
        recognition_dialog,recognition_dialog_token,captured_control=dialog_capture
        if waiting_until and not recognition_ear.capture_current(waiting_receipt):waiting_until=0
    else:
        # Direct synthetic calls have no capture provider. A production
        # Listener must never silently admit an untagged audio array.
        if callable(getattr(recognition_ear,"phrase_scope",None)):return 0
        admission=task_cancel.generation()
        recognition_epoch=command_admission_epoch
        recognition_person=identity.current
        recognition_mic=mic
        recognition_dialog = getattr(ui, "local_dialog", None)
        recognition_dialog_token = getattr(recognition_dialog, "token", None)
    def input_current():
        # Recognition is not an admission: input device/identity may change
        # while TinyASR runs. Never apply a late transcript to a new session.
        return (not ui.off and bool(ui.name) and mic==recognition_mic
                and ear is recognition_ear and identity.current is recognition_person
                and task_cancel.current(admission)
                and (capture_receipt is None or (not getattr(ui,"_shutting_down",False)
                     and recognition_ear.capture_epoch_current(capture_receipt))))
    def recognition_current(expected_epoch=recognition_epoch):
        return (input_current() and expected_epoch==command_admission_epoch
                and getattr(ui,"local_dialog",None) is recognition_dialog
                and getattr(recognition_dialog,"token",None) is recognition_dialog_token)
    def capture_busy_current():
        return capture_receipt is None or busy.locked()==captured_busy
    def ask_current():
        if capture_receipt is None:return ask(recognition_person)
        return ask(recognition_person,capture_guard=lambda:recognition_current() and capture_busy_current()
                   and not getattr(ui,"_shutting_down",False))
    adopted_core=False
    def dialog_boundary(*,slot_owned=False,expected_epoch=recognition_epoch):
        # Stricter eligibility for the new dialog paths only. The existing
        # native pending/RPS and deaf-resume routes keep their own admission.
        token=recognition_dialog_token
        return (recognition_current(expected_epoch) and token is not None and not token.is_set()
                and not getattr(ui,"_shutting_down",False) and busy.locked()==slot_owned
                and not deaf and time.time()>=test_until and commands.pending is None
                and not commands.RPS_ACTIVE and not getattr(recognition_dialog,"running",False))
    def command_current(*,slot_owned=False,expected_epoch=recognition_epoch):
        return (recognition_current(expected_epoch) and
                (not adopted_core or dialog_boundary(slot_owned=slot_owned,expected_epoch=expected_epoch)))
    if not recognition_current() or not capture_busy_current():return 0
    if capture_receipt is not None and getattr(ui,"_shutting_down",False):return 0
    # A stop detected by the live monitor owns this entire utterance even if
    # speech has already ended; do not cancel another workflow or alarm with it.
    stopped_at = getattr(ear, "stopped_at", 0)
    if stopped_at and time.time() - len(audio) / 16000 < stopped_at:
        return 0
    generation, reading = voice.speech_snapshot()
    correction = None
    if generation is not None:
        # Independent live watcher normally stops before the regular endpoint.
        # Full phrase fallback must still target the very same speech generation.
        if len(audio) < 16000 * 4:
            heard = ear.quick(audio)
            active, spoken = voice.speech_snapshot()
            if active is generation and recognition_current():
                guide = getattr(ui, "window_guide", None)
                phrase = identity.current.strip(heard)
                if (guide and guide.speech is generation and guide.listening
                        and window_intent.intent(phrase) in ("first", "second")
                        and recognition_current() and voice.stop_speaking(expected_event=generation)):
                    correction = heard
                else:
                    if recognition_current():ear._apply_live_stop(heard, generation, spoken)
        if correction is None:
            return 0
    # Decode only one bounded utterance for an admitted assistant plan, even
    # during the short interval before its worker acquires the ordinary busy lock.
    # A captured ticket binds voice STOP/correction to that exact generation.
    dialog=getattr(ui,"local_dialog",None)
    ticket_fn=getattr(dialog,"steering_ticket",None)
    ticket=ticket_fn() if callable(ticket_fn) else None
    if not capture_busy_current():return 0
    if capture_receipt is not None and ((ticket is None and captured_control is not None)
            or (ticket is not None and ticket[0] is not captured_control)):return 0
    if ticket is not None:
        if ear and len(audio)<=16000*10:
            try:
                heard=ear.quick(audio,hints())
                # A plan ticket itself is the stronger exact-task receipt;
                # the plan may acquire the busy slot during recognition.
                # Do not reject that same ticket merely because its epoch moved.
                if input_current() and getattr(ui,"local_dialog",None) is dialog:dialog.offer_running_voice(heard,ticket)
            except Exception:
                pass
        return 0
    if busy.locked():
        # During a visual workflow, an explicit voice "стоп" cancels the
        # remaining blocks. Regular commands still remain ignored while busy.
        try:
            from jarvis import conversation
            workflow_owner=active_workflow_stop
            running_text=globals().get("active_command","")
            memory_active=bool(running_text and (
                getattr(conversation,"context_intent",lambda _:None)(running_text)
                or getattr(conversation,"tracks_app",lambda _:False)(running_text)))
            if (active_workflow_stop is not None or getattr(getattr(ui, "window_guide", None), "active", False)
                    or getattr(getattr(ui, "local_dialog", None), "busy", False)
                    or running_text or memory_active
                    or getattr(getattr(commands,"youtube",None),"selection_in_progress",lambda:False)()) and ear and ear.is_stop(audio):
                owner = workflow_owner
                if not recognition_current() or not capture_busy_current() or active_workflow_stop is not owner:return 0
                stop_home_activity()
                if owner is None or active_workflow_stop is not owner:return 0
                answer("Останавливаю текущий сценарий.")
                show("Останавливаю сценарий", True)
        except Exception:
            pass
        return 0
    started = time.time()
    if started - len(audio) / 16000 < ear.stopped_at:
        return 0
    # Продолжение без wake-word разрешено только после явного запроса
    # подтверждения/выбора, а не после каждой обычной команды.
    if getattr(ui, "_wake_follow_identity", None) is not recognition_person:
        waiting_until = 0
    active_follow=follow_until
    if capture_receipt is not None and active_follow:
        scope=_voice_onset_follow
        if (not isinstance(scope,tuple) or len(scope)!=6 or scope[1]!=active_follow
                or scope[2] is not recognition_person or scope[3]!=admission
                or scope[4]!=recognition_epoch or scope[5]!=recognition_mic):
            active_follow=0
    deadline = max(waiting_until, active_follow)
    follow = started - len(audio) / 16000 < deadline or bool(commands.pending)
    testing = started < test_until
    # Raw command context belongs to the admitted command, not an unaccepted ASR phrase.
    recognition_started = time.perf_counter()
    heard = correction if correction is not None else ear.quick(audio, hints())
    record_latency("recognition", (time.perf_counter() - recognition_started) * 1000, bool(heard))
    # Reuse the full recognized phrase instead of running TinyASR twice for a follow-up.
    # The busy-workflow stop check above remains independent and unhinted.
    # STOP is an action too: stale decoded speech must not cancel newer work.
    if not recognition_current() or not capture_busy_current():return 0
    if not testing and identity.stop_text(heard) in identity.STOP:
        if not recognition_current() or not capture_busy_current():return 0
        if getattr(getattr(ui, "window_guide", None), "active", False):
            if not recognition_current() or not capture_busy_current():return 0
            stop_home_activity()
            show("Остановлено")
            return 0
        if not recognition_current() or not capture_busy_current():return 0
        return cancel("стоп")
    rest = split_wake(heard)
    if not recognition_current():
        return 0
    dialog=getattr(ui,"local_dialog",None)
    if (dialog and hasattr(dialog,"offer_voice") and not testing and not deaf
            and commands.pending is None and not commands.RPS_ACTIVE and started>=active_follow
            and not window_intent.followup(heard,getattr(ui,"window_guide",None))):
        if not recognition_current():return 0
        def core_handoff(previous,replacement=None):
            # The dialog may revoke its own token when handing an exact Core
            # command back to the host. Adopt only that exact replacement,
            # never a later task, identity, input device or STOP generation.
            nonlocal recognition_dialog_token,adopted_core
            if (previous is not recognition_dialog_token or not input_current()
                    or recognition_epoch!=command_admission_epoch
                    or getattr(ui,"local_dialog",None) is not recognition_dialog):
                return False
            if replacement is None:return dialog_boundary()
            if (replacement is previous or recognition_dialog.token is not replacement
                    or not previous.is_set() or replacement.is_set()):
                return False
            recognition_dialog_token=replacement
            adopted_core=True
            return dialog_boundary()
        offer={"addressed":rest is not None or follow,"core_handoff":core_handoff}
        if capture_receipt is not None:offer["capture_guard"]=dialog_boundary
        if rest and not follow:
            # Qt can consume an explicit wake+command before either native
            # earcon branch. Queue the cue with the same recognition receipt.
            # Bare wake and follow-up already own their existing cues.
            def fresh_wake():
                if not dialog_boundary():return False
                try:
                    voice.play_wake_earcon()
                except Exception:
                    pass  # Best effort only; audio failure cannot reject the command.
                return dialog_boundary()
            offer["fresh_wake"]=fresh_wake
        if dialog.offer_voice(heard if rest is None else rest, **offer):
            return 0
        if not command_current():return 0
    if not deaf and rest is None and window_intent.followup(heard, getattr(ui, "window_guide", None)):
        follow = True
    if not (follow or testing) and rest is None:
        return waiting_until
    if rest == "" and not (follow or testing) and not deaf:
        if capture_receipt is not None and (not recognition_current() or not capture_busy_current()):return 0
        return ask_current()
    watch_raw=heard if rest is None else rest
    from jarvis import semantic_memory
    from jarvis import automatic_memory
    from jarvis import scoped_filename
    from jarvis.core.mixed_plan_intent import private_input as mixed_private_input
    private_mixed=mixed_private_input(watch_raw)
    private_filename=not private_mixed and scoped_filename.route_request(watch_raw)
    private_memory=private_mixed or private_filename or semantic_memory.request(watch_raw) or automatic_memory.private(watch_raw)
    watch_parsed=None if private_memory else watchlist.parse(watch_raw)
    watch_request=(watch_parsed,watchlist.service().ticket()) if watch_parsed is not None else None
    if adopted_core and not command_current():return 0
    try:
        from jarvis import conversation
        conversation.note_heard("Поиск имени файла" if private_filename else "Смысловая память" if private_memory else "Команда списка просмотра" if watch_request else heard)
    except Exception:
        pass
    cmd = commands.imperative(custom.clean(heard if rest is None else rest))
    if adopted_core and not command_current():return 0
    if deaf:
        if re.fullmatch(r"(слушай( снова)?|проснись)", cmd):
            deaf = False
            answer("Снова слушаю")
            show("Снова слушаю")
        return 0
    if not testing and commands.pending is None and cmd == "не слушай":
        if not command_current():return 0
        deaf = True
        answer(f"Не слушаю. Скажите «{identity.current.display}, слушай»")
        show("Не слушаю", state="deaf")
        return 0
    if not testing and CANCEL.fullmatch(cmd):
        if not command_current():return 0
        return cancel(cmd)
    if not testing and commands.pending is None and (MINI.fullmatch(cmd) or SHOW.fullmatch(cmd) or RETURN_FULL.fullmatch(cmd)):
        if not command_current():return 0
        show_words(cmd)
        if not command_current():return 0
        if rest is not None and not follow:
            voice.play_wake_earcon()
        if not command_current():return 0
        appear(cmd)
        return 0
    rps_follow = bool(commands.RPS_ACTIVE and re.fullmatch(r"(камень|камешек|ножницы|бумага|бумагу|отмена|отбой|стоп|не хочу)", cmd.lower().replace("ё", "е")))
    if testing or not (watch_request or window_intent.intent(cmd) or commands.pending or rps_follow or commands.is_rps_start(cmd) or SIMPLE.fullmatch(cmd) or commands.intent(cmd) or commands.explain(cmd) or commands.priority(cmd) or commands.question(cmd) or FAST_TAB.fullmatch(cmd) or MINI.fullmatch(cmd) or SHOW.fullmatch(cmd) or RETURN_FULL.fullmatch(cmd) or HIDE_JARVIS.fullmatch(cmd)):
        # Фраза уже распознана целиком: второй проход по тому же звуку не нужен.
        text = heard
        text = commands.fix_names(text)
        print("основная: распознана фраза (текст не записывается)")
        fixed_rest = rest if text == heard else split_wake(text)
        if testing:
            show_words(fixed_rest or text)
            answer("Слышу: " + (text or "слов не разобрал"))
            show("Проверка распознавания", True)
            return 0
        cmd = fixed_rest
        if cmd is None:
            cmd = text.strip(" .!?") if follow else rest
        if not cmd:
            return waiting_until if follow else ask_current()
    raw_cmd = cmd
    cmd = commands.imperative(custom.clean(cmd))
    if not testing and CANCEL.fullmatch(cmd):
        if not command_current():return 0
        return cancel(cmd)
    # Recognition itself does not reserve the command slot. A typed command
    # can acquire it during decoding; reject rather than enqueue stale speech.
    if adopted_core and not command_current():return 0
    if not capture_busy_current():return 0
    if not busy.acquire(blocking=False):
        return 0
    gate = None
    accepted = False
    speech_request = None
    admitted_epoch=None
    try:
        # Another ordinary command may have finished while ASR was running.
        if not command_current(slot_owned=True):
            return 0
        gate = threading.Event()
        ticket = window_ticket()
        def job():
            gate.wait()
            if not accepted:
                return
            global active_command
            completed=False
            try:
                with task_cancel.bind(speech_request, admission), native_speech.scope(speech_request):
                    if not task_cancel.admitted():return
                    if (adopted_core or capture_receipt is not None) and not command_current(slot_owned=True,expected_epoch=admitted_epoch):return
                    dispatch_admitted(cmd, started, "voice", ticket, watch_request, raw=watch_raw)
                completed=True
            finally:
                active_command = ""
                busy.release()
                native_speech.finish(speech_request,success=completed)
        # Start the gated worker first. A failed/uncertain start cannot
        # publish accepted text, replace raw context or dispatch.
        threading.Thread(target=job, daemon=True).start()
        commands.note_raw("Поиск имени файла" if private_filename else "Смысловая память" if private_memory else "Команда списка просмотра" if watch_request else raw_cmd)
        show_words("Поиск имени файла" if private_filename else "Смысловая память" if private_memory else "Команда списка просмотра" if watch_request else cmd)
        set_follow(0)
        if adopted_core:
            if not command_current(slot_owned=True):return 0
            if rest is not None and not follow and not testing:
                try:voice.play_wake_earcon()
                except Exception:pass
                if not command_current(slot_owned=True):return 0
        if capture_receipt is not None and not command_current(slot_owned=True):return 0
        speech_request=native_speech.begin()
        if (adopted_core or capture_receipt is not None) and not command_current(slot_owned=True):
            speech_request.set();return 0
        command_admission_epoch += 1
        admitted_epoch=command_admission_epoch
        accepted = True
        if not adopted_core and rest is not None and not follow and not testing:
            voice.play_wake_earcon()
        return 0
    finally:
        if not accepted:
            busy.release()
        if gate is not None:
            gate.set()

busy = threading.Lock()
from jarvis.native_speech import NativeSpeech

def _native_reply_current(request,generation,epoch):
    from jarvis import task_cancel
    return (native_speech.owns(request) and task_cancel.current(generation)
            and epoch==command_admission_epoch and not getattr(ui,"off",False)
            and not getattr(ui,"_shutting_down",False)
            and getattr(ui,"_private_text_dialog",None) is None)


def _native_reply_bubble(text,request,generation,epoch,external,*,background_only=False,delivery_guard=None):
    # Qt owns visibility and delivery; no widget access on this worker.
    def guard():
        try:return (_native_reply_current(request,generation,epoch)
                    and (delivery_guard is None or delivery_guard() is True))
        except Exception:return False
    if not guard():return
    show_bubble=getattr(ui,"show_reply_bubble",None)
    if callable(show_bubble):
        try:show_bubble(text,guard=guard,generation=generation,external=external,
                        external_notice=True,ordinary_external=True,background_only=background_only)
        except Exception:pass


def _present_native_reply(text, *, private=False, external=False, reaction=None, key=None):
    """One owned final response: ready clip or immediate text-only bubble."""
    from jarvis import task_cancel
    from jarvis.privacy_metadata import is_private_response
    from jarvis.chat_recent import _ApprovedResponse
    if private or is_private_response(text) or not isinstance(text,str):return
    request=native_speech.scoped_request()
    if request is None or not task_cancel.admitted():return
    generation=task_cancel.generation();epoch=command_admission_epoch
    if not _native_reply_current(request,generation,epoch) or not task_cancel.admitted():return
    # Convert only after the explicit privacy gate; preserve the narrow public
    # projection marker only when it was issued by approved_response.
    external=external is True and type(text) is _ApprovedResponse
    text=text if external else str(text)
    try:
        plan=(voice.prepare_recorded_reaction(reaction) if reaction is not None
              else voice.prepare_recorded_key(key) if key is not None else None)
        if plan is None:plan=voice.prepare_recorded_reply(text)
    except Exception:plan=None
    if not _native_reply_current(request,generation,epoch):return
    if plan is None:
        _native_reply_bubble(text,request,generation,epoch,external)
        return
    # A ready recording must not suppress the brief desktop transcript.
    # Main-window behavior remains unchanged; Qt owns visibility.
    _native_reply_bubble(text,request,generation,epoch,external,background_only=True)
    native_speech.stage("recorded",(plan,text,generation,epoch,external))


def _play_native_speech(kind, payload, request):
    """Only an existing prepared clip may reach the response-audio worker."""
    if kind!="recorded":return
    plan,text,generation,epoch,external=payload
    if not _native_reply_current(request,generation,epoch):return
    started=time.perf_counter();ok=False
    try:ok=voice.play_prepared_reply(plan,request=request)
    except Exception:pass
    finally:
        if _native_reply_current(request,generation,epoch):
            try:record_latency("speech",(time.perf_counter()-started)*1000,bool(ok))
            except Exception:pass
    if not ok:_native_reply_bubble(text,request,generation,epoch,external)


native_speech=NativeSpeech(_play_native_speech,voice.reserve_speech,voice.release_speech)

def _stop_desktop_fixture(*,shutdown=False):
    """Revoke an existing owned fixture without importing or starting it."""
    module=sys.modules.get("jarvis.desktop_fixture_launcher")
    if module is None:return False
    try:
        callback=getattr(module,"shutdown_if_exists" if shutdown else "cancel_if_exists",None)
        return bool(callback()) if callable(callback) else False
    except Exception:
        print("JARVIS desktop fixture stop unavailable")
        return False

def _stop_native_speech():
    fixture=_stop_desktop_fixture()
    deferred=native_speech.cancel()
    active=voice.stop_speaking()
    return bool(fixture or deferred or active)

# Monotonic generation of admitted ordinary typed/voice commands. Writers
# own busy; the recognition snapshot is read before the initial busy check.
command_admission_epoch = 0
active_workflow_stop = None

def _workflow_status(workflow, node_id, state):
    """Publish visual execution state without touching Tk widgets off-thread."""
    try:
        item = next((node for node in workflow.get("nodes", []) if node.get("id") == node_id), {})
        label = item.get("title", "Действие")
        ui.status(f"Сценарий «{workflow.get('name', 'Своя команда')}»: {label} — {state}", state == "running")
        ui.post(lambda nid=node_id, st=state: ui.set_workflow_node_status(nid, st))
    except Exception as exc:
        print("workflow status update:", exc)

def _workflow_notify(text):
    # Text-only workflow notifications: no TTS is invoked here.
    try:
        ui.say("jarvis", str(text))
    except Exception:
        pass

def _workflow_pending():
    return commands.pending is not None

def _run_workflow_step(command_text, stop_event):
    """Resolve existing quick macros through Core; preserve legacy confirmations."""
    from jarvis import spn_direct_episode
    if spn_direct_episode.parse(command_text) is not None:
        return apps.Problem(spn_direct_episode.REFUSED)
    if commands.pending is None:
        legacy_steps = custom.find(command_text)
        if legacy_steps:
            if CORE is not None:
                return _core_execute("custom.command.run", {
                    "steps": legacy_steps, "cfg": cfg, "stop_on_pending": True,
                })
            return custom.run(legacy_steps, cfg, stop_event=stop_event, stop_on_pending=True)
    if CORE is not None:
        return _core_execute("legacy.command.run", {"text": command_text, "cfg": cfg})
    return commands.run(command_text, cfg)

def _parallel_workflow_launch(program_name):
    """Parallel workflow actions are intentionally restricted to opening programs.

    This bypasses the stateful conversational dispatcher but reuses the same
    installed-app catalog and launcher. Destructive commands and messages never
    enter the parallel worker pool.
    """
    try:
        return bool(apps.launch([str(program_name)]))
    except Exception as exc:
        print("parallel workflow launch:", exc)
        raise


def run_workflow_test(workflow, status_callback=None, editor=None):
    """Run a visual-editor test without racing the global command lock."""
    if commands.pending is not None:
        ui.say("jarvis", "Сначала завершите ожидающее подтверждение обычной командой «да» или «нет», затем запускайте сценарий.")
        return
    # Keep the originally confirmed resume intent/state immutable while the
    # worker waits for admission. Do not adopt a later editor checkpoint.
    import copy
    confirmed_resume = bool(editor is not None and getattr(editor, "resume_mode", False))
    confirmed_state = copy.deepcopy(getattr(editor, "resume_state", None)) if confirmed_resume else None
    stop_event = threading.Event()
    from jarvis import task_cancel
    admission = task_cancel.generation()
    # Attach the cancellation token synchronously on the UI thread, before the
    # background worker starts, so an immediate click on «Стоп» is not lost.
    if editor is not None:
        editor.stop_event = stop_event

    def owns_editor_token():
        return editor is not None and getattr(editor, "stop_event", None) is stop_event

    def clear_editor_token():
        if owns_editor_token():
            editor.stop_event = None

    def worker():
        global active_workflow_stop
        acquired = busy.acquire(blocking=False)
        if not acquired:
            ui.say("jarvis", "Сейчас уже выполняется другая команда. Повторите тест позже.")
            if editor is not None:
                ui.post(clear_editor_token)
            return
        if editor is not None and not owns_editor_token():
            busy.release()
            return
        trigger = next(iter(workflow.get("triggers", []) or []), "запусти сценарий")
        try:
            action_id = action_center.begin(trigger, source="ui", kind="workflow", label=workflow.get("name", "Своя команда"))
            action_center.set_kind(action_id, "workflow", label=workflow.get("name", "Своя команда"), cancellable=True)
        except Exception as journal_error:
            print("JARVIS workflow journal unavailable:", journal_error)
            action_id = None
        ui.post(lambda: setattr(ui, "dirty", True))
        active_workflow_stop = stop_event
        if not task_cancel.current(admission):stop_event.set()
        try:
            callback = (lambda nid, state: ui.post(lambda: status_callback(nid, state))) if status_callback else None
            resume_requested = confirmed_resume
            resume_state = confirmed_state
            checkpoint_current = not resume_requested or workflows.resume_checkpoint_matches(workflow, resume_state)
            # Reads and journal callbacks can yield. Recheck exact ownership and
            # foreign pending confirmation at the last possible admission point.
            admission_refused = (editor is not None and not owns_editor_token()) or commands.pending is not None
            if admission_refused:
                result = workflows.ExecutionResult(False, "\u0417\u0430\u043f\u0443\u0441\u043a \u043e\u0442\u043c\u0435\u043d\u0451\u043d: \u0441\u043e\u0441\u0442\u043e\u044f\u043d\u0438\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0438\u044f \u0438\u043b\u0438 \u0432\u043b\u0430\u0434\u0435\u043b\u0435\u0446 \u0442\u0435\u0441\u0442\u0430 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u0438\u0441\u044c.", resume_rejected=True)
            elif not checkpoint_current:
                result = workflows.ExecutionResult(False, "\u0422\u043e\u0447\u043a\u0430 \u043f\u0440\u043e\u0434\u043e\u043b\u0436\u0435\u043d\u0438\u044f \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u0430; \u043d\u043e\u0432\u044b\u0439 \u0437\u0430\u043f\u0443\u0441\u043a \u043e\u0442\u043c\u0435\u043d\u0451\u043d.", resume_rejected=True)
            else:
                result = workflows.execute(workflow, lambda text: _run_workflow_step(text, stop_event),
                                            stop_event=stop_event, status_callback=callback,
                                            notify_callback=_workflow_notify, pending_check=_workflow_pending,
                                            resume_state=resume_state, parallel_action_runner=_parallel_workflow_launch,
                                            parallel_prepare=apps.installed)
            rejected = getattr(result, "resume_rejected", False)
            blocked = getattr(result, "resume_blocked", False)
            if not rejected:
                workflows.save_run_checkpoint(workflow, result.checkpoint)
            if editor is not None and not admission_refused:
                ui.post(lambda state=None if rejected or blocked else result.checkpoint: editor.set_resume_state(state) if owns_editor_token() else None)
            if admission_refused:
                journal_status = "cancelled"
            elif commands.pending is not None:
                journal_status = "awaiting_confirmation"
            elif result.cancelled:
                journal_status = "cancelled"
            else:
                journal_status = "succeeded" if result.ok else "failed"
            if action_id:
                try:
                    action_center.finish(action_id, journal_status, result.message)
                except Exception as journal_error:
                    print("JARVIS workflow journal finish failed:", journal_error)
            ui.say("jarvis", result.message)
            ui.status("Тест сценария завершён" if result.ok else "Тест сценария остановлен", False,
                      "ok" if result.ok else "error")
        except Exception as exc:
            traceback.print_exc()
            if action_id:
                try:
                    action_center.finish(action_id, "failed", f"Ошибка сценария: {type(exc).__name__}: {exc}")
                except Exception as journal_error:
                    print("JARVIS workflow journal finish failed:", journal_error)
            ui.say("jarvis", f"Не удалось выполнить сценарий: {exc}")
        finally:
            active_workflow_stop = None
            if editor is not None:
                ui.post(clear_editor_token)
            busy.release()

    try:
        threading.Thread(target=worker, daemon=True, name="JARVIS-workflow-test").start()
    except (RuntimeError, OSError):
        # No worker was started. Only release the token this launch attached.
        clear_editor_token()
        ui.say("jarvis", "\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0437\u0430\u043f\u0443\u0441\u0442\u0438\u0442\u044c \u0442\u0435\u0441\u0442 \u0441\u0446\u0435\u043d\u0430\u0440\u0438\u044f. \u041a\u043e\u043c\u0430\u043d\u0434\u044b \u043d\u0435 \u0432\u044b\u043f\u043e\u043b\u043d\u044f\u043b\u0438\u0441\u044c.")

def appear(cmd):
    full = bool(SHOW.fullmatch(cmd) or RETURN_FULL.fullmatch(cmd))
    maximize = full and bool(re.fullmatch(r"(?:вернись в полный экран|вернись в полноэкранный режим|верни полный экран|покажи полный экран|открой полный экран|максимизируй окно)", cmd))
    if maximize:
        ui.post(getattr(ui, "show_fullscreen", ui.show_full))
    else:
        ui.post(ui.show_full if full else ui.show_mini)
    answer("Возвращаю полноразмерное окно." if full else "Перехожу в мини-окно.")

def _pending_dispatch_preflight(cmd):
    """Finish the old journal before unrelated input can enter another route."""
    if commands.pending is None:
        return "none"
    kind = commands.pending_reply_kind(cmd)
    if kind in ("none", "accept", "reminder"):
        return kind
    reply = commands._consume_pending_reply(kind)
    try:
        pending_action = action_center.pending_id()
        if pending_action:
            action_center.cancel_awaiting_confirmation(pending_action)
    except Exception as journal_error:
        print("JARVIS pending journal update failed:", journal_error)
    set_follow(0)
    if kind == "urgent_alarm":
        return kind
    answer(reply)
    show("Отменено")
    forget()
    return "handled"


def execute(cmd, started, source="voice", *, _busy_held=False, _schedule_batch=None, _schedule_ticket=None, _schedule_native=False, _recovered_native=None, _recovered_ticket=None, _spn_episode=None, _spn_ticket=None, _spn_epoch=None, _yt_pair=None, _mixed_receipt=None):
    """Выполняет команду через единый диспетчер и записывает жизненный цикл."""
    global last, active_command, active_workflow_stop
    from jarvis import spn_direct_episode,task_cancel
    if _mixed_receipt is not None:return _mixed_host_execute(cmd,source,_mixed_receipt)
    from jarvis import semantic_memory
    if semantic_memory.project_correction_reserved(cmd):return 0
    from jarvis.core.mixed_plan_intent import classify as mixed_classify
    if mixed_classify(cmd).status!="not_ours" and not _native_recovery_collision(cmd):
        return 0
    media_epoch,media_owner=command_admission_epoch,identity.current
    def media_current():
        return (not ui.off and active_workflow_stop is None and command_admission_epoch==media_epoch
                and media_owner is identity.current)
    def valid_yt_pair():
        from jarvis import youtube_search_intent
        pair,ticket,epoch=_yt_pair
        if isinstance(pair,youtube_search_intent.PlaybackPlan) and not task_cancel.owned(epoch):return False
        return (media_current() and source in ("chat","voice") and commands.pending is None and task_cancel.admitted()
                and task_cancel.current(epoch) and (ticket is None or not ticket.is_set())
                and not ui.off and not getattr(ui,"_shutting_down",False)
                and getattr(ui,"_private_text_dialog",None) is None
                and youtube_search_intent.host_pair(cmd)==pair and not _native_recovery_collision(cmd))
    if _yt_pair is not None and not valid_yt_pair():return 0
    def valid_spn_boundary():
        return (media_current() and _spn_episode is not None and source in ("voice","chat")
                and commands.pending is None and type(_spn_epoch) is int
                and task_cancel.admitted() and task_cancel.current(_spn_epoch)
                and (_spn_ticket is None or not _spn_ticket.is_set())
                and not getattr(ui,"_shutting_down",False)
                and getattr(ui,"_private_text_dialog",None) is None)
    def valid_spn():
        return (valid_spn_boundary() and spn_direct_episode.parse(cmd)==_spn_episode
                and not _native_recovery_collision(cmd))
    if _spn_episode is not None or spn_direct_episode.parse(cmd) is not None:
        if not valid_spn():
            answer(spn_direct_episode.REFUSED);return 0
    if _recovered_native is not None and (source not in ("voice","chat") or commands.pending is not None
            or (_recovered_ticket is not None and _recovered_ticket.is_set())
            or not _native_recovery_matches(cmd,_recovered_native)):
        answer(_NATIVE_RECOVERY_REFUSED)
        return 0
    pending_kind = _pending_dispatch_preflight(cmd)
    if pending_kind == "handled":
        return 0
    if _schedule_batch is None and pending_kind != "reminder" and _reject_legacy_choice(cmd):return 0
    from jarvis import conversation, command_aliases
    context_op = None
    direct_context = False
    if pending_kind == "none":
        context_op = conversation.context_intent(cmd) if _yt_pair is None and _recovered_native is None and _spn_episode is None else None
        # User-defined exact aliases and macros retain their own routing.
        if context_op and (workflows.find_trigger(cmd) or custom.has_exact_phrase(cmd) or command_aliases.resolve(cmd)):
            conversation.clear_context()
            context_op = None
        if context_op == "repeat":
            resolved = conversation.resolve(cmd)
            if resolved != cmd:
                cmd = resolved
                context_op = None
        context_ticket = conversation.begin(cmd)
    else:
        conversation.clear_context()
        context_ticket = None
    if _schedule_batch is None and pending_kind != "reminder" and _reject_legacy_choice(cmd):
        conversation.clear_context()
        return 0
    if _yt_pair is None and _recovered_native is None and _spn_episode is None:cmd = commands.imperative(cmd)
    status_query = "" if pending_kind == "reminder" else cmd.lower().replace("ё", "е").strip(" .!?")
    planning_section = re.fullmatch(r"открой (напоминания|правила|будильники)", status_query)
    planning_page = re.fullmatch(r"(?:открой|покажи) (?:планирование|центр действий|историю действий|журнал(?: действий)?|историю команд)", status_query)
    if planning_page or planning_section:
        section = planning_section.group(1) if planning_section else None
        action_filter = {"напоминания": "reminders", "правила": "rules", "будильники": "alarms"}.get(section, "reminders")
        ui.post(lambda: ui.go_page("actions", action_filter))
        answer(f"Открываю планирование: {section}." if section else "Открываю планирование.")
        return 0
    if re.fullmatch(r"(?:покажи|открой) (?:последние )?(?:ошибки|ошибки команд|неудачные действия)", status_query):
        counts = action_center.summary()
        ui.post(lambda: ui.go_page("diagnostics"))
        answer(f"Открываю диагностику. Ошибочных и прерванных действий: {counts['failed']}.")
        return 0
    if re.fullmatch(r"(?:что ты услышал|покажи что ты услышал|какую команду ты услышал)", status_query):
        heard = conversation.last_heard() if conversation else ""
        answer("Последняя распознанная фраза: " + heard if heard else "Пока нет сохранённой распознанной фразы.")
        return 0
    if re.fullmatch(r"(?:что ты сейчас делаешь|какая сейчас задача|покажи текущую задачу)", status_query):
        answer("Сейчас выполняю: " + active_command if active_command else "Сейчас ничего не выполняю.")
        return 0
    if re.fullmatch(r"(?:почему не получилось|почему не сработало|что пошло не так)", status_query):
        answer(last_failure or "Последних ошибок выполнения в этой сессии нет.")
        return 0
    if pending_kind != "reminder" and HIDE_JARVIS.fullmatch(cmd):
        set_follow(0)
        ui.post(ui.to_hud)
        answer("\u0421\u0432\u043e\u0440\u0430\u0447\u0438\u0432\u0430\u044e \u043e\u043a\u043d\u043e. \u0413\u043e\u043b\u043e\u0441\u043e\u0432\u043e\u0435 \u0443\u043f\u0440\u0430\u0432\u043b\u0435\u043d\u0438\u0435 \u043f\u0440\u043e\u0434\u043e\u043b\u0436\u0430\u0435\u0442 \u0440\u0430\u0431\u043e\u0442\u0430\u0442\u044c.")
        return 0
    if pending_kind != "reminder" and (MINI.fullmatch(cmd) or SHOW.fullmatch(cmd) or RETURN_FULL.fullmatch(cmd)):
        set_follow(0)
        appear(cmd)
        return 0
    if CANCEL.fullmatch(cmd) and not (commands.pending and "отмени" in cmd):
        pending_action = action_center.pending_id()
        commands.pending = None
        if pending_action:
            try:
                action_center.finish(pending_action, "cancelled", "Пользователь отменил ожидающее подтверждение.")
            except Exception as journal_error:
                print("JARVIS pending journal update failed:", journal_error)
        set_follow(0)
        answer("Хорошо, не слушаю запрос")
        return 0
    set_follow(0)
    command_started = time.perf_counter()
    normalized_command = cmd.lower().replace("ё", "е").strip(" .!?")
    if CORE is not None:
        audit_command,_=action_center.history_command_text(cmd)
        CORE.publish("command.started", {"source": source, "command": audit_command[:240]})
    from contextlib import nullcontext
    from jarvis import background_activity
    with (nullcontext() if _busy_held else busy), background_activity.scope(source) as activity:
        active_command = cmd
        # Show the acknowledged command immediately; actual execution still
        # follows the durable journal begin/resume below.
        show(cmd, True)
        journal_started = time.perf_counter()
        pending_action = action_center.pending_id() if commands.pending is not None else None
        try:
            if pending_action and action_center.resume_pending(pending_action):
                journal_id = pending_action
                was_confirmation = True
            else:
                journal_id = action_center.begin(cmd, source=source)
                was_confirmation = False
        except Exception as journal_error:
            print("JARVIS action journal unavailable:", journal_error)
            journal_id = None
            was_confirmation = bool(pending_action)
        record_latency("journal_begin", (time.perf_counter() - journal_started) * 1000, bool(journal_id))
        ui.post(lambda: setattr(ui, "dirty", True))
        activity.set("execute")
        execution_error = ""
        private_result_error=False
        from jarvis.privacy_metadata import private_summary,is_private_response,PRIVATE_RESULT_METADATA
        from jarvis.chat_recent import approved_response
        try:
            from jarvis import deferred_actions,conditional_reminders,viewing_reminders,volume_restore,freefall_observation,freefall_uia
            theme_cmd = cmd.lower().replace("ё", "е").strip(" .!?")
            dark_terms = r"(?:темную тему|темная тема|темный режим|темное оформление|темный интерфейс)"
            light_terms = r"(?:светлую тему|светлая тема|светлый режим|светлое оформление|светлый интерфейс)"
            activate = r"(?:включи|включить|установи|поставь|активируй|переключи на) "
            deactivate = r"(?:выключи|выключить|отключи|убери|сними) "
            from jarvis import task_cancel
            if not task_cancel.admitted():
                commands.pending = None
                result = commands.ConfirmationCancelled("Остановлено до запуска действия.")
            elif _yt_pair is not None:
                from jarvis import youtube
                from jarvis import youtube_search_intent
                if pending_kind!="none" or not valid_yt_pair():
                    result=apps.Problem("Команда отменена.")
                else:
                    activity.set("youtube")
                    selected_plan=_yt_pair[0]
                    if isinstance(selected_plan,youtube_search_intent.PlaybackPlan):
                        query,index=selected_plan.query,selected_plan.index
                    else:query,index=selected_plan
                    if isinstance(selected_plan,youtube_search_intent.PlaybackPlan):
                        result=(youtube.select_deictic_ordinal(index,valid_yt_pair,play=True) if query is None
                                else youtube.search_then_ordinal(query,index,valid_yt_pair,play=True))
                    elif query is None:
                        result=youtube.select_deictic_ordinal(index,valid_yt_pair)
                    elif index is None:
                        result=youtube_search_intent.perform(cmd,commands.browser,youtube,apps.Problem,deictic_owner=valid_yt_pair)
                    else:
                        result=youtube.search_then_ordinal(query,index,valid_yt_pair)
            elif _spn_episode is not None:
                if pending_kind!="none" or not valid_spn():
                    result=apps.Problem(spn_direct_episode.REFUSED)
                else:
                    from jarvis import spn
                    activity.set("series")
                    from jarvis import action_links,task_context
                    with action_links.capture(task_context.session,lambda:not valid_spn_boundary()) as publish:
                        result=spn.handle(cmd,commands.near,episode_authorized=True,
                                          episode_cancel=lambda:not valid_spn_boundary())
                        if result and not isinstance(result,apps.Problem) and valid_spn_boundary():publish()
                    if result is None:result=apps.Problem(spn_direct_episode.REFUSED)
            elif _recovered_native is not None:
                # Same Core/journal path, but never interpret canonical text
                # as a saved workflow, fuzzy custom command or alias.
                if (pending_kind!="none" or commands.pending is not None
                        or (_recovered_ticket is not None and _recovered_ticket.is_set())
                        or not _native_recovery_matches(cmd,_recovered_native)):
                    result=apps.Problem(_NATIVE_RECOVERY_REFUSED)
                else:
                    direct_context=True
                    with volume_restore.session.direct_legacy_scope(True):
                        if CORE is not None:
                            result=_core_execute("legacy.command.run",{"text":cmd,"cfg":cfg,"recovered_from":_recovered_native})
                        else:
                            result=commands.run(cmd,cfg,allow_aliases=False)
                        if volume_restore.session.may_track() and not result:volume_restore.session.stop()
            elif context_op is not None:
                contextual = conversation.perform(cmd)
                result = contextual.message if contextual and contextual.ok else apps.Problem(
                    contextual.message if contextual else "Уточните приложение.")
            elif pending_kind == "urgent_alarm":
                result = commands.extra(" ".join(cmd.lower().replace("ё", "е").split()).strip(" .!?,"))
            elif pending_kind == "reminder":
                if CORE is not None:
                    result = _core_execute("legacy.command.run", {"text": cmd, "cfg": cfg})
                else:
                    result = commands.run(cmd, cfg)
            elif pending_kind=="none" and _schedule_batch is not None:
                from jarvis import schedule_command,one_shot_reminders
                activity.set("schedule")
                schedule_stop=threading.Event()
                active_workflow_stop=schedule_stop
                if not task_cancel.admitted():schedule_stop.set()
                try:
                    stopped=lambda:schedule_stop.is_set() or (_schedule_ticket is not None and _schedule_ticket.is_set())
                    reminder_manager=(one_shot_reminders.manager() if _schedule_batch.reminder is not None and not _schedule_batch.error and not stopped() else None)
                    ok,message=schedule_command.execute(_schedule_batch,commands.alarm_manager,reminder_manager,stop=stopped)
                    result=message if ok else apps.Problem(message)
                finally:
                    active_workflow_stop=None
            elif pending_kind=="none" and freefall_uia.is_request(cmd):
                # Explicit host-only read of an already foreground Calculator.
                # No user app is launched, focused, read as text or controlled.
                if source not in ("voice","chat"):
                    result=apps.Problem("Наблюдение доступно только по вашей явной команде.")
                else:
                    activity.set("screen")
                    calculator_observation=freefall_uia.observe_calculator(consent=True)
                    message=freefall_uia.format_result(calculator_observation)
                    result=message if calculator_observation.status=="confirmed" else apps.Problem(message)
            elif pending_kind=="none" and freefall_observation.is_request(cmd):
                # Literal host command only; no alias, saved workflow, event
                # automation or model output is allowed to trigger this read.
                if source not in ("voice","chat"):
                    result=apps.Problem("Наблюдение доступно только по вашей явной команде.")
                else:
                    activity.set("screen")
                    observation=freefall_observation.observe_named(freefall_observation.parse_request(cmd),consent=True)
                    message=freefall_observation.format_result(observation)
                    result=message if observation.status=="confirmed" else apps.Problem(message)
            elif pending_kind=="none" and viewing_reminders.is_request(cmd):
                result=viewing_reminders.handle(cmd)
            elif pending_kind=="none" and conditional_reminders.is_request(cmd):
                result=conditional_reminders.handle(cmd)
            elif pending_kind=="none" and volume_restore.is_request(cmd):
                activity.set("volume")
                ok,message=volume_restore.result(cmd)
                result=message if ok else apps.Problem(message)
            elif pending_kind=="none" and deferred_actions.is_request(cmd):
                # Deferred user intent must not pass through fuzzy custom
                # matching or a neural planner before its literal validation.
                result=deferred_actions.handle(cmd)
            elif re.fullmatch(r"(?:" + activate + r")?" + dark_terms, theme_cmd):
                ui.post(lambda: ui.set_theme("dark"))
                result = "Включаю тёмную тему JARVIS."
            elif re.fullmatch(r"(?:" + deactivate + r")" + dark_terms, theme_cmd):
                ui.post(lambda: ui.set_theme("light"))
                result = "Тёмная тема отключена. Включаю светлую тему JARVIS."
            elif re.fullmatch(r"(?:" + activate + r")?" + light_terms, theme_cmd):
                ui.post(lambda: ui.set_theme("light"))
                result = "Включаю светлую тему JARVIS."
            elif re.fullmatch(r"(?:" + deactivate + r")" + light_terms, theme_cmd):
                ui.post(lambda: ui.set_theme("dark"))
                result = "Светлая тема отключена. Включаю тёмную тему JARVIS."
            elif re.fullmatch(r"(переключи тему|сменить тему|поменяй тему|измени тему)", theme_cmd):
                ui.post(lambda: ui.set_theme())
                result = "Переключаю тему JARVIS."
            else:
                if commands.pending is not None:
                    # Preserve the legacy confirmation flow: «да»/«нет» must
                    # reach commands.run(), never be swallowed by workflow routing.
                    workflow = None
                    if CORE is not None:
                        result = _core_execute("legacy.command.run", {"text": cmd, "cfg": cfg})
                    else:
                        result = commands.run(cmd, cfg)
                else:
                    workflow = workflows.find_trigger(cmd)
                    if workflow:
                        activity.set("workflow")
                        if journal_id:
                            action_center.set_kind(journal_id, "workflow", label=workflow.get("name", "Своя команда"), cancellable=True)
                        workflow_stop = threading.Event()
                        active_workflow_stop = workflow_stop
                        if not task_cancel.admitted():workflow_stop.set()
                        try:
                            workflows.save_run_checkpoint(workflow, None)
                            if CORE is not None:
                                result = _core_execute("workflow.execute", {"workflow": workflow})
                            else:
                                execution = workflows.execute(
                                    workflow, lambda text: _run_workflow_step(text, workflow_stop),
                                    stop_event=workflow_stop,
                                    status_callback=lambda node_id, state: _workflow_status(workflow, node_id, state),
                                    notify_callback=_workflow_notify,
                                    pending_check=_workflow_pending,
                                    parallel_action_runner=_parallel_workflow_launch,
                                    parallel_prepare=apps.installed,
                                )
                                workflows.save_run_checkpoint(workflow, execution.checkpoint)
                                result = execution.message if execution.ok else apps.Problem(execution.message)
                        finally:
                            active_workflow_stop = None
                    else:
                        from jarvis import youtube_search_intent,youtube_result_intent,clock_intent
                        exact_native = (youtube_search_intent.is_request(cmd) or youtube_result_intent.parse(cmd) is not None
                                        or clock_intent.intent(cmd) is not None or commands._calculator_launch_intent(cmd))
                        steps = custom.find(cmd) if not (_schedule_native or exact_native) or custom.has_exact_phrase(cmd) else None
                        direct_context = not steps and not command_aliases.resolve(cmd)
                        with volume_restore.session.direct_legacy_scope(direct_context):
                            if CORE is not None:
                                result = (_core_execute("custom.command.run", {"steps": steps, "cfg": cfg})
                                          if steps else _core_execute("legacy.command.run", {"text": cmd, "cfg": cfg}))
                            else:
                                result = custom.run(steps, cfg) if steps else commands.run(cmd, cfg)
                            if volume_restore.session.may_track() and not result:
                                volume_restore.session.stop()
        except Exception as exc:
            private_result_error=is_private_response(exc)
            traceback.print_exc()
            execution_error = f"{type(exc).__name__}: {exc}"
            result = False
        activity.set("result")
        elapsed_ms = (time.perf_counter() - command_started) * 1000
        record_latency("command", elapsed_ms, bool(result))
        print(f"выполнено за {elapsed_ms / 1000:.2f} с:", bool(result))
        confirmation_cancelled = getattr(result, "confirmation_cancelled", False) is True
        if confirmation_cancelled:
            journal_status = "cancelled"
            journal_summary = str(result)
        elif isinstance(result, apps.Problem):
            journal_status = "failed"
            journal_summary = str(result)
        elif commands.pending is not None:
            journal_status = "awaiting_confirmation"
            journal_summary = str(result) if isinstance(result, str) else "Действие ожидает подтверждения пользователя."
        elif was_confirmation and normalized_command in {"нет", "не подтверждаю", "отмена", "отмени"}:
            journal_status = "cancelled"
            journal_summary = "Пользователь отказался от действия."
        elif result:
            journal_status = "succeeded"
            journal_summary = str(result) if isinstance(result, str) else "Действие выполнено."
        else:
            journal_status = "failed"
            journal_summary = execution_error or "Команда не выполнена. Скажите «почему не получилось?» для подсказки."
        # Metadata only: keep the original result for answer()/voice.speak().
        _,private_input=action_center.history_command_text(cmd)
        if journal_id:
            try:
                persisted_event=action_center.get_event(journal_id)
                private_input=private_input or bool(persisted_event and persisted_event.get("redacted"))
            except Exception:private_input=True  # fail private, never suppress the user response
        journal_summary=private_summary(cmd,result,journal_summary,force=private_input or private_result_error)
        if CORE is not None:
            CORE.publish("command.completed", {"source": source, "status": journal_status,
                                                 "duration_ms": int(elapsed_ms),
                                                 "summary": journal_summary[:500]})
        if journal_id:
            journal_finished = time.perf_counter()
            journal_ok = False
            try:
                action_center.finish(journal_id, journal_status, journal_summary, duration_ms=int(elapsed_ms))
                journal_ok = True
            except Exception as journal_error:
                print("JARVIS action journal finish failed:", journal_error)
            record_latency("journal_finish", (time.perf_counter() - journal_finished) * 1000, journal_ok)
        if confirmation_cancelled:
            answer(result)
            show("Отменено")
            forget()
        elif isinstance(result, apps.Problem):
            ui.log(cmd, False)
            answer(result)
            show("Не получилось")
            _present_native_reply(result,private=(private_input or private_result_error
                or journal_summary==PRIVATE_RESULT_METADATA or was_confirmation or commands.pending is not None))
            forget()
        elif result:
            done_cmd = last if re.fullmatch(r"(да|давай|подтверждаю|отправь|отправляй|да отправь)", cmd) else cmd
            last = done_cmd  # после «да» повторять надо саму команду
            try:
                if conversation:
                    # Only successful direct literal command completion binds context.
                    # A positive journal result from a macro/model is never a window identity.
                    if (direct_context and context_ticket is not None and journal_status == "succeeded"
                            and commands.pending is None):
                        from jarvis.verified_context import READ_ONLY, plain
                        conversation.commit(context_ticket, cmd, result is True or plain(cmd) in READ_ONLY)
                    dialog=getattr(ui,"local_dialog",None)
                    if dialog and hasattr(dialog,"remember_command"):dialog.remember_command(cmd)
            except Exception:
                pass
            ui.log(cmd, True)
            private_final=(private_input or private_result_error or journal_summary==PRIVATE_RESULT_METADATA
                           or was_confirmation or commands.pending is not None)
            displayed=approved_response(cmd,result if isinstance(result,str) else "Готово.",
                                        generated_ack=not isinstance(result,str),private=private_final)
            answer(displayed)
            show(f"Скажите «{identity.current.display}»")
            from jarvis.chat_recent import _ApprovedResponse
            _present_native_reply(displayed,private=private_final,
                external=type(displayed) is _ApprovedResponse,
                reaction=None if isinstance(result,str) else done_cmd)
            forget()
        else:
            fail(cmd)
        active_command = ""
    # Не оставляем микрофон открытым после обычной команды. Исключения —
    # явное подтверждение и запрос номера результата поиска.
    return set_follow(20 if commands.pending or str(result) == "Назовите номер сайта." else 0)

def command(text):
    """Команда, набранная в чате или нажатая кнопкой."""
    global last, active_workflow_stop, command_admission_epoch
    from jarvis import task_cancel
    admission = task_cancel.generation()
    stop_phrase = identity.stop_text(text)
    direct_raw=identity.current.strip(text)
    # Vision intent/active mode is queued to the Qt GUI thread. No widgets or
    # image capture may run in this command admission/voice worker.
    from jarvis import screen_intelligence
    host=globals().get("ui")
    from jarvis.core.mixed_plan_intent import classify as mixed_classify
    from jarvis import semantic_memory,youtube_search_intent
    if not youtube_search_intent.new_tab_reserved(direct_raw) and not semantic_memory.project_correction_reserved(direct_raw) and mixed_classify(direct_raw).status=="not_ours" and stop_phrase not in identity.STOP and host is not None and callable(getattr(host,"post",None)) and screen_intelligence.wants_route(host,direct_raw):
        host.post(lambda:screen_intelligence.route_request(host,direct_raw) if task_cancel.current(admission) else None)
        return True
    from jarvis import semantic_memory
    from jarvis import automatic_memory
    from jarvis import scoped_filename
    from jarvis.core.mixed_plan_intent import private_input as mixed_private_input
    private_mixed=mixed_private_input(direct_raw)
    private_filename=not private_mixed and scoped_filename.route_request(direct_raw)
    private_memory=private_mixed or private_filename or semantic_memory.request(direct_raw) or automatic_memory.private(direct_raw)
    watch_parsed=None if private_memory else watchlist.parse(direct_raw)
    watch_request=(watch_parsed,watchlist.service().ticket()) if watch_parsed is not None else None
    def note_accepted_text():
        commands.note_raw("Поиск имени файла" if private_filename else "Смысловая память" if private_memory else "Команда списка просмотра" if watch_request else text)
        try:
            from jarvis import conversation
            conversation.note_heard("Поиск имени файла" if private_filename else "Смысловая память" if private_memory else "Команда списка просмотра" if watch_request else text)
        except Exception:
            pass

    if stop_phrase in identity.STOP:
        stop_home_activity()
        set_follow(0)
        forget()
        show_words(stop_phrase)
        show("Остановлено")
        return True
    speech_stop_checked = bool(STOP_READING.fullmatch(stop_phrase))
    if speech_stop_checked and _stop_native_speech():
        note_accepted_text()
        show_words(stop_phrase)
        answer("Остановил чтение.")
        return True
    workflow_stop = active_workflow_stop
    if workflow_stop is not None and stop_phrase in (
        "стоп", "стоп выполнение", "останови выполнение сценария", "останови сценарий", "останови выполнение"
    ):
        workflow_stop.set()
        answer("Запросил остановку текущего сценария.")
        return True
    cmd = commands.imperative(custom.clean(split_wake(text) or text))
    normalized = cmd.lower().replace("ё", "е").strip(" .!?")
    if not cmd:
        return False
    # Explicit stop-reading bypasses a busy command. An ordinary rejected draft
    # must not mutate the recognized text or interrupt the in-flight speech.
    stop_reading=bool(STOP_READING.fullmatch(cmd))
    if stop_reading and not speech_stop_checked and _stop_native_speech():
        note_accepted_text()
        show_words(cmd)
        answer("Остановил чтение.")
        return True
    if not busy.acquire(blocking=False):
        answer("Сейчас выполняю другую команду. Новая команда не принята; повторите после завершения.")
        return False
    # Transfer the primitive lock to one accepted worker, without reacquiring
    # it inside execute. A failed/uncertain Thread.start cannot run the command.
    gate = None
    accepted = False
    speech_request = None
    try:
        gate = threading.Event()
        started = time.time()
        ticket = window_ticket()
        def job():
            gate.wait()
            if not accepted:
                return
            global active_command
            completed=False
            try:
                with task_cancel.bind(speech_request, admission), native_speech.scope(speech_request):
                    if not task_cancel.admitted():return
                    dispatch_admitted(cmd, started, "chat", ticket, watch_request, raw=direct_raw)
                completed=True
            except Exception:
                answer("Не удалось завершить команду. Проверьте результат перед повтором.")
            finally:
                active_command = ""
                busy.release()
                native_speech.finish(speech_request,success=completed)
        threading.Thread(target=job, daemon=True).start()
        note_accepted_text()
        show_words("Поиск имени файла" if private_filename else "Смысловая память" if private_memory else "Команда списка просмотра" if watch_request else cmd)
        # The accepted new command interrupts ongoing speech as before.
        if not stop_reading:voice.stop_speaking()
        speech_request=native_speech.begin()
        command_admission_epoch += 1
        accepted = True
        return True
    except Exception:
        answer("Не удалось принять команду. Повторите попытку.")
        return False
    finally:
        if not accepted:
            busy.release()
        if gate is not None:
            gate.set()

def ui_resource_snapshot():
    from jarvis.resource_snapshot import sample_current_resources
    return sample_current_resources(backend_provider=lambda:getattr(globals().get("ear"),"backend",None),ui_backend=selected_backend)

def ui_quiet_state():
    from jarvis import notifications
    return notifications.snapshot_for_ui()

def ui_quiet_disable(seconds,expected_token):
    from jarvis import notifications
    return notifications.disable_for_ui(seconds,expected_token)

def ui_quiet_restore(expected_token):
    from jarvis import notifications
    return notifications.restore_for_ui(expected_token)

def ui_activity_status():
    from jarvis import activity_stats
    return activity_stats.status_for_ui()

def ui_activity_set_enabled(enabled,expected):
    from jarvis import activity_stats
    return activity_stats.set_enabled_for_ui(enabled,expected)

def list_ui_reminders():
    from jarvis import reminders
    manager=reminders.existing_manager()
    if manager is not None:rows=manager.list_for_ui()
    elif reminders.FILE.is_file():raise RuntimeError("Reminder scheduler not loaded yet")
    else:rows=[]
    from jarvis import conditional_reminders
    return rows+commands.list_one_shot_reminders()+conditional_reminders.list_planning_rows()

def cancel_ui_reminder(identifier,expected):
    if isinstance(expected,dict) and expected.get("kind")=="conditional":
        from jarvis import conditional_reminders
        return conditional_reminders.cancel_planning_row(identifier,expected)
    if isinstance(expected,dict) and expected.get("kind")=="once":
        return commands.cancel_one_shot_exact(identifier,expected)
    from jarvis import reminders
    manager=reminders.existing_manager()
    return manager.cancel_exact(identifier,expected) if manager is not None else False

def add_ui_reminder(message,interval_seconds,expected_rows,kind="recurring"):
    # Explicit confirmed UI create only; read/list never starts the worker.
    from jarvis import reminders
    if kind=="once":
        return commands.add_one_shot_for_ui(message,interval_seconds,[r for r in expected_rows if r.get("kind")=="once"])
    if kind!="recurring":raise ValueError(kind)
    return reminders.add_for_ui(message,interval_seconds,[r for r in expected_rows if r.get("kind") not in ("once","conditional")])

def ui_alarm_snapshot():
    return commands.alarm_manager.snapshot_for_ui()

def cancel_ui_pending_alarm(expected):
    return commands.alarm_manager.cancel_exact(expected)

def add_ui_alarm(target_iso,daily,expected):
    return commands.alarm_manager.schedule_for_ui(target_iso,daily,expected)

def list_ui_event_rules():
    from jarvis import event_automation
    return event_automation.list_for_ui()

def _ensure_ui_event_scheduler(event_automation):
    # Only explicit creation/enabling calls this; list/read never starts a worker.
    try:return str(event_automation.start(_event_automation_action))
    except Exception:return "\u041f\u0440\u0430\u0432\u0438\u043b\u043e \u0441\u043e\u0445\u0440\u0430\u043d\u0435\u043d\u043e, \u043d\u043e \u0441\u043b\u0435\u0436\u0435\u043d\u0438\u0435 \u043d\u0435 \u0437\u0430\u043f\u0443\u0441\u0442\u0438\u043b\u043e\u0441\u044c."

def set_ui_event_enabled(identifier,enabled,expected):
    from jarvis import event_automation
    saved=event_automation.set_enabled_exact(identifier,enabled,expected)
    if saved and enabled:return {"saved":True,"status":_ensure_ui_event_scheduler(event_automation)}
    return saved

def delete_ui_event_rule(identifier,expected):
    from jarvis import event_automation
    return event_automation.delete_exact(identifier,expected)

def add_ui_event_rule(event,value,action,expected_rows):
    from jarvis import event_automation
    row=event_automation.add_for_ui(event,value,action,expected_rows)
    return {"saved":True,"row":row,"status":_ensure_ui_event_scheduler(event_automation)}

def stop_home_activity():
    """Stop cooperative workflows, speech and any idle pending confirmation."""
    global command_admission_epoch
    owner=active_workflow_stop
    youtube_stopped=bool(stop_window())
    stopping=owner is not None
    if stopping and not owner.is_set():owner.set()
    silenced=_stop_native_speech()
    # Do not steal a running command or wait for its lock on the UI thread.
    if not busy.acquire(blocking=False):
        return bool(stopping or silenced or youtube_stopped)
    cancelled=False
    try:
        # Invalidate any recognition started before this idle Stop, not only
        # a phrase answering a pending confirmation.
        command_admission_epoch+=1
        if commands.pending is not None:
            commands.pending=None
            cancelled=True
            set_follow(0)
            forget()
            message="Ожидающее подтверждение отменено."
            try:
                event_id=action_center.pending_id()
                if event_id:
                    action_center.cancel_awaiting_confirmation(event_id)
            except Exception:
                message+=" Не удалось обновить журнал действий."
            answer(message)
    finally:
        busy.release()
    return bool(stopping or silenced or cancelled or youtube_stopped)

def stop_active_workflow():
    """Stop only cooperative workflow runs; arbitrary OS processes are never force-killed here."""
    global active_workflow_stop
    if active_workflow_stop is None:
        answer("Сейчас нет выполняемого сценария, который можно безопасно остановить.")
        return False
    active_workflow_stop.set()
    answer("Запросил остановку текущего сценария. Текущий системный вызов может завершиться перед остановкой следующего шага.")
    return True

def work():
    global ear, load_error,_voice_capture_off,_voice_capture_named
    _voice_capture_off=bool(ui.off);_voice_capture_named=bool(ui.name)
    try:
        show("Загружаю распознавание...", state="load")
        ear = Listener(cfg, ui.loading)
        ear.on_live_stop = stop_window
        from jarvis import task_cancel
        def live_stop_scope(owner=ear):
            if ear is not owner or owner.restart or ui.off or not ui.name:return None
            return (mic,ui.name,command_admission_epoch,task_cancel.generation())
        ear.live_stop_scope=live_stop_scope
        def phrase_scope(owner,selected):
            # Callback reads only Python host state and the short process-local
            # generation fence. No Qt/widget, decoder or filesystem access.
            if (ear is not owner or owner.restart or mic!=selected
                    or _voice_capture_off or not _voice_capture_named):return None
            generation=task_cancel.generation()
            epoch=command_admission_epoch;person=identity.current;device=mic
            dialog_capture=_voice_dialog_capture;busy_state=busy.locked()
            if (ear is not owner or owner.restart or epoch!=command_admission_epoch
                    or person is not identity.current or device!=mic or device!=selected
                    or dialog_capture is None or dialog_capture is not _voice_dialog_capture
                    or dialog_capture[1].is_set() or busy_state!=busy.locked()
                    or _voice_capture_off or not _voice_capture_named
                    or not task_cancel.current(generation)):return None
            return generation,epoch,person,device,dialog_capture,busy_state
    except Exception as e:
        traceback.print_exc()
        load_error = traceback.format_exc()
        # Сохраняем отдельный диагностический отчёт, чтобы ошибка не терялась
        # после закрытия чата и не приходилось угадывать причину.
        try:
            diagnostic = [
                "JARVIS — ошибка загрузки распознавания",
                f"Python: {sys.version}",
                f"Исполняемый файл: {sys.executable}",
                f"Папка приложения: {APP_DIR}",
                f"Папка моделей: {data_path('models')}",
                f"Каталог моделей существует: {data_path('models').is_dir()}",
                "",
                f"Папка движка TinyASR: {data_path('models') / 'tinyasr'}",
            ]
            diagnostic.extend(["", load_error])
            data_path("recognition_error.txt").write_text("\n".join(diagnostic), "utf-8")
        except Exception:
            traceback.print_exc()
        ui.loading("Ошибка", 1)
        reason = str(e).replace("\r", " ").replace("\n", " ")
        if len(reason) > 420:
            reason = reason[:417] + "..."
        answer(f"Распознавание не загрузилось: {reason}. Подробности сохранены в recognition_error.txt. Команды можно писать в чат.")
        return show("Распознавание не загрузилось", state="error")
    # Application startup is intentionally silent; UI readiness is unchanged.
    ui.loading("Запуск завершён", 1)
    if mic not in mics:
        answer("Микрофон не найден. Доступны команды в чате. Подключите микрофон и перезапустите JARVIS.")
        return show("Текстовый режим", state="error")
    from jarvis.chat_recent import StartupNotice
    answer(StartupNotice(f"{identity.current.display} на связи, {ui.name}." if ui.name else "Представьтесь, пожалуйста."))
    show(f"Скажите «{identity.current.display}»")
    threading.Thread(target=apps.installed, daemon=True).start()  # список программ заранее
    while True:
        try:
            show(f"Скажите «{identity.current.display}»")
            selected=mic
            if selected not in mics:
                raise RuntimeError("микрофон не найден")
            waiting = 0
            waiting_receipt=None
            ear.onset_scope=lambda:_voice_onset_scope(waiting)
            ear.phrase_scope=lambda owner=ear,device=selected:phrase_scope(owner,device)
            for capture_receipt,audio in ear.phrases(mics[selected],stream_valid=lambda owner=ear,device=selected:ear is owner and mic==device):
                try:
                    waiting = handle(audio, waiting, capture_receipt=capture_receipt,waiting_receipt=waiting_receipt)
                    waiting_receipt=capture_receipt if waiting and ear.capture_current(capture_receipt) else None
                    if waiting_receipt is None:waiting=0
                except Exception as e:
                    waiting=0;waiting_receipt=None
                    traceback.print_exc()
                    show(f"Ошибка распознавания: {e}")
                ui.listen_until = max(waiting, follow_until)
                # Always give JARVIS the full 3-second post-speech window to
                # finish a question/command before VAD submits it to recognition.
                ear.pause = ear.phrase_end_silence_blocks
        except Exception:
            traceback.print_exc()
            show("Микрофон не отвечает", state="error")
            answer("Микрофон не отвечает. Выберите другой в настройках.")
            ear.restart = False
            current = mic
            while mic == current and not ear.restart:
                time.sleep(1)

def meter():
    ui.busy = busy.locked()
    if ear:
        ui.bands = [0] * 24 if ui.off else ear.bands
    ticket=getattr(ear,"onset_ticket",lambda:None)() if ear else None
    ui._voice_onset=ticket
    # Render rechecks the exact receipt, not a stale queued Boolean.
    ui._voice_onset_guard=(lambda held=ticket,owner=ear: ear is owner and owner.onset_ticket() is held) if ticket is not None else None
    feedback=getattr(ui,"reply_feedback_tick",None)
    if callable(feedback):
        try:feedback()
        except Exception:pass
    ui.root.after(33, meter)

def run_steps(steps):
    """Admit one editor test; do not leave a hidden, confirmable OS action."""
    global command_admission_epoch
    if not busy.acquire(blocking=False):
        answer("Сейчас выполняется другая команда. Повторите тест позже.")
        return False
    if commands.pending is not None:
        busy.release()
        answer("Сначала завершите ожидающее подтверждение, затем повторите тест.")
        return False
    gate = None
    accepted = False

    def worker():
        gate.wait()
        if not accepted:
            return
        try:
            result = custom.run(steps, cfg, stop_on_pending=True)
            if commands.pending is not None:
                # Editor tests are not conversational requests and have no
                # confirmation journal. A newly created token must not escape.
                commands.pending = None
                set_follow(0)
                forget()
                answer("Тест остановлен: действие потребовало подтверждения. Подтверждение отменено; запустите сохранённую команду отдельно.")
            elif isinstance(result, apps.Problem):
                answer(str(result))
            elif result:
                answer("Тест макрокоманды завершён.")
            else:
                answer("Тест макрокоманды не выполнен.")
        except Exception:
            if commands.pending is not None:
                commands.pending = None
                set_follow(0)
                forget()
            answer("Тест макрокоманды прерван. Проверьте результат перед повтором.")
        finally:
            busy.release()

    try:
        gate = threading.Event()
        threading.Thread(target=worker, daemon=True, name="JARVIS-custom-test").start()
        command_admission_epoch += 1
        accepted = True
        return True
    except (RuntimeError, OSError):
        answer("Не удалось запустить тест макрокоманды.")
        return False
    finally:
        if not accepted:
            busy.release()
        if gate is not None:
            gate.set()

def diagnose():
    global test_until
    test_until = time.time() + 120  # чтобы во время проверки команды не выполнялись
    def job():
        global test_until
        def report(text):
            answer(text)
            show("Диагностика", True)
        diag.run(ear, mics.get(mic), mic, load_error, report)
        show(f"Скажите «{identity.current.display}»")
        test_until = 0
    threading.Thread(target=job, daemon=True).start()

# Qt NEXUS is the sole interface. Runtime/import failure is explicit.
_ui_import_started=time.perf_counter()
requested_backend=os.environ.get("JARVIS_UI_BACKEND","").lower()
from jarvis.qt_runtime import select_ui_backend

def _prepare_qt_runtime():
    import sysconfig
    from jarvis.qt_runtime import verify_runtime,read_manifest,bind_qt_packages
    site=Path(os.environ.get("JARVIS_QT_PATH") or sysconfig.get_path("purelib"))
    descriptor=os.environ.get("JARVIS_QT_MANIFEST","")
    expected=read_manifest(descriptor) if descriptor else None
    # Launcher has already probed native imports and, for a managed sidecar,
    # critical hashes. Recheck exact metadata before loading the same site.
    verify_runtime(site,expected,level="metadata")
    bind_qt_packages(site)

def _load_qt_ui(mode):
    from jarvis.qt_ui import QtUI
    return QtUI

UI,selected_backend=select_ui_backend(requested_backend,
    prepare_qt=_prepare_qt_runtime,load_qt=_load_qt_ui)
record_latency("startup_ui_import",(time.perf_counter()-_ui_import_started)*1000,True)
print("JARVIS UI backend:",selected_backend)
_ui_construct_started=time.perf_counter()

try:
    ui = UI(list(mics), mic, dict(on_mic=set_mic, on_assistant_name=set_assistant_name, on_name=set_name, on_profile=save_profile, on_off=set_off, on_export=export, on_run=run_steps,
                  on_diag=diagnose, on_command=command, on_workflow_run=run_workflow_test,
                  qwen_settings=settings.get("qwen_local",{}), can_ask_qwen=can_ask_qwen,
                  on_qwen_settings=lambda value: save("qwen_local",value),
                  assistant_options=settings.get("assistant_options",{}),
                  save_assistant_options=lambda value:save("assistant_options",value),
                  reserved_command=reserved_command,run_assistant_plan=run_assistant_plan,
                  pending_command=lambda:commands.pending is not None or commands.RPS_ACTIVE or time.time()<follow_until,
                  speak_assistant=voice.speak_assistant,prepare_recorded_reply=voice.prepare_recorded_reply,
                  play_prepared_reply=voice.play_prepared_reply,publish_voice_dialog=publish_voice_dialog,
                  on_stop=stop_active_workflow,on_stop_home=stop_home_activity,
                  on_list_reminders=list_ui_reminders,on_cancel_reminder=cancel_ui_reminder,on_add_reminder=add_ui_reminder,
                  on_alarm_snapshot=ui_alarm_snapshot,on_cancel_alarm=cancel_ui_pending_alarm,on_add_alarm=add_ui_alarm,
                  on_list_rules=list_ui_event_rules,on_set_rule_enabled=set_ui_event_enabled,
                  on_delete_rule=delete_ui_event_rule,on_add_rule=add_ui_event_rule,
                  on_quiet_state=ui_quiet_state,on_quiet_disable=ui_quiet_disable,on_quiet_restore=ui_quiet_restore,
                  on_activity_status=ui_activity_status,on_activity_set_enabled=ui_activity_set_enabled,on_resource_snapshot=ui_resource_snapshot), settings.get("user_name", ""), profile=settings)
except Exception:
    traceback.print_exc()
    raise
record_latency("startup_ui_construct",(time.perf_counter()-_ui_construct_started)*1000,True)

# Capture provenance while the actual launcher is still waiting for our ready
# marker. No registry or restart operation runs until an explicit self command.
from jarvis.app_lifecycle import capture_launcher_context,LifecycleController

def _request_lifecycle_shutdown():
    def close_owned_ui():
        try:
            _stop_desktop_fixture(shutdown=True)
            native_speech.shutdown()
            voice.stop_speaking()
        finally:
            closer=getattr(ui,"quit",None)
            if callable(closer):closer()
            else:ui.root.destroy()
    ui.post(close_owned_ui)

commands.configure_lifecycle(LifecycleController(capture_launcher_context(steam=STEAM_MODE),
    graceful=_request_lifecycle_shutdown))


def report_window_ready():
    global _window_ready
    if not ui.root.winfo_viewable():
        ui.root.after(100, report_window_ready)
        return
    _window_ready=True
    record_latency("startup_ui_ready",(time.perf_counter()-_startup_started)*1000,True)
    for arg in sys.argv[1:]:
        if re.fullmatch(r"--ready=[0-9a-f]{32}", arg):
            ready=APP_DIR/("ready-"+arg[8:])
            temp=ready.with_suffix(".tmp")
            temp.write_text(selected_backend,"ascii");temp.replace(ready)
ui.root.after(100, report_window_ready)

# Restore only a previously explicitly consented native browser association.
if voice.opt("browser_native_association_enabled",False) is True:
    def _resume_browser_native():
        try:
            from jarvis.native_pairing_service import resume_if_enabled
            resume_if_enabled()
        except Exception:pass
    threading.Thread(target=_resume_browser_native,name="Jarvis-native-resume",daemon=True).start()

# Restore notification quiet mode after an app restart and initialize opt-in
# local activity/event services after the UI exists. Event actions are routed
# through the same command parser, but the automation module enforces a strict
# safe allowlist and reports results in chat without TTS.
def _event_automation_action(command_text):
    # A scheduled rule must never steal an active command/confirmation or use
    # user aliases to reinterpret the action after the safe allowlist.
    acquired=busy.acquire(blocking=False)
    try:
        if not acquired:
            message="\u041f\u0440\u0430\u0432\u0438\u043b\u043e \u043f\u0440\u043e\u043f\u0443\u0449\u0435\u043d\u043e: JARVIS \u0437\u0430\u043d\u044f\u0442."
        elif commands.pending is not None:
            message="\u041f\u0440\u0430\u0432\u0438\u043b\u043e \u043f\u0440\u043e\u043f\u0443\u0449\u0435\u043d\u043e: \u043e\u0436\u0438\u0434\u0430\u0435\u0442\u0441\u044f \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0438\u0435."
        else:
            from jarvis import event_automation
            literal=event_automation.safe_action(command_text)
            result=commands.run(literal,cfg,allow_aliases=False)
            message=str(result) if result or isinstance(result,apps.Problem) else "\u041a\u043e\u043c\u0430\u043d\u0434\u0430 \u0430\u0432\u0442\u043e\u043c\u0430\u0442\u0438\u0437\u0430\u0446\u0438\u0438 \u043d\u0435 \u0432\u044b\u043f\u043e\u043b\u043d\u0435\u043d\u0430."
    except Exception as exc:
        message="\u0410\u0432\u0442\u043e\u043c\u0430\u0442\u0438\u0437\u0430\u0446\u0438\u044f \u043d\u0435 \u0432\u044b\u043f\u043e\u043b\u043d\u0435\u043d\u0430: "+str(exc)
    finally:
        if acquired:busy.release()
    try:
        ui.post(lambda msg=message:ui.say("jarvis","\u0410\u0432\u0442\u043e\u043c\u0430\u0442\u0438\u0437\u0430\u0446\u0438\u044f: "+msg))
    except Exception:
        print("JARVIS event automation result:",message)

def _deferred_automation_action(action):
    """Exact persisted user action through the existing typed Core gate."""
    global active_workflow_stop, command_admission_epoch
    from jarvis.deferred_actions import ScheduledAction
    from jarvis.core.assistant_plan import Step
    if type(action) is not ScheduledAction:return
    cancel=threading.Event()
    locked=False
    try:
        checked=ScheduledAction(action.op,action.arg)
        lines=()
        if plan_executor and busy.acquire(blocking=False):
            locked=True
            if (commands.pending is None and active_workflow_stop is None
                    and not commands.RPS_ACTIVE and time.time()>=follow_until):
                active_workflow_stop=cancel
                command_admission_epoch+=1
                lines=plan_executor.run((Step(checked.op,checked.arg),),cancel,lambda *_:None)
        if cancel.is_set():
            message="Отложенная команда остановлена; автоматического повтора не будет."
        else:
            message="\n".join(lines) if lines else "Отложенная команда пропущена: JARVIS занят или ожидает подтверждения."
    except Exception:
        message="Результат отложенной команды не подтверждён. Автоматического повтора не будет."
    finally:
        if active_workflow_stop is cancel:active_workflow_stop=None
        if locked:busy.release()
    try:ui.post(lambda msg=message:ui.say("jarvis","Отложенная команда: "+msg))
    except Exception:print("JARVIS deferred action result unavailable")


from jarvis.optional_services import start_optional_services
start_optional_services(_event_automation_action,deferred_handler=_deferred_automation_action)

count(); meter()
if not _PUBLIC_SMOKE_NO_MIC:
    threading.Thread(target=work, daemon=True).start()
else:
    ui.loading("Тестовый текстовый режим",1)
try:
    ui.root.mainloop()
finally:
    _stop_desktop_fixture(shutdown=True)
    native_speech.shutdown()
    voice.stop_speaking()
    dialog = getattr(ui, "local_dialog", None)
    if dialog:
        dialog.session.shutdown()
    # Pairing is opt-in; never start or import a browser listener during shutdown.
    native_browser_service=sys.modules.get("jarvis.native_pairing_service")
    if native_browser_service is not None:
        try:native_browser_service.shutdown()
        except Exception:pass
    bridge_module=sys.modules.get("jarvis.browser_bridge")
    if bridge_module is not None:
        try:bridge_module.stop()
        except Exception:print("JARVIS browser bridge shutdown unavailable")
    for service_name in ("jarvis.one_shot_reminders","jarvis.deferred_actions","jarvis.conditional_reminders","jarvis.viewing_reminders"):
        service=sys.modules.get(service_name)
        if service is not None:
            try:service.stop_existing()
            except Exception:print("JARVIS scheduled service shutdown unavailable")
    if CORE is not None:
        CORE.close()
