import hashlib
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import requests
from PySide6.QtCore import QThread, Signal

from app.paths import get_app_dir, is_frozen
from app.version import APP_VERSION, EXE_ASSET_NAME, GITHUB_REPO

try:
    from app.logger import get_logger

    _LOG = get_logger("updater")
except Exception:
    _LOG = None

# Prevents parallel background + manual Settings update downloads from colliding on the same .part/.new file (WinError 32!)
_UPDATE_DOWNLOAD_LOCK = threading.Lock()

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


def _safe_unlink(path: Path, retries: int = 4, delay: float = 0.25) -> None:
    for i in range(max(1, retries)):
        try:
            if path.exists():
                path.unlink()
            return
        except OSError:
            if i + 1 < retries:
                time.sleep(delay)


def _safe_replace(src: Path, dst: Path, retries: int = 12, delay: float = 0.45) -> None:
    """
    Atomically replaces dst with src, retrying on Windows WinError 32/5
    when antivirus briefly scans a freshly downloaded .exe/.part file.
    """
    last_exc: Optional[Exception] = None
    for i in range(max(1, retries)):
        try:
            os.replace(str(src), str(dst))
            return
        except OSError as exc:
            last_exc = exc
            if i + 1 < retries:
                time.sleep(delay)
    if last_exc is not None:
        raise last_exc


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


def _release_has_asset(rel: Dict[str, Any], asset_name: str) -> bool:
    want = (asset_name or "").strip().lower()
    if not want:
        return True
    for a in (rel.get("assets") or []):
        if str(a.get("name") or "").strip().lower() == want and int(a.get("size") or 0) > 1_000_000:
            return True
    return False


def _select_newest_release(releases: Any, asset_name: str) -> Optional[Dict[str, Any]]:
    if not isinstance(releases, list):
        return None
    valid = [
        r
        for r in releases
        if isinstance(r, dict) and not r.get("draft") and not r.get("prerelease")
    ]
    if not valid:
        return None
    valid.sort(key=lambda r: parse_version(str(r.get("tag_name") or "")), reverse=True)
    # Prefer the highest version whose EXE asset is already built & attached!
    for r in valid:
        if _release_has_asset(r, asset_name):
            return r
    return valid[0]


def _fetch_latest_release_info(asset_name: str = "") -> Tuple[Optional[Dict[str, Any]], str]:
    """
    Fetches up to 25 recent releases from GitHub and picks the strictly highest semantic version
    that has our target EXE asset attached — guaranteeing a direct jump to the newest version
    (e.g. 0.1.45 -> 0.1.48) without stepping through intermediate releases.
    """
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"X-Service-Updater/{APP_VERSION}",
        "Cache-Control": "no-cache",
    }
    target_asset = asset_name or _target_exe_asset_name()
    last_err = ""

    url_list = f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=25"
    try:
        resp = requests.get(url_list, headers=headers, timeout=(10, 15))
        if resp.status_code == 200:
            best = _select_newest_release(resp.json(), target_asset)
            if best is not None:
                return best, ""
            return None, "На GitHub пока нет опубликованных релизов."
        if resp.status_code == 403:
            return None, "GitHub временно ограничил число проверок (лимит API). Попробуйте через пару минут."
        last_err = f"HTTP {resp.status_code}"
    except Exception as exc:
        last_err = str(exc)

    # Fallback to /releases/latest
    url_latest = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
    try:
        resp2 = requests.get(url_latest, headers=headers, timeout=(10, 15))
        if resp2.status_code == 200:
            return resp2.json(), ""
        if resp2.status_code == 403:
            return None, "GitHub временно ограничил число проверок (лимит API). Попробуйте через пару минут."
        return None, f"GitHub ответил ошибкой: HTTP {resp2.status_code}"
    except Exception as exc2:
        return None, f"Не удалось связаться с GitHub: {exc2 or last_err}"


