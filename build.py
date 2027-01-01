"""Build-time source proposal. Importing this file never opens an archive."""
import re
import stat
from pathlib import Path, PureWindowsPath
from hashlib import sha256
from zipfile import ZipFile, ZIP_DEFLATED

REQUIRED = {"jarvis/qt_assistant.py","jarvis/assistant_router.py","jarvis/core/assistant_plan.py","jarvis/qwen_runtime.json","jarvis/qwen_runtime.py","jarvis/qt_qwen.py","jarvis/qwen_session.py","jarvis/local_ai.py","BrowserAccess.exe","jarvis/qt_ambient_dashboard.py","jarvis/qt_ambient_sheen.py","jarvis/qt_minimal_core.py","jarvis/qt_mini_mode.py","jarvis/chat_client.py","jarvis/reminder_command.py","jarvis/chat_recent.py","jarvis/qt_seasonal_snow.py","jarvis/qt_history_sidebar.py","jarvis/qt_sidebar_profile.py","jarvis/privacy_metadata.py","jarvis/qt_icons.py","jarvis/qt_glass_interaction.py","jarvis/app_lifecycle.py","jarvis/qt_runtime.py","jarvis/qt_workflow_history.py","jarvis/qt_workflow_params.py","main.py", "config.json", "requirements.txt", "jarvis/__init__.py",
            "jarvis/paths.py", "jarvis/profile_owner.py", "jarvis/listener.py", "JARVIS_VERSION.txt"}


def record(name, data, seen):
    parts = name.split("/")
    if len(name)>1024 or len(parts)>24 or len(seen)>=8192:
        raise ValueError("payload shape exceeds launcher limits")
    if any(part.casefold() in {"__pycache__",".payload-ready"} or
           part.casefold().endswith((".pyc",".pyo")) or
           re.fullmatch(r"ready-[a-f0-9]{32}(?:\.tmp)?",part,re.I) or part in ("", ".", "..") or part.endswith((" ", ".")) or
           PureWindowsPath(part).is_reserved() or
           any(ord(ch)<32 or ch in '\\:*?"<>|' for ch in part) for part in parts):
        raise ValueError("unsafe payload name")
    if name.casefold() in seen or name.casefold()==".payload-ready":
        raise ValueError("duplicate or reserved payload item")
    seen.add(name.casefold())
    return f"{len(data)}\t{sha256(data).hexdigest()}\t{name}\n"



# Source packaging must not follow redirected entries or accidentally include
# known profile/log files. The only intentional configuration is config.json.
PRIVATE_NAMES = {
    "task_memory_history.json", "task_memory_history.lock",
    "api_ai.json", "settings.json", "prefs.json", "history.json", "response_history.json",
    "activity_stats.json", "browser_session.json", "action_history.json", "recent_chat.json",
    "event_automation.json", "alarm.json", "recurring_reminders.json",
    "commands.json", "command_aliases.json", "workflows.json",
    "notifications_state.json", "workflow_run_checkpoint.json",
    "unanswered.txt", "notes.txt", "shopping.txt", "share.json", "last_series.json",
    "beta_token.txt", "beta_bridge_port.txt", "jarvis.db",
}
PRIVATE_SUFFIXES={".log",".tmp",".bak",".db",".sqlite",".sqlite3"}

def _source_kind(path):
    info=path.lstat()
    if stat.S_ISLNK(info.st_mode) or (
            getattr(info,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0)):
        raise ValueError("redirected payload source")
    if stat.S_ISDIR(info.st_mode):
        return "directory"
    if stat.S_ISREG(info.st_mode):
        return "file"
    raise ValueError("non-regular payload source")

def collect_files(root):
    """Deterministic bounded source inventory; no writes or archive operations."""
    root=Path(root)
    if _source_kind(root)!="directory":
        raise ValueError("payload root is not a directory")
    todo=[root]
    files=[]
    folders=0
    names=set()
    while todo:
        folder=todo.pop()
        for entry in folder.iterdir():
            kind=_source_kind(entry) # check before exclusion or descent
            relative=entry.relative_to(root)
            leaf=entry.name.casefold()
            if kind=="directory":
                if leaf in {"__pycache__","beta_extension"}:
                    continue
                if len(relative.parts)>=24:
                    raise ValueError("payload exceeds nesting limit")
                folders+=1
                if folders>2048:
                    raise ValueError("too many payload directories")
                todo.append(entry)
                continue
            if entry.suffix.casefold() in (".pyc",".pyo") or leaf in {
                    "spn.js","adfilter.py","payload_manifest.json","requirements-tinyasr.txt"}:
                continue
            if leaf.startswith(("semantic-memory.sqlite","semantic_memory.db","semantic_memory.sqlite")) or leaf in PRIVATE_NAMES or leaf.startswith(".task_memory_history-") or entry.suffix.casefold() in PRIVATE_SUFFIXES:
                raise ValueError("private or transient payload source")
            name=relative.as_posix()
            record(name,b"",names) # validate exact Windows path and duplicate names before ZIP
            files.append(entry)
    missing={n for n in REQUIRED if n.casefold() not in names}
    if missing:
        raise ValueError(f"missing payload inputs: {sorted(missing)}")
    return sorted(files,key=lambda p:p.relative_to(root).as_posix().casefold())

def build():
    root = Path("new")
    files=collect_files(root) # no output created before source validation
    seen, rows = set(), []
    with ZipFile("app.zip","w",ZIP_DEFLATED,compresslevel=5) as z:
        for f in files:
            if _source_kind(f)!="file":
                raise ValueError("payload source changed")
            name=f.relative_to(root).as_posix()
            data=f.read_bytes()
            rows.append(record(name,data,seen))
            z.writestr(name,data)
    Path("payload.tsv").write_bytes("".join(rows).encode("utf8"))


if __name__ == "__main__":
    build()

