import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_app_dir() -> Path:
    """Directory next to X-Service.exe (portable mode) or project root in dev."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_resource_dir() -> Path:
    """Directory containing bundled read-only assets."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def get_icon_png() -> Path:
    return get_resource_dir() / "assets" / "icon.png"


def get_icon_ico() -> Path:
    return get_resource_dir() / "assets" / "icon.ico"


def get_arrow_down_png() -> Path:
    return get_resource_dir() / "assets" / "arrow_down.png"


def get_arrow_up_png() -> Path:
    return get_resource_dir() / "assets" / "arrow_up.png"


def get_chat_sound_wav() -> Optional[Path]:
    """
    Returns custom chat_sound.wav / icq.wav placed next to X-Service.exe if present,
    otherwise the bundled classic ICQ-style assets/icq_uhoh.wav.
    """
    app_dir = get_app_dir()
    for custom_name in ("chat_sound.wav", "icq.wav", "uh-oh.wav"):
        cand = app_dir / custom_name
        if cand.is_file():
            return cand
    bundled = get_resource_dir() / "assets" / "icq_uhoh.wav"
    if bundled.is_file():
        return bundled
    return None


def get_typo_sound_wav() -> Optional[Path]:
    """
    Returns custom typo_sound.wav / bubble.wav placed next to X-Service.exe if present,
    otherwise the bundled Typography bubble sound assets/typo_bubble.wav.
    """
    app_dir = get_app_dir()
    for custom_name in ("typo_sound.wav", "bubble.wav"):
        cand = app_dir / custom_name
        if cand.is_file():
            return cand
    bundled = get_resource_dir() / "assets" / "typo_bubble.wav"
    if bundled.is_file():
        return bundled
    return None


def get_config_path() -> Path:
    return get_app_dir() / "config.json"


def get_db_path() -> Path:
    return get_app_dir() / "cache.db"


def get_backups_dir() -> Path:
    return get_app_dir() / "backups"


def get_recovery_journal_path() -> Path:
    """Append-only local recovery journal (JSONL) — never cleared by cloud sync."""
    d = get_backups_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / "recovery_journal.jsonl"


def get_logs_dir() -> Path:
    d = get_app_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_chat_files_dir() -> Path:
    d = get_app_dir() / "chat_files"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_typo_files_dir() -> Path:
    d = get_app_dir() / "typo_files"
    d.mkdir(parents=True, exist_ok=True)
    return d


_WIN_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
}
_GENERIC_CLIENT_NAMES = {
    "", "физ. лицо", "физ лицо", "физлицо", "фл", "ф/л", "ф\л", "ф.л", "ф.л.",
    "ч/л", "частное лицо", "без клиента", "без имени", "клиент", "-", "—",
}


def _sanitize_folder_segment(text: str, max_len: int = 52) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", str(text or ""))
    s = re.sub(r"\s+", " ", s).strip(" ._-")
    if len(s) > max_len:
        s = s[:max_len].rstrip(" ._-")
    if s.upper() in _WIN_RESERVED_NAMES:
        s = f"_{s}"
    return s


def _extract_iso_date_folder(created_at: str) -> str:
    s = str(created_at or "").strip()
    m_ru = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", s)
    if m_ru:
        dd, mm, yyyy = int(m_ru.group(1)), int(m_ru.group(2)), int(m_ru.group(3))
        if 1 <= mm <= 12 and 1 <= dd <= 31:
            return f"{yyyy:04d}-{mm:02d}-{dd:02d}"
    m_iso = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m_iso:
        yyyy, mm, dd = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        if 1 <= mm <= 12 and 1 <= dd <= 31:
            return f"{yyyy:04d}-{mm:02d}-{dd:02d}"
    return datetime.now().strftime("%Y-%m-%d")


def get_typo_order_dir(
    order_uid: str,
    order_num: int = 0,
    client: str = "",
    phone: str = "",
    created_at: str = "",
    create: bool = True,
) -> Path:
    """
    Variant 3 folder layout (without month folder):
        typo_files\YYYY-MM-DD\№14 — Иванов\
    Falls back to phone if client is empty/'Физ. лицо', or 'Без имени' if both are empty.
    Preserves backward compatibility with legacy typo_files\<order_uid> folders.
    """
    base_dir = get_typo_files_dir()
    safe_uid = "".join(ch for ch in str(order_uid or "order") if ch.isalnum() or ch in ("_", "-"))[:48] or "order"

    num = int(order_num or 0)
    if num > 0:
        date_folder = _extract_iso_date_folder(created_at)
        cl_raw = str(client or "").strip()
        ph_raw = str(phone or "").strip()
        if cl_raw.lower() in _GENERIC_CLIENT_NAMES:
            label = _sanitize_folder_segment(ph_raw) if ph_raw else ""
        else:
            label = _sanitize_folder_segment(cl_raw)
        if not label:
            label = "Без имени"
        folder_name = f"№{num} — {label}"
        target = base_dir / date_folder / folder_name
        if create:
            target.mkdir(parents=True, exist_ok=True)
        return target

    # Draft / legacy fallback
    legacy = base_dir / safe_uid
    if legacy.exists():
        return legacy
    date_folder = _extract_iso_date_folder(created_at)
    draft_dir = base_dir / date_folder / f"_черновик_{safe_uid[:10]}"
    if create:
        draft_dir.mkdir(parents=True, exist_ok=True)
    return draft_dir