class UpdateCheckerThread(QThread):
    status_update = Signal(str)
    download_progress = Signal(str, int)
    update_ready = Signal(str, str)
    up_to_date = Signal(str)
    check_failed = Signal(str)

    def __init__(self, manual: bool = False, already_downloaded_version: str = ""):
        super().__init__()
        self.manual = manual
        self.already_downloaded_version = str(already_downloaded_version or "").strip()

    def run(self) -> None:
        acquired = _UPDATE_DOWNLOAD_LOCK.acquire(blocking=False)
        if not acquired:
            self.status_update.emit("Обновление уже загружается в фоновом режиме, ожидание завершения...")
            _UPDATE_DOWNLOAD_LOCK.acquire()
        try:
            self._run_locked()
        except Exception as exc:
            if _LOG is not None:
                _LOG.warning("Ошибка проверки/загрузки обновления: %s", exc)
            self.check_failed.emit(f"Ошибка при проверке обновления: {exc}")
        finally:
            _UPDATE_DOWNLOAD_LOCK.release()

    def _run_locked(self) -> None:
        self.status_update.emit("Проверка наличия новой версии на GitHub...")
        asset_name = _target_exe_asset_name()
        data, err = _fetch_latest_release_info(asset_name)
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

        if (
            not self.manual
            and self.already_downloaded_version
            and parse_version(clean_new) <= parse_version(self.already_downloaded_version)
            and (get_app_dir() / f"{EXE_ASSET_NAME}.new").exists()
        ):
            self.up_to_date.emit(self.already_downloaded_version)
            return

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

        app_dir = get_app_dir()
        target_new = app_dir / f"{EXE_ASSET_NAME}.new"
        tmp_part = app_dir / f"{EXE_ASSET_NAME}.{clean_new}.part"

        # Clean stale .part files from older versions
        for old_part in app_dir.glob(f"{EXE_ASSET_NAME}*.part"):
            if old_part != tmp_part:
                _safe_unlink(old_part, retries=2, delay=0.15)

        # Already downloaded and verified (e.g. by background worker just seconds ago)?
        if target_new.exists() and expected_size > 1_000_000:
            try:
                if target_new.stat().st_size == expected_size:
                    if (not expected_sha) or (_sha256_file(target_new) == expected_sha):
                        _write_pending_update_version(target_new, clean_new)
                        self.download_progress.emit(clean_new, 100)
                        self.update_ready.emit(clean_new, str(target_new))
                        return
                _safe_unlink(target_new)
            except OSError:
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
                _safe_unlink(tmp_part)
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
                        _safe_unlink(tmp_part)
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
                _safe_unlink(tmp_part)
                self.check_failed.emit("Контрольная сумма SHA-256 не совпала (файл повреждён при передаче). Повторите загрузку.")
                return

        self.status_update.emit(f"Подготовка файла v{clean_new}...")
        _safe_replace(tmp_part, target_new, retries=12, delay=0.45)
        _write_pending_update_version(target_new, clean_new)

        self.download_progress.emit(clean_new, 100)
        self.update_ready.emit(clean_new, str(target_new))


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


def _pending_version_file(new_exe_path: Path) -> Path:
    return new_exe_path.with_name(new_exe_path.name + ".ver")


def _pending_attempt_file(new_exe_path: Path) -> Path:
    return new_exe_path.with_name(new_exe_path.name + ".attempt")


def _write_pending_update_version(new_exe_path: Path, ver_str: str) -> None:
    try:
        _pending_version_file(new_exe_path).write_text(str(ver_str or "").strip(), encoding="utf-8")
        _safe_unlink(_pending_attempt_file(new_exe_path), retries=2, delay=0.1)
    except Exception:
        pass


def apply_pending_update_on_startup() -> bool:
    """
    If a newer X-Service.exe.new was already downloaded during a previous session (but the user
    never clicked Restart), forces the swap immediately on next startup and relaunches into the new version.
    Includes a 25-second anti-loop guard in case antivirus blocks file replacement.
    Returns True if swap was triggered and current process should exit immediately.
    """
    if not is_frozen() or os.name != "nt":
        return False
    app_dir = get_app_dir()
    target_new = app_dir / f"{EXE_ASSET_NAME}.new"
    ver_file = _pending_version_file(target_new)
    att_file = _pending_attempt_file(target_new)

    if not target_new.exists():
        _safe_unlink(ver_file, retries=1, delay=0.05)
        _safe_unlink(att_file, retries=1, delay=0.05)
        return False

    try:
        if target_new.stat().st_size < 1_000_000:
            _safe_unlink(target_new, retries=1, delay=0.05)
            _safe_unlink(ver_file, retries=1, delay=0.05)
            return False
    except OSError:
        return False

    # Verify version marker if present (clean stale .new if current EXE is already >= downloaded version)
    if ver_file.exists():
        try:
            dl_ver = ver_file.read_text(encoding="utf-8", errors="ignore").strip()
            if dl_ver and parse_version(dl_ver) <= parse_version(APP_VERSION):
                _safe_unlink(target_new, retries=2, delay=0.1)
                _safe_unlink(ver_file, retries=2, delay=0.1)
                _safe_unlink(att_file, retries=2, delay=0.1)
                return False
        except Exception:
            pass

    # Anti-loop guard: never retry swap twice within 25 seconds
    now_ts = time.time()
    if att_file.exists():
        try:
            prev_ts = float(att_file.read_text(encoding="utf-8", errors="ignore").strip() or "0")
            if (now_ts - prev_ts) < 25.0:
                return False
        except Exception:
            pass

    try:
        att_file.write_text(f"{now_ts:.2f}", encoding="utf-8")
    except Exception:
        pass

    ok, _msg = _launch_ps_swap(str(target_new), relaunch=True)
    return bool(ok)
