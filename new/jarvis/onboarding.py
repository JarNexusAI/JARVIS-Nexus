"""Локальный мастер первого запуска JARVIS (без пароля и сетевого аккаунта)."""
from __future__ import annotations

import re

ONBOARDING_VERSION = 6
ONBOARDING_RELEASE = "0.1.14.2"
ONBOARDING_STEPS = ("welcome", "constructor", "companion", "activity", "appearance", "finish")
ACTIVITY_OPTIONS = (
    ("games", "Игры", "Запуск игр и игровые сценарии"),
    ("coding", "Программирование", "Инструменты разработчика и проекты"),
    ("study", "Учёба", "Заметки, поиск информации и обучение"),
    ("work", "Работа", "Задачи, встречи и продуктивность"),
    ("creator", "Создание контента", "Стримы, видео, музыка и публикации"),
    ("daily", "Повседневные задачи", "Управление ПК и ежедневные дела"),
)
ACTIVITY_LABELS = {key: title for key, title, _description in ACTIVITY_OPTIONS}
VOICE_OPTIONS = (("jarvis", "JARVIS", True), ("friday", "Пятница", False))
PROFILE_FIELDS = frozenset({
    "user_name", "activity", "activities", "theme", "voice_profile",
    "onboarding_started", "onboarding_step", "onboarding_complete", "onboarding_version",
    "onboarding_release", "onboarding_draft",
})


def selected_activities(profile):
    values = profile.get("activities")
    if not isinstance(values, list):
        values = [profile.get("activity")]
    return list(dict.fromkeys(x for x in values if isinstance(x,str) and x in ACTIVITY_LABELS))


def needs_onboarding(name: str, profile: dict | None) -> bool:
    """Show the current onboarding once for every profile, including upgrades.

    A completed older profile must see the current onboarding once. Existing values are not cleared; UI
    reads them as preselected values so the user only confirms or changes them.
    Interrupted onboarding always resumes at the stored step.
    """
    profile = profile if isinstance(profile, dict) else {}
    if not str(name or "").strip():
        return True
    if profile.get("onboarding_started") and not profile.get("onboarding_complete"):
        return True
    if not profile.get("onboarding_complete"):
        return True
    try:
        version = int(profile.get("onboarding_version", 0) or 0)
    except (TypeError, ValueError):
        version = 0
    return version < ONBOARDING_VERSION or profile.get("onboarding_release") != ONBOARDING_RELEASE


def initial_onboarding_step(name: str, profile: dict | None) -> str:
    """Returns a safe start/resume step for the current onboarding version."""
    profile = profile if isinstance(profile, dict) else {}
    draft = valid_onboarding_draft(profile.get("onboarding_draft"))
    if needs_onboarding(name,profile) and draft:
        return draft["step"]
    if profile.get("onboarding_started") and not profile.get("onboarding_complete"):
        saved = str(profile.get("onboarding_step", "") or "")
        # Resume existing unfinished local setup without forcing completed users.
        saved = {"name":"welcome","theme":"appearance","voice":"finish"}.get(saved,saved)
        return saved if saved in ONBOARDING_STEPS else "welcome"
    return "welcome" if needs_onboarding(name, profile) else "done"


def validate_name(value: object) -> tuple[str, str]:
    """Returns a normalized display name and a user-facing validation message."""
    name = re.sub(r"\s+", " ", str(value or "")).strip()[:30]
    if not name or not any(ch.isalpha() for ch in name):
        return "", "Введите имя, содержащее хотя бы одну букву."
    if len(name) < 2:
        return "", "Имя должно содержать хотя бы два символа."
    if any(ord(ch) < 32 for ch in name):
        return "", "Имя содержит недопустимые символы."
    return name, ""


def valid_onboarding_draft(value):
    """Version-bound, local, bounded progress; never an active profile mutation."""
    if not isinstance(value,dict) or value.get("release") != ONBOARDING_RELEASE or value.get("step") not in ONBOARDING_STEPS:
        return None
    result={"release":ONBOARDING_RELEASE,"step":value["step"]}
    for key,limit in (("user_name",30),("assistant_name",64),("assistant_alias",64),("theme",32),("mascot",32)):
        if isinstance(value.get(key),str):
            result[key]=value[key][:limit]
    result["activities"]=selected_activities(value)
    return result


def merge_profile(current: dict, profile: dict) -> dict:
    """Merges only allow-listed local profile fields; credentials are never stored."""
    merged = dict(current) if isinstance(current, dict) else {}
    if isinstance(profile,dict) and set(profile)=={"onboarding_draft"}:
        draft=valid_onboarding_draft(profile["onboarding_draft"])
        if draft is None:raise ValueError("Invalid onboarding progress")
        merged["onboarding_draft"]=draft
        return merged
    if isinstance(profile, dict):
        merged.update({key: value for key, value in profile.items() if key in PROFILE_FIELDS})
        if profile.get("onboarding_complete") is True and profile.get("onboarding_version")==ONBOARDING_VERSION:
            merged["onboarding_release"]=ONBOARDING_RELEASE
            merged.pop("onboarding_draft",None)
    merged.pop("password", None)
    merged.pop("password_hash", None)
    merged.pop("auth_token", None)
    # Friday is displayed as a future voice, but must not be activated by editing
    # settings.json or by a stale profile written by an earlier experimental build.
    if merged.get("voice_profile") != "jarvis":
        merged["voice_profile"] = "jarvis"
    return merged


def migrate_legacy_profile(settings: dict, current_theme: str = "classic") -> bool:
    """Annotate legacy profiles without marking the new onboarding as completed.

    Existing profiles are kept at the previous wizard version. The current
    onboarding is intentionally shown to existing users once after an upgrade;
    their name/activity/theme are preserved and preselected.
    """
    if not isinstance(settings, dict) or not settings.get("user_name") or settings.get("onboarding_started"):
        return False
    changed = False
    defaults = {
        "activity": "daily",
        "theme": current_theme,
        "voice_profile": "jarvis",
    }
    for key, value in defaults.items():
        if not settings.get(key):
            settings[key] = value
            changed = True
    try:
        version = int(settings.get("onboarding_version", 0) or 0)
    except (TypeError, ValueError):
        version = 0
    # Legacy installs are considered complete only up to the previous wizard.
    if version < ONBOARDING_VERSION - 1:
        settings["onboarding_version"] = ONBOARDING_VERSION - 1
        changed = True
    if "onboarding_complete" not in settings:
        settings["onboarding_complete"] = True
        changed = True
    return changed
