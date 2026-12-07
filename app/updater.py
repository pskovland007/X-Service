import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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

MANIFEST_FILENAME = "_xservice_app_manifest.txt"

# Protected workstation files/folders that an update MUST NEVER delete or overwrite
PROTECTED_USER_ROOTS = {
    "config.json",
    "cache.db",
    "cache.db-wal",
    "cache.db-shm",
    "credentials.json",
    "backup",
    "chat_files",
    "typo_files",
    "logs",
}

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


def _is_win7_or_8() -> bool:
    if os.name == "nt":
        try:
            return sys.getwindowsversion().major < 10
        except Exception:
            pass
    return False


def _target_exe_asset_name() -> str:
    """Returns X-Service-Win7.exe on Windows 7/8 (major < 10), otherwise X-Service.exe."""
    if _is_win7_or_8():
        return "X-Service-Win7.exe"
    return EXE_ASSET_NAME


def _target_zip_asset_name() -> str:
    """Returns X-Service-Win7.zip on Windows 7/8 (major < 10), otherwise X-Service.zip."""
    if _is_win7_or_8():
        return "X-Service-Win7.zip"
    return "X-Service.zip"


def _preferred_asset_names() -> List[str]:
    """Prefers fast --onedir ZIP bundle when published; falls back seamlessly to legacy single .exe."""
    return [_target_zip_asset_name(), _target_exe_asset_name()]


def _local_new_zip_path(app_dir: Optional[Path] = None) -> Path:
    return (app_dir or get_app_dir()) / "X-Service.zip.new"


def _local_new_exe_path(app_dir: Optional[Path] = None) -> Path:
    return (app_dir or get_app_dir()) / f"{EXE_ASSET_NAME}.new"


def _is_zip_update_path(path: Path) -> bool:
    low = path.name.lower()
    if low.endswith(".zip") or low.endswith(".zip.new"):
        return True
    try:
        return path.exists() and zipfile.is_zipfile(str(path))
    except Exception:
        return False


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
    when antivirus briefly scans a freshly downloaded file.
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


def _release_has_any_asset(rel: Dict[str, Any], candidate_names: List[str]) -> bool:
    wants = {str(n or "").strip().lower() for n in (candidate_names or []) if str(n or "").strip()}
    if not wants:
        return True
    for a in (rel.get("assets") or []):
        aname = str(a.get("name") or "").strip().lower()
        if aname in wants and int(a.get("size") or 0) > 1_000_000:
            return True
    return False


def _pick_asset_from_release(
    rel: Dict[str, Any],
    candidate_names: List[str],
) -> Tuple[str, str, int, str]:
    """Returns (matched_asset_name, download_url, expected_size, sha_url) honoring priority order."""
    assets = rel.get("assets") or []
    by_low: Dict[str, Dict[str, Any]] = {}
    for a in assets:
        if isinstance(a, dict):
            k = str(a.get("name") or "").strip().lower()
            if k:
                by_low[k] = a

    for cand in candidate_names:
        low = str(cand or "").strip().lower()
        a = by_low.get(low)
        if a is not None and int(a.get("size") or 0) > 1_000_000:
            sha_a = by_low.get(f"{low}.sha256")
            return (
                str(a.get("name") or cand),
                str(a.get("browser_download_url") or ""),
                int(a.get("size") or 0),
                str(sha_a.get("browser_download_url") or "") if sha_a else "",
            )
    return "", "", 0, ""


def _select_newest_release(releases: Any, candidate_names: List[str]) -> Optional[Dict[str, Any]]:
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
    # Prefer the highest version whose ZIP or EXE asset is already built & attached!
    for r in valid:
        if _release_has_any_asset(r, candidate_names):
            return r
    return valid[0]


