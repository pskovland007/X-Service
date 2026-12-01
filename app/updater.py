import hashlib
import os
import subprocess
import sys
import tempfile
import time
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


def _target_exe_asset_name() -> str:
    """Returns X-Service-Win7.exe on Windows 7/8 (major < 10), otherwise X-Service.exe."""
    if os.name == "nt":
        try:
            if sys.getwindowsversion().major < 10:
                return "X-Service-Win7.exe"
        except Exception:
            pass
    return EXE_ASSET_NAME


def parse_version(version_str: str) -> Tuple[int, ...]:
    cleaned = (version_str or "").strip().lstrip("vV")
    parts = []
    for token in cleaned.split("."):
        digits = "".join(ch for ch in token if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts) if parts else (0,)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            buf = f.read(1024 * 1024)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest().lower()


def _fetch_expected_sha256(sha_url: str, headers: Dict[str, str]) -> str:
    if not sha_url:
        return ""
    try:
        r = requests.get(sha_url, headers=headers, timeout=(10, 15))
        if r.status_code == 200:
            token = (r.text or "").strip().split()[0].lower()
            if len(token) == 64 and all(c in "0123456789abcdef" for c in token):
                return token
    except Exception:
        pass
    return ""


def _fetch_latest_release_info() -> Tuple[Optional[Dict[str, Any]], str]:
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
        last_err = str(exc)
    else:
        last_err = f"HTTP {resp.status_code}"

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
    status_update = Signal(str)
    download_progress = Signal(str, int)
    update_ready = Signal(str, str)
    up_to_date = Signal(str)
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

            asset_name = _target_exe_asset_name()
            download_url = ""
            expected_size = 0
            sha_url = ""
            for asset in data.get("assets") or []:
                aname = str(asset.get("name", "")).lower()
                if aname == asset_name.lower():
                    download_url = str(asset.get("browser_download_url") or "")
                    expected_size = int(asset.get("size") or 0)
                elif aname == f"{asset_name.lower()}.sha256":
                    sha_url = str(asset.get("browser_download_url") or "")

            if not download_url:
                self.check_failed.emit(
                    f"Найден релиз v{clean_new}, но файл {asset_name} ещё собирается или не прикреплён."
                )
                return

            base_headers = {"User-Agent": f"X-Service-Updater/{APP_VERSION}"}
            expected_sha = _fetch_expected_sha256(sha_url, base_headers)

            target_new = get_app_dir() / f"{EXE_ASSET_NAME}.new"
            tmp_part = get_app_dir() / f"{EXE_ASSET_NAME}.{clean_new}.part"

            # Clean stale .part files from older versions
            for old_part in get_app_dir().glob(f"{EXE_ASSET_NAME}*.part"):
                if old_part != tmp_part:
                    try:
                        old_part.unlink(missing_ok=True)
                    except Exception:
                        pass

            # Already downloaded and verified?
            if target_new.exists() and expected_size > 1_000_000 and target_new.stat().st_size == expected_size:
                if (not expected_sha) or (_sha256_file(target_new) == expected_sha):
                    self.download_progress.emit(clean_new, 100)
                    self.update_ready.emit(clean_new, str(target_new))
                    return
                try:
                    target_new.unlink(missing_ok=True)
                except Exception:
                    pass

            self.status_update.emit(f"Найдена версия v{clean_new} — загрузка с поддержкой докачки...")
            self.download_progress.emit(clean_new, 1)

            max_attempts = 10
            last_pct = 0
            last_err = ""
            total_bytes = expected_size

            for attempt in range(1, max_attempts + 1):
                existing = tmp_part.stat().st_size if tmp_part.exists() else 0
                if total_bytes > 0 and existing > total_bytes:
                    tmp_part.unlink(missing_ok=True)
                    existing = 0
                if total_bytes > 0 and existing == total_bytes:
                    break

                req_headers = dict(base_headers)
                if existing > 0:
                    req_headers["Range"] = f"bytes={existing}-"

                try:
                    with requests.get(
                        download_url,
                        headers=req_headers,
                        stream=True,
                        timeout=(15, 15),
                    ) as dl:
                        if dl.status_code == 416:
                            tmp_part.unlink(missing_ok=True)
                            continue
                        if dl.status_code not in (200, 206):
                            last_err = f"HTTP {dl.status_code}"
                            time.sleep(min(4, attempt))
                            continue

                        if dl.status_code == 200:
                            mode = "wb"
                            downloaded = 0
                            cl = int(dl.headers.get("Content-Length") or 0)
                            if cl > 0:
                                total_bytes = cl
                        else:
                            mode = "ab"
                            downloaded = existing
                            cr = str(dl.headers.get("Content-Range") or "")
                            if "/" in cr:
                                try:
                                    total_bytes = int(cr.rsplit("/", 1)[1])
                                except ValueError:
                                    pass

                        with open(tmp_part, mode) as f:
                            for chunk in dl.iter_content(chunk_size=262144):
                                if chunk:
                                    f.write(chunk)
                                    downloaded += len(chunk)
                                    if total_bytes > 0:
                                        pct = min(99, max(1, int(downloaded * 100 / total_bytes)))
                                        if pct != last_pct:
                                            last_pct = pct
                                            self.download_progress.emit(clean_new, pct)

                    if total_bytes > 0 and tmp_part.exists() and tmp_part.stat().st_size == total_bytes:
                        break
                    if total_bytes == 0 and tmp_part.exists() and tmp_part.stat().st_size > 1_000_000:
                        break
                    last_err = "Обрыв соединения, докачка..."
                except Exception as exc:
                    last_err = str(exc)

                if attempt < max_attempts:
                    self.status_update.emit(
                        f"Докачка v{clean_new} (попытка {attempt + 1}/{max_attempts})..."
                    )
                    time.sleep(min(4, attempt))

            if not tmp_part.exists() or tmp_part.stat().st_size < 1_000_000:
                self.check_failed.emit(f"Не удалось завершить загрузку v{clean_new}: {last_err or 'обрыв сети'}")
                return

            actual_size = tmp_part.stat().st_size
            if expected_size > 0 and actual_size != expected_size:
                self.check_failed.emit(
                    f"Файл v{clean_new} скачался не полностью ({actual_size} из {expected_size} байт). Повторите проверку — докачка продолжится с места обрыва."
                )
                return

            if expected_sha:
                self.status_update.emit(f"Проверка целостности v{clean_new} (SHA-256)...")
                actual_sha = _sha256_file(tmp_part)
                if actual_sha != expected_sha:
                    tmp_part.unlink(missing_ok=True)
                    self.check_failed.emit("Контрольная сумма SHA-256 не совпала (файл повреждён при передаче). Повторите загрузку.")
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


