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


def _ps_escape(s: str) -> str:
    return s.replace("'", "''")


def apply_update_and_restart(new_exe_path: str) -> Tuple[bool, str]:
    """
    Launches a completely hidden detached PowerShell helper that:
    1. Waits cleanly for the old process PID to exit (force-stopping if stuck after 6s).
    2. Replaces X-Service.exe atomically with retries.
    3. Clears all PyInstaller env vars and restarts X-Service.exe cleanly.
    """
    new_path = Path(new_exe_path)
    if not new_path.exists():
        return False, "Файл обновления не найден."

    if not is_frozen() or os.name != "nt":
        return False, f"Обновление скачано в:\n{new_path}\n(Автозамена работает в собранном .exe на Windows.)"

    current_exe = Path(sys.executable).resolve()
    work_dir = current_exe.parent
    pid = os.getpid()

    clear_vars_ps = "\n".join(
        f"Remove-Item Env:{var} -ErrorAction SilentlyContinue" for var in PYINSTALLER_ENV_VARS
    )

    ps_script = f"""$ErrorActionPreference = 'SilentlyContinue'
{clear_vars_ps}
$targetPid = {pid}
$newExe = '{_ps_escape(str(new_path))}'
$curExe = '{_ps_escape(str(current_exe))}'
$workDir = '{_ps_escape(str(work_dir))}'

for ($i = 0; $i -lt 30; $i++) {{
    $proc = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
    if (-not $proc) {{ break }}
    Start-Sleep -Milliseconds 250
}}
$proc = Get-Process -Id $targetPid -ErrorAction SilentlyContinue
if ($proc) {{
    Stop-Process -Id $targetPid -Force -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 500
}}

$moved = $false
for ($j = 0; $j -lt 20; $j++) {{
    try {{
        if (Test-Path -LiteralPath $newExe) {{
            Move-Item -LiteralPath $newExe -Destination $curExe -Force -ErrorAction Stop
            $moved = $true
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
    creation_flags = (
        getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    )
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
        creationflags=creation_flags,
        close_fds=True,
    )
    return True, "Перезапуск для установки обновления..."