def _fetch_latest_release_info(candidate_names: Optional[List[str]] = None) -> Tuple[Optional[Dict[str, Any]], str]:
    """
    Fetches up to 25 recent releases from GitHub and picks the strictly highest semantic version
    that has our target ZIP (--onedir) or EXE (--onefile) asset attached.
    """
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"X-Service-Updater/{APP_VERSION}",
        "Cache-Control": "no-cache",
    }
    candidates = list(candidate_names) if candidate_names else _preferred_asset_names()
    last_err = ""

    url_list = f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=25"
    try:
        resp = requests.get(url_list, headers=headers, timeout=(10, 15))
        if resp.status_code == 200:
            best = _select_newest_release(resp.json(), candidates)
            if best is not None:
                return best, ""
            return None, "На GitHub пока нет опубликованных релизов."
        if resp.status_code == 403:
            return None, "GitHub временно ограничил число проверок (лимит API). Попробуйте через пару минут."
        last_err = f"HTTP {resp.status_code}"
    except Exception as exc:
        last_err = str(exc)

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
        candidates = _preferred_asset_names()
        data, err = _fetch_latest_release_info(candidates)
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

        asset_name, download_url, expected_size, sha_url = _pick_asset_from_release(data, candidates)
        if not download_url:
            self.check_failed.emit(
                f"Найден релиз v{clean_new}, но файл обновления ({candidates[0]} / {candidates[-1]}) ещё собирается."
            )
            return

        is_zip_pkg = asset_name.lower().endswith(".zip")
        app_dir = get_app_dir()
        target_new = _local_new_zip_path(app_dir) if is_zip_pkg else _local_new_exe_path(app_dir)
        other_new = _local_new_exe_path(app_dir) if is_zip_pkg else _local_new_zip_path(app_dir)
        tmp_prefix = "X-Service.zip" if is_zip_pkg else EXE_ASSET_NAME
        tmp_part = app_dir / f"{tmp_prefix}.{clean_new}.part"

        if (
            not self.manual
            and self.already_downloaded_version
            and parse_version(clean_new) <= parse_version(self.already_downloaded_version)
            and target_new.exists()
        ):
            self.up_to_date.emit(self.already_downloaded_version)
            return

        base_headers = {"User-Agent": f"X-Service-Updater/{APP_VERSION}"}
        expected_sha = _fetch_expected_sha256(sha_url, base_headers)

        # Clean stale .part files from older versions
        for pat in (f"{EXE_ASSET_NAME}*.part", "X-Service.zip*.part"):
            for old_part in app_dir.glob(pat):
                if old_part != tmp_part:
                    _safe_unlink(old_part, retries=2, delay=0.15)

        # Already downloaded and verified?
        if target_new.exists() and expected_size > 1_000_000:
            try:
                if target_new.stat().st_size == expected_size:
                    sha_ok = (not expected_sha) or (_sha256_file(target_new) == expected_sha)
                    zip_ok = (not is_zip_pkg) or _verify_zip_integrity(target_new)
                    if sha_ok and zip_ok:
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

        if is_zip_pkg:
            self.status_update.emit(f"Проверка архива v{clean_new}...")
            if not _verify_zip_integrity(tmp_part):
                _safe_unlink(tmp_part)
                self.check_failed.emit("Архив обновления повреждён. Повторите загрузку.")
                return

        self.status_update.emit(f"Подготовка файла v{clean_new}...")
        _safe_replace(tmp_part, target_new, retries=12, delay=0.45)
        _write_pending_update_version(target_new, clean_new)

        # Clean obsolete pending update file of the other format (e.g. old .exe.new when .zip.new arrived)
        _safe_unlink(other_new, retries=2, delay=0.1)
        _safe_unlink(_pending_version_file(other_new), retries=2, delay=0.1)
        _safe_unlink(_pending_attempt_file(other_new), retries=2, delay=0.1)

        self.download_progress.emit(clean_new, 100)
        self.update_ready.emit(clean_new, str(target_new))


def _verify_zip_integrity(zip_path: Path) -> bool:
    try:
        with zipfile.ZipFile(str(zip_path), "r") as zf:
            names = zf.namelist()
            if not names:
                return False
            has_exe = any(n.lower().endswith(".exe") for n in names)
            if not has_exe:
                return False
            return zf.testzip() is None
    except Exception:
        return False


