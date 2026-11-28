import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Tuple

import requests
from PySide6.QtCore import QThread, Signal

from app.paths import get_app_dir, is_frozen
from app.version import APP_VERSION, EXE_ASSET_NAME, GITHUB_REPO

PYINSTALLER_ENV_VARS = (
    "_MEIPASS",
    "_MEIPASS2",
    "_PYI_ARCHIVE_FILE",
    "_PYI_APPLICATION_HOME_DIR",
    "_PYI_PARENT_PROCESS_LEVEL",
    "_PYI_SPLASH_IPC",
    "TCL_LIBRARY",
    "TK_LIBRARY",
    "PYTHONHOME",
    "PYTHONPATH",
)


def parse_version(version_str: str) -> Tuple[int, ...]:
    cleaned = (version_str or "").strip().lstrip("vV")
    parts = []
    for token in cleaned.split("."):
        digits = "".join(ch for ch in token if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts) if parts else (0,)


class UpdateCheckerThread(QThread):
    """Silently checks GitHub Releases and downloads newer X-Service.exe in background."""

    update_ready = Signal(str, str)

    def run(self) -> None:
        try:
            api_url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
            resp = requests.get(
                api_url,
                headers={"Accept": "application/vnd.github+json", "User-Agent": "X-Service-Updater"},
                timeout=8,
            )
            if resp.status_code != 200:
                return

            data = resp.json()
            tag_name = str(data.get("tag_name") or "").strip()
            if not tag_name:
                return

            if parse_version(tag_name) <= parse_version(APP_VERSION):
                return

            download_url = ""
            for asset in data.get("assets") or []:
                if str(asset.get("name", "")).lower() == EXE_ASSET_NAME.lower():
                    download_url = str(asset.get("browser_download_url") or "")
                    break

            if not download_url:
                return

            target_new = get_app_dir() / f"{EXE_ASSET_NAME}.new"
            tmp_part = get_app_dir() / f"{EXE_ASSET_NAME}.part"

            with requests.get(download_url, stream=True, timeout=60) as dl:
                if dl.status_code != 200:
                    return
                with open(tmp_part, "wb") as f:
                    for chunk in dl.iter_content(chunk_size=131072):
                        if chunk:
                            f.write(chunk)

            if not tmp_part.exists() or tmp_part.stat().st_size < 1_000_000:
                if tmp_part.exists():
                    tmp_part.unlink(missing_ok=True)
                return

            if target_new.exists():
                target_new.unlink(missing_ok=True)
            tmp_part.rename(target_new)

            self.update_ready.emit(tag_name.lstrip("vV"), str(target_new))
        except Exception:
            return


def apply_update_and_restart(new_exe_path: str) -> Tuple[bool, str]:
    new_path = Path(new_exe_path)
    if not new_path.exists():
        return False, "Файл обновления не найден."

    if not is_frozen() or os.name != "nt":
        return False, f"Обновление скачано в:\n{new_path}\n(Автозамена работает в собранном .exe на Windows.)"

    current_exe = Path(sys.executable).resolve()
    work_dir = current_exe.parent
    pid = os.getpid()

    # Explicitly clear all PyInstaller temp-folder variables so the restarted .exe
    # NEVER tries to load python311.dll from the deleted _MEI... folder!
    unset_lines = "\r\n".join(f'set "{var}="' for var in PYINSTALLER_ENV_VARS)

    bat_content = (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        f"{unset_lines}\r\n"
        ":waitloop\r\n"
        f'tasklist /FI "PID eq {pid}" 2>NUL | find /I "{pid}" >NUL\r\n'
        'if "%ERRORLEVEL%"=="0" (\r\n'
        "    timeout /t 1 /nobreak >NUL\r\n"
        "    goto waitloop\r\n"
        ")\r\n"
        "set /a retries=0\r\n"
        ":moveloop\r\n"
        "timeout /t 1 /nobreak >NUL\r\n"
        f'move /Y "{new_path}" "{current_exe}" >NUL 2>&1\r\n'
        'if errorlevel 1 (\r\n'
        "    set /a retries+=1\r\n"
        "    if %retries% LSS 12 goto moveloop\r\n"
        ")\r\n"
        f'start "" /D "{work_dir}" "{current_exe}"\r\n'
        'del "%~f0"\r\n'
    )
    bat_path = Path(tempfile.gettempdir()) / "xservice_apply_update.bat"
    bat_path.write_text(bat_content, encoding="utf-8")

    # Strip PyInstaller env vars from child process environment as well
    clean_env = {k: v for k, v in os.environ.items() if k.upper() not in PYINSTALLER_ENV_VARS}

    creation_flags = (
        getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    )
    subprocess.Popen(
        ["cmd.exe", "/c", str(bat_path)],
        env=clean_env,
        cwd=str(work_dir),
        creationflags=creation_flags,
        close_fds=True,
    )
    return True, "Перезапуск для установки обновления..."
