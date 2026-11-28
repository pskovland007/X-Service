import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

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


def _fetch_latest_release_info() -> Tuple[Optional[Dict[str, Any]], str]:
    """Queries /releases/latest with automatic fallback to /releases list."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"X-Service-Updater/{APP_VERSION}",
    }
    url_latest = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
    try:
        resp = requests.get(url_latest, headers=headers, timeout=(10, 15))
        if resp.status_code == 200:
            return resp.json(), ""
        if resp.status_code == 403:
            return None, "GitHub временно ограничил число проверок (лимит API). Попробуйте через пару минут."
    except Exception as exc:
        # Try fallback before giving up
        last_err = str(exc)
    else:
        last_err = f"HTTP {resp.status_code}"

    # Fallback: fetch list of releases and pick the newest non-draft release
    url_list = f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=5"
    try:
        resp2 = requests.get(url_list, headers=headers, timeout=(10, 15))
        if resp2.status_code == 200:
            rel_list = resp2.json()
            if isinstance(rel_list, list):
                valid = [r for r in rel_list if isinstance(r, dict) and not r.get("draft")]
                if valid:
                    valid.sort(key=lambda r: parse_version(str(r.get("tag_name") or "")), reverse=True)
                    return valid[0], ""
            return None, "На GitHub пока нет опубликованных релизов."
        return None, f"GitHub ответил ошибкой: HTTP {resp2.status_code}"
    except Exception as exc2:
        return None, f"Не удалось связаться с GitHub: {exc2 or last_err}"


class UpdateCheckerThread(QThread):
    """
    Checks GitHub Releases and downloads newer X-Service.exe with live progress signals.
    Never silently swallows failures — emits check_failed(reason) so UI can report if manual check.
    """

    status_update = Signal(str)
    download_progress = Signal(str, int)  # (new_version, percent 0..100)
    update_ready = Signal(str, str)  # (new_version, downloaded_file_path)
    up_to_date = Signal(str)  # current_version
    check_failed = Signal(str)

    def __init__(self, manual: bool = False):
        super().__init__()
        self.manual = manual

    def run(self) -> None:
        try:
            self.status_update.emit("Проверка наличия новой версии на GitHub...")
            data, err = _fetch_latest_release_info()
            if not data:
                self.check_failed.emit(err or "Не удалось получить информацию о релизе.")
                return

            tag_name = str(data.get("tag_name") or "").strip()
            clean_new = tag_name.lstrip("vV")
            if not clean_new:
                self.check_failed.emit("Некорректный тег релиза на GitHub.")
                return

            if parse_version(clean_new) <= parse_version(APP_VERSION):
                self.up_to_date.emit(APP_VERSION)
                return

            download_url = ""
            expected_size = 0
            for asset in data.get("assets") or []:
                if str(asset.get("name", "")).lower() == EXE_ASSET_NAME.lower():
                    download_url = str(asset.get("browser_download_url") or "")
                    expected_size = int(asset.get("size") or 0)
                    break

            if not download_url:
                self.check_failed.emit(
                    f"Найден релиз v{clean_new}, но файл {EXE_ASSET_NAME} ещё собирается или не прикреплён."
                )
                return

            target_new = get_app_dir() / f"{EXE_ASSET_NAME}.new"
            tmp_part = get_app_dir() / f"{EXE_ASSET_NAME}.part"

            # Reuse already downloaded valid .new file of exact expected size
            if target_new.exists() and expected_size > 1_000_000 and target_new.stat().st_size == expected_size:
                self.download_progress.emit(clean_new, 100)
                self.update_ready.emit(clean_new, str(target_new))
                return

            self.status_update.emit(f"Найдена версия v{clean_new} — загрузка...")
            self.download_progress.emit(clean_new, 1)

            with requests.get(
                download_url,
                headers={"User-Agent": f"X-Service-Updater/{APP_VERSION}"},
                stream=True,
                timeout=(15, 120),
            ) as dl:
                if dl.status_code != 200:
                    self.check_failed.emit(f"Ошибка загрузки v{clean_new}: HTTP {dl.status_code}")
                    return

                total_bytes = int(dl.headers.get("Content-Length") or expected_size or 0)
                downloaded = 0
                last_pct = 0

                with open(tmp_part, "wb") as f:
                    for chunk in dl.iter_content(chunk_size=131072):
                        if chunk:
                            f.write(chunk)
                            downloaded += len(chunk)
                            if total_bytes > 0:
                                pct = min(99, max(1, int(downloaded * 100 / total_bytes)))
                                if pct != last_pct:
                                    last_pct = pct
                                    self.download_progress.emit(clean_new, pct)

            if not tmp_part.exists() or tmp_part.stat().st_size < 1_000_000:
                if tmp_part.exists():
                    tmp_part.unlink(missing_ok=True)
                self.check_failed.emit("Скачанный файл обновления повреждён или неполный.")
                return

            if target_new.exists():
                target_new.unlink(missing_ok=True)
            tmp_part.rename(target_new)

            self.download_progress.emit(clean_new, 100)
            self.update_ready.emit(clean_new, str(target_new))
        except Exception as exc:
            self.check_failed.emit(f"Ошибка при проверке обновления: {exc}")


def _ps_escape(s: str) -> str:
    return s.replace("'", "''")


def apply_update_and_restart(new_exe_path: str) -> Tuple[bool, str]:
    """
    Launches a completely hidden PowerShell helper on Windows:
    - Fixes WinError 87 by using ONLY CREATE_NO_WINDOW + SW_HIDE (no conflicting DETACHED_PROCESS!)
    - Waits for both current PID and parent PyInstaller bootloader PID to exit cleanly
    - Replaces X-Service.exe atomically and relaunches with clean environment (no _MEIPASS DLL error!)
    """
    new_path = Path(new_exe_path)
    if not new_path.exists():
        return False, "Файл обновления не найден."

    if not is_frozen() or os.name != "nt":
        return False, f"Обновление скачано в:\n{new_path}\n(Автозамена работает в собранном .exe на Windows.)"

    current_exe = Path(sys.executable).resolve()
    work_dir = current_exe.parent
    pid = os.getpid()
    ppid = os.getppid() if hasattr(os, "getppid") else 0

    clear_vars_ps = "\n".join(
        f"Remove-Item Env:{var} -ErrorAction SilentlyContinue" for var in PYINSTALLER_ENV_VARS
    )

    ps_script = f"""$ErrorActionPreference = 'SilentlyContinue'
{clear_vars_ps}
$pids = @({pid}, {ppid}) | Where-Object {{ $_ -gt 0 }}
$newExe = '{_ps_escape(str(new_path))}'
$curExe = '{_ps_escape(str(current_exe))}'
$workDir = '{_ps_escape(str(work_dir))}'