def _stage_zip_bundle(
    zip_path: Path,
    current_exe_name: str,
    work_dir: Optional[Path] = None,
) -> Tuple[Optional[Path], Optional[Path], str]:
    """
    Extracts an --onedir ZIP bundle into a clean staging directory (preferring work_dir on the same
    NTFS volume so Move-Item is atomic & instant and avoids Windows %TEMP% 8.3 short-path mismatches!),
    normalizes the root EXE filename to match `current_exe_name`, and writes a manifest.
    Returns (stage_container_dir, stage_root_dir, error_msg).
    """
    base_stage = work_dir if (work_dir is not None and work_dir.exists()) else Path(tempfile.gettempdir())
    stage_container = (base_stage / f"_xservice_upd_stage_{os.getpid()}_{int(time.time())}").resolve()
    try:
        if stage_container.exists():
            shutil.rmtree(stage_container, ignore_errors=True)
        stage_container.mkdir(parents=True, exist_ok=True)

        with zipfile.ZipFile(str(zip_path), "r") as zf:
            for member in zf.infolist():
                # Zip-slip path traversal guard
                rel = Path(member.filename)
                if rel.is_absolute() or ".." in rel.parts:
                    continue
                zf.extract(member, str(stage_container))

        # Locate actual root directory containing the .exe (handles flat ZIP or single top-level folder)
        stage_root = stage_container
        top_exes = [p for p in stage_root.iterdir() if p.is_file() and p.suffix.lower() == ".exe"]
        if not top_exes:
            subdirs = [p for p in stage_root.iterdir() if p.is_dir()]
            for sd in subdirs:
                if any(p.is_file() and p.suffix.lower() == ".exe" for p in sd.iterdir()):
                    stage_root = sd
                    top_exes = [p for p in stage_root.iterdir() if p.is_file() and p.suffix.lower() == ".exe"]
                    break

        if not top_exes:
            shutil.rmtree(stage_container, ignore_errors=True)
            return None, None, "В архиве обновления не найден исполняемый файл .exe."

        # Strip any accidental user-data files from staging so user workstation files can NEVER be overwritten
        for child in list(stage_root.iterdir()):
            if child.name.lower() in PROTECTED_USER_ROOTS:
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    _safe_unlink(child, retries=2, delay=0.1)

        # Ensure the staged main EXE matches the running EXE filename so shortcuts/autostart never break
        want_name = str(current_exe_name or _target_exe_asset_name()).strip()
        if want_name and not (stage_root / want_name).exists():
            src_exe = None
            for cand in top_exes:
                if cand.name.lower().startswith("x-service"):
                    src_exe = cand
                    break
            if src_exe is None:
                src_exe = top_exes[0]
            try:
                src_exe.rename(stage_root / want_name)
            except Exception:
                pass

        # Write relative file manifest so future --onedir updates can clean up obsolete DLLs safely
        rel_files: List[str] = []
        for root_d, _dirs, files in os.walk(str(stage_root)):
            for fn in files:
                full = Path(root_d) / fn
                rel_p = str(full.relative_to(stage_root)).replace("/", "\\")
                if rel_p.lower() != MANIFEST_FILENAME.lower():
                    rel_files.append(rel_p)
        rel_files.sort()
        (stage_root / MANIFEST_FILENAME).write_text("\n".join(rel_files), encoding="utf-8")

        stage_root_res = stage_root.resolve()
        staged_internal = stage_root_res / "_internal"
        if staged_internal.exists():
            py_dlls = list(staged_internal.glob("python3*.dll"))
            if not py_dlls:
                shutil.rmtree(stage_container, ignore_errors=True)
                return None, None, "В распакованном обновлении повреждена папка _internal (нет python3*.dll)."
        return stage_container.resolve(), stage_root_res, ""
    except Exception as exc:
        shutil.rmtree(stage_container, ignore_errors=True)
        return None, None, f"Не удалось распаковать архив обновления: {exc}"


def _ps_escape(s: str) -> str:
    return s.replace("'", "''")


def _spawn_hidden_powershell(ps_script: str, work_dir: Path) -> Tuple[bool, str]:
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


def _build_wait_pids_ps(pid: int, ppid: int) -> str:
    return f"""$pids = @({pid}, {ppid}) | Where-Object {{ $_ -gt 0 }}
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
Start-Sleep -Milliseconds 450"""


def _launch_ps_exe_swap(new_path: Path, relaunch: bool = True) -> Tuple[bool, str]:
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

    ver_file = _pending_version_file(new_path)
    att_file = _pending_attempt_file(new_path)

    ps_script = f"""$ErrorActionPreference = 'SilentlyContinue'
{clear_vars_ps}
$newExe = '{_ps_escape(str(new_path))}'
$verFile = '{_ps_escape(str(ver_file))}'
$attFile = '{_ps_escape(str(att_file))}'
$curExe = '{_ps_escape(str(current_exe))}'
$workDir = '{_ps_escape(str(work_dir))}'

{_build_wait_pids_ps(pid, ppid)}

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

Remove-Item -LiteralPath $verFile -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $attFile -Force -ErrorAction SilentlyContinue

{relaunch_block}

Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force -ErrorAction SilentlyContinue
"""
    return _spawn_hidden_powershell(ps_script, work_dir)