def _launch_ps_swap(new_exe_path: str, relaunch: bool = True) -> Tuple[bool, str]:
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

    relaunch_block = (
        """if (Test-Path -LiteralPath $curExe) {
    Start-Process -FilePath $curExe -WorkingDirectory $workDir
}"""
        if relaunch
        else "# Silent swap on exit — do not reopen app"
    )

    ps_script = f"""$ErrorActionPreference = 'SilentlyContinue'
{clear_vars_ps}
$pids = @({pid}, {ppid}) | Where-Object {{ $_ -gt 0 }}
$newExe = '{_ps_escape(str(new_path))}'
$curExe = '{_ps_escape(str(current_exe))}'
$workDir = '{_ps_escape(str(work_dir))}'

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

foreach ($p in $pids) {{
    $proc = Get-Process -Id $p -ErrorAction SilentlyContinue
    if ($proc -and $proc.ProcessName -like 'X-Service*') {{
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
    }}
}}
Start-Sleep -Milliseconds 400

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

{relaunch_block}

Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force -ErrorAction SilentlyContinue
"""

    ps_path = Path(tempfile.gettempdir()) / "xservice_apply_update.ps1"
    ps_path.write_text(ps_script, encoding="utf-8-sig")

    clean_env = {k: v for k, v in os.environ.items() if k.upper() not in PYINSTALLER_ENV_VARS}

    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 0  # SW_HIDE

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


def apply_update_and_restart(new_exe_path: str) -> Tuple[bool, str]:
    return _launch_ps_swap(new_exe_path, relaunch=True)


def apply_update_silently_on_exit(new_exe_path: str) -> Tuple[bool, str]:
    """Silently swaps X-Service.exe.new -> X-Service.exe when user closes the app normally."""
    return _launch_ps_swap(new_exe_path, relaunch=False)