# Wait up to 8 seconds for app & PyInstaller bootloader to exit cleanly
for ($i = 0; $i -lt 32; $i++) {{
    $alive = @()
    foreach ($p in $pids) {{
        $proc = Get-Process -Id $p -ErrorAction SilentlyContinue
        if ($proc -and $proc.ProcessName -like 'X-Service*') {{
            $alive += $proc
        }}
    }}
    if ($alive.Count -eq 0) {{ break }}
    Start-Sleep -Milliseconds 250
}}

# Force-close any stubborn X-Service process still holding the .exe lock
foreach ($p in $pids) {{
    $proc = Get-Process -Id $p -ErrorAction SilentlyContinue
    if ($proc -and $proc.ProcessName -like 'X-Service*') {{
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    }}
}}
Start-Sleep -Milliseconds 400

# Atomically replace X-Service.exe with retries
for ($j = 0; $j -lt 25; $j++) {{
    try {{
        if (Test-Path -LiteralPath $newExe) {{
            Move-Item -LiteralPath $newExe -Destination $curExe -Force -ErrorAction Stop
            break
        }}
    }} catch {{
        Start-Sleep -Milliseconds 350
    }}
}}

if (Test-Path -LiteralPath $curExe) {{
    Start-Process -FilePath $curExe -WorkingDirectory $workDir
}}

Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force -ErrorAction SilentlyContinue
"""

    ps_path = Path(tempfile.gettempdir()) / "xservice_apply_update.ps1"
    ps_path.write_text(ps_script, encoding="utf-8-sig")

    clean_env = {k: v for k, v in os.environ.items() if k.upper() not in PYINSTALLER_ENV_VARS}

    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 0  # SW_HIDE

    # IMPORTANT: NEVER combine CREATE_NO_WINDOW with DETACHED_PROCESS on Windows (causes WinError 87!)
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    try:
        subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ps_path),
            ],
            env=clean_env,
            cwd=str(work_dir),
            startupinfo=startupinfo,
            creationflags=creation_flags,
            close_fds=True,
        )
        return True, "Перезапуск для установки обновления..."
    except Exception as exc:
        return False, f"Не удалось запустить скрипт обновления:\n{exc}"