def _launch_ps_zip_swap(zip_path: Path, relaunch: bool = True) -> Tuple[bool, str]:
    current_exe = Path(sys.executable).resolve()
    work_dir = current_exe.parent.resolve()
    pid = os.getpid()
    ppid = os.getppid() if hasattr(os, "getppid") else 0

    stage_container, stage_root, err = _stage_zip_bundle(zip_path, current_exe.name, work_dir=work_dir)
    if stage_container is None or stage_root is None:
        return False, err or "Не удалось подготовить файлы обновления."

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

    ver_file = _pending_version_file(zip_path)
    att_file = _pending_attempt_file(zip_path)
    manifest_dst = work_dir / MANIFEST_FILENAME
    manifest_src = stage_root / MANIFEST_FILENAME
    protected_ps = ", ".join(f"'{_ps_escape(x)}'" for x in sorted(PROTECTED_USER_ROOTS))

    ps_script = f"""$ErrorActionPreference = 'SilentlyContinue'
{clear_vars_ps}
$zipFile = '{_ps_escape(str(zip_path))}'
$verFile = '{_ps_escape(str(ver_file))}'
$attFile = '{_ps_escape(str(att_file))}'
$stageContainer = '{_ps_escape(str(stage_container))}'
$stageRoot = '{_ps_escape(str(stage_root))}'
$curExe = '{_ps_escape(str(current_exe))}'
$workDir = '{_ps_escape(str(work_dir))}'
$oldManifest = '{_ps_escape(str(manifest_dst))}'
$newManifest = '{_ps_escape(str(manifest_src))}'
$protected = @({protected_ps})

# Resolve real NTFS long paths to eliminate Windows 8.3 short-path (~1) substring bugs forever
try {{ $stageRoot = (Get-Item -LiteralPath $stageRoot).FullName.TrimEnd('\') }} catch {{}}
try {{ $workDir = (Get-Item -LiteralPath $workDir).FullName.TrimEnd('\') }} catch {{}}

{_build_wait_pids_ps(pid, ppid)}

# Kill any remaining X-Service process running from this exact workDir so _internal isn't locked
try {{
    Get-Process -Name 'X-Service*' -ErrorAction SilentlyContinue | ForEach-Object {{
        try {{
            if ($_.Path -and $_.Path.ToLower().StartsWith($workDir.ToLower())) {{
                Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
            }}
        }} catch {{}}
    }}
}} catch {{}}
Start-Sleep -Milliseconds 350

$stagedInternal = Join-Path $stageRoot '_internal'
$dstInternal = Join-Path $workDir '_internal'
$bakInternal = Join-Path $workDir '_internal_upd_bak'
$swapOk = $true

# Step 1: Atomic swap of _internal directory (instant rename on same volume + automatic rollback!)
if (Test-Path -LiteralPath $stagedInternal) {{
    if (Test-Path -LiteralPath $bakInternal) {{
        Remove-Item -LiteralPath $bakInternal -Recurse -Force -ErrorAction SilentlyContinue
    }}
    $movedOld = $false
    if (Test-Path -LiteralPath $dstInternal) {{
        for ($k = 0; $k -lt 25; $k++) {{
            try {{
                Move-Item -LiteralPath $dstInternal -Destination $bakInternal -Force -ErrorAction Stop
                $movedOld = $true
                break
            }} catch {{
                Start-Sleep -Milliseconds 300
            }}
        }}
        if (-not $movedOld) {{
            $swapOk = $false
        }}
    }}
    if ($swapOk) {{
        $movedNew = $false
        for ($k = 0; $k -lt 20; $k++) {{
            try {{
                Move-Item -LiteralPath $stagedInternal -Destination $dstInternal -Force -ErrorAction Stop
                $movedNew = $true
                break
            }} catch {{
                Start-Sleep -Milliseconds 250
            }}
        }}
        if (-not $movedNew) {{
            # Rollback old _internal immediately so app stays 100% bootable!
            if ($movedOld -and (Test-Path -LiteralPath $bakInternal) -and (-not (Test-Path -LiteralPath $dstInternal))) {{
                Move-Item -LiteralPath $bakInternal -Destination $dstInternal -Force -ErrorAction SilentlyContinue
            }}
            $swapOk = $false
        }}
    }}
}}

# Step 2: Copy/replace remaining root files (X-Service.exe, manifest, etc.) — never touching protected user data
if ($swapOk) {{
    $srcItems = Get-ChildItem -LiteralPath $stageRoot -Recurse | Where-Object {{ -not $_.PSIsContainer }}
    foreach ($f in $srcItems) {{
        if ($f.FullName.Length -le $stageRoot.Length) {{ continue }}
        if (-not $f.FullName.ToLower().StartsWith($stageRoot.ToLower())) {{ continue }}
        $rel = $f.FullName.Substring($stageRoot.Length).TrimStart('\')
        $top = ($rel.Split('\')[0]).ToLower()
        if ($protected -contains $top) {{ continue }}
        if ($top -eq '_internal') {{ continue }}
        $dst = Join-Path $workDir $rel
        $dstDir = Split-Path -Parent $dst
        if ($dstDir -and (-not (Test-Path -LiteralPath $dstDir))) {{
            New-Item -ItemType Directory -Path $dstDir -Force -ErrorAction SilentlyContinue | Out-Null
        }}
        for ($j = 0; $j -lt 25; $j++) {{
            try {{
                Copy-Item -LiteralPath $f.FullName -Destination $dst -Force -ErrorAction Stop
                break
            }} catch {{
                Start-Sleep -Milliseconds 300
            }}
        }}
    }}
}}

# Cleanup backup & staging only after verifying _internal is intact
if ($swapOk) {{
    if (Test-Path -LiteralPath $bakInternal) {{
        Remove-Item -LiteralPath $bakInternal -Recurse -Force -ErrorAction SilentlyContinue
    }}
    Remove-Item -LiteralPath $zipFile -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $verFile -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $attFile -Force -ErrorAction SilentlyContinue
}}
Remove-Item -LiteralPath $stageContainer -Recurse -Force -ErrorAction SilentlyContinue

{relaunch_block}

Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force -ErrorAction SilentlyContinue
"""
    return _spawn_hidden_powershell(ps_script, work_dir)


