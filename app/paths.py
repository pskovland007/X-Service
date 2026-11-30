import sys
from pathlib import Path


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


def get_config_path() -> Path:
    return get_app_dir() / "config.json"


def get_db_path() -> Path:
    return get_app_dir() / "cache.db"


def get_backups_dir() -> Path:
    return get_app_dir() / "backups"


def get_chat_files_dir() -> Path:
    d = get_app_dir() / "chat_files"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_typo_files_dir() -> Path:
    d = get_app_dir() / "typo_files"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_typo_order_dir(order_uid: str) -> Path:
    safe = "".join(ch for ch in str(order_uid or "order") if ch.isalnum() or ch in ("_", "-"))[:48] or "order"
    d = get_typo_files_dir() / safe
    d.mkdir(parents=True, exist_ok=True)
    return d
