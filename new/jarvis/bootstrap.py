r"""Установка/обновление JARVIS в %LOCALAPPDATA%\Jarvis."""
from __future__ import annotations

import filecmp
import os
import shutil
import subprocess
from pathlib import Path
from typing import Sequence

RESOURCE_FILES = ("config.json", "JARVIS_commands.txt", "JARVIS_opisanie.txt")


def same_path(first: Path, second: Path) -> bool:
    return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))


def sync_resources(bundle_dir: Path, install_dir: Path) -> Path:
    """Синхронизирует ресурсы в подпапку resources, сохраняя модели/настройки."""
    bundle_dir = Path(bundle_dir)
    resource_dir = Path(install_dir) / "resources"
    resource_dir.mkdir(parents=True, exist_ok=True)

    for name in RESOURCE_FILES:
        source = bundle_dir / name
        if not source.is_file():
            raise FileNotFoundError(f"Не найден ресурс JARVIS: {source}")
        destination = resource_dir / name
        if not destination.is_file() or not filecmp.cmp(source, destination, shallow=False):
            shutil.copy2(source, destination)

    source_voice = bundle_dir / "voice"
    if not source_voice.is_dir():
        raise FileNotFoundError(f"Не найдена папка голосовых ресурсов: {source_voice}")
    for source in source_voice.rglob("*"):
        if source.is_file():
            destination = resource_dir / "voice" / source.relative_to(source_voice)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.is_file() or not filecmp.cmp(source, destination, shallow=False):
                shutil.copy2(source, destination)
    return resource_dir


def install_or_update(
    executable: Path,
    bundle_dir: Path,
    install_dir: Path,
    argv: Sequence[str] = (),
    launch: bool = True,
) -> bool:
    """Обновляет файлы в LOCALAPPDATA. Возвращает True, если запущена копия из install_dir."""
    executable = Path(executable).resolve()
    install_dir = Path(install_dir)
    install_dir.mkdir(parents=True, exist_ok=True)
    target_exe = install_dir / "JARVIS.exe"
    already_installed = same_path(executable, target_exe)

    # Ресурсы обновляются даже при запуске уже установленной копии.
    sync_resources(Path(bundle_dir), install_dir)

    if already_installed:
        return False

    temp_exe = install_dir / "JARVIS.exe.new"
    shutil.copy2(executable, temp_exe)
    os.replace(temp_exe, target_exe)

    if launch:
        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(
            [str(target_exe), *list(argv)],
            cwd=str(install_dir),
            close_fds=True,
            creationflags=creationflags,
        )
        return True
    return False