def _launch_ps_swap(new_pkg_path: str, relaunch: bool = True) -> Tuple[bool, str]:
    new_path = Path(new_pkg_path)
    if not new_path.exists():
        return False, "Файл обновления не найден."

    if not is_frozen() or os.name != "nt":
        return False, f"Обновление скачано в:\n{new_path}\n(Автозамена работает в собранном .exe на Windows.)"

    if _is_zip_update_path(new_path):
        return _launch_ps_zip_swap(new_path, relaunch=relaunch)
    return _launch_ps_exe_swap(new_path, relaunch=relaunch)


def apply_update_and_restart(new_exe_path: str) -> Tuple[bool, str]:
    return _launch_ps_swap(new_exe_path, relaunch=True)


def apply_update_silently_on_exit(new_exe_path: str) -> Tuple[bool, str]:
    """Silently applies downloaded .zip.new or .exe.new when user closes the app normally."""
    return _launch_ps_swap(new_exe_path, relaunch=False)


def _pending_version_file(new_pkg_path: Path) -> Path:
    return new_pkg_path.with_name(new_pkg_path.name + ".ver")


def _pending_attempt_file(new_pkg_path: Path) -> Path:
    return new_pkg_path.with_name(new_pkg_path.name + ".attempt")


def _write_pending_update_version(new_pkg_path: Path, ver_str: str) -> None:
    try:
        _pending_version_file(new_pkg_path).write_text(str(ver_str or "").strip(), encoding="utf-8")
        _safe_unlink(_pending_attempt_file(new_pkg_path), retries=2, delay=0.1)
    except Exception:
        pass


def _try_apply_single_pending(target_new: Path) -> bool:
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

    if _is_zip_update_path(target_new) and not _verify_zip_integrity(target_new):
        _safe_unlink(target_new, retries=2, delay=0.1)
        _safe_unlink(ver_file, retries=2, delay=0.1)
        return False

    try:
        att_file.write_text(f"{now_ts:.2f}", encoding="utf-8")
    except Exception:
        pass

    ok, _msg = _launch_ps_swap(str(target_new), relaunch=True)
    return bool(ok)


def apply_pending_update_on_startup() -> bool:
    """
    If a newer X-Service.zip.new (--onedir) or X-Service.exe.new (--onefile) was already downloaded
    during a previous session, forces the swap immediately on next startup and relaunches into the new version.
    """
    if not is_frozen() or os.name != "nt":
        return False
    app_dir = get_app_dir()
    for cand in (_local_new_zip_path(app_dir), _local_new_exe_path(app_dir)):
        if _try_apply_single_pending(cand):
            return True
    return False
