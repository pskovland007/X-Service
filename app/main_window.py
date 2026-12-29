from html import escape
import json
import os
import random
import threading
import time
from datetime import datetime
import sys
from typing import Any, Dict, List, Optional, Tuple, Set

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QAbstractTableModel, QModelIndex, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QIcon, QPainter, QPainterPath, QPen, QPixmap, QRegion
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QDialog,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QStatusBar,
    QSystemTrayIcon,
    QTabBar,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.avatars import render_avatar_icon, render_avatar_pixmap
from app.cache_db import CacheDB, is_individual_client, make_audit_record_key
from app.chat_stickers import sticker_preview_text
from app.lan_chat import DEFAULT_CHAT_PORT, LanChatService
from app.lan_presence import LanPresenceService
from app.motivation import motivation_confirm_label, pick_motivation_message, plan_daily_motivation_minutes, render_motivation_icon
from app.config import AppConfig
from app.date_utils import date_sort_key, normalize_date_str
from app.employee_tab import EmployeeTab, _norm_org_key
from app.logger import get_logger
from app.diag_export import install_global_diag_hooks
from app.net_bypass import stop_local_bypass_proxy
from app.paths import get_app_dir, get_chat_sound_wav, get_icon_ico, get_icon_png, get_typo_sound_wav
from app.price_tab import PriceTab
from app.computers_tab import ComputersTab
from app.printers_tab import PrintersSearchTab, PrintersTab
from app.reports_tab import ReportsTab
from app.typo_data import TYPO_STATUS_LABELS
from app.typo_tab import TypographyTab
from app.sheets_api import SheetsClient
from app.table_prefs import DENSITY_ROW_HEIGHT
from app.themes import get_theme_palette
from app.ui_scale import clamp_ui_scale_pct, relaunch_application
from app.updater import UpdateCheckerThread, apply_update_and_restart, apply_update_silently_on_exit, parse_version
from app.version import APP_NAME, APP_VERSION
from app.widgets import (
    FL_DISPLAY,
    ROLE_CLIENT_GROUP_PARITY,
    ROLE_COMMENT,
    ROLE_IS_BILLED,
    ROLE_IS_END_CLIENT,
    ROLE_IS_NEW_CLIENT,
    ROLE_DAY_HEADER,
    ROLE_DAY_HEADER_COUNT,
    ROLE_IS_NEW_DAY,
    ROLE_PENDING,
    ROLE_WEAR,
    WEAR_LABELS,
    StyledTableDelegate,
    TableGearOverlay,
    UnifiedSelectBox,
    format_russian_day_banner,
    make_alert_icon,
    make_toolbar_gear_button,
    make_badged_app_icon,
    make_bell_icon,
    make_clean_files_icon,
    make_unread_alert_icon,
    make_color_dot_icon,
    make_plus_icon,
    setup_persistent_header,
)

SEARCH_PALETTE = {
    "bg": "#F0F4F2",
    "card": "#F5FAF7",
    "border": "#C5D8CD",
    "header": "#145A32",
    "selection": "#D4EFDF",
    "selection_text": "#145A32",
    "dot": "#2ECC71",
}


class GlobalSearchModel(QAbstractTableModel):
    HEADERS = ["Файл", "Лист", "Клиент", "Картридж", "№", "Вып. работа", "Мастер", "Износ"]

    def __init__(self, prefs: Dict[str, Any], parent=None):
        super().__init__(parent)
        self._raw_rows: List[Dict[str, Any]] = []
        self._rows: List[Dict[str, Any]] = []
        self._meta: List[Dict[str, Any]] = []
        self._prefs: Dict[str, Any] = prefs

    def set_prefs(self, prefs: Dict[str, Any]) -> None:
        self._prefs = prefs
        if self._rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._rows) - 1, len(self.HEADERS) - 1))

    def set_rows(self, rows: List[Dict[str, Any]]) -> None:
        self.beginResetModel()
        self._raw_rows = list(rows or [])
        self._build_display_rows()
        self.endResetModel()

    def _build_display_rows(self) -> None:
        display: List[Dict[str, Any]] = []
        meta: List[Dict[str, Any]] = []

        groups: List[Tuple[str, str, List[Dict[str, Any]]]] = []
        for rec in self._raw_rows:
            scope = f"{rec.get('file_id')}|{rec.get('sheet_name')}"
            raw_d = normalize_date_str(str(rec.get("date_str") or ""))
            d_key = date_sort_key(raw_d) if raw_d else ""
            g_key = f"{scope}|{d_key}"
            if groups and groups[-1][0] == g_key:
                groups[-1][2].append(rec)
            else:
                groups.append((g_key, raw_d, [rec]))

        for _g_key, d_str, grp_recs in groups:
            banner_lbl = format_russian_day_banner(d_str)
            fn_lbl = str(grp_recs[0].get("file_name") or "").strip()
            sh_lbl = str(grp_recs[0].get("sheet_name") or "").strip()
            if fn_lbl or sh_lbl:
                scope_lbl = f"{fn_lbl} / {sh_lbl}" if (fn_lbl and sh_lbl) else (fn_lbl or sh_lbl)
                banner_lbl = f"{banner_lbl}  •  {scope_lbl}"
            display.append(
                {
                    "_is_day_header": True,
                    "date_str": d_str,
                    "header_label": banner_lbl,
                    "day_count": len(grp_recs),
                }
            )
            meta.append(
                {
                    "is_day_header": True,
                    "is_new_day": False,
                    "is_new_client": False,
                    "is_end_client": False,
                    "parity": 0,
                }
            )

            parity = 0
            prev_client = ""
            day_start_idx = len(meta)
            for idx_in_day, rec in enumerate(grp_recs):
                c_key = _norm_org_key(str(rec.get("org") or ""))
                org_exp = int(rec.get("org_explicit", -1))
                if idx_in_day == 0:
                    is_new_client = True
                elif org_exp == 1:
                    is_new_client = True
                elif org_exp == 0:
                    is_new_client = False
                else:
                    is_new_client = c_key != prev_client

                if idx_in_day > 0 and is_new_client:
                    parity = 1 - parity

                display.append(rec)
                meta.append(
                    {
                        "is_day_header": False,
                        "is_new_day": False,
                        "is_new_client": is_new_client,
                        "is_end_client": False,
                        "parity": parity,
                    }
                )
                prev_client = c_key

            day_end_idx = len(meta)
            for k in range(day_start_idx, day_end_idx):
                if k == day_end_idx - 1 or meta[k + 1]["is_new_client"]:
                    meta[k]["is_end_client"] = True

        self._rows = display
        self._meta = meta

    def is_day_header_row(self, row: int) -> bool:
        if 0 <= row < len(self._meta):
            return bool(self._meta[row].get("is_day_header", False))
        return False

    def is_new_day_row(self, row: int) -> bool:
        return False

    def client_batch_row_indices(self, row: int) -> List[int]:
        """Returns all consecutive data row indices belonging to the same client batch on that day/sheet."""
        n = len(self._rows)
        if not (0 <= row < n) or len(self._meta) != n or self.is_day_header_row(row):
            return []
        start = row
        while start > 0 and not self.is_day_header_row(start - 1) and not self._meta[start].get("is_new_client", True):
            start -= 1
        end = row
        while end + 1 < n and not self.is_day_header_row(end + 1) and not self._meta[end + 1].get("is_new_client", True):
            end += 1
        return list(range(start, end + 1))

    def all_rows(self) -> List[Dict[str, Any]]:
        return list(self._raw_rows)

    def row_at(self, row: int) -> Optional[Dict[str, Any]]:
        if 0 <= row < len(self._rows):
            r = self._rows[row]
            if r.get("_is_day_header"):
                return None
            return r
        return None

    def flags(self, index: QModelIndex):
        _item_flag = getattr(Qt, "ItemFlag", Qt)
        if not index.isValid():
            return _item_flag.NoItemFlags
        if self.is_day_header_row(index.row()):
            return _item_flag.ItemIsEnabled
        return super().flags(index)

    def rowCount(self, parent=QModelIndex()) -> int:
        return len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self.HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row_idx = index.row()
        rec = self._rows[row_idx]
        m = self._meta[row_idx] if row_idx < len(self._meta) else {}

        if rec.get("_is_day_header"):
            if role == ROLE_DAY_HEADER:
                return str(rec.get("header_label") or "")
            if role == ROLE_DAY_HEADER_COUNT:
                return int(rec.get("day_count") or 0)
            return None

        col = index.column()

        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return rec.get("file_name", "")
            if col == 1:
                return rec.get("sheet_name", "")
            if col == 2:
                org = str(rec.get("org") or "")
                disp = FL_DISPLAY if is_individual_client(org) else org
                if not m.get("is_new_client", True):
                    return ""
                return disp
            if col == 3:
                return rec.get("cartridge", "")
            if col == 4:
                return rec.get("number", "")
            if col == 5:
                return rec.get("work", "")
            if col == 6:
                return rec.get("master", "")
            return ""

        if role == Qt.ItemDataRole.FontRole:
            scale = max(0.85, min(1.4, float(self._prefs.get("scale_pct", 100)) / 100.0))
            pt = max(8.0, round(10.0 * scale, 1))
            family = (
                "Consolas"
                if (col == 4 and self._prefs.get("mono_number", False))
                else str(self._prefs.get("font_family", "Segoe UI"))
            )
            f = QFont(family)
            f.setPointSizeF(pt)
            return f

        if role == ROLE_DAY_HEADER:
            return ""
        if role == ROLE_IS_NEW_DAY:
            return False
        if role == ROLE_IS_NEW_CLIENT:
            return bool(m.get("is_new_client", True))
        if role == ROLE_IS_END_CLIENT:
            return bool(m.get("is_end_client", True))
        if role == ROLE_CLIENT_GROUP_PARITY:
            return int(m.get("parity", 0))
        if role == ROLE_IS_BILLED:
            return bool(rec.get("billed"))
        if role == ROLE_COMMENT:
            return str(rec.get("comment") or "").strip()
        if role == ROLE_WEAR:
            return int(rec.get("wear") or 0)
        if role == ROLE_PENDING:
            return bool(rec.get("pending"))

        if role == Qt.ItemDataRole.ForegroundRole and rec.get("pending") and col != 2:
            return QBrush(QColor("#7D6608"))

        if role == Qt.ItemDataRole.ToolTipRole:
            if col == 7:
                rec_parts: List[str] = []
                if rec.get("details_json"):
                    try:
                        d_obj = json.loads(rec["details_json"])
                        if isinstance(d_obj, dict):
                            rec_parts = [str(x).strip() for x in (d_obj.get("recommended_parts") or []) if str(x).strip()]
                    except Exception:
                        rec_parts = []
                if not rec_parts:
                    return None
                return (
                    "<div style='color:#9A5B06;font-weight:700;margin-bottom:2px;'>Рекомендуется заменить:</div>"
                    f"<div style='color:#1C2833;'>{escape(', '.join(rec_parts))}</div>"
                )
            comment = str(rec.get("comment") or "").strip()
            if not comment:
                return None
            return (
                "<div style='color:#B9770E;font-weight:700;margin-bottom:2px;'>Комментарий:</div>"
                f"<div style='color:#1C2833;'>{escape(comment)}</div>"
            )

        return None

class SyncWorker(QThread):
    progress = Signal(str)
    finished_ok = Signal(str, bool, object)
    failed = Signal(str, bool)

    def __init__(
        self,
        sheets: SheetsClient,
        config: AppConfig,
        cache_db: CacheDB,
        target_file_id: str = "",
        only_flush_queue: bool = False,
        include_shared: bool = True,
        force_shared: bool = False,
    ):
        super().__init__()
        self.sheets = sheets
        self.config = config
        self.cache_db = cache_db
        self.target_file_id = target_file_id
        self.only_flush_queue = only_flush_queue
        self.include_shared = include_shared
        self.force_shared = force_shared

    def run(self) -> None:
        try:
            self.sheets.last_changed_file_ids = set()
            self.sheets.last_flushed_file_ids = set()

            tables = self.config.get_tables()
            sys_tbl = self.config.get_system_table()
            prn_tbl = self.config.get_printers_table()
            if prn_tbl and str(prn_tbl.get("spreadsheet_id") or "") == "LOCAL_PRINTERS_TEST":
                prn_tbl = None
            comp_tbl = self.config.get_computers_table()
            if comp_tbl and str(comp_tbl.get("spreadsheet_id") or "") == "LOCAL_COMPUTERS_TEST":
                comp_tbl = None
            if not tables and not prn_tbl and not comp_tbl and not sys_tbl:
                self.finished_ok.emit("Подключите Google Таблицу в Настройках", True, {"changed": set(), "flushed": set(), "synced": set(), "typo": False})
                return

            flushed, remaining, err = self.sheets.flush_pending_ops(self.cache_db)
            if remaining > 0:
                self.failed.emit(err or "Нет связи с Google", True)
                return

            flushed_ids = set(self.sheets.last_flushed_file_ids)
            if self.only_flush_queue:
                msg = f"Отправлено изменений: {flushed}" if flushed else "Нет несохранённых изменений"
                self.finished_ok.emit(msg, True, {"changed": set(), "flushed": flushed_ids, "synced": set(), "typo": False})
                return

            active_year = str(self.config.get("active_year", "2027"))
            prn_active_sheet = self.config.get_printers_active_sheet()
            comp_active_sheet = self.config.get_computers_active_sheet()
            main_tbl = self.config.get_main_table()
            typo_synced = False
            price_synced = False
            catalogs_synced = False
            registry_updated = False
            unfinished_synced = False
            if main_tbl and self.include_shared:
                self.progress.emit("Синхронизация справочников...")
                f_sh = bool(self.force_shared)
                if self.sheets.should_run_shared_task("tables_registry", 300.0, force=f_sh):
                    try:
                        if self.sheets.sync_tables_registry(main_tbl):
                            registry_updated = True
                            tables = self.config.get_tables()
                            prn_tbl = self.config.get_printers_table()
                            if prn_tbl and str(prn_tbl.get("spreadsheet_id") or "") == "LOCAL_PRINTERS_TEST":
                                prn_tbl = None
                            active_year = str(self.config.get("active_year", "2027"))
                            prn_active_sheet = self.config.get_printers_active_sheet()
                            comp_tbl = self.config.get_computers_table()
                            if comp_tbl and str(comp_tbl.get("spreadsheet_id") or "") == "LOCAL_COMPUTERS_TEST":
                                comp_tbl = None
                            comp_active_sheet = self.config.get_computers_active_sheet()
                    except Exception:
                        pass
                if self.sheets.should_run_shared_task("shared_lists", 300.0, force=f_sh):
                    try:
                        self.sheets.sync_shared_lists(main_tbl, push_local=False)
                    except Exception:
                        pass
                if self.sheets.should_run_shared_task("unfinished_marks", 180.0, force=f_sh):
                    try:
                        if self.sheets.sync_unfinished_marks(main_tbl, self.cache_db):
                            unfinished_synced = True
                    except Exception:
                        pass
                try:
                    catalogs_synced = bool(self.sheets.sync_catalogs_sheet(main_tbl, self.cache_db))
                except Exception:
                    pass
                if self.sheets.should_run_shared_task("price", 300.0, force=f_sh):
                    try:
                        self.sheets.sync_price_sheet(main_tbl, self.cache_db)
                        if getattr(self.sheets, "last_price_changed", False):
                            price_synced = True
                    except Exception:
                        pass
                if self.sheets.should_run_shared_task("audit", 300.0, force=f_sh):
                    try:
                        self.sheets.sync_audit_sheet(main_tbl, self.cache_db)
                    except Exception:
                        pass
                if self.sheets.should_run_shared_task("profiles", 300.0, force=f_sh):
                    try:
                        self.sheets.sync_profiles_sheet(main_tbl, self.cache_db)
                    except Exception:
                        pass
                if self.sheets.should_run_shared_task("arcade", 600.0, force=f_sh):
                    try:
                        self.sheets.sync_arcade_sheet(main_tbl, self.cache_db)
                    except Exception:
                        pass
                if self.sheets.should_run_shared_task("workload", 180.0, force=f_sh):
                    try:
                        self.sheets.sync_workload_sheet(main_tbl, self.cache_db)
                    except Exception:
                        pass
                if self.sheets.should_run_shared_task("typo_services", 300.0, force=f_sh):
                    try:
                        self.sheets.sync_typo_services_sheet(main_tbl, self.cache_db)
                    except Exception:
                        pass
                if self.sheets.should_run_shared_task("typo_orders", 120.0, force=f_sh):
                    try:
                        self.sheets.sync_typo_orders_sheet(main_tbl, self.cache_db)
                        typo_synced = True
                    except Exception:
                        pass

                # Auto-reservation disabled on background sync so non-cartridge PCs never burn number ranges!

            synced_ids = set()
            sync_errors: List[str] = []
            active_total = 0
            for tbl in tables:
                if self.target_file_id and tbl["spreadsheet_id"] != self.target_file_id:
                    continue
                try:
                    self.progress.emit(f"Проверка «{tbl['name']}» ({active_year})...")
                    active_total += self.sheets.sync_active_sheet(tbl, self.cache_db, active_year, full_color_scan=bool(self.force_shared))
                    synced_ids.add(tbl["spreadsheet_id"])
                except Exception as t_exc:
                    sync_errors.append(f"{tbl['name']}: {t_exc}")

            prn_total = 0
            if prn_tbl and (not self.target_file_id or self.target_file_id == prn_tbl["spreadsheet_id"]):
                try:
                    self.progress.emit(f"Проверка техники «{prn_tbl['name']}» ({prn_active_sheet})...")
                    prn_total = self.sheets.sync_printer_active_sheet(prn_tbl, self.cache_db, prn_active_sheet, full_color_scan=bool(self.force_shared))
                    synced_ids.add(prn_tbl["spreadsheet_id"])
                except Exception as p_exc:
                    sync_errors.append(f"{prn_tbl['name']}: {p_exc}")

            comp_total = 0
            if comp_tbl and (not self.target_file_id or self.target_file_id == comp_tbl["spreadsheet_id"]):
                try:
                    self.progress.emit(f"Проверка ПК «{comp_tbl['name']}» ({comp_active_sheet})...")
                    comp_total = self.sheets.sync_computer_active_sheet(comp_tbl, self.cache_db, comp_active_sheet, full_color_scan=bool(self.force_shared))
                    synced_ids.add(comp_tbl["spreadsheet_id"])
                except Exception as c_exc:
                    sync_errors.append(f"{comp_tbl['name']}: {c_exc}")

            if sync_errors and not synced_ids and flushed == 0 and not (typo_synced or price_synced or catalogs_synced or registry_updated):
                self.failed.emit("\n".join(sync_errors), True)
                return

            changed_ids = set(self.sheets.last_changed_file_ids)
            err_suffix = f" (ошибка на: {', '.join(e.split(':', 1)[0] for e in sync_errors)})" if sync_errors else ""
            if not changed_ids and flushed == 0:
                msg = ("Актуально — изменений нет" + err_suffix) if not err_suffix else ("Синхронизировано частично" + err_suffix)
            else:
                prn_note = f", принтеры: {prn_total}" if (prn_tbl and prn_tbl["spreadsheet_id"] in synced_ids) else ""
                if comp_tbl and comp_tbl["spreadsheet_id"] in synced_ids:
                    prn_note += f", ПК: {comp_total}"
                if flushed > 0:
                    msg = f"Отправлено: {flushed}, обновлено ({active_year}): {active_total}{prn_note}{err_suffix}"
                else:
                    msg = f"Обновлено ({active_year}): {active_total} картриджей{prn_note}{err_suffix}"
            self.finished_ok.emit(
                msg,
                True,
                {"changed": changed_ids, "flushed": flushed_ids, "synced": synced_ids, "typo": typo_synced, "price": price_synced, "catalogs": catalogs_synced, "registry_updated": registry_updated, "unfinished_synced": unfinished_synced},
            )
        except Exception as exc:
            self.failed.emit(str(exc), True)


class ReserveNumbersWorker(QThread):
    finished_ok = Signal(int, int)
    failed = Signal(str)

    def __init__(self, sheets: SheetsClient, config: AppConfig):
        super().__init__()
        self.sheets = sheets
        self.config = config

    def run(self) -> None:
        try:
            main_tbl = self.config.get_main_table()
            if not main_tbl:
                return
            b_size = max(1, int(self.config.get("counter_block_size", 5) or 5))
            master = str(self.config.get("current_master", "Костя"))
            s_num, e_num = self.sheets.reserve_number_block(main_tbl, master=master, block_size=b_size)
            self.config.add_reserved_block(s_num, e_num)
            self.finished_ok.emit(s_num, e_num)
        except Exception as exc:
            self.failed.emit(str(exc))


class PushListsWorker(QThread):
    def __init__(self, sheets: SheetsClient, main_table: Dict[str, Any]):
        super().__init__()
        self.sheets = sheets
        self.main_table = main_table

    def run(self) -> None:
        try:
            self.sheets.sync_shared_lists(self.main_table, push_local=True)
        except Exception:
            pass



GLOBAL_ROUNDED_SCROLLBAR_QSS = """
QToolTip {
    background-color: #FFFFFF;
    color: #1C2833;
    border: 1.5px solid #A9D4BA;
    border-radius: 6px;
    padding: 6px 10px;
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 9pt;
}
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px 1px 2px 1px;
}
QScrollBar::handle:vertical {
    background: #B8C9BF;
    min-height: 28px;
    border-radius: 4px;
}
QScrollBar::handle:vertical:hover {
    background: #8FA99A;
}
QScrollBar::handle:vertical:pressed {
    background: #198744;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
    subcontrol-origin: margin;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 1px 2px 1px 2px;
}
QScrollBar::handle:horizontal {
    background: #B8C9BF;
    min-width: 28px;
    border-radius: 4px;
}
QScrollBar::handle:horizontal:hover {
    background: #8FA99A;
}
QScrollBar::handle:horizontal:pressed {
    background: #198744;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
    subcontrol-origin: margin;
}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
}
"""


class _ProfilesFetchWorker(QThread):
    """Fetches remote _Профили from Google Sheets asynchronously so ProfileDialog locks offline colleagues' avatars."""

    profiles_loaded = Signal(list)

    def __init__(self, config: AppConfig, cache_db: CacheDB, sheets_client: SheetsClient, parent=None):
        super().__init__(parent)
        self._config = config
        self._cache_db = cache_db
        self._sheets = sheets_client

    def run(self) -> None:
        try:
            main_tbl = self._config.get_main_table()
            if not main_tbl or not self._config.resolve_credentials_path().exists():
                return
            self._sheets.sync_profiles_sheet(main_tbl, self._cache_db)
            my_uid = str(self._config.get_user_id() or "")
            rows = self._cache_db.get_other_profiles(exclude_user_id=my_uid)
            self.profiles_loaded.emit(rows)
        except Exception:
            pass


class _HeaderAvatarTile(QFrame):
    """Clickable header avatar tile: larger 36x36 circular avatar + concise nickname directly underneath."""

    clicked = Signal()
    right_clicked = Signal(QPoint)

    def __init__(
        self,
        avatar_id: str,
        display_name: str,
        online: bool = True,
        is_self: bool = False,
        unread_count: int = 0,
        tooltip: str = "",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setObjectName("HeaderAvatarTile")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tooltip)
        self.setFixedWidth(56)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(1)

        self._icon_lbl = QLabel()
        self._icon_lbl.setFixedSize(40, 38)
        self._icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon_lbl.setStyleSheet("QLabel { background: transparent; border: none; }")
        self._icon_lbl.setPixmap(
            render_avatar_pixmap(
                avatar_id,
                size=36,
                online_dot=online,
                highlight_ring=is_self,
                unread_count=unread_count,
                dimmed=not online,
            )
        )

        short_nm = str(display_name or "").strip() or "—"
        if len(short_nm) > 9:
            short_nm = short_nm[:8] + "…"
        self._name_lbl = QLabel(short_nm)
        self._name_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if unread_count > 0:
            nm_col, nm_w = "#C0392B", "700"
        elif is_self:
            nm_col, nm_w = "#145A32", "700"
        elif online:
            nm_col, nm_w = "#2C3E50", "600"
        else:
            nm_col, nm_w = "#7F8C8D", "600"
        self._name_lbl.setStyleSheet(
            f"QLabel {{ font-size: 7.8pt; font-weight: {nm_w}; color: {nm_col}; background: transparent; border: none; }}"
        )

        lay.addWidget(self._icon_lbl, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self._name_lbl, 0, Qt.AlignmentFlag.AlignHCenter)

        if unread_count <= 0:
            hover_bg = "#E6F7EC" if is_self else "#EBF5FB"
            self.setStyleSheet(
                f"QFrame#HeaderAvatarTile {{ background: transparent; border: 1px solid transparent; border-radius: 8px; }}"
                f"QFrame#HeaderAvatarTile:hover {{ background: {hover_bg}; border-color: #C8DDD0; }}"
            )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        _apply_rounded_window_mask(self, radius=8.0)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.right_clicked.emit(event.pos())
            event.accept()
            return
        super().mousePressEvent(event)


class _CleanTabBar(QTabBar):
    """Uniform-width, compact tab bar scaled cleanly with ui_scale_pct (Option 2)."""

    def __init__(self, ui_scale_pct: int = 100, parent=None):
        super().__init__(parent)
        s = clamp_ui_scale_pct(ui_scale_pct) / 100.0
        self._fixed_tab_w = max(100, int(round(130 * s)))
        self._fixed_tab_h = max(22, int(round(25 * s)))
        icon_sz = max(9, int(round(10 * s)))
        self.setIconSize(QSize(icon_sz, icon_sz))
        self.setElideMode(Qt.TextElideMode.ElideRight)

    def tabSizeHint(self, index: int) -> QSize:
        return QSize(self._fixed_tab_w, self._fixed_tab_h)


class _TabStripWidget(QWidget):
    """Draws the crisp 1px pane top border everywhere EXCEPT right under the active tab (seamless single-piece look)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._active_bar: Optional[QTabBar] = None
        self._active_bg: str = "#FFFFFF"

    def set_active_tab_context(self, bar: Optional[QTabBar], bg_hex: str) -> None:
        self._active_bar = bar
        self._active_bg = bg_hex or "#FFFFFF"
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        p = QPainter(self)
        y = self.height() - 1
        w = self.width()
        p.setPen(QPen(QColor("#BDC3C7"), 1))
        p.drawLine(0, y, w, y)

        bar = self._active_bar
        if bar is not None and bar.isVisible() and bar.currentIndex() >= 0:
            tr = bar.tabRect(bar.currentIndex())
            if tr.isValid() and tr.width() > 2:
                x1 = max(1, bar.x() + tr.left() + 1)
                x2 = min(w - 2, bar.x() + tr.right() - 1)
                if x2 > x1:
                    p.setPen(QPen(QColor(self._active_bg), 1))
                    p.drawLine(x1, y, x2, y)
        p.end()


def _apply_rounded_window_mask(widget: QWidget, radius: float = 9.0) -> None:
    """
    Physically clips top-level frameless popup windows to a rounded rectangle using QWidget.setMask().
    Eliminates white/black square corner artifacts on Windows 7 (Aero & Basic themes) and Windows 10/11!
    """
    try:
        r = widget.rect()
        if r.width() <= 2 or r.height() <= 2:
            return
        path = QPainterPath()
        path.addRoundedRect(QRectF(r), float(radius), float(radius))
        widget.setMask(QRegion(path.toFillPolygon().toPolygon()))
    except Exception:
        pass


def _make_header_gamepad_icon(size: int = 18) -> QIcon:
    """Crisp vector gamepad icon for the X-Arcade button in the top header (zero startup module import!)."""
    S = max(32, int(size) * 2)
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(S / 100.0, S / 100.0)
    col = QColor("#145A32")
    p.setPen(QPen(col, 6.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.setBrush(QColor("#EAF8EF"))
    p.drawRoundedRect(QRectF(10, 26, 80, 48), 22, 22)
    p.setPen(QPen(col, 6.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(30, 40), QPointF(30, 60))
    p.drawLine(QPointF(20, 50), QPointF(40, 50))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#E74C3C"))
    p.drawEllipse(QPointF(68, 43), 5.2, 5.2)
    p.setBrush(QColor("#2ECC71"))
    p.drawEllipse(QPointF(76, 53), 5.2, 5.2)
    p.setBrush(QColor("#F39C12"))
    p.drawEllipse(QPointF(60, 53), 5.2, 5.2)
    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def _make_header_workload_icon(size: int = 16, status_key: str = "green") -> QIcon:
    """Compact 3-bar chart icon with a status indicator dot (green/orange/red) for the top header."""
    S = max(32, int(size) * 2)
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(S / 100.0, S / 100.0)

    dot_map = {"green": "#2ECC71", "orange": "#F39C12", "red": "#E74C3C"}
    dot_col = QColor(dot_map.get(status_key, "#2ECC71"))

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#145A32"))
    p.drawRoundedRect(QRectF(12, 52, 18, 36), 5, 5)
    p.drawRoundedRect(QRectF(38, 34, 18, 54), 5, 5)
    p.drawRoundedRect(QRectF(64, 20, 18, 68), 5, 5)

    p.setBrush(dot_col)
    p.setPen(QPen(QColor("#FFFFFF"), 4.0))
    p.drawEllipse(QPointF(80, 22), 14, 14)

    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


class _SilentTrayToast(QFrame):
    """
    Completely silent branded notification popup anchored near the taskbar clock.
    Replaces QSystemTrayIcon.showMessage() so Windows 10/11 NEVER plays its own system chime
    on top of our ICQ / Typography Bubble sounds, and never steals keyboard focus.
    """

    toast_clicked = Signal(str, str)  # kind, peer_uid

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._kind: str = ""
        self._peer_uid: str = ""

        self.setObjectName("SilentTrayToast")
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedWidth(332)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 10, 0)
        outer.setSpacing(10)

        self._accent_bar = QFrame()
        self._accent_bar.setFixedWidth(5)
        self._accent_bar.setStyleSheet("QFrame { background-color: #198744; border: none; }")
        outer.addWidget(self._accent_bar)

        self._icon_lbl = QLabel()
        self._icon_lbl.setFixedSize(36, 36)
        self._icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon_lbl.setStyleSheet("background: transparent; border: none;")
        outer.addWidget(self._icon_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 10, 0, 10)
        text_col.setSpacing(3)

        self._title_lbl = QLabel("")
        self._title_lbl.setStyleSheet(
            "font-size: 9.8pt; font-weight: 700; color: #145A32; background: transparent; border: none;"
        )
        self._msg_lbl = QLabel("")
        self._msg_lbl.setWordWrap(True)
        self._msg_lbl.setStyleSheet(
            "font-size: 9pt; color: #2C3E50; background: transparent; border: none;"
        )
        text_col.addWidget(self._title_lbl)
        text_col.addWidget(self._msg_lbl)
        outer.addLayout(text_col, 1)

        self._btn_close = QToolButton()
        self._btn_close.setText("×")
        self._btn_close.setFixedSize(22, 22)
        self._btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_close.setToolTip("Скрыть уведомление")
        self._btn_close.setStyleSheet(
            "QToolButton { background: transparent; color: #7F8C8D; border: none; font-size: 12pt; font-weight: 700; }"
            "QToolButton:hover { color: #1C2833; background: #ECF0F1; border-radius: 4px; }"
        )
        self._btn_close.clicked.connect(self.hide)
        outer.addWidget(self._btn_close, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)

        self._auto_hide_timer = QTimer(self)
        self._auto_hide_timer.setSingleShot(True)
        self._auto_hide_timer.timeout.connect(self.hide)

        self._apply_accent("#198744", "#145A32")

    def _apply_accent(self, bar_hex: str, title_hex: str) -> None:
        self.setStyleSheet(
            f"QFrame#SilentTrayToast {{ background-color: #FFFFFF; border: 1.5px solid {bar_hex}; border-radius: 8px; }}"
        )
        self._accent_bar.setStyleSheet(
            f"QFrame {{ background-color: {bar_hex}; border: none; border-top-left-radius: 6px; border-bottom-left-radius: 6px; }}"
        )
        self._title_lbl.setStyleSheet(
            f"font-size: 9.8pt; font-weight: 700; color: {title_hex}; background: transparent; border: none;"
        )

    def show_toast(
        self,
        title: str,
        message: str,
        pixmap: Optional[QPixmap] = None,
        kind: str = "",
        peer_uid: str = "",
        urgent: bool = False,
        timeout_ms: int = 5500,
    ) -> None:
        self._kind = str(kind or "")
        self._peer_uid = str(peer_uid or "")
        if urgent:
            self._apply_accent("#E74C3C", "#922B21")
        elif kind == "typo":
            self._apply_accent("#2874A6", "#1B4F72")
        elif kind == "motivation":
            self._apply_accent("#F39C12", "#9A5B06")
        else:
            self._apply_accent("#198744", "#145A32")

        self._title_lbl.setText(str(title or APP_NAME))
        msg_clean = str(message or "").strip()
        if len(msg_clean) > 120:
            msg_clean = msg_clean[:117] + "..."
        self._msg_lbl.setText(msg_clean)

        if pixmap is not None and not pixmap.isNull():
            self._icon_lbl.setPixmap(
                pixmap.scaled(
                    34,
                    34,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            self._icon_lbl.setVisible(True)
        else:
            self._icon_lbl.setVisible(False)

        self.adjustSize()
        tw = max(332, self.width())
        th = max(68, self.sizeHint().height())
        self.resize(tw, th)
        _apply_rounded_window_mask(self, radius=8.0)

        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = avail.right() - tw - 14
            y = avail.bottom() - th - 14
            self.move(max(avail.left() + 8, x), max(avail.top() + 8, y))

        self.show()
        self.raise_()
        self._auto_hide_timer.start(max(2000, int(timeout_ms)))

    def enterEvent(self, event) -> None:
        self._auto_hide_timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if self.isVisible():
            self._auto_hide_timer.start(2200)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._auto_hide_timer.stop()
            kind = self._kind
            peer_uid = self._peer_uid
            self.hide()
            self.toast_clicked.emit(kind, peer_uid)
            return
        super().mousePressEvent(event)


class _MotivationCard(QFrame):
    """
    Dedicated sticky motivational popup card:
    - Does NOT auto-hide — stays gently in the bottom-right corner until the employee clicks
      the confirmation button or close (×), so nobody misses it while away from the desk.
    - Never steals keyboard focus (WA_ShowWithoutActivating + WindowDoesNotAcceptFocus).
    - Lives independently from _SilentTrayToast so chat / Typography alerts never overwrite it.
    """

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("MotivationCard")
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedWidth(366)
        self.setStyleSheet(
            "QFrame#MotivationCard { background-color: #FFFDF7; border: 2px solid #F39C12; border-radius: 10px; }"
        )

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 12, 0)
        outer.setSpacing(10)

        bar = QFrame()
        bar.setFixedWidth(6)
        bar.setStyleSheet(
            "QFrame { background-color: #F39C12; border: none; border-top-left-radius: 8px; border-bottom-left-radius: 8px; }"
        )
        outer.addWidget(bar)

        self._icon_lbl = QLabel()
        self._icon_lbl.setFixedSize(44, 44)
        self._icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon_lbl.setStyleSheet("QLabel { background: transparent; border: none; }")
        outer.addWidget(self._icon_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        col = QVBoxLayout()
        col.setContentsMargins(0, 10, 0, 10)
        col.setSpacing(6)

        hdr_row = QHBoxLayout()
        hdr_row.setContentsMargins(0, 0, 0, 0)
        self._title_lbl = QLabel("")
        self._title_lbl.setStyleSheet(
            "QLabel { font-size: 9.2pt; font-weight: 700; color: #9A5B06; background: transparent; border: none; }"
        )
        btn_x = QToolButton()
        btn_x.setText("×")
        btn_x.setFixedSize(22, 22)
        btn_x.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_x.setStyleSheet(
            "QToolButton { background: transparent; color: #7F8C8D; border: none; font-size: 12pt; font-weight: 700; }"
            "QToolButton:hover { color: #1C2833; background: #FCF3CF; border-radius: 4px; }"
        )
        btn_x.clicked.connect(self.hide)
        hdr_row.addWidget(self._title_lbl, 1)
        hdr_row.addWidget(btn_x)
        col.addLayout(hdr_row)

        self._msg_lbl = QLabel("")
        self._msg_lbl.setWordWrap(True)
        self._msg_lbl.setFixedWidth(284)
        self._msg_lbl.setStyleSheet(
            "QLabel { font-size: 10pt; font-weight: 600; color: #1C2833; background: transparent; border: none; }"
        )
        col.addWidget(self._msg_lbl)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 2, 0, 0)
        btn_row.addStretch(1)
        self._btn_ok = QPushButton("Принято!")
        self._btn_ok.setFixedHeight(26)
        self._btn_ok.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_ok.setStyleSheet(
            "QPushButton { background-color: #F39C12; color: #FFFFFF; border: 1px solid #D68910; "
            "border-radius: 6px; padding: 0px 14px; font-size: 8.8pt; font-weight: 700; }"
            "QPushButton:hover { background-color: #D68910; }"
        )
        self._btn_ok.clicked.connect(self.hide)
        btn_row.addWidget(self._btn_ok)
        col.addLayout(btn_row)

        outer.addLayout(col, 1)

    def show_message(self, title: str, message: str, pixmap: Optional[QPixmap], confirm_text: str = "Принято!") -> None:
        self._title_lbl.setText(str(title or "Минутка настроения"))
        self._msg_lbl.setText(str(message or ""))
        self._btn_ok.setText(str(confirm_text or "Принято!"))
        if pixmap is not None and not pixmap.isNull():
            self._icon_lbl.setPixmap(
                pixmap.scaled(42, 42, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            )
            self._icon_lbl.setVisible(True)
        else:
            self._icon_lbl.setVisible(False)

        msg_str = str(message or "")
        # Compute exact wrapped text height using QFontMetrics so 3-4 line messages NEVER clip on Win7 or Win11
        self._msg_lbl.ensurePolished()
        fm = QFontMetrics(self._msg_lbl.font())
        rect_h = fm.boundingRect(0, 0, 280, 1000, int(Qt.TextFlag.TextWordWrap), msg_str).height()
        self._msg_lbl.setMinimumHeight(max(24, rect_h + 10))
        if self.layout() is not None:
            self.layout().activate()
        self.adjustSize()
        tw = 366
        th = max(108, self.sizeHint().height() + 8, rect_h + 86)
        self.setFixedSize(tw, th)
        _apply_rounded_window_mask(self, radius=10.0)

        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = avail.right() - tw - 14
            y = avail.bottom() - th - 14
            self.move(max(avail.left() + 8, x), max(avail.top() + 8, y))

        self.show()
        self.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        _apply_rounded_window_mask(self, radius=10.0)


class _PersistentStatusBar(QStatusBar):
    """
    Custom QStatusBar with a permanently visible left slot (for Online/Offline/Queue badge)
    followed by a dedicated status message label so showMessage() NEVER hides the left badge.
    """

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setSizeGripEnabled(True)
        self._left_host = QWidget()
        self._left_host.setObjectName("StatusLeftHost")
        self._left_host.setStyleSheet("QWidget#StatusLeftHost { background: transparent; }")
        self._left_host.setMinimumWidth(0)
        self._left_host.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._left_lay = QHBoxLayout(self._left_host)
        self._left_lay.setContentsMargins(4, 1, 8, 1)
        self._left_lay.setSpacing(8)

        self._msg_lbl = QLabel("")
        self._msg_lbl.setMinimumWidth(0)
        self._msg_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._msg_lbl.setStyleSheet("QLabel { color: #2C3E50; font-size: 8.6pt; background: transparent; border: none; }")
        self._left_lay.addWidget(self._msg_lbl, 1)

        self._clear_timer = QTimer(self)
        self._clear_timer.setSingleShot(True)
        self._clear_timer.timeout.connect(self._clear_text)

        self.addPermanentWidget(self._left_host, 1)

    def add_left_permanent_widget(self, widget: QWidget) -> None:
        self._left_lay.insertWidget(max(0, self._left_lay.count() - 1), widget)

    def _clear_text(self) -> None:
        self._msg_lbl.setText("")
        self._msg_lbl.setToolTip("")

    def showMessage(self, message: str, timeout: int = 0) -> None:
        self._clear_timer.stop()
        full = " ".join(str(message or "").split())
        disp = (full[:135] + "…") if len(full) > 138 else full
        self._msg_lbl.setText(disp)
        self._msg_lbl.setToolTip(full if full != disp else "")
        if int(timeout or 0) > 0:
            self._clear_timer.start(int(timeout))

    def clearMessage(self) -> None:
        self._clear_timer.stop()
        self._msg_lbl.setText("")
        self._msg_lbl.setToolTip("")


class MainWindow(QMainWindow):
    def __init__(self, config: AppConfig, cache_db: CacheDB, sheets: SheetsClient):
        super().__init__()
        self.config = config
        self.cache_db = cache_db
        self.sheets = sheets

        if getattr(self.config, "cloned_machine_reset", False):
            try:
                self.cache_db.purge_workstation_private_data(get_app_dir())
            except Exception:
                pass
        self._rollover_2027_triggered: bool = self.config.apply_auto_rollover_2027()
        self._sync_cache_archive_flags()
        self.employee_tabs: Dict[str, EmployeeTab] = {}
        self.local_tabs: Dict[str, Any] = {}
        self.printers_tab: Optional[PrintersTab] = None
        self.computers_tab: Optional[ComputersTab] = None
        self._workers: List[QThread] = []
        self._sync_busy: bool = False
        self._resync_flush_needed: bool = False
        self._dirty_tabs = set()
        self._catalogs_dirty_tabs = set()
        self._tab_sync_ts_cache: Dict[str, str] = {}
        self._known_peer_versions: Dict[str, str] = {}
        self._last_conn_badge_sig: Tuple[Any, ...] = ()
        self._last_tab_bar_visual_sig: Tuple[str, str, str, int] = ('', '', '', 0)
        self._motivation_card: Optional[_MotivationCard] = None
        self._arcade_window: Optional[Any] = None
        self._workload_window: Optional[Any] = None
        self._last_file_sync_ts: Dict[str, float] = {}
        self._pending_sync_target: str = ""
        self._pending_sync_targets: List[str] = []
        self._lan_hint_queue: List[str] = []
        self._lan_sync_hint_timer = QTimer(self)
        self._lan_sync_hint_timer.setSingleShot(True)
        self._lan_sync_hint_timer.setInterval(650)
        self._lan_sync_hint_timer.timeout.connect(self._flush_lan_sync_hints)
        self._initial_sync_done: bool = False
        self._active_sel_count: int = 0
        self._active_sel_sum: int = 0
        self._is_online: bool = True
        self._handling_tab_move: bool = False
        self._pending_update_path: str = ""
        self._pending_update_version: str = ""
        self._restart_triggered: bool = False
        self._really_quit: bool = False
        self._tray_hint_shown: bool = False
        self._geom_ready: bool = False
        self._geom_save_timer = QTimer(self)
        self._geom_save_timer.setSingleShot(True)
        self._geom_save_timer.setInterval(550)
        self._geom_save_timer.timeout.connect(self._save_window_geometry_now)
        self._tray_icon: Optional[QSystemTrayIcon] = None
        self._tray_menu: Optional[QMenu] = None
        self._tray_toast: Optional[_SilentTrayToast] = None
        self._last_tray_alert_kind: str = ""
        self._last_tray_alert_peer_uid: str = ""
        install_global_diag_hooks()
        self._log = get_logger("main_window")
        self._remote_update_requested_by: str = ""
        self._remote_update_countdown_dlg: Optional[QDialog] = None
        self._log.info(
            "Запуск %s v%s | DPI-обход=%s | прокси=%s",
            APP_NAME,
            APP_VERSION,
            bool(config.get("google_dpi_bypass", True)),
            str(config.get("google_proxy", "") or "нет"),
        )
        self._search_prefs: Dict[str, Any] = config.get_table_prefs("search", is_search=True)
        self._search_custom_gap_rows = set()

        self._base_app_icon: QIcon = self._load_base_app_icon()
        self._alert_app_icon: QIcon = make_badged_app_icon(self._base_app_icon)
        self._has_unread_alert: bool = False
        self._chat_unread_total: int = 0
        self._typo_unread_count: int = 0
        self._typo_unread_last_num: int = 0
        self._typo_unread_last_client: str = ""
        self._typo_unread_urgent: bool = False
        self._typo_base_tab_icon: QIcon = QIcon()
        try:
            self._known_typo_order_uids = set(self.cache_db.get_active_typo_order_uids())
        except Exception:
            self._known_typo_order_uids = set()
        self._typo_alerted_uids = set()
        self._unread_avatar_buttons: List[QToolButton] = []
        self._unread_pulse_phase: int = 0
        self._unread_pulse_timer = QTimer(self)
        self._unread_pulse_timer.setInterval(520)
        self._unread_pulse_timer.timeout.connect(self._on_unread_pulse_tick)

        self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
        self._restore_window_geometry()
        if not self._base_app_icon.isNull():
            self.setWindowIcon(self._base_app_icon)

        self._search_debounce = QTimer(self)
        self._search_debounce.setSingleShot(True)
        self._search_debounce.setInterval(180)
        self._search_debounce.timeout.connect(self._run_search)

        self._build_ui()
        self._setup_tray_icon()
        self._apply_search_prefs(self._search_prefs)
        try:
            _init_cart_ids = [str(t.get("spreadsheet_id") or "") for t in self.config.get_tables() if t.get("spreadsheet_id")]
            _init_prn = self.config.get_printers_table()
            _init_prn_id = str(_init_prn.get("spreadsheet_id") or "") if _init_prn else ""
            _init_comp = self.config.get_computers_table()
            _init_comp_id = str(_init_comp.get("spreadsheet_id") or "") if _init_comp else ""
            if _init_cart_ids or _init_prn_id or _init_comp_id:
                self.cache_db.purge_disconnected_tables(
                    _init_cart_ids,
                    printers_file_id=_init_prn_id,
                    computers_file_id=_init_comp_id,
                )
        except Exception:
            pass
        self._rebuild_tabs()
        if self.pages_stack.currentWidget() is self.search_page:
            self._refresh_filter_combos()
            self._run_search()
        else:
            self._dirty_tabs.add("search_cartridges")
        self._refresh_typo_unread_state()
        self._update_status_indicators()

        self._update_busy: bool = False
        QTimer.singleShot(3500, lambda: self._start_update_check(manual=False))
        self._upd_timer = QTimer(self)
        self._upd_timer.timeout.connect(self._on_update_timer_tick)
        self._upd_timer.start(30 * 60 * 1000)

        self._bg_timer = QTimer(self)
        self._bg_timer.timeout.connect(self._on_background_tick)
        self._configure_sync_timer()

        self._backup_timer = QTimer(self)
        self._backup_timer.timeout.connect(self._trigger_daily_backup)
        self._backup_timer.start(4 * 60 * 60 * 1000)
        QTimer.singleShot(4500, self._trigger_daily_backup)
        QTimer.singleShot(1800, self._refresh_workload_indicator)

        # Random motivational notifications (2–3 times per workday, silent & non-intrusive)
        self._motivation_plan_date: str = ""
        self._motivation_schedule: List[int] = []
        self._motivation_fired_today: Set[int] = set()
        self._motivation_used_indices: List[int] = []
        self._motivation_timer = QTimer(self)
        self._motivation_timer.setInterval(60_000)
        self._motivation_timer.timeout.connect(self._check_motivation_tick)
        self._motivation_timer.start()

        self._rollover_timer = QTimer(self)
        self._rollover_timer.setInterval(60 * 60 * 1000)
        self._rollover_timer.timeout.connect(self._check_auto_rollover_2027)
        self._rollover_timer.start()

        prof = self.config.get_user_profile()
        self._online_peers: List[Dict[str, Any]] = []
        self._chat_windows: Dict[str, Any] = {}
        self._pending_send_peer: Dict[str, str] = {}  # msg_uid -> peer_uid

        self._lan_chat = LanChatService(
            user_id=prof["user_id"],
            user_name=prof["user_name"],
            user_avatar=prof["user_avatar"],
            parent=self,
        )
        chat_port = self._lan_chat.start()
        self._lan_chat.message_received.connect(self._on_chat_message_received)
        self._lan_chat.message_edited.connect(self._on_chat_message_edited)
        self._lan_chat.admin_profile_command.connect(self._on_admin_profile_command)
        self._lan_chat.arcade_score_received.connect(self._on_remote_arcade_score)
        self._lan_chat.workload_event_received.connect(self._on_remote_workload_event)
        self._lan_chat.tables_config_received.connect(self._on_remote_tables_config)
        self._lan_chat.send_finished.connect(self._on_chat_send_finished)
        self._lan_chat.set_typo_file_resolver(self.typo_tab.resolve_local_file_for_peer)
        self._lan_chat.typo_event_received.connect(self._on_typo_remote_event)
        self._lan_chat.typo_file_downloaded.connect(self.typo_tab.on_file_downloaded)

        self._lan_presence = LanPresenceService(
            user_id=prof["user_id"],
            user_name=prof["user_name"],
            user_avatar=prof["user_avatar"],
            app_version=APP_VERSION,
            chat_port=chat_port,
            parent=self,
        )
        self._lan_presence.peers_changed.connect(self._on_lan_peers_changed)
        self._refresh_online_avatars()
        self._refresh_typo_unread_state()
        self.price_tab.apply_admin_mode()
        self._lan_presence.start()

        _cloned_reset = bool(getattr(self.config, "cloned_machine_reset", False))
        _generic_names = {"", "вы", "сотрудник", "user", "пользователь", "без имени"}
        if not prof["configured"] and not _cloned_reset:
            _my_uid = str(prof.get("user_id") or "").strip()
            _prof_nm = str(prof.get("user_name") or "").strip()
            _prof_av = str(prof.get("user_avatar") or "cap_master").strip() or "cap_master"
            _cfg_nm = str(
                self.config.get("user_name", "")
                or self.config.get("profile_name", "")
                or ""
            ).strip()
            _db_match = None
            if _my_uid:
                try:
                    for _pr in self.cache_db.get_all_profiles():
                        if str(_pr.get("user_id") or "").strip() == _my_uid:
                            _db_match = _pr
                            break
                except Exception:
                    _db_match = None

            _heal_name = ""
            _heal_av = _prof_av
            if _db_match is not None and str(_db_match.get("user_name") or "").strip().lower() not in _generic_names:
                _heal_name = str(_db_match.get("user_name") or "").strip()
                _heal_av = str(_db_match.get("user_avatar") or _prof_av).strip() or _prof_av
            elif _cfg_nm.lower() not in _generic_names:
                _heal_name = _cfg_nm
            elif _prof_nm.lower() not in _generic_names and _prof_av != "cap_master":
                _heal_name = _prof_nm

            if _heal_name:
                self._log.info(
                    "Авто-подтверждение существующего профиля при запуске: uid=%s, name=%s, avatar=%s",
                    _my_uid,
                    _heal_name,
                    _heal_av,
                )
                try:
                    self.config.set_user_profile(_heal_name, _heal_av)
                except Exception:
                    pass
                self.config.set("profile_configured", True)
                prof = self.config.get_user_profile()
                prof["configured"] = True
            else:
                self._log.info(
                    "Профиль не настроен при запуске: uid=%s, prof_name=%r, avatar=%r, cfg_name=%r, cloned=%s",
                    _my_uid,
                    _prof_nm,
                    _prof_av,
                    _cfg_nm,
                    _cloned_reset,
                )
        elif not prof["configured"] and _cloned_reset:
            self._log.warning(
                "Сработал сброс профиля (cloned_machine_reset=True): uid=%s, prof_name=%r",
                str(prof.get("user_id") or ""),
                str(prof.get("user_name") or ""),
            )

        if prof["configured"]:
            self.cache_db.upsert_user_profile(prof["user_id"], prof["user_name"], prof["user_avatar"])
            self._sync_default_master_from_profile()
        else:
            if getattr(self.config, "cloned_machine_reset", False):
                self.statusBar().showMessage(
                    "Обнаружен новый ПК: создан отдельный профиль, очищены чужая переписка, буфер и запас номеров.",
                    9000,
                )
            # Brief delay so initial LAN beacons & Google profile sync can populate taken names/avatars
            QTimer.singleShot(650, self._prompt_first_run_profile)

        QTimer.singleShot(350, lambda: setattr(self, "_geom_ready", True))
        if self._has_google_connection_configured():
            QTimer.singleShot(random.randint(1200, 5500), self._startup_lazy_sync)

    @staticmethod
    def _load_base_app_icon() -> QIcon:
        ic = QIcon()
        png = get_icon_png()
        if png.exists():
            pix = QPixmap(str(png))
            if not pix.isNull():
                for sz in (16, 24, 32, 48, 64, 128, 256):
                    ic.addPixmap(
                        pix.scaled(
                            sz,
                            sz,
                            Qt.AspectRatioMode.KeepAspectRatio,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                    )
                if not ic.isNull():
                    return ic
        ico = get_icon_ico()
        if ico.exists():
            ic_ico = QIcon(str(ico))
            if not ic_ico.isNull():
                return ic_ico
        return QIcon()

    def _find_screen_avail_for_point(self, x: Optional[int], y: Optional[int]):
        try:
            screens = QApplication.screens()
            if x is not None and y is not None and screens:
                for s in screens:
                    ag = s.availableGeometry()
                    if ag.contains(int(x) + 40, int(y) + 30):
                        return ag
            scr = QApplication.primaryScreen()
            return scr.availableGeometry() if scr is not None else None
        except Exception:
            return None

    def _restore_window_geometry(self) -> None:
        geom = self.config.get("window_geometry") or {}
        has_saved = bool(geom.get("width") and geom.get("height"))
        gx_raw = int(geom["x"]) if "x" in geom else None
        gy_raw = int(geom["y"]) if "y" in geom else None
        avail = self._find_screen_avail_for_point(gx_raw, gy_raw)

        w = max(860, int(geom.get("width") or 1220))
        h = max(520, int(geom.get("height") or 740))
        if avail is not None:
            if has_saved:
                w = min(w, avail.width())
                h = min(h, avail.height())
            else:
                w = min(w, max(860, avail.width() - 24))
                h = min(h, max(520, avail.height() - 40))
        self.resize(w, h)

        if gx_raw is not None and gy_raw is not None:
            try:
                gx, gy = gx_raw, gy_raw
                if avail is not None:
                    gx = max(avail.left(), min(gx, avail.right() - min(w, avail.width()) + 1))
                    gy = max(avail.top(), min(gy, avail.bottom() - min(h, avail.height()) + 1))
                self.move(gx, gy)
            except Exception:
                pass
        if geom.get("maximized"):
            self.setWindowState(Qt.WindowState.WindowMaximized)

    def _save_window_geometry_now(self, autosave: bool = True) -> None:
        try:
            is_max = bool(self.isMaximized())
            if self.isMinimized():
                return
            norm = self.normalGeometry()
            geom_rect = norm if (is_max and norm.width() >= 600 and norm.height() >= 400) else self.geometry()
            if geom_rect.width() >= 600 and geom_rect.height() >= 400:
                self.config.set(
                    "window_geometry",
                    {
                        "x": int(geom_rect.x()),
                        "y": int(geom_rect.y()),
                        "width": int(geom_rect.width()),
                        "height": int(geom_rect.height()),
                        "maximized": is_max,
                    },
                    autosave=autosave,
                )
        except Exception:
            pass

    def _restore_dialog_geometry(self, dlg: QDialog, config_key: str, min_w: int = 680, min_h: int = 440) -> None:
        geom = self.config.get(config_key) or {}
        if not isinstance(geom, dict) or not (geom.get("width") and geom.get("height")):
            return
        try:
            gx_raw = int(geom["x"]) if "x" in geom else None
            gy_raw = int(geom["y"]) if "y" in geom else None
            avail = self._find_screen_avail_for_point(gx_raw, gy_raw)
            frame_w = 20
            frame_h = 52
            w = max(min_w, int(geom["width"]))
            h = max(min_h, int(geom["height"]))
            if avail is not None:
                max_w = max(min_w, avail.width() - frame_w)
                max_h = max(min_h, avail.height() - frame_h)
                w = min(w, max_w)
                h = min(h, max_h)
            dlg.resize(w, h)
            if gx_raw is not None and gy_raw is not None:
                gx, gy = gx_raw, gy_raw
                if avail is not None:
                    min_x = avail.left() + 6
                    max_x = max(min_x, avail.right() - w - 10)
                    min_y = avail.top() + 30
                    max_y = max(min_y, avail.bottom() - h - 12)
                    gx = max(min_x, min(gx, max_x))
                    gy = max(min_y, min(gy, max_y))
                dlg.move(gx, gy)
            if geom.get("maximized"):
                dlg.setWindowState(Qt.WindowState.WindowMaximized)
        except Exception:
            pass

    def _save_dialog_geometry(self, dlg: QDialog, config_key: str) -> None:
        try:
            is_max = bool(dlg.isMaximized())
            norm = dlg.normalGeometry()
            rect = norm if (is_max and norm.width() >= 480 and norm.height() >= 340) else dlg.geometry()
            if rect.width() >= 480 and rect.height() >= 340:
                self.config.set(
                    config_key,
                    {
                        "x": int(rect.x()),
                        "y": int(rect.y()),
                        "width": int(rect.width()),
                        "height": int(rect.height()),
                        "maximized": is_max,
                    },
                )
        except Exception:
            pass

    def _build_ui(self) -> None:
        app_inst = QApplication.instance()
        if app_inst is not None:
            cur_qss = app_inst.styleSheet() or ""
            if "QScrollBar::handle:vertical" not in cur_qss:
                app_inst.setStyleSheet(cur_qss + "\n" + GLOBAL_ROUNDED_SCROLLBAR_QSS)
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setSpacing(6)
        root.setContentsMargins(10, 8, 10, 6)

        self.update_banner = QFrame()
        self.update_banner.setObjectName("UpdateBanner")
        self.update_banner.setVisible(False)
        ub_lay = QHBoxLayout(self.update_banner)
        ub_lay.setContentsMargins(12, 6, 12, 6)
        self.update_label = QLabel("")
        self.update_label.setStyleSheet("font-weight: 600; color: #145A32;")
        self.btn_apply_upd = QPushButton("Перезапустить и обновиться")
        self.btn_apply_upd.setObjectName("PrimaryBtn")
        self.btn_apply_upd.setVisible(False)
        self.btn_apply_upd.clicked.connect(self._apply_update)
        ub_lay.addWidget(self.update_label, 1)
        ub_lay.addWidget(self.btn_apply_upd)
        root.addWidget(self.update_banner)

        header_card = QFrame()
        header_card.setObjectName("HeaderCard")
        hdr_lay = QHBoxLayout(header_card)
        hdr_lay.setContentsMargins(12, 4, 12, 4)
        hdr_lay.setSpacing(10)

        lbl_title = QLabel(f"{APP_NAME}")
        lbl_title.setStyleSheet("font-size: 16px; font-weight: 700; color: #145A32;")
        hdr_lay.addWidget(lbl_title)

        self.online_avatars_host = QWidget()
        self.online_avatars_host.setObjectName("OnlineAvatarsHost")
        self.online_avatars_host.setStyleSheet("QWidget#OnlineAvatarsHost { background: transparent; }")
        self.online_avatars_lay = QHBoxLayout(self.online_avatars_host)
        self.online_avatars_lay.setContentsMargins(4, 0, 4, 0)
        self.online_avatars_lay.setSpacing(4)
        hdr_lay.addWidget(self.online_avatars_host)

        hdr_lay.addStretch()

        self.btn_workload = QPushButton("Загруженность")
        self.btn_workload.setObjectName("HeaderWorkloadBtn")
        self.btn_workload.setIcon(_make_header_workload_icon(16, "green"))
        self.btn_workload.setIconSize(QSize(16, 16))
        self.btn_workload.setFixedHeight(28)
        self.btn_workload.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_workload.setToolTip("Загруженность мастерской на 5 рабочих дней")
        self.btn_workload.setStyleSheet(
            "QPushButton#HeaderWorkloadBtn { background: #FFFFFF; color: #145A32; border: 1px solid #C8D6CE; "
            "border-radius: 6px; padding: 0 10px; font-weight: 600; }"
            "QPushButton#HeaderWorkloadBtn:hover { background: #EAFAF1; border-color: #198744; }"
        )
        self.btn_workload.clicked.connect(self._open_workload_dialog)
        hdr_lay.addWidget(self.btn_workload)

        self.btn_arcade = QToolButton()
        self.btn_arcade.setIcon(_make_header_gamepad_icon(18))
        self.btn_arcade.setIconSize(QSize(18, 18))
        self.btn_arcade.setFixedSize(32, 28)
        self.btn_arcade.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_arcade.setToolTip("X-Arcade — Тетрис, Змейка, Арканоид, 2048, Космос, Пакман и рекорды офиса")
        self.btn_arcade.setStyleSheet(
            "QToolButton { background: #FFFFFF; border: 1px solid #C8D6CE; border-radius: 6px; }"
            "QToolButton:hover { background: #EAFAF1; border-color: #198744; }"
        )
        self.btn_arcade.clicked.connect(self._open_arcade_dialog)
        hdr_lay.addWidget(self.btn_arcade)

        self.btn_settings = QPushButton("Настройки и справочники")
        self.btn_settings.setFixedHeight(28)
        self.btn_settings.clicked.connect(self._open_settings)
        hdr_lay.addWidget(self.btn_settings)

        self.master_hdr_host = QWidget()
        self.master_hdr_host.setObjectName("HeaderMasterHost")
        self.master_hdr_host.setStyleSheet("QWidget#HeaderMasterHost { background: transparent; }")
        mh_lay = QHBoxLayout(self.master_hdr_host)
        mh_lay.setContentsMargins(6, 0, 0, 0)
        mh_lay.setSpacing(6)
        lbl_m_hdr = QLabel("Мастер:")
        lbl_m_hdr.setStyleSheet("QLabel { background: transparent; border: none; }")
        self.master_combo = UnifiedSelectBox(min_width=112, fixed_width=118, accent_hex="#198744")
        self._populate_masters()
        self.master_combo.currentTextChanged.connect(self._on_master_changed)
        mh_lay.addWidget(lbl_m_hdr)
        mh_lay.addWidget(self.master_combo)
        hdr_lay.addWidget(self.master_hdr_host)

        root.addWidget(header_card)

        self.setup_banner = QFrame()
        self.setup_banner.setObjectName("SetupBanner")
        sb_lay = QHBoxLayout(self.setup_banner)
        sb_lay.setContentsMargins(12, 7, 12, 7)
        sb_lbl = QLabel(
            "Для начала работы нажмите <b>«Настройки и справочники»</b>, проверьте ключ <b>credentials.json</b> "
            "и добавьте ссылки на Google Таблицы сотрудников."
        )
        btn_go_setup = QPushButton("Открыть настройки")
        btn_go_setup.setObjectName("PrimaryBtn")
        btn_go_setup.clicked.connect(self._open_settings)
        sb_lay.addWidget(sb_lbl, 1)
        sb_lay.addWidget(btn_go_setup)
        root.addWidget(self.setup_banner)

        tabs_shell = QWidget()
        tabs_shell_lay = QVBoxLayout(tabs_shell)
        tabs_shell_lay.setContentsMargins(0, 0, 0, 0)
        tabs_shell_lay.setSpacing(0)

        self.tab_strip = _TabStripWidget()
        self.tab_strip.setObjectName("SplitTabStrip")
        tab_strip_lay = QHBoxLayout(self.tab_strip)
        tab_strip_lay.setContentsMargins(0, 0, 0, 0)
        tab_strip_lay.setSpacing(0)

        ui_pct = int(self.config.get("ui_scale_pct", 100) or 100)
        tab_bar_qss = self._build_tab_bar_qss(ui_pct)

        self.left_tab_bar = _CleanTabBar(ui_scale_pct=ui_pct)
        self.left_tab_bar.setMovable(True)
        self.left_tab_bar.setExpanding(False)
        self.left_tab_bar.setDrawBase(False)
        self.left_tab_bar.setUsesScrollButtons(True)
        self.left_tab_bar.setProperty("inactiveBar", False)
        self.left_tab_bar.setStyleSheet(tab_bar_qss)
        self.left_tab_bar.tabMoved.connect(self._on_tab_moved)
        self.left_tab_bar.tabBarClicked.connect(self._on_left_tab_clicked)
        self.left_tab_bar.currentChanged.connect(self._on_left_tab_changed)

        self.right_tab_bar = _CleanTabBar(ui_scale_pct=ui_pct)
        self.right_tab_bar.setObjectName("RightTabBar")
        self.right_tab_bar.setMovable(False)
        self.right_tab_bar.setExpanding(False)
        self.right_tab_bar.setDrawBase(False)
        self.right_tab_bar.setUsesScrollButtons(False)
        self.right_tab_bar.setProperty("inactiveBar", True)
        self.right_tab_bar.setStyleSheet(tab_bar_qss)
        self.right_tab_bar.tabBarClicked.connect(self._on_right_tab_clicked)
        self.right_tab_bar.currentChanged.connect(self._on_right_tab_changed)

        tab_strip_lay.addWidget(self.left_tab_bar, 0, Qt.AlignmentFlag.AlignBottom)
        tab_strip_lay.addStretch(1)
        tab_strip_lay.addWidget(self.right_tab_bar, 0, Qt.AlignmentFlag.AlignBottom)
        tabs_shell_lay.addWidget(self.tab_strip)

        self.tabs_pane = QFrame()
        self.tabs_pane.setObjectName("TabsContentPane")
        self.tabs_pane.setStyleSheet(
            "QFrame#TabsContentPane { background: #FFFFFF; border-left: 1px solid #BDC3C7; "
            "border-right: 1px solid #BDC3C7; border-bottom: 1px solid #BDC3C7; border-top: none; "
            "border-bottom-left-radius: 4px; border-bottom-right-radius: 4px; }"
        )
        pane_lay = QVBoxLayout(self.tabs_pane)
        pane_lay.setContentsMargins(0, 0, 0, 0)
        pane_lay.setSpacing(0)

        self.pages_stack = QStackedWidget()
        self.pages_stack.setMinimumWidth(640)
        pane_lay.addWidget(self.pages_stack, 1)
        tabs_shell_lay.addWidget(self.tabs_pane, 1)
        root.addWidget(tabs_shell, 1)

        self._left_widgets: List[QWidget] = []
        self._right_widgets: List[QWidget] = []
        self._active_side: str = "left"

        self.search_page = self._build_search_tab()
        self.printers_search_tab = PrintersSearchTab(self.config, self.cache_db)
        self.printers_search_tab.record_edited.connect(self._on_printer_search_record_edited)
        self.printers_search_tab.record_deleted.connect(self._on_printer_search_record_deleted)
        self.printers_search_tab.computer_record_edited.connect(self._on_computer_search_record_edited)
        self.printers_search_tab.computer_record_deleted.connect(self._on_computer_search_record_deleted)
        self.printers_search_tab.status_message.connect(lambda m: self.statusBar().showMessage(m, 6500))
        self.printers_search_tab.selection_summary_changed.connect(self._on_tab_selection_summary)
        self.printers_search_tab.unfinished_marks_changed.connect(self._on_local_unfinished_marks_changed)

        self.typo_tab = TypographyTab(self.config, self.cache_db)
        self.typo_tab.orders_changed.connect(self._on_typo_orders_changed)
        self.typo_tab.services_changed.connect(self._on_typo_services_changed)
        self.typo_tab.download_file_requested.connect(self._on_typo_download_file_requested)
        self.typo_tab.status_message.connect(lambda m: self.statusBar().showMessage(m, 6500))

        self.price_tab = PriceTab(self.config, self.cache_db)
        self.price_tab.price_changed.connect(self._on_price_changed)

        self.reports_tab = ReportsTab(self.config, self.cache_db)
        self.reports_tab.billed_changed.connect(self._on_reports_billed_changed)

        self._persistent_sb = _PersistentStatusBar(self)
        self.setStatusBar(self._persistent_sb)

        self.btn_conn_status = QPushButton("● Онлайн")
        self.btn_conn_status.setObjectName("FooterConnStatusBtn")
        self.btn_conn_status.setFixedHeight(22)
        self.btn_conn_status.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_conn_status.setToolTip("Статус связи с Google — нажмите для немедленной синхронизации и отправки очереди")
        self.btn_conn_status.clicked.connect(lambda: self._start_sync(include_shared=True, force_shared=True))
        self._persistent_sb.add_left_permanent_widget(self.btn_conn_status)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFixedWidth(130)
        self.progress_bar.setVisible(False)
        self.btn_unread_status = QPushButton("")
        self.btn_unread_status.setObjectName("UnreadStatusBtn")
        self.btn_unread_status.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_unread_status.setFixedHeight(22)
        self.btn_unread_status.setIcon(make_unread_alert_icon(15, pulse_alt=False))
        self.btn_unread_status.setIconSize(QSize(15, 15))
        self.btn_unread_status.setVisible(False)
        self.btn_unread_status.setToolTip("Есть непрочитанные сообщения в чате — нажмите, чтобы открыть")
        self.btn_unread_status.clicked.connect(self._open_first_unread_chat)
        self.statusBar().addPermanentWidget(self.btn_unread_status)

        self.btn_typo_alert_status = QPushButton("")
        self.btn_typo_alert_status.setObjectName("TypoAlertStatusBtn")
        self.btn_typo_alert_status.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_typo_alert_status.setFixedHeight(22)
        self.btn_typo_alert_status.setIcon(make_unread_alert_icon(15, pulse_alt=False))
        self.btn_typo_alert_status.setIconSize(QSize(15, 15))
        self.btn_typo_alert_status.setVisible(False)
        self.btn_typo_alert_status.setToolTip("Поступил новый заказ в Типографии — нажмите, чтобы открыть вкладку")
        self.btn_typo_alert_status.clicked.connect(self._open_typo_from_alert)
        self.statusBar().addPermanentWidget(self.btn_typo_alert_status)

        self.status_stats_label = QLabel("")
        self.statusBar().addPermanentWidget(self.status_stats_label)
        self.statusBar().addPermanentWidget(self.progress_bar)

    def _build_search_tab(self) -> QWidget:
        page = QWidget()
        page.setObjectName("SearchTabPage")
        page.setStyleSheet(
            f"""
            QWidget#SearchTabPage {{ background-color: {SEARCH_PALETTE['bg']}; }}
            QTableView#SearchTable {{
                background-color: {SEARCH_PALETTE['bg']};
                border: none;
                selection-background-color: {SEARCH_PALETTE['selection']};
                selection-color: {SEARCH_PALETTE['selection_text']};
            }}
            QTableView#SearchTable QHeaderView {{
                background-color: transparent;
                border: none;
            }}
            QTableView#SearchTable QHeaderView::section {{
                background-color: {SEARCH_PALETTE['header']};
                color: #FFFFFF;
                font-weight: 600;
                padding: 6px 8px;
                border: none;
                border-right: 1px solid #1E8449;
            }}
            QTableView#SearchTable QHeaderView::section:first {{
                border-top-left-radius: 5px;
            }}
            QTableView#SearchTable QHeaderView::section:last {{
                border-top-right-radius: 5px;
                border-right: none;
            }}
            QPushButton#BillGreenBtn {{
                background-color: #EAFAF1;
                color: #145A32;
                border: 1px solid #82E0AA;
                font-weight: 600;
            }}
            QPushButton#BillGreenBtn:hover {{
                background-color: #D4EFDF;
            }}
            """
        )
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(8)

        search_row = QHBoxLayout()
        search_row.setSpacing(6)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(
            "Поиск по базе картриджей (все файлы и годы): № картриджа, клиент, модель, работа или дата..."
        )
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFixedHeight(28)
        self.search_edit.textChanged.connect(lambda _: self._search_debounce.start())

        self.file_filter_combo = UnifiedSelectBox(min_width=120, accent_hex="#198744")
        self.file_filter_combo.currentIndexChanged.connect(self._run_search)

        self.sheet_filter_combo = UnifiedSelectBox(min_width=96, accent_hex="#198744")
        self.sheet_filter_combo.currentIndexChanged.connect(self._run_search)

        self.chk_only_unbilled = QCheckBox("Без счёта")
        self.chk_only_unbilled.setFixedHeight(28)
        self.chk_only_unbilled.toggled.connect(self._run_search)

        self.chk_only_comments = QCheckBox("")
        self.chk_only_comments.setFixedHeight(28)
        self.chk_only_comments.setIcon(make_alert_icon(16))
        self.chk_only_comments.setIconSize(QSize(16, 16))
        self.chk_only_comments.setToolTip("Показать только записи с комментарием (!)")
        self.chk_only_comments.toggled.connect(self._run_search)

        self.btn_search_bill = QPushButton("Счёт")
        self.btn_search_bill.setObjectName("BillGreenBtn")
        self.btn_search_bill.setFixedHeight(28)
        self.btn_search_bill.setToolTip("Отметить выделенные строки (весь блок клиента) как «Счёт выставлен» (#92D050)")
        self.btn_search_bill.clicked.connect(lambda: self._mark_search_selected_billed(True))

        self.btn_search_unbill = QPushButton("Снять счёт")
        self.btn_search_unbill.setFixedHeight(28)
        self.btn_search_unbill.clicked.connect(lambda: self._mark_search_selected_billed(False))

        btn_info = QPushButton("ℹ Инфо")
        btn_info.setFixedHeight(28)
        btn_info.clicked.connect(self._open_selected_search_info)

        btn_print = QPushButton("Печать / PDF")
        btn_print.setFixedHeight(28)
        btn_print.clicked.connect(self._print_search_results)

        search_row.addWidget(self.search_edit, 1)
        search_row.addWidget(QLabel("Файл:"))
        search_row.addWidget(self.file_filter_combo)
        search_row.addWidget(QLabel("Лист:"))
        search_row.addWidget(self.sheet_filter_combo)
        search_row.addWidget(self.chk_only_unbilled, 0, Qt.AlignmentFlag.AlignVCenter)
        search_row.addWidget(self.chk_only_comments, 0, Qt.AlignmentFlag.AlignVCenter)
        self.btn_search_table_settings = make_toolbar_gear_button(self)
        self.btn_search_table_settings.clicked.connect(self._open_search_table_settings)

        search_row.addWidget(self.btn_search_bill)
        search_row.addWidget(self.btn_search_unbill)
        search_row.addWidget(btn_info)
        search_row.addWidget(btn_print)
        search_row.addWidget(self.btn_search_table_settings)
        lay.addLayout(search_row)

        self.search_model = GlobalSearchModel(self._search_prefs, self)
        self.search_table = QTableView()
        self.search_table.setObjectName("SearchTable")
        self.search_table.setModel(self.search_model)
        self.search_table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.search_table.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self.search_table.setShowGrid(False)
        self.search_table.setAlternatingRowColors(False)
        self.search_table.verticalHeader().setVisible(False)

        self.search_delegate = StyledTableDelegate(
            client_col=2,
            cart_col=3,
            wear_col=7,
            palette_cfg=SEARCH_PALETTE,
            prefs=self._search_prefs,
            parent=self.search_table,
        )
        self.search_table.setItemDelegate(self.search_delegate)
        self.search_table.clicked.connect(self._on_search_cell_clicked)
        self.search_table.doubleClicked.connect(self._on_search_double_click)
        self.search_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.search_table.customContextMenuRequested.connect(self._show_search_context_menu)
        self.search_table.selectionModel().selectionChanged.connect(lambda *_: self._on_tab_selection_summary(len(self._selected_search_records()), 0))

        setup_persistent_header(
            self.search_table.horizontalHeader(),
            self.config,
            table_key="global_search_table_v3",
            default_widths=[90, 70, 250, 185, 80, 290, 90, 100],
        )

        lay.addWidget(self.search_table, 1)
        return page

    def _open_search_table_settings(self) -> None:
        from app.table_settings_dialog import TableSettingsDialog
        dlg = TableSettingsDialog(
            headers=GlobalSearchModel.HEADERS,
            current_prefs=self._search_prefs,
            is_search=True,
            parent=self,
        )
        dlg.prefs_changed.connect(self._on_search_prefs_live)
        dlg.exec()

    def _on_search_prefs_live(self, prefs: Dict[str, Any]) -> None:
        self.config.set_table_prefs("search", prefs)
        self._apply_search_prefs(prefs)

    def _apply_search_prefs(self, prefs: Dict[str, Any]) -> None:
        self._search_prefs = dict(prefs)
        col_count = len(GlobalSearchModel.HEADERS)
        self.search_model.set_prefs(self._search_prefs)
        self.search_delegate.set_prefs(self._search_prefs, total_cols=col_count)
        self.search_table.setWordWrap(bool(prefs.get("word_wrap", False)))

        hdr = self.search_table.horizontalHeader()
        hdr.setProperty("_restoring_widths", True)
        try:
            stretch_on = bool(prefs.get("stretch_to_window", False))
            for c in range(col_count):
                if stretch_on and c == 5:
                    hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch)
                else:
                    hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.Interactive)

            if not stretch_on:
                saved = self.config.get_column_widths("global_search_table_v3")
                if len(saved) == col_count:
                    for c, w in enumerate(saved):
                        hdr.resizeSection(c, max(30, int(w)))

            hidden = set(int(c) for c in (prefs.get("hidden_columns") or []) if 0 <= int(c) < col_count)
            for c in range(col_count):
                self.search_table.setColumnHidden(c, c in hidden)
        finally:
            hdr.setProperty("_restoring_widths", False)

        self._apply_search_row_heights()
        self.search_table.viewport().update()

    def _apply_search_row_heights(self) -> None:
        base = DENSITY_ROW_HEIGHT.get(str(self._search_prefs.get("density", "normal")), 29)
        scale = max(0.85, min(1.4, float(self._search_prefs.get("scale_pct", 100)) / 100.0))
        row_h = max(22, int(round(base * scale)))
        if self._search_prefs.get("word_wrap", False):
            row_h = max(row_h, int(round(row_h * 1.25)))
        hdr_h = max(25, int(round(27 * scale)))

        self.search_table.verticalHeader().setDefaultSectionSize(row_h)
        self.search_table.clearSpans()
        col_cnt = self.search_model.columnCount()
        hidden = set(int(c) for c in (self._search_prefs.get("hidden_columns") or []) if 0 <= int(c) < col_cnt)
        vis_cols = [c for c in range(col_cnt) if c not in hidden]
        first_vis = vis_cols[0] if vis_cols else 0
        span_len = max(1, col_cnt - first_vis)

        row_cnt = self.search_model.rowCount()
        new_hdr_rows = {r for r in range(row_cnt) if self.search_model.is_day_header_row(r)}
        for r in self._search_custom_gap_rows - new_hdr_rows:
            if r < row_cnt:
                self.search_table.setRowHeight(r, row_h)
        for r in new_hdr_rows:
            self.search_table.setSpan(r, first_vis, 1, span_len)
            self.search_table.setRowHeight(r, hdr_h)
        self._search_custom_gap_rows = new_hdr_rows

    def _populate_masters(self) -> None:
        cur = str(self.config.get("current_master", "Костя"))
        self.master_combo.blockSignals(True)
        self.master_combo.clear()
        self.master_combo.addItems(list(self.config.get("masters") or ["Костя", "Дэн"]))
        idx = self.master_combo.findText(cur)
        if idx >= 0:
            self.master_combo.setCurrentIndex(idx)
        self.master_combo.blockSignals(False)

    def _sync_default_master_from_profile(self) -> None:
        prof = self.config.get_user_profile()
        uname = str(prof.get("user_name") or "").strip()
        if not uname:
            return
        masters = list(self.config.get("masters") or [])
        saved_flag = self.config.get("user_is_master", None)
        match = next((m for m in masters if str(m or "").strip().lower() == uname.lower()), "")
        if saved_flag is True or (saved_flag is None and match):
            target = match or uname
            if not match:
                self.config.add_unique_list_item("masters", uname)
            self.config.set("current_master", target)
            self._populate_masters()

    def _on_master_changed(self, text: str) -> None:
        clean = (text or "").strip()
        if clean:
            self.config.set("current_master", clean)

    def _add_master_inline(self) -> None:
        name, ok = QInputDialog.getText(self, "Новый сотрудник", "Имя сотрудника:")
        if ok and name.strip():
            self.config.add_unique_list_item("masters", name.strip())
            self._populate_masters()
            self.master_combo.setCurrentText(name.strip())
            self._push_lists_async()

    @staticmethod
    def _build_tab_bar_qss(
        ui_scale_pct: int = 100,
        active_bg: str = "#FFFFFF",
        active_accent: str = "#198744",
    ) -> str:
        s = clamp_ui_scale_pct(ui_scale_pct) / 100.0
        pt = round(9.0 * s, 1)
        pv = max(2, int(round(3 * s)))
        ph = max(5, int(round(7 * s)))
        tab_w = max(100, int(round(130 * s)))
        tab_h = max(22, int(round(25 * s)))
        return f"""
            QTabBar {{
                background: transparent;
            }}
            QTabBar::tab {{
                background: #E8EEEC;
                color: #2C3E50;
                border: 1px solid #BDC3C7;
                border-bottom: none;
                border-top-left-radius: 5px;
                border-top-right-radius: 5px;
                padding: {pv}px {ph}px;
                margin-right: 2px;
                margin-bottom: 1px;
                font-size: {pt}pt;
                min-width: {tab_w - ph * 2 - 2}px;
                max-width: {tab_w - ph * 2 - 2}px;
                min-height: {tab_h - pv * 2 - 1}px;
            }}
            QTabBar#RightTabBar::tab:last {{
                margin-right: 0px;
            }}
            QTabBar::tab:hover {{
                background: #F4F8F6;
            }}
            QTabBar[inactiveBar="false"]::tab:selected {{
                background: {active_bg};
                color: #145A32;
                font-weight: 700;
                border-top: 2px solid {active_accent};
                border-left: 1px solid #BDC3C7;
                border-right: 1px solid #BDC3C7;
                border-bottom: none;
                margin-bottom: 0px;
                padding-top: {max(1, pv - 1)}px;
                padding-bottom: {pv + 1}px;
            }}
            QTabBar[inactiveBar="true"]::tab:selected {{
                background: #E8EEEC;
                color: #2C3E50;
                font-weight: 400;
                border: 1px solid #BDC3C7;
                border-bottom: none;
                margin-bottom: 1px;
            }}
            QTabBar[inactiveBar="true"]::tab:selected:hover {{
                background: #F4F8F6;
            }}
        """

    def _restart_for_ui_scale(self) -> None:
        self._restart_triggered = True
        self._really_quit = True
        try:
            self.close()
        except Exception:
            pass
        if relaunch_application():
            QApplication.quit()
            QTimer.singleShot(400, lambda: os._exit(0))

    def _configure_sync_timer(self) -> None:
        mode = str(self.config.get("sync_mode", "lazy") or "lazy")
        if mode == "periodic":
            interval_ms = max(30, int(self.config.get("sync_interval_sec", 120) or 120)) * 1000
            self._bg_timer.start(interval_ms)
        else:
            self._bg_timer.stop()

    def _has_google_connection_configured(self) -> bool:
        prn = self.config.get_printers_table()
        has_prn_cloud = bool(prn and str(prn.get("spreadsheet_id") or "") != "LOCAL_PRINTERS_TEST")
        comp = self.config.get_computers_table()
        has_comp_cloud = bool(comp and str(comp.get("spreadsheet_id") or "") != "LOCAL_COMPUTERS_TEST")
        has_sys = bool(self.config.get_system_table())
        return bool((self.config.get_tables() or has_prn_cloud or has_comp_cloud or has_sys) and self.config.resolve_credentials_path().exists())

    def _startup_lazy_sync(self) -> None:
        if not self._has_google_connection_configured():
            return
        mode = str(self.config.get("sync_mode", "lazy") or "lazy")
        if mode == "periodic":
            self._start_sync(silent=True)
            return
        cur_w = self.pages_stack.currentWidget() if self.pages_stack.count() > 0 else None
        if isinstance(cur_w, EmployeeTab):
            self._start_sync(target_file_id=cur_w.table_cfg["spreadsheet_id"], silent=True, include_shared=True)
        elif cur_w is self.printers_tab and self.printers_tab is not None:
            sid = str(self.printers_tab.table_cfg.get("spreadsheet_id") or "")
            if sid and sid != "LOCAL_PRINTERS_TEST":
                self._start_sync(target_file_id=sid, silent=True, include_shared=True)
            elif self.cache_db.count_pending_ops() > 0:
                self._start_sync(only_flush_queue=True, silent=True)
        elif cur_w is self.computers_tab and self.computers_tab is not None:
            sid = str(self.computers_tab.table_cfg.get("spreadsheet_id") or "")
            if sid and sid != "LOCAL_COMPUTERS_TEST":
                self._start_sync(target_file_id=sid, silent=True, include_shared=True)
            elif self.cache_db.count_pending_ops() > 0:
                self._start_sync(only_flush_queue=True, silent=True)
        else:
            main_tbl = self.config.get_main_table()
            if main_tbl and main_tbl.get("spreadsheet_id"):
                self._start_sync(target_file_id=str(main_tbl["spreadsheet_id"]), silent=True, include_shared=True)
            elif self.cache_db.count_pending_ops() > 0:
                self._start_sync(only_flush_queue=True, silent=True)

    def _refresh_widget_from_cache(self, w: Optional[QWidget]) -> None:
        if w is None:
            return
        key = self._tab_key_for_widget(w)
        if key in self._dirty_tabs:
            self._dirty_tabs.discard(key)
        if w is self.search_page:
            self._refresh_filter_combos()
            self._run_search()
        elif w is self.printers_search_tab:
            self.printers_search_tab.refresh_filters()
            self.printers_search_tab.run_search()
        elif w is self.typo_tab:
            self.typo_tab.refresh_all()
        elif w is self.price_tab:
            self.price_tab.refresh_all(preserve_state=True)
        elif w is self.reports_tab:
            self.reports_tab.refresh_if_unlocked()
        elif isinstance(w, EmployeeTab):
            if key in self._catalogs_dirty_tabs:
                self._catalogs_dirty_tabs.discard(key)
                w.reload_autocomplete()
            w.refresh_sheet_combo()
            w.reload_table(scroll_to_bottom=False)
        elif w is self.printers_tab and self.printers_tab is not None:
            if key in self._catalogs_dirty_tabs:
                self._catalogs_dirty_tabs.discard(key)
                w.reload_autocomplete()
            w.refresh_sheet_combo()
            w.reload_table(scroll_to_bottom=False)
        elif w is self.computers_tab and self.computers_tab is not None:
            if key in self._catalogs_dirty_tabs:
                self._catalogs_dirty_tabs.discard(key)
                w.reload_autocomplete()
            w.refresh_sheet_combo()
            w.reload_table(scroll_to_bottom=False)

    def _maybe_lazy_sync_tab(self, w: Optional[QWidget]) -> None:
        if w is None or str(self.config.get("sync_mode", "lazy") or "lazy") != "lazy":
            return
        if not self._has_google_connection_configured():
            return
        sid = ""
        if isinstance(w, EmployeeTab):
            sid = str(w.table_cfg.get("spreadsheet_id") or "")
        elif w is self.printers_tab and self.printers_tab is not None:
            cand = str(self.printers_tab.table_cfg.get("spreadsheet_id") or "")
            if cand and cand != "LOCAL_PRINTERS_TEST":
                sid = cand
        elif w is self.computers_tab and self.computers_tab is not None:
            cand = str(self.computers_tab.table_cfg.get("spreadsheet_id") or "")
            if cand and cand != "LOCAL_COMPUTERS_TEST":
                sid = cand
        if not sid:
            return
        last_ts = self._last_file_sync_ts.get(sid, 0.0)
        if (time.monotonic() - last_ts) >= 60.0:
            self._start_sync(target_file_id=sid, silent=True, include_shared=False)

    def _widget_tab_bg_and_accent(self, w: Optional[QWidget]) -> Tuple[str, str]:
        if isinstance(w, EmployeeTab):
            p = getattr(w, "palette_cfg", {}) or {}
            return str(p.get("bg") or "#FFFFFF"), str(p.get("accent") or "#198744")
        if w is self.printers_tab and self.printers_tab is not None:
            p = getattr(self.printers_tab, "palette_cfg", {}) or {}
            return str(p.get("bg") or "#FFFFFF"), str(p.get("accent") or "#2874A6")
        if w is self.computers_tab and self.computers_tab is not None:
            p = getattr(self.computers_tab, "palette_cfg", {}) or {}
            return str(p.get("bg") or "#FFFFFF"), str(p.get("accent") or "#B9770E")
        if w in self.local_tabs.values():
            p = getattr(w, "palette_cfg", {}) or {}
            return str(p.get("bg") or "#FFFFFF"), str(p.get("accent") or "#198744")
        if w is self.printers_search_tab:
            p = getattr(self.printers_search_tab, "_palette_cfg", {}) or {}
            return str(p.get("bg") or "#EEF4F8"), str(p.get("accent") or "#2874A6")
        if w is self.search_page:
            tc = self.config.get_tab_theme("search_cartridges", default_theme="mint")
            p = get_theme_palette(tc["theme"], tc["custom_color"])
            return str(p.get("bg") or "#F4F8F6"), str(p.get("accent") or "#198744")
        return "#FFFFFF", "#198744"

    def _sync_seamless_active_tab_visual(self, w: Optional[QWidget] = None) -> None:
        cur_w = w if w is not None else (self.pages_stack.currentWidget() if self.pages_stack.count() > 0 else None)
        bg_hex, acc_hex = self._widget_tab_bg_and_accent(cur_w)
        ui_pct = int(self.config.get("ui_scale_pct", 100) or 100)
        active_bar = self.left_tab_bar if self._active_side == "left" else self.right_tab_bar
        sig = (self._active_side, bg_hex, acc_hex, ui_pct)
        if sig != self._last_tab_bar_visual_sig:
            self._last_tab_bar_visual_sig = sig
            qss = self._build_tab_bar_qss(ui_pct, active_bg=bg_hex, active_accent=acc_hex)
            active_bar.setStyleSheet(qss)
        self.tab_strip.set_active_tab_context(active_bar, bg_hex)

    def _set_tab_bars_active_side(self, side: str) -> None:
        new_side = "right" if side == "right" else "left"
        if new_side == self._active_side and self.left_tab_bar.property("inactiveBar") == (new_side != "left"):
            return
        self._active_side = new_side
        self.left_tab_bar.setProperty("inactiveBar", self._active_side != "left")
        self.right_tab_bar.setProperty("inactiveBar", self._active_side != "right")
        for bar in (self.left_tab_bar, self.right_tab_bar):
            bar.style().unpolish(bar)
            bar.style().polish(bar)
            bar.update()

    def _activate_tab_widget(self, w: Optional[QWidget], persist: bool = True) -> None:
        if w is None:
            return
        target_side = "left" if w in self._left_widgets else ("right" if w in self._right_widgets else "")
        if not target_side:
            return

        already_current = (self.pages_stack.currentWidget() is w) and (self._active_side == target_side)
        if already_current:
            return

        if target_side == "left":
            idx = self._left_widgets.index(w)
            self.left_tab_bar.blockSignals(True)
            self.left_tab_bar.setCurrentIndex(idx)
            self.left_tab_bar.blockSignals(False)
            self._set_tab_bars_active_side("left")
        else:
            idx = self._right_widgets.index(w)
            self.right_tab_bar.blockSignals(True)
            self.right_tab_bar.setCurrentIndex(idx)
            self.right_tab_bar.blockSignals(False)
            self._set_tab_bars_active_side("right")

        self.pages_stack.setCurrentWidget(w)
        self._sync_seamless_active_tab_visual(w)
        self.master_hdr_host.setVisible(isinstance(w, EmployeeTab) or (self.printers_tab is not None and w is self.printers_tab))
        key = self._tab_key_for_widget(w)
        if w is self.typo_tab and self._typo_unread_count > 0:
            self._clear_typo_alert()

        # Defer heavy SQLite/widget refreshes by 0ms so the tab switch paints INSTANTLY without freezing!
        need_dirty = key in self._dirty_tabs
        need_price = (w is self.price_tab) and (not self.price_tab._loaded)
        need_prn_search = (w is self.printers_search_tab) and (not getattr(self.printers_search_tab, "_loaded", True))
        need_reports = (w is self.reports_tab) and (need_dirty or not getattr(self.reports_tab, "_loaded_once", False))
        if need_dirty or need_price or need_prn_search or need_reports:
            def _deferred_tab_refresh(target_w: QWidget = w, t_key: str = key) -> None:
                try:
                    if self.pages_stack.currentWidget() is not target_w:
                        return
                    if t_key in self._dirty_tabs:
                        self._refresh_widget_from_cache(target_w)
                    elif target_w is self.reports_tab and not getattr(self.reports_tab, "_loaded_once", False):
                        self.reports_tab.refresh_if_unlocked()
                    if target_w is self.price_tab:
                        self.price_tab.ensure_loaded()
                    if target_w is self.printers_search_tab:
                        self.printers_search_tab.ensure_loaded()
                except RuntimeError:
                    pass
            QTimer.singleShot(0, _deferred_tab_refresh)

        if persist and key and str(self.config.get("last_active_tab", "")) != key:
            # Keep in memory (saved cleanly on closeEvent) — avoids disk/antivirus stall on every tab click!
            self.config.set("last_active_tab", key, autosave=False)
        self._active_sel_count = 0
        self._active_sel_sum = 0
        self._update_minimal_footer(use_cache_only=True)
        if persist:
            self._maybe_lazy_sync_tab(w)

    def _on_left_tab_clicked(self, idx: int) -> None:
        if self._handling_tab_move or not (0 <= idx < len(self._left_widgets)):
            return
        self._activate_tab_widget(self._left_widgets[idx], persist=True)

    def _on_left_tab_changed(self, idx: int) -> None:
        if self._handling_tab_move or not (0 <= idx < len(self._left_widgets)):
            return
        self._activate_tab_widget(self._left_widgets[idx], persist=True)

    def _on_right_tab_clicked(self, idx: int) -> None:
        if self._handling_tab_move or not (0 <= idx < len(self._right_widgets)):
            return
        self._activate_tab_widget(self._right_widgets[idx], persist=True)

    def _on_right_tab_changed(self, idx: int) -> None:
        if self._handling_tab_move or not (0 <= idx < len(self._right_widgets)):
            return
        self._activate_tab_widget(self._right_widgets[idx], persist=True)

    def _rebuild_tabs(self) -> None:
        prev_widget = self.pages_stack.currentWidget() if self.pages_stack.count() > 0 else None
        prev_tab_key = self._tab_key_for_widget(prev_widget) if prev_widget is not None else ""
        saved_emp_clients: Dict[str, Tuple[str, bool]] = {}
        for _sid, _etab in self.employee_tabs.items():
            try:
                _cl_txt = _etab.client_box.text().strip()
                if _cl_txt:
                    saved_emp_clients[_sid] = (_cl_txt, bool(getattr(_etab, "_client_explicitly_chosen", False)))
            except Exception:
                pass
        saved_prn_client = ""
        if self.printers_tab is not None:
            try:
                saved_prn_client = self.printers_tab.client_box.text().strip()
            except Exception:
                pass
        saved_comp_client = ""
        if self.computers_tab is not None:
            try:
                saved_comp_client = self.computers_tab.client_box.text().strip()
            except Exception:
                pass

        self._handling_tab_move = True
        self.left_tab_bar.blockSignals(True)
        self.right_tab_bar.blockSignals(True)

        while self.left_tab_bar.count():
            self.left_tab_bar.removeTab(0)
        while self.right_tab_bar.count():
            self.right_tab_bar.removeTab(0)

        for w in list(self._left_widgets) + list(self._right_widgets):
            self.pages_stack.removeWidget(w)
        self._left_widgets.clear()
        self._right_widgets.clear()

        for old_tab in self.employee_tabs.values():
            old_tab.deleteLater()
        self.employee_tabs.clear()

        if self.printers_tab is not None:
            self.printers_tab.deleteLater()
            self.printers_tab = None

        if self.computers_tab is not None:
            self.computers_tab.deleteLater()
            self.computers_tab = None

        for old_loc in self.local_tabs.values():
            old_loc.deleteLater()
        self.local_tabs.clear()

        tables = self.config.get_tables()
        prn_tbl = self.config.get_printers_table()
        comp_tbl = self.config.get_computers_table()
        sys_tbl = self.config.get_system_table()
        local_files = self.config.get_local_files()
        has_any_online = bool(tables or prn_tbl or comp_tbl or sys_tbl)
        self.setup_banner.setVisible(
            (not has_any_online and not local_files)
            or (has_any_online and not self.config.resolve_credentials_path().exists())
        )

        # Always keep EmployeeTab / PrintersTab instances ready if visible
        def _add_left(widget: QWidget, label: str, icon=None) -> None:
            self.pages_stack.addWidget(widget)
            self._left_widgets.append(widget)
            if icon is not None:
                self.left_tab_bar.addTab(icon, label)
            else:
                self.left_tab_bar.addTab(label)

        def _add_right(widget: QWidget, label: str, icon=None) -> None:
            self.pages_stack.addWidget(widget)
            self._right_widgets.append(widget)
            if icon is not None:
                self.right_tab_bar.addTab(icon, label)
            else:
                self.right_tab_bar.addTab(label)

        def _tab_dot(tab_key: str, default_theme: str) -> Any:
            tc = self.config.get_tab_theme(tab_key, default_theme=default_theme)
            pal = get_theme_palette(tc["theme"], tc["custom_color"])
            return make_color_dot_icon(pal["dot"], size=11), pal

        # Apply custom palette to Search Cartridges & Search Printers
        sc_icon, sc_pal = _tab_dot("search_cartridges", "mint")
        self._apply_search_page_palette(sc_pal)
        sp_icon, sp_pal = _tab_dot("search_printers", "sky")
        self.printers_search_tab.apply_palette(sp_pal)

        # Left side: Search Cartridges, Search Printers, Employee Cartridge Sheets, Printers Journal
        if self.config.is_tab_visible("search_cartridges"):
            _add_left(self.search_page, "Поиск: Картриджи", icon=sc_icon)

        if self.config.is_tab_visible("search_printers"):
            _add_left(self.printers_search_tab, "Поиск: Техника", icon=sp_icon)

        for tbl in tables:
            sid = tbl["spreadsheet_id"]
            if not self.config.is_tab_visible(sid):
                continue
            pal = get_theme_palette(tbl.get("theme", "mint"), tbl.get("custom_color", ""))
            emp_tab = EmployeeTab(tbl, self.config, self.cache_db)
            emp_tab.request_flush_queue.connect(lambda: self._start_sync(only_flush_queue=True))
            emp_tab.request_sync_table.connect(lambda s: self._start_sync(target_file_id=s, include_shared=False))
            emp_tab.request_reserve_numbers.connect(self._reserve_numbers_async)
            emp_tab.request_push_lists.connect(self._push_lists_async)
            emp_tab.request_global_history.connect(self._jump_to_global_history)
            emp_tab.table_prefs_changed.connect(self._sync_employee_table_prefs)
            emp_tab.status_message.connect(lambda m: self.statusBar().showMessage(m, 7000))
            emp_tab.data_changed.connect(self._on_any_data_changed)
            emp_tab.selection_summary_changed.connect(self._on_tab_selection_summary)
            if sid in saved_emp_clients:
                _cl_v, _cl_exp = saved_emp_clients[sid]
                emp_tab.client_box.setText(_cl_v)
                emp_tab._client_explicitly_chosen = _cl_exp
            self.employee_tabs[sid] = emp_tab
            _add_left(emp_tab, tbl["name"], icon=make_color_dot_icon(pal["dot"], size=11))

        if prn_tbl and self.config.is_tab_visible("printers"):
            p_pal = get_theme_palette(prn_tbl.get("theme", "lavender"), prn_tbl.get("custom_color", ""))
            self.printers_tab = PrintersTab(prn_tbl, self.config, self.cache_db)
            self.printers_tab.request_flush_queue.connect(lambda: self._start_sync(only_flush_queue=True))
            self.printers_tab.request_sync_printers.connect(
                lambda sid=prn_tbl["spreadsheet_id"]: self._start_sync(target_file_id=sid, include_shared=False)
            )
            self.printers_tab.request_push_lists.connect(self._push_lists_async)
            self.printers_tab.request_serial_history.connect(self._jump_to_printer_serial_history)
            self.printers_tab.status_message.connect(lambda m: self.statusBar().showMessage(m, 7000))
            self.printers_tab.data_changed.connect(self._on_printers_data_changed)
            self.printers_tab.selection_summary_changed.connect(self._on_tab_selection_summary)
            self.printers_tab.unfinished_marks_changed.connect(self._on_local_unfinished_marks_changed)
            if saved_prn_client:
                self.printers_tab.client_box.setText(saved_prn_client)
            _add_left(self.printers_tab, prn_tbl["name"], icon=make_color_dot_icon(p_pal["dot"], size=11))

        if comp_tbl and self.config.is_tab_visible("computers"):
            c_pal = get_theme_palette(comp_tbl.get("theme", "peach"), comp_tbl.get("custom_color", ""))
            self.computers_tab = ComputersTab(comp_tbl, self.config, self.cache_db)
            self.computers_tab.request_flush_queue.connect(lambda: self._start_sync(only_flush_queue=True))
            self.computers_tab.request_sync_computers.connect(
                lambda sid=comp_tbl["spreadsheet_id"]: self._start_sync(target_file_id=sid, include_shared=False)
            )
            self.computers_tab.request_push_lists.connect(self._push_lists_async)
            self.computers_tab.request_serial_history.connect(self._jump_to_printer_serial_history)
            self.computers_tab.status_message.connect(lambda m: self.statusBar().showMessage(m, 7000))
            self.computers_tab.data_changed.connect(self._on_computers_data_changed)
            self.computers_tab.selection_summary_changed.connect(self._on_tab_selection_summary)
            self.computers_tab.unfinished_marks_changed.connect(self._on_local_unfinished_marks_changed)
            if saved_comp_client:
                self.computers_tab.client_box.setText(saved_comp_client)
            _add_left(self.computers_tab, comp_tbl["name"], icon=make_color_dot_icon(c_pal["dot"], size=11))

        if local_files:
            from app.local_excel_tab import LocalExcelTab
            for lf in local_files:
                luid = str(lf.get("uid") or "")
                lkey = f"local:{luid}"
                if not luid or not self.config.is_tab_visible(lkey):
                    continue
                l_pal = get_theme_palette(lf.get("theme", "mint"), lf.get("custom_color", ""))
                ltab = LocalExcelTab(lf, self.config, self.cache_db)
                ltab.status_message.connect(lambda m: self.statusBar().showMessage(m, 6500))
                ltab.selection_summary_changed.connect(self._on_tab_selection_summary)
                self.local_tabs[luid] = ltab
                _add_left(ltab, str(lf.get("name") or "Файл"), icon=make_color_dot_icon(l_pal["dot"], size=11))

        # Right side: Typography, Price List, Reports (all toggleable + custom tab colors!)
        if self.config.is_tab_visible("typo"):
            t_ic, t_pal = _tab_dot("typo", "peach")
            self.typo_tab.apply_palette(t_pal)
            self._typo_base_tab_icon = t_ic
            _add_right(self.typo_tab, "Типография", icon=t_ic)

        if self.config.is_tab_visible("price"):
            pr_ic, _pr_pal = _tab_dot("price", "sand")
            _add_right(self.price_tab, "Прайс", icon=pr_ic)

        if self.config.is_tab_visible("reports"):
            r_ic, _r_pal = _tab_dot("reports", "rose")
            _add_right(self.reports_tab, "Отчёты", icon=r_ic)

        # Safety guard: never leave the window with 0 visible tabs
        if not self._left_widgets and not self._right_widgets:
            _add_left(self.search_page, "Поиск: Картриджи")

        self.left_tab_bar.blockSignals(False)
        self.right_tab_bar.blockSignals(False)
        self._update_typo_tab_alert_visual()
        self._handling_tab_move = False

        target_key = prev_tab_key or str(self.config.get("last_active_tab", "") or "")
        if target_key == "search":
            target_key = "search_cartridges"
        all_widgets = list(self._left_widgets) + list(self._right_widgets)
        restored = False
        if target_key:
            for w in all_widgets:
                if self._tab_key_for_widget(w) == target_key:
                    self._activate_tab_widget(w, persist=False)
                    restored = True
                    break
        if not restored:
            # Prefer first working journal tab if present, else first available tab
            work_tabs = [w for w in self._left_widgets if isinstance(w, (EmployeeTab, PrintersTab, ComputersTab))]
            if work_tabs:
                self._activate_tab_widget(work_tabs[0], persist=False)
            elif all_widgets:
                self._activate_tab_widget(all_widgets[0], persist=False)

    def _sync_employee_table_prefs(self, prefs: Dict[str, Any]) -> None:
        sender = self.sender()
        for tab in self.employee_tabs.values():
            if tab is not sender:
                tab.apply_table_prefs(prefs)

    def _tab_key_for_widget(self, w: Optional[QWidget]) -> str:
        if w is self.search_page:
            return "search_cartridges"
        if w is self.printers_search_tab:
            return "search_printers"
        if self.printers_tab is not None and w is self.printers_tab:
            return "printers"
        if self.computers_tab is not None and w is self.computers_tab:
            return "computers"
        if w is self.typo_tab:
            return "typo"
        if w is self.price_tab:
            return "price"
        if w is self.reports_tab:
            return "reports"
        if isinstance(w, EmployeeTab):
            return str(w.table_cfg.get("spreadsheet_id") or "")
        for luid, ltab in self.local_tabs.items():
            if w is ltab:
                return f"local:{luid}"
        return ""

    def _on_tab_moved(self, from_idx: int, to_idx: int) -> None:
        if self._handling_tab_move:
            return
        self._handling_tab_move = True
        try:
            if 0 <= from_idx < len(self._left_widgets) and 0 <= to_idx < len(self._left_widgets):
                moved_w = self._left_widgets.pop(from_idx)
                self._left_widgets.insert(to_idx, moved_w)

            pin_pos = 0
            for pinned_w in (self.search_page, self.printers_search_tab):
                if pinned_w in self._left_widgets:
                    cur_idx = self._left_widgets.index(pinned_w)
                    if cur_idx != pin_pos:
                        self.left_tab_bar.moveTab(cur_idx, pin_pos)
                        self._left_widgets.pop(cur_idx)
                        self._left_widgets.insert(pin_pos, pinned_w)
                    pin_pos += 1

            ordered_ids = [
                w.table_cfg["spreadsheet_id"]
                for w in self._left_widgets
                if isinstance(w, EmployeeTab)
            ]
            if ordered_ids:
                self.config.reorder_tables_by_ids(ordered_ids)
                self._refresh_filter_combos()

            if self._active_side == "left":
                cur_i = self.left_tab_bar.currentIndex()
                if 0 <= cur_i < len(self._left_widgets):
                    self.pages_stack.setCurrentWidget(self._left_widgets[cur_i])
        finally:
            self._handling_tab_move = False

    def _on_any_data_changed(self) -> None:
        cur = self.pages_stack.currentWidget()
        if cur is self.search_page:
            self._refresh_filter_combos()
            self._run_search()
        else:
            self._dirty_tabs.add("search_cartridges")
        if cur is self.reports_tab:
            self.reports_tab.refresh_if_unlocked()
        else:
            self._dirty_tabs.add("reports")
        self._update_status_indicators()

    def _refresh_filter_combos(self) -> None:
        cur_file = self.file_filter_combo.currentData()
        self.file_filter_combo.blockSignals(True)
        self.file_filter_combo.clear()
        self.file_filter_combo.addItem("Все файлы", "")
        for tbl in self.config.get_tables():
            self.file_filter_combo.addItem(tbl["name"], tbl["spreadsheet_id"])
        idx = self.file_filter_combo.findData(cur_file)
        self.file_filter_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.file_filter_combo.blockSignals(False)

        cur_sheet = self.sheet_filter_combo.currentData()
        self.sheet_filter_combo.blockSignals(True)
        self.sheet_filter_combo.clear()
        self.sheet_filter_combo.addItem("Все годы", "")
        for s in self.cache_db.get_distinct_sheets():
            self.sheet_filter_combo.addItem(s, s)
        idx_s = self.sheet_filter_combo.findData(cur_sheet)
        self.sheet_filter_combo.setCurrentIndex(idx_s if idx_s >= 0 else 0)
        self.sheet_filter_combo.blockSignals(False)

    def _run_search(self) -> None:
        rows, total = self.cache_db.search_records(
            query=self.search_edit.text(),
            file_id=str(self.file_filter_combo.currentData() or ""),
            sheet_name=str(self.sheet_filter_combo.currentData() or ""),
            only_comments=self.chk_only_comments.isChecked(),
            only_unbilled=self.chk_only_unbilled.isChecked(),
            limit=1500,
        )
        self._search_custom_gap_rows.clear()
        self.search_model.set_rows(rows)
        self._apply_search_row_heights()
        if rows:
            QTimer.singleShot(25, self.search_table.scrollToBottom)

        buf_cnt = self.cache_db.count_buffer_matches(self.search_edit.text())
        buf_note = f"  (+ в буфере «В работе»: {buf_cnt})" if buf_cnt > 0 else ""
        if total > len(rows):
            self.statusBar().showMessage(
                (f"Показано последних {len(rows)} из {total:,} найденных записей" + buf_note).replace(",", " ")
            )
        else:
            self.statusBar().showMessage((f"Найдено записей: {total:,}" + buf_note).replace(",", " "))

    def _update_status_indicators(self) -> None:
        st = self.cache_db.get_stats()
        pending = st["pending"]
        reserve = len(self.config.get_reserved_numbers())

        if not self._is_online or pending > 0:
            if not self._is_online and pending > 0:
                txt = f"● Офлайн • в очереди: {pending}"
            elif not self._is_online:
                txt = "● Офлайн"
            else:
                txt = f"● Отправка очереди: {pending}"
            sig = ("warn", txt)
            if sig != self._last_conn_badge_sig:
                self._last_conn_badge_sig = sig
                self.btn_conn_status.setText(txt)
                self.btn_conn_status.setStyleSheet(
                    "QPushButton#FooterConnStatusBtn { background: #FEF5E7; color: #B9770E; border: 1px solid #F5B041; "
                    "font-size: 8.4pt; font-weight: 700; padding: 1px 9px; border-radius: 10px; }"
                    "QPushButton#FooterConnStatusBtn:hover { background: #FDEBD0; }"
                )
        else:
            sig = ("ok", "● Онлайн")
            if sig != self._last_conn_badge_sig:
                self._last_conn_badge_sig = sig
                self.btn_conn_status.setText("● Онлайн")
                self.btn_conn_status.setStyleSheet(
                    "QPushButton#FooterConnStatusBtn { background: #EAFAF1; color: #145A32; border: 1px solid #82E0AA; "
                    "font-size: 8.4pt; font-weight: 600; padding: 1px 9px; border-radius: 10px; }"
                    "QPushButton#FooterConnStatusBtn:hover { background: #D4EFDF; }"
                )

        self._update_minimal_footer()
        for tab in self.employee_tabs.values():
            tab.update_reserve_badge()

    def _apply_search_page_palette(self, pal: Dict[str, str]) -> None:
        self.search_page.setStyleSheet(
            f"""
            QWidget#SearchTabPage {{ background-color: {pal['bg']}; }}
            QTableView#SearchTable {{
                background-color: {pal['bg']};
                border: none;
                selection-background-color: {pal['selection']};
                selection-color: {pal['selection_text']};
            }}
            QTableView#SearchTable QHeaderView {{
                background-color: transparent;
                border: none;
            }}
            QTableView#SearchTable QHeaderView::section {{
                background-color: {pal['header']};
                color: #FFFFFF;
                font-weight: 600;
                padding: 6px 8px;
                border: none;
                border-right: 1px solid {pal['header_sep']};
            }}
            QTableView#SearchTable QHeaderView::section:first {{
                border-top-left-radius: 5px;
            }}
            QTableView#SearchTable QHeaderView::section:last {{
                border-top-right-radius: 5px;
                border-right: none;
            }}
            QPushButton#BillGreenBtn {{
                background-color: #EAFAF1;
                color: #145A32;
                border: 1px solid #82E0AA;
                font-weight: 600;
            }}
            QPushButton#BillGreenBtn:hover {{
                background-color: #D4EFDF;
            }}
            """
        )
        self.search_delegate.palette_cfg = dict(pal)
        self.search_table.viewport().update()

    def _on_tab_selection_summary(self, count: int, total_rub: int) -> None:
        self._active_sel_count = max(0, int(count or 0))
        self._active_sel_sum = max(0, int(total_rub or 0))
        self._update_minimal_footer()

    def _update_minimal_footer(self, use_cache_only: bool = False) -> None:
        cur_w = self.pages_stack.currentWidget() if self.pages_stack.count() > 0 else None
        key = self._tab_key_for_widget(cur_w) if cur_w is not None else ""

        parts: List[str] = []
        if self._active_sel_count >= 2:
            if self._active_sel_sum > 0:
                sum_s = f"{self._active_sel_sum:,} ₽".replace(",", " ")
                parts.append(f"Выделено: {self._active_sel_count} ({sum_s})")
            else:
                parts.append(f"Выделено: {self._active_sel_count}")

        if key == "price":
            parts.append("Локальный прайс")
        elif key == "printers" and self.printers_tab is not None and self.printers_tab._is_local_test():
            parts.append("Локальный тест (Excel)")
        elif key == "computers" and self.computers_tab is not None and self.computers_tab._is_local_test():
            parts.append("Локальный тест (Excel)")
        elif key.startswith("local:"):
            parts.append("Локальный файл (.xlsx)")
        elif key:
            tab_ts = self._tab_sync_ts_cache.get(key, "")
            if not tab_ts and not use_cache_only:
                tab_ts = self.cache_db.get_tab_last_sync(key)
                if not tab_ts and key in ("search_cartridges", "search_printers", "reports"):
                    tab_ts = self.cache_db.get_meta("last_sync_at", "")
                if tab_ts:
                    self._tab_sync_ts_cache[key] = tab_ts
            parts.append(f"Синхр.: {tab_ts}" if tab_ts else "Синхр.: —")
        else:
            parts.append("Синхр.: —")

        self.status_stats_label.setText("  |  ".join(parts))

    def _collect_taken_profiles(self) -> List[Dict[str, Any]]:
        prof = self.config.get_user_profile()
        my_uid = prof["user_id"]
        by_uid: Dict[str, Dict[str, Any]] = {}
        for row in self.cache_db.get_other_profiles(exclude_user_id=my_uid):
            uid = str(row.get("user_id") or "").strip()
            if uid and uid != my_uid:
                by_uid[uid] = {
                    "user_id": uid,
                    "user_name": str(row.get("user_name") or "").strip(),
                    "user_avatar": str(row.get("user_avatar") or "cap_master").strip(),
                }
        for peer in self._online_peers:
            uid = str(peer.get("uid") or "").strip()
            if uid and uid != my_uid:
                by_uid[uid] = {
                    "user_id": uid,
                    "user_name": str(peer.get("name") or "").strip(),
                    "user_avatar": str(peer.get("avatar") or "cap_master").strip(),
                }
        return list(by_uid.values())

    def _after_profile_saved(self, master_added: bool = False) -> None:
        prof = self.config.get_user_profile()
        self._populate_masters()
        if master_added:
            if self.printers_tab is not None:
                self.printers_tab.reload_autocomplete()
            if self.computers_tab is not None:
                self.computers_tab.reload_autocomplete()
            self._push_lists_async()
        self._lan_presence.update_identity(prof["user_name"], prof["user_avatar"])
        self._lan_chat.update_identity(prof["user_name"], prof["user_avatar"])
        self.cache_db.upsert_user_profile(prof["user_id"], prof["user_name"], prof["user_avatar"])
        main_tbl = self.config.get_main_table()
        if main_tbl:
            self.cache_db.enqueue_op(
                op_type="upsert_profile",
                file_id=main_tbl["spreadsheet_id"],
                file_name=main_tbl["name"],
                sheet_name="_Профили",
                local_record_id=0,
                payload={
                    "user_id": prof["user_id"],
                    "user_name": prof["user_name"],
                    "user_avatar": prof["user_avatar"],
                },
            )
            self._start_sync(only_flush_queue=True, silent=True)
        self._refresh_online_avatars()

    def _attach_live_profiles_fetch(self, dlg: Any) -> None:
        if not self._has_google_connection_configured():
            return
        worker = _ProfilesFetchWorker(self.config, self.cache_db, self.sheets, parent=self)
        def _on_loaded(rows: List[Dict[str, Any]], d: Any = dlg) -> None:
            try:
                if d.isVisible():
                    d.merge_taken_profiles(rows)
            except RuntimeError:
                pass
        worker.profiles_loaded.connect(_on_loaded)
        self._track_worker(worker)
        worker.start()

    def _prompt_first_run_profile(self) -> None:
        if self.config.get("profile_configured", False):
            return
        from app.profile_dialog import ProfileDialog
        dlg = ProfileDialog(
            self.config,
            first_run=True,
            taken_profiles=self._collect_taken_profiles(),
            parent=self,
        )
        self._attach_live_profiles_fetch(dlg)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._after_profile_saved(master_added=bool(getattr(dlg, 'master_added', False)))

    def _open_profile_dialog(self) -> None:
        from app.profile_dialog import ProfileDialog
        dlg = ProfileDialog(
            self.config,
            first_run=False,
            taken_profiles=self._collect_taken_profiles(),
            parent=self,
        )
        self._attach_live_profiles_fetch(dlg)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._after_profile_saved(master_added=bool(getattr(dlg, 'master_added', False)))

    def _show_self_avatar_menu(self, btn: QWidget, pos: QPoint) -> None:
        menu = QMenu(self)
        act_edit = menu.addAction("Изменить имя и аватарку...")
        act_edit.triggered.connect(self._open_profile_dialog)
        menu.addSeparator()
        act_new = menu.addAction("Создать новый профиль для этого ПК...")
        act_new.triggered.connect(self._reset_workstation_profile_now)
        menu.addSeparator()
        act_adm = menu.addAction("Управление пользователями (Мастер-админ)...")
        act_adm.triggered.connect(self._open_user_admin_dialog)
        menu.exec(btn.mapToGlobal(pos))

    def _open_user_admin_dialog(self, parent_widget: Optional[QWidget] = None, skip_password: bool = False) -> None:
        host = parent_widget if isinstance(parent_widget, QWidget) else self
        from app.user_admin_dialog import UserAdminDialog, verify_master_admin_password
        if not verify_master_admin_password(self.config, parent=host, skip_prompt=bool(skip_password)):
            return
        dlg = UserAdminDialog(
            config=self.config,
            cache_db=self.cache_db,
            online_peers_provider=lambda: list(self._online_peers),
            parent=host,
        )
        dlg.profile_updated.connect(self._on_admin_edit_user)
        dlg.profile_deleted.connect(self._on_admin_delete_user)
        dlg.refresh_requested.connect(lambda d=dlg: self._refresh_admin_dialog_from_google(d))
        if hasattr(dlg, "remote_update_requested"):
            dlg.remote_update_requested.connect(self._on_admin_remote_update_requested)
        self._refresh_admin_dialog_from_google(dlg)
        dlg.exec()

    def _refresh_admin_dialog_from_google(self, dlg: Any) -> None:
        if not self._has_google_connection_configured():
            return
        worker = _ProfilesFetchWorker(self.config, self.cache_db, self.sheets, parent=self)
        def _on_loaded(_rows: List[Dict[str, Any]], d: Any = dlg) -> None:
            try:
                if d.isVisible():
                    d.reload_users()
            except RuntimeError:
                pass
        worker.profiles_loaded.connect(_on_loaded)
        self._track_worker(worker)
        worker.start()

    def _on_admin_edit_user(self, payload: Dict[str, Any]) -> None:
        uid = str(payload.get("user_id") or "").strip()
        uname = str(payload.get("user_name") or "").strip()
        uav = str(payload.get("user_avatar") or "cap_master").strip()
        if not uid or not uname:
            return
        my_uid = str(self.config.get_user_id() or "").strip()
        self.cache_db.upsert_user_profile(uid, uname, uav)
        self.cache_db.update_chat_peer_identity(uid, uname, uav)
        if uid == my_uid:
            self.config.set_user_profile(uname, uav)
            self._lan_presence.update_identity(uname, uav)
            self._lan_chat.update_identity(uname, uav)
            self._sync_default_master_from_profile()
        else:
            for p in self._online_peers:
                if str(p.get("uid") or "") == uid:
                    p["name"] = uname
                    p["avatar"] = uav
            self._lan_chat.broadcast_admin_profile_cmd_async(
                self._online_peers,
                action="update",
                target_uid=uid,
                user_name=uname,
                user_avatar=uav,
            )
        main_tbl = self.config.get_main_table()
        if main_tbl:
            self.cache_db.enqueue_op(
                op_type="upsert_profile",
                file_id=main_tbl["spreadsheet_id"],
                file_name=main_tbl["name"],
                sheet_name="_Профили",
                local_record_id=0,
                payload={"user_id": uid, "user_name": uname, "user_avatar": uav},
            )
            self._start_sync(only_flush_queue=True, silent=True)
        self._refresh_online_avatars()

    def _on_admin_delete_user(self, target_uid: str) -> None:
        uid = str(target_uid or "").strip()
        if not uid:
            return
        my_uid = str(self.config.get_user_id() or "").strip()
        self.cache_db.delete_user_profile(uid)
        self._online_peers = [p for p in self._online_peers if str(p.get("uid") or "") != uid]
        main_tbl = self.config.get_main_table()
        if main_tbl:
            self.cache_db.enqueue_op(
                op_type="delete_profile",
                file_id=main_tbl["spreadsheet_id"],
                file_name=main_tbl["name"],
                sheet_name="_Профили",
                local_record_id=0,
                payload={"user_id": uid},
            )
            self._start_sync(only_flush_queue=True, silent=True)
        if uid == my_uid:
            self.config.reset_workstation_identity(autosave=True)
            self._restart_for_ui_scale()
            return
        self._lan_chat.broadcast_admin_profile_cmd_async(
            self._lan_presence.get_online_peers(),
            action="delete",
            target_uid=uid,
        )
        self._refresh_online_avatars()

    def _on_admin_remote_update_requested(self, target_uids: List[str]) -> None:
        uids = [str(u or "").strip() for u in (target_uids or []) if str(u or "").strip()]
        if not uids:
            return
        my_uid = str(self.config.get_user_id() or "").strip()
        my_name = str(self.config.get_user_profile().get("user_name") or "Администратор")
        online = list(self._lan_presence.get_online_peers())
        sent_cnt = 0
        if "*" in uids or "ALL" in uids:
            targets = [p for p in online if str(p.get("uid") or "") != my_uid]
            if targets:
                self._lan_chat.broadcast_admin_profile_cmd_async(
                    targets,
                    action="remote_update",
                    target_uid="*",
                    user_name=my_name,
                    user_avatar=APP_VERSION,
                )
                sent_cnt = len(targets)
        else:
            uid_set = set(uids)
            for p in online:
                puid = str(p.get("uid") or "").strip()
                if puid in uid_set and puid != my_uid:
                    self._lan_chat.broadcast_admin_profile_cmd_async(
                        [p],
                        action="remote_update",
                        target_uid=puid,
                        user_name=my_name,
                        user_avatar=APP_VERSION,
                    )
                    sent_cnt += 1
        self._log.info("Отправлена команда удалённого обновления на %d ПК (цели: %s)", sent_cnt, uids)
        self.statusBar().showMessage(
            f"Команда обновления отправлена по LAN на {sent_cnt} ПК (с предупреждением 10 сек).",
            7000,
        )

    def _on_admin_profile_command(self, cmd: Dict[str, Any]) -> None:
        target_uid = str(cmd.get("target_uid") or "").strip()
        action = str(cmd.get("action") or "").strip().lower()
        my_uid = str(self.config.get_user_id() or "").strip()
        if not target_uid:
            return
        if action == "remote_update":
            if target_uid in (my_uid, "*", "ALL"):
                initiator = str(cmd.get("user_name") or "Администратор").strip()
                target_ver = str(cmd.get("user_avatar") or "").strip()
                self._handle_remote_update_command(initiator, target_ver=target_ver)
            return
        if target_uid != my_uid:
            if action == "delete":
                self.cache_db.delete_user_profile(target_uid)
                self._online_peers = [p for p in self._online_peers if str(p.get("uid") or "") != target_uid]
                self._refresh_online_avatars()
            elif action == "update":
                uname = str(cmd.get("user_name") or "").strip()
                uav = str(cmd.get("user_avatar") or "cap_master").strip()
                if uname:
                    self.cache_db.upsert_user_profile(target_uid, uname, uav)
                    self.cache_db.update_chat_peer_identity(target_uid, uname, uav)
                    self._refresh_online_avatars()
            return

        if action == "update":
            uname = str(cmd.get("user_name") or "").strip()
            uav = str(cmd.get("user_avatar") or "cap_master").strip()
            if uname:
                self.config.set_user_profile(uname, uav)
                self.cache_db.upsert_user_profile(my_uid, uname, uav)
                self._lan_presence.update_identity(uname, uav)
                self._lan_chat.update_identity(uname, uav)
                self._sync_default_master_from_profile()
                self._refresh_online_avatars()
                self.statusBar().showMessage(f"Мастер-админ обновил ваш профиль: {uname}", 8000)
        elif action == "delete":
            self.cache_db.delete_user_profile(my_uid)
            self.config.reset_workstation_identity(autosave=True)
            QMessageBox.information(
                self,
                "Профиль сброшен Мастер-админом",
                "Мастер-админ удалил старый профиль этого ПК (для устранения дублей).\n"
                "Сейчас выберите свободное имя и аватарку.",
            )
            self._prompt_first_run_profile()

    def _reset_workstation_profile_now(self) -> None:
        ans = QMessageBox.question(
            self,
            "Новый профиль для этого ПК",
            "Создать отдельный профиль для этого компьютера?\n\n"
            "• Выдаст новый уникальный сетевой ID (коллеги увидят этот ПК в сети)\n"
            "• Очистит чужую переписку, принятые файлы чата, чужой буфер «В работе» и чужой запас номеров\n"
            "• Все подключённые Google Таблицы, ключ, прайс, справочники и настройки сохранятся\n\n"
            "Программа быстро перезапустится и предложит выбрать имя и аватарку.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            self.cache_db.purge_workstation_private_data(get_app_dir())
        except Exception:
            pass
        self.config.reset_workstation_identity(autosave=True)
        self._restart_for_ui_scale()

    def _on_lan_peers_changed(self, peers: List[Dict[str, Any]]) -> None:
        self._online_peers = list(peers)
        peers_by_uid = {}
        for peer in self._online_peers:
            uid = str(peer.get("uid") or "").strip()
            if uid:
                peers_by_uid[uid] = peer
                p_nm = str(peer.get("name") or "Сотрудник")
                p_av = str(peer.get("avatar") or "cap_master")
                p_ver = str(peer.get("ver") or peer.get("version") or "").strip()
                self.cache_db.upsert_user_profile(uid, p_nm, p_av)
                self.cache_db.update_chat_peer_identity(uid, p_nm, p_av)
                if p_ver and self._known_peer_versions.get(uid) != p_ver:
                    self._known_peer_versions[uid] = p_ver
                    try:
                        self.cache_db.set_meta(f"peer_ver:{uid}", p_ver)
                    except Exception:
                        pass
        for uid, win in list(self._chat_windows.items()):
            if uid in peers_by_uid:
                win.update_peer_info(peers_by_uid[uid], online=True)
            else:
                win.update_peer_info({"uid": uid}, online=False)
        self.typo_tab.set_online_peers(self._online_peers)
        self._refresh_online_avatars()

    def _play_chat_sound(self) -> None:
        if not bool(self.config.get("chat_sound_enabled", True)):
            return
        if sys.platform.startswith("win"):
            try:
                import winsound

                wav_path = get_chat_sound_wav()
                if wav_path is not None and wav_path.is_file():
                    winsound.PlaySound(
                        str(wav_path),
                        winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
                    )
                    return
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
                return
            except Exception:
                try:
                    import winsound

                    winsound.MessageBeep(winsound.MB_ICONASTERISK)
                    return
                except Exception:
                    pass
        QApplication.beep()

    def _open_chat_with_peer(self, peer: Dict[str, Any], online: bool = True) -> None:
        uid = str(peer.get("uid") or "").strip()
        if not uid:
            return
        try:
            win = self._chat_windows.get(uid)
            if win is None:
                p_copy = dict(peer)
                p_copy["online"] = online
                # parent=None keeps open chat windows visible even when MainWindow minimizes or hides to tray
                from app.chat_dialog import ChatDialog
                win = ChatDialog(p_copy, self.config, self.cache_db, parent=None)
                if not self._base_app_icon.isNull():
                    win.setWindowIcon(self._base_app_icon)
                win.send_payload_requested.connect(self._on_chat_send_requested)
                win.edit_payload_requested.connect(self._on_chat_edit_requested)
                win.marked_read.connect(lambda _u: QTimer.singleShot(0, self._refresh_online_avatars))
                win.sound_toggled.connect(self._sync_chat_sound_buttons)
                self._chat_windows[uid] = win
            else:
                win.update_peer_info(peer, online=online)
                if self.cache_db.get_unread_counts().get(uid, 0) > 0:
                    win.reload_history(preserve_unread_highlight=True)

            self.cache_db.mark_chat_read(uid)
            # Defer avatar rebuild so we never destroy the clicked tile synchronously inside its own mousePressEvent
            QTimer.singleShot(0, self._refresh_online_avatars)
            if win.isMinimized():
                win.setWindowState(win.windowState() & ~Qt.WindowState.WindowMinimized)
            if hasattr(win, "ensure_on_visible_screen"):
                win.ensure_on_visible_screen()
            win.show()
            win.raise_()
            win.activateWindow()
        except Exception as exc:
            self._log.exception("Не удалось открыть окно чата (uid=%s): %s", uid, exc)
            QMessageBox.warning(self, "Чат", f"Не удалось открыть окно чата:\n{exc}")

    def _sync_chat_sound_buttons(self, _enabled: bool) -> None:
        for win in self._chat_windows.values():
            win.sync_sound_state()

    def _on_chat_send_requested(self, payload: Dict[str, Any]) -> None:
        peer_uid = str(payload.get("peer_uid") or "").strip()
        msg_uid = str(payload.get("msg_uid") or "").strip()
        if not peer_uid or not msg_uid:
            return

        # Resolve freshest IP / chat_port from live peers
        target_ip = str(payload.get("peer_ip") or "")
        target_port = int(payload.get("peer_chat_port") or 0)
        for p in self._online_peers:
            if str(p.get("uid") or "") == peer_uid:
                target_ip = str(p.get("ip") or target_ip)
                target_port = int(p.get("chat_port") or target_port)
                break
        if target_port <= 0:
            target_port = DEFAULT_CHAT_PORT

        saved_msg = self.cache_db.add_chat_message(
            peer_uid=peer_uid,
            peer_name=str(payload.get("peer_name") or "Сотрудник"),
            peer_avatar=str(payload.get("peer_avatar") or "cap_master"),
            direction="out",
            kind=str(payload.get("kind") or "text"),
            text=str(payload.get("text") or ""),
            file_name=str(payload.get("file_name") or ""),
            file_path=str(payload.get("file_path") or ""),
            file_size=int(payload.get("file_size") or 0),
            timestamp_str=str(payload.get("timestamp_str") or ""),
            is_read=True,
            msg_uid=msg_uid,
        )
        win = self._chat_windows.get(peer_uid)
        if win is not None:
            win.append_message(saved_msg)

        self._pending_send_peer[msg_uid] = peer_uid
        self._lan_chat.send_message_async(
            target_ip=target_ip,
            target_port=target_port,
            msg_uid=msg_uid,
            kind=saved_msg["kind"],
            text=saved_msg["text"],
            file_path=saved_msg["file_path"],
            timestamp_str=saved_msg["timestamp_str"],
        )

    def _on_chat_send_finished(self, msg_uid: str, ok: bool, err: str) -> None:
        peer_uid = self._pending_send_peer.pop(msg_uid, "")
        if not ok and peer_uid:
            win = self._chat_windows.get(peer_uid)
            if win is not None:
                win.show_send_error(err or "Не удалось доставить сообщение")
            self.statusBar().showMessage(f"Чат: {err}", 5000)

    def _on_chat_edit_requested(self, payload: Dict[str, Any]) -> None:
        peer_uid = str(payload.get("peer_uid") or "").strip()
        msg_uid = str(payload.get("msg_uid") or "").strip()
        new_text = str(payload.get("new_text") or "").strip()
        if not peer_uid or not msg_uid or not new_text:
            return
        self.cache_db.update_chat_message_text(peer_uid, msg_uid, new_text)
        win = self._chat_windows.get(peer_uid)
        if win is not None:
            win.reload_history(preserve_unread_highlight=False)

        target_ip = str(payload.get("peer_ip") or "")
        target_port = int(payload.get("peer_chat_port") or 0)
        for p in self._online_peers:
            if str(p.get("uid") or "") == peer_uid:
                target_ip = str(p.get("ip") or target_ip)
                target_port = int(p.get("chat_port") or target_port)
                break
        if target_ip:
            self._lan_chat.send_edit_async(
                target_ip=target_ip,
                target_port=target_port or DEFAULT_CHAT_PORT,
                msg_uid=msg_uid,
                new_text=new_text,
            )

    def _on_chat_message_edited(self, data: Dict[str, Any]) -> None:
        peer_uid = str(data.get("peer_uid") or "").strip()
        msg_uid = str(data.get("msg_uid") or "").strip()
        new_text = str(data.get("new_text") or "")
        if not peer_uid or not msg_uid:
            return
        if self.cache_db.update_chat_message_text(peer_uid, msg_uid, new_text):
            win = self._chat_windows.get(peer_uid)
            if win is not None:
                win.reload_history(preserve_unread_highlight=False)

    def _on_chat_message_received(self, msg: Dict[str, Any]) -> None:
        peer_uid = str(msg.get("peer_uid") or "").strip()
        if not peer_uid:
            return
        peer_name = str(msg.get("peer_name") or "Сотрудник")
        peer_avatar = str(msg.get("peer_avatar") or "cap_master")

        win = self._chat_windows.get(peer_uid)
        is_actively_viewing = bool(win is not None and win.isVisible() and win.isActiveWindow())

        saved_msg = self.cache_db.add_chat_message(
            peer_uid=peer_uid,
            peer_name=peer_name,
            peer_avatar=peer_avatar,
            direction="in",
            kind=str(msg.get("kind") or "text"),
            text=str(msg.get("text") or ""),
            file_name=str(msg.get("file_name") or ""),
            file_path=str(msg.get("file_path") or ""),
            file_size=int(msg.get("file_size") or 0),
            timestamp_str=str(msg.get("timestamp_str") or ""),
            is_read=is_actively_viewing,
            msg_uid=str(msg.get("msg_uid") or ""),
        )
        if win is not None:
            win.append_message(saved_msg)

        if not is_actively_viewing:
            self._play_chat_sound()
            preview = sticker_preview_text(saved_msg["text"])[:45] if saved_msg["text"] else f"файл: {saved_msg['file_name']}"
            self.statusBar().showMessage(f"Новое сообщение от {peer_name}: {preview}", 7000)
            try:
                QApplication.alert(self, 0)
            except Exception:
                pass
            if not self.isVisible() or self.isMinimized() or not self.isActiveWindow():
                self._show_tray_notification(
                    title=f"Чат: {peer_name}",
                    message=preview,
                    kind="chat",
                    peer_uid=peer_uid,
                    avatar_id=peer_avatar,
                )

        self._refresh_online_avatars()

    def _enhance_chat_dialog_buttons(self, win: QDialog, peer_uid: str, peer_name: str) -> None:
        """
        Replaces Win7-incompatible emoji glyphs (🔕 / 🗑) in ChatDialog header with crisp vector icons
        and converts the clear button to clean ONLY transferred local files while keeping full chat history.
        """
        sound_btn: Optional[QAbstractButton] = None
        clear_btn: Optional[QAbstractButton] = None

        for attr in ("btn_sound", "sound_btn", "btn_mute", "mute_btn", "btn_notify"):
            cand = getattr(win, attr, None)
            if isinstance(cand, QAbstractButton):
                sound_btn = cand
                break

        for attr in ("btn_clear", "clear_btn", "btn_clear_history", "btn_trash", "trash_btn"):
            cand = getattr(win, attr, None)
            if isinstance(cand, QAbstractButton):
                clear_btn = cand
                break

        all_btns = list(win.findChildren(QAbstractButton))
        if sound_btn is None:
            for b in all_btns:
                txt = str(b.text() or "")
                tip = str(b.toolTip() or "").lower()
                if any(ch in txt for ch in ("🔔", "🔕", "🔊", "🔇")) or any(
                    kw in tip for kw in ("звук", "оповещ", "уведомл", "sound", "mute")
                ):
                    sound_btn = b
                    break

        if clear_btn is None:
            for b in all_btns:
                if b is sound_btn:
                    continue
                txt = str(b.text() or "")
                tip = str(b.toolTip() or "").lower()
                if any(skip in tip or skip in txt.lower() for skip in ("отправ", "файл", "прикреп", "встав")):
                    continue
                if any(ch in txt for ch in ("🗑", "🧹")) or any(
                    kw in tip for kw in ("очист", "истор", "удал", "clear", "trash")
                ):
                    clear_btn = b
                    break

        # Sibling fallback: if sound_btn sits next to a twin small square button in the same parent
        if clear_btn is None and sound_btn is not None and sound_btn.parentWidget() is not None:
            for b in sound_btn.parentWidget().findChildren(QAbstractButton):
                if b is sound_btn:
                    continue
                if b.maximumWidth() <= 44 and b.maximumHeight() <= 44:
                    txt_l = str(b.text() or "").lower()
                    if not any(skip in txt_l for skip in ("отправ", "файл", "+")):
                        clear_btn = b
                        break

        if sound_btn is not None:
            def _apply_bell_visual() -> None:
                en = bool(self.config.get("chat_sound_enabled", True))
                sound_btn.setText("")
                sound_btn.setIcon(make_bell_icon(enabled=en, size=18))
                sound_btn.setIconSize(QSize(18, 18))
                sound_btn.setToolTip(
                    "Звук уведомлений: ВКЛ (нажмите, чтобы выключить)"
                    if en
                    else "Звук уведомлений: ВЫКЛ (нажмите, чтобы включить)"
                )

            orig_sync = getattr(win, "sync_sound_state", None)
            if callable(orig_sync):
                def _wrapped_sync(_orig=orig_sync, _apply=_apply_bell_visual) -> None:
                    _orig()
                    _apply()

                setattr(win, "sync_sound_state", _wrapped_sync)

            sound_btn.clicked.connect(lambda *_: QTimer.singleShot(0, _apply_bell_visual))
            _apply_bell_visual()

        if clear_btn is not None:
            try:
                clear_btn.clicked.disconnect()
            except Exception:
                pass
            clear_btn.setText("")
            clear_btn.setIcon(make_clean_files_icon(size=18))
            clear_btn.setIconSize(QSize(18, 18))
            clear_btn.setToolTip("Очистить пересланные файлы этого чата (история переписки сохранится)")
            clear_btn.clicked.connect(
                lambda _c=False, u=peer_uid, n=peer_name, w=win: self._clear_peer_transferred_files(u, n, w)
            )

    def _clear_peer_transferred_files(self, peer_uid: str, peer_name: str, parent_dlg: QWidget) -> None:
        rows = self.cache_db.get_chat_received_files(peer_uid)
        existing: List[Tuple[int, str, int]] = []
        total_bytes = 0
        for r in rows:
            fp = str(r.get("file_path") or "").strip()
            if fp and os.path.isfile(fp):
                try:
                    sz = os.path.getsize(fp)
                except Exception:
                    sz = int(r.get("file_size") or 0)
                existing.append((int(r["id"]), fp, sz))
                total_bytes += sz

        if not existing:
            QMessageBox.information(
                parent_dlg,
                "Очистка пересланных файлов",
                f"В чате с «{peer_name}» нет сохранённых принятых файлов на диске.\n"
                f"История переписки полностью сохранена.",
            )
            return

        if total_bytes >= 1024 * 1024:
            size_txt = f"{total_bytes / (1024.0 * 1024.0):.1f} МБ"
        else:
            size_txt = f"{max(1, total_bytes // 1024)} КБ"

        ans = QMessageBox.question(
            parent_dlg,
            "Очистить пересланные файлы",
            f"Удалить с диска принятые файлы из чата с «{peer_name}» ({len(existing)} шт., {size_txt})?\n\n"
            f"Вся история переписки в чате полностью сохранится.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        deleted_ids: List[int] = []
        for mid, fp, _sz in existing:
            try:
                os.remove(fp)
                deleted_ids.append(mid)
            except Exception:
                pass

        if deleted_ids:
            self.cache_db.clear_chat_file_paths(deleted_ids)
        self.statusBar().showMessage(
            f"Удалено принятых файлов чата с «{peer_name}»: {len(deleted_ids)} ({size_txt}). История сохранена.",
            6500,
        )

    def _style_unread_avatar_btn(self, btn: QWidget, phase: int) -> None:
        if phase % 2 == 0:
            btn.setStyleSheet(
                "QFrame#HeaderAvatarTile { background-color: #FADBD8; border: 1.5px solid #E74C3C; "
                "border-radius: 8px; }"
                "QFrame#HeaderAvatarTile:hover { background-color: #F5B7B1; }"
            )
        else:
            btn.setStyleSheet(
                "QFrame#HeaderAvatarTile { background-color: #FCF3CF; border: 1.5px solid #F39C12; "
                "border-radius: 8px; }"
                "QFrame#HeaderAvatarTile:hover { background-color: #F9E79F; }"
            )

    def _style_unread_status_btn(self, phase: int) -> None:
        self.btn_unread_status.setIcon(make_unread_alert_icon(15, pulse_alt=(phase % 2 == 1)))
        if phase % 2 == 0:
            self.btn_unread_status.setStyleSheet(
                "QPushButton#UnreadStatusBtn { background-color: #FDEDEC; color: #922B21; "
                "border: 1.5px solid #E74C3C; border-radius: 10px; padding: 1px 9px; font-weight: 700; }"
                "QPushButton#UnreadStatusBtn:hover { background-color: #FADBD8; }"
            )
        else:
            self.btn_unread_status.setStyleSheet(
                "QPushButton#UnreadStatusBtn { background-color: #FEF5E7; color: #9A5B06; "
                "border: 1.5px solid #F39C12; border-radius: 10px; padding: 1px 9px; font-weight: 700; }"
                "QPushButton#UnreadStatusBtn:hover { background-color: #FDEBD0; }"
            )

    def _play_typo_new_order_sound(self, urgent: bool = False) -> None:
        """Distinct ascending chime for new Typography orders (or custom typo_sound.wav next to .exe)."""
        if sys.platform.startswith("win"):
            custom_wav = get_typo_sound_wav()
            if custom_wav is not None and custom_wav.is_file():
                try:
                    import winsound

                    winsound.PlaySound(
                        str(custom_wav),
                        winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
                    )
                    return
                except Exception:
                    pass

            def _beep_worker(is_urg: bool = bool(urgent)) -> None:
                try:
                    import winsound

                    notes = [(988, 95), (1319, 95), (1568, 170)] if is_urg else [(880, 110), (1175, 165)]
                    for freq, dur in notes:
                        winsound.Beep(freq, dur)
                    return
                except Exception:
                    try:
                        import winsound

                        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                        return
                    except Exception:
                        pass

            threading.Thread(target=_beep_worker, daemon=True).start()
            return
        QApplication.beep()

    def _style_typo_alert_status_btn(self, phase: int) -> None:
        self.btn_typo_alert_status.setIcon(make_unread_alert_icon(15, pulse_alt=(phase % 2 == 1)))
        if phase % 2 == 0:
            self.btn_typo_alert_status.setStyleSheet(
                "QPushButton#TypoAlertStatusBtn { background-color: #FDEDEC; color: #922B21; "
                "border: 1.5px solid #E74C3C; border-radius: 10px; padding: 1px 9px; font-weight: 700; }"
                "QPushButton#TypoAlertStatusBtn:hover { background-color: #FADBD8; }"
            )
        else:
            self.btn_typo_alert_status.setStyleSheet(
                "QPushButton#TypoAlertStatusBtn { background-color: #FEF5E7; color: #9A5B06; "
                "border: 1.5px solid #F39C12; border-radius: 10px; padding: 1px 9px; font-weight: 700; }"
                "QPushButton#TypoAlertStatusBtn:hover { background-color: #FDEBD0; }"
            )

    def _update_typo_tab_alert_visual(self) -> None:
        if self.typo_tab not in self._right_widgets:
            return
        t_idx = self._right_widgets.index(self.typo_tab)
        if not (0 <= t_idx < self.right_tab_bar.count()):
            return
        if self._typo_unread_count > 0:
            self.right_tab_bar.setTabText(t_idx, f"Типография ({self._typo_unread_count})")
            self.right_tab_bar.setTabIcon(
                t_idx,
                make_unread_alert_icon(12, pulse_alt=(self._unread_pulse_phase % 2 == 1)),
            )
        else:
            self.right_tab_bar.setTabText(t_idx, "Типография")
            if not self._typo_base_tab_icon.isNull():
                self.right_tab_bar.setTabIcon(t_idx, self._typo_base_tab_icon)

    def _typo_notify_mode(self) -> str:
        mode = str(self.config.get("typo_notify_mode", "printer") or "printer").strip().lower()
        return mode if mode in ("printer", "receiver", "off") else "printer"

    def _notify_new_typo_order(self, order: Dict[str, Any], sender: str = "Коллега") -> None:
        if self._typo_notify_mode() != "printer":
            return
        num = int(order.get("order_num") or 0)
        client = str(order.get("client") or "").strip()
        is_urgent = bool(order.get("urgent"))

        self._play_typo_new_order_sound(urgent=is_urgent)
        try:
            QApplication.alert(self, 0)
        except Exception:
            pass

        urg_txt = "СРОЧНЫЙ " if is_urgent else ""
        cl_txt = f" ({client})" if client else ""
        self.statusBar().showMessage(f"Типография: {urg_txt}новый заказ №{num}{cl_txt} от {sender}", 9000)

        self._refresh_typo_unread_state()
        if not self.isVisible() or self.isMinimized() or not self.isActiveWindow():
            dl_req = str(order.get("deadline_requested") or "").strip()
            dl_part = f" • срок: {dl_req}" if dl_req else ""
            self._show_tray_notification(
                title=f"Типография: {urg_txt}заказ №{num}",
                message=f"{client or 'Клиент'} (от {sender}){dl_part}",
                kind="typo",
                urgent=is_urgent,
            )

    def _refresh_typo_unread_state(self) -> None:
        if self._typo_notify_mode() != "printer":
            self._typo_unread_count = 0
            self._typo_unread_last_num = 0
            self._typo_unread_last_client = ""
            self._typo_unread_urgent = False
            self._update_all_alert_indicators()
            return
        my_uid = str(self.config.get_user_id() or "")
        unconfirmed = self.cache_db.get_unconfirmed_typo_orders(exclude_creator_uid=my_uid)
        self._typo_unread_count = len(unconfirmed)
        if unconfirmed:
            top = unconfirmed[0]
            self._typo_unread_last_num = int(top.get("order_num") or 0)
            self._typo_unread_last_client = str(top.get("client") or "").strip()
            self._typo_unread_urgent = any(bool(o.get("urgent")) for o in unconfirmed)
        else:
            self._typo_unread_last_num = 0
            self._typo_unread_last_client = ""
            self._typo_unread_urgent = False
        self._update_all_alert_indicators()

    def _clear_typo_alert(self) -> None:
        self._refresh_typo_unread_state()

    def _open_typo_from_alert(self) -> None:
        if self.typo_tab in self._right_widgets:
            self._activate_tab_widget(self.typo_tab, persist=True)
        self._refresh_typo_unread_state()

    def _on_unread_pulse_tick(self) -> None:
        if not self._has_unread_alert:
            self._unread_pulse_timer.stop()
            return
        self._unread_pulse_phase = (self._unread_pulse_phase + 1) % 2
        for btn in list(self._unread_avatar_buttons):
            try:
                self._style_unread_avatar_btn(btn, self._unread_pulse_phase)
            except RuntimeError:
                pass
        if self.btn_unread_status.isVisible():
            self._style_unread_status_btn(self._unread_pulse_phase)
        if self.btn_typo_alert_status.isVisible():
            self._style_typo_alert_status_btn(self._unread_pulse_phase)
        if self._typo_unread_count > 0:
            self._update_typo_tab_alert_visual()
        if self._tray_icon is not None and self._tray_icon.isVisible():
            ic = self._alert_app_icon if (self._unread_pulse_phase % 2 == 0) else self._base_app_icon
            if not ic.isNull():
                self._tray_icon.setIcon(ic)

    def _update_all_alert_indicators(self) -> None:
        chat_cnt = int(self._chat_unread_total or 0)
        typo_cnt = int(self._typo_unread_count or 0)
        total_alerts = chat_cnt + typo_cnt
        self._has_unread_alert = total_alerts > 0

        if chat_cnt > 0:
            lbl = f"Сообщение ({chat_cnt})" if chat_cnt == 1 else f"Сообщения ({chat_cnt})"
            self.btn_unread_status.setText(lbl)
            self._style_unread_status_btn(self._unread_pulse_phase)
            self.btn_unread_status.setVisible(True)
        else:
            self.btn_unread_status.setVisible(False)

        if typo_cnt > 0:
            if typo_cnt == 1 and self._typo_unread_last_num > 0:
                prefix = "Типография СРОЧНО" if self._typo_unread_urgent else "Типография"
                t_lbl = f"{prefix}: №{self._typo_unread_last_num}"
            else:
                prefix = "Типография СРОЧНО" if self._typo_unread_urgent else "Типография"
                t_lbl = f"{prefix} (+{typo_cnt})"
            self.btn_typo_alert_status.setText(t_lbl)
            self._style_typo_alert_status_btn(self._unread_pulse_phase)
            self.btn_typo_alert_status.setVisible(True)
        else:
            self.btn_typo_alert_status.setVisible(False)

        self._update_typo_tab_alert_visual()

        if total_alerts > 0:
            self.setWindowTitle(f"(! {total_alerts}) {APP_NAME} v{APP_VERSION}")
            if not self._alert_app_icon.isNull():
                self.setWindowIcon(self._alert_app_icon)
                app_inst = QApplication.instance()
                if app_inst is not None:
                    app_inst.setWindowIcon(self._alert_app_icon)
            if not self._unread_pulse_timer.isActive():
                self._unread_pulse_timer.start()
        else:
            self._unread_pulse_timer.stop()
            self._unread_pulse_phase = 0
            self.setWindowTitle(f"{APP_NAME} v{APP_VERSION}")
            if not self._base_app_icon.isNull():
                self.setWindowIcon(self._base_app_icon)
                app_inst = QApplication.instance()
                if app_inst is not None:
                    app_inst.setWindowIcon(self._base_app_icon)
        self._refresh_tray_visual()

    def _update_unread_indicators(self, unread_map: Dict[str, int]) -> None:
        self._chat_unread_total = sum(int(v or 0) for v in (unread_map or {}).values())
        self._update_all_alert_indicators()

    def _open_first_unread_chat(self) -> None:
        unread_peers = self.cache_db.get_unread_peers_info()
        if not unread_peers:
            self._refresh_online_avatars()
            return
        target = unread_peers[0]
        uid = str(target.get("uid") or "")
        for p in self._online_peers:
            if str(p.get("uid") or "") == uid:
                self._open_chat_with_peer(dict(p), online=True)
                return
        self._open_chat_with_peer(dict(target), online=False)

    def _refresh_online_avatars(self) -> None:
        self._unread_avatar_buttons = []
        while self.online_avatars_lay.count():
            it = self.online_avatars_lay.takeAt(0)
            if it.widget():
                w_old = it.widget()
                w_old.hide()
                w_old.setParent(None)
                w_old.deleteLater()

        prof = self.config.get_user_profile()
        my_uid = str(prof.get("user_id") or "").strip()
        my_name = str(prof.get("user_name") or "").strip() or "Вы"
        unread_map = self.cache_db.get_unread_counts()

        # Self avatar tile (larger 36x36 + nickname underneath)
        self_tile = _HeaderAvatarTile(
            avatar_id=prof["user_avatar"],
            display_name=my_name,
            online=True,
            is_self=True,
            unread_count=0,
            tooltip=(
                f"Вы: {my_name} (в сети · ID: {my_uid})\n"
                f"ЛКМ — изменить имя/иконку | ПКМ — меню профиля / Мастер-админ"
            ),
        )
        self_tile.clicked.connect(self._open_profile_dialog)
        self_tile.right_clicked.connect(lambda pos, b=self_tile: self._show_self_avatar_menu(b, pos))
        self.online_avatars_lay.addWidget(self_tile)

        shown_uids = {my_uid} if my_uid else set()
        shown_ips: Set[str] = set()

        # Online LAN colleagues (36x36 + nickname underneath)
        for peer in self._online_peers:
            uid = str(peer.get("uid") or "").strip()
            p_ip = str(peer.get("ip") or "").strip()
            p_name = str(peer.get("name") or "Сотрудник").strip()
            if not uid or uid in shown_uids:
                continue
            if p_ip and p_ip in shown_ips:
                continue
            shown_uids.add(uid)
            if p_ip:
                shown_ips.add(p_ip)
            p_av = str(peer.get("avatar") or "cap_master")
            u_cnt = unread_map.get(uid, 0)

            ip_note = f" ({p_ip})" if p_ip else ""
            unread_note = f"\n! Непрочитанных сообщений: {u_cnt}" if u_cnt > 0 else ""
            p_tile = _HeaderAvatarTile(
                avatar_id=p_av,
                display_name=p_name,
                online=True,
                is_self=False,
                unread_count=u_cnt,
                tooltip=f"{p_name} — в сети{ip_note}{unread_note}\nНажмите, чтобы открыть чат / отправить файл",
            )
            if u_cnt > 0:
                self._style_unread_avatar_btn(p_tile, self._unread_pulse_phase)
                self._unread_avatar_buttons.append(p_tile)
            p_tile.clicked.connect(lambda pr=dict(peer): self._open_chat_with_peer(pr, online=True))
            self.online_avatars_lay.addWidget(p_tile)

        # Offline colleagues who still have unread messages
        fresh_profiles = {
            str(r.get("user_id") or "").strip(): r
            for r in self.cache_db.get_other_profiles(exclude_user_id=my_uid)
        }
        for u_peer in self.cache_db.get_unread_peers_info():
            uid = str(u_peer.get("uid") or "").strip()
            if not uid or uid in shown_uids:
                continue
            shown_uids.add(uid)
            fp = fresh_profiles.get(uid)
            if fp:
                u_peer = dict(u_peer)
                u_peer["name"] = str(fp.get("user_name") or u_peer["name"])
                u_peer["avatar"] = str(fp.get("user_avatar") or u_peer["avatar"])
            p_tile = _HeaderAvatarTile(
                avatar_id=u_peer["avatar"],
                display_name=u_peer["name"],
                online=False,
                is_self=False,
                unread_count=int(u_peer.get("unread") or 0),
                tooltip=f"{u_peer['name']} — не в сети\n! Непрочитанных сообщений: {u_peer['unread']}\nНажмите, чтобы прочитать",
            )
            self._style_unread_avatar_btn(p_tile, self._unread_pulse_phase)
            self._unread_avatar_buttons.append(p_tile)
            p_tile.clicked.connect(lambda pr=dict(u_peer): self._open_chat_with_peer(pr, online=False))
            self.online_avatars_lay.addWidget(p_tile)

        self._update_unread_indicators(unread_map)

    def _refresh_workload_indicator(self) -> None:
        try:
            from datetime import date as _dt_date, timedelta as _td
            from app.workload_engine import (
                ProductionCalendarCache,
                WorkloadStore,
                compute_today_load_summary,
                load_workload_settings,
            )
            cal = ProductionCalendarCache(self.cache_db)
            store = WorkloadStore(self.cache_db)
            st = load_workload_settings(self.config)
            today_d = _dt_date.today()
            entries = store.list_entries(min_date=today_d - _td(days=10), max_date=today_d + _td(days=10))
            pct, key = compute_today_load_summary(entries, cal, st)
            self.btn_workload.setIcon(_make_header_workload_icon(16, key))
            if key == "red":
                self.btn_workload.setStyleSheet(
                    "QPushButton#HeaderWorkloadBtn { background: #FDEDEC; color: #922B21; border: 1px solid #F5B7B1; "
                    "border-radius: 6px; padding: 0 10px; font-weight: 600; }"
                    "QPushButton#HeaderWorkloadBtn:hover { background: #FADBD8; border-color: #E74C3C; }"
                )
            elif key == "orange":
                self.btn_workload.setStyleSheet(
                    "QPushButton#HeaderWorkloadBtn { background: #FEF5E7; color: #9A5B06; border: 1px solid #F5B041; "
                    "border-radius: 6px; padding: 0 10px; font-weight: 600; }"
                    "QPushButton#HeaderWorkloadBtn:hover { background: #FDEBD0; border-color: #E67E22; }"
                )
            else:
                self.btn_workload.setStyleSheet(
                    "QPushButton#HeaderWorkloadBtn { background: #FFFFFF; color: #145A32; border: 1px solid #C8D6CE; "
                    "border-radius: 6px; padding: 0 10px; font-weight: 600; }"
                    "QPushButton#HeaderWorkloadBtn:hover { background: #EAFAF1; border-color: #198744; }"
                )
            self.btn_workload.setToolTip(f"Загруженность мастерской (сегодня: {pct}%)")
        except Exception:
            pass

    def _open_workload_dialog(self) -> None:
        if self._workload_window is None:
            from app.workload_dialog import WorkloadDialog
            win = WorkloadDialog(self.config, self.cache_db, parent=None)
            if not self._base_app_icon.isNull():
                win.setWindowIcon(self._base_app_icon)
            win.workload_changed.connect(self._refresh_workload_indicator)
            win.entry_mutated.connect(self._on_local_workload_mutated)
            self._workload_window = win
        else:
            self._workload_window.refresh_board()

        if self._workload_window.isMinimized():
            self._workload_window.setWindowState(
                self._workload_window.windowState() & ~Qt.WindowState.WindowMinimized
            )
        self._workload_window.show()
        self._workload_window.raise_()
        self._workload_window.activateWindow()

    def _on_local_workload_mutated(self, entry: Dict[str, Any]) -> None:
        self._refresh_workload_indicator()
        if isinstance(entry, dict) and entry.get("entry_uid"):
            if self._online_peers:
                self._lan_chat.broadcast_workload_event_async(self._online_peers, entry)
        main_tbl = self.config.get_main_table()
        if main_tbl:
            try:
                from app.workload_engine import WorkloadStore
                WorkloadStore(self.cache_db).replace_pending_workload_sync(
                    main_tbl["spreadsheet_id"], main_tbl["name"]
                )
                self._start_sync(only_flush_queue=True, silent=True)
            except Exception:
                pass

    def _on_remote_workload_event(self, data: Dict[str, Any]) -> None:
        sender_uid = str(data.get("sender_uid") or "").strip()
        if sender_uid and sender_uid == str(self.config.get_user_id() or ""):
            return
        entry = data.get("entry")
        if not isinstance(entry, dict) or not entry.get("entry_uid"):
            return
        try:
            from app.workload_engine import WorkloadStore
            changed = WorkloadStore(self.cache_db).upsert_remote_entry(entry)
            if changed:
                self._refresh_workload_indicator()
                if self._workload_window is not None and self._workload_window.isVisible():
                    self._workload_window.refresh_board()
        except Exception:
            pass

    def _open_arcade_dialog(self) -> None:
        if self._arcade_window is None:
            from app.arcade_dialog import ArcadeDialog
            win = ArcadeDialog(self.config, self.cache_db, parent=None)
            if not self._base_app_icon.isNull():
                win.setWindowIcon(self._base_app_icon)
            win.score_achieved.connect(self._on_local_arcade_score)
            self._arcade_window = win
        else:
            self._arcade_window.refresh_leaderboard()

        if self._arcade_window.isMinimized():
            self._arcade_window.setWindowState(
                self._arcade_window.windowState() & ~Qt.WindowState.WindowMinimized
            )
        self._arcade_window.show()
        self._arcade_window.raise_()
        self._arcade_window.activateWindow()

    @staticmethod
    def _normalize_arcade_season_key(raw_gid: str) -> Tuple[str, str]:
        """Normalizes 'tetris' -> ('tetris:YYYY-MM', 'Тетрис') so v0.1.54 & v0.1.55 share monthly seasons cleanly."""
        s = str(raw_gid or "").strip().lower()
        if ":" in s:
            base, stag = s.split(":", 1)
            base, stag = base.strip(), stag.strip()
        else:
            base = s
            stag = datetime.now().strftime("%Y-%m")
        lbl = {"tetris": "Тетрис", "snake": "Змейка", "arkanoid": "Арканоид", "2048": "2048", "invaders": "Космос", "pacman": "Пакман"}.get(base, base)
        return (f"{base}:{stag}" if (base and stag) else s), lbl

    def _on_local_arcade_score(self, game_id: str, score: int) -> None:
        skey, g_lbl = self._normalize_arcade_season_key(game_id)
        if not skey or int(score or 0) <= 0:
            return
        prof = self.config.get_user_profile()
        dt_str = datetime.now().strftime("%d.%m.%Y")
        is_new_best = self.cache_db.upsert_arcade_score(
            game_id=skey,
            user_id=prof["user_id"],
            user_name=prof["user_name"],
            user_avatar=prof["user_avatar"],
            score=int(score),
            achieved_at=dt_str,
        )
        if is_new_best:
            main_tbl = self.config.get_main_table()
            if main_tbl:
                self.cache_db.enqueue_op(
                    op_type="upsert_arcade_score",
                    file_id=main_tbl["spreadsheet_id"],
                    file_name=main_tbl["name"],
                    sheet_name="_Рекорды",
                    local_record_id=0,
                    payload={
                        "game_id": skey,
                        "user_id": prof["user_id"],
                        "user_name": prof["user_name"],
                        "user_avatar": prof["user_avatar"],
                        "best_score": int(score),
                        "achieved_at": dt_str,
                    },
                )
                self._start_sync(only_flush_queue=True, silent=True)
            if self._online_peers:
                self._lan_chat.broadcast_arcade_score_async(
                    self._online_peers,
                    game_id=skey,
                    best_score=int(score),
                    achieved_at=dt_str,
                )
            self.statusBar().showMessage(
                f"X-Arcade: новый рекорд месяца в «{g_lbl}» — {int(score):,}!".replace(",", " "),
                6500,
            )
        if self._arcade_window is not None and self._arcade_window.isVisible():
            self._arcade_window.refresh_leaderboard()

    def _on_remote_arcade_score(self, data: Dict[str, Any]) -> None:
        raw_gid = str(data.get("game_id") or "").strip().lower()
        uid = str(data.get("user_id") or "").strip()
        sc = int(data.get("best_score") or 0)
        if not raw_gid or not uid or sc <= 0 or uid == str(self.config.get_user_id() or ""):
            return
        skey, g_lbl = self._normalize_arcade_season_key(raw_gid)
        uname = str(data.get("user_name") or "Сотрудник")
        uav = str(data.get("user_avatar") or "cap_master")
        dt_str = str(data.get("achieved_at") or datetime.now().strftime("%d.%m.%Y"))
        updated = self.cache_db.upsert_arcade_score(skey, uid, uname, uav, sc, achieved_at=dt_str)
        if updated:
            self.statusBar().showMessage(
                f"X-Arcade: {uname} поставил новый рекорд месяца в «{g_lbl}» — {sc:,}!".replace(",", " "),
                7000,
            )
            if self._arcade_window is not None and self._arcade_window.isVisible():
                self._arcade_window.refresh_leaderboard()
            self._refresh_workload_indicator()
            if self._workload_window is not None and self._workload_window.isVisible():
                self._workload_window.refresh_board()

    def _sync_cache_archive_flags(self) -> None:
        try:
            cart_ids = [str(t.get("spreadsheet_id") or "") for t in self.config.get_tables() if t.get("spreadsheet_id")]
            prn_t = self.config.get_printers_table()
            prn_id = str(prn_t.get("spreadsheet_id") or "") if prn_t else ""
            comp_t = self.config.get_computers_table()
            comp_id = str(comp_t.get("spreadsheet_id") or "") if comp_t else ""
            self.cache_db.sync_archive_flags_for_active_sheets(
                active_cartridge_sheet=str(self.config.get("active_year") or "2027"),
                active_printer_sheet=self.config.get_printers_active_sheet(),
                active_computer_sheet=self.config.get_computers_active_sheet(),
                cartridge_file_ids=cart_ids,
                printer_file_id=prn_id,
                computer_file_id=comp_id,
            )
        except Exception as exc:
            self._log.warning("Не удалось обновить флаги архивных листов в кэше: %s", exc)

    def _check_auto_rollover_2027(self) -> None:
        if self.config.apply_auto_rollover_2027():
            self._sync_cache_archive_flags()
            self._rebuild_tabs()
            self._update_status_indicators()
            self.statusBar().showMessage(
                "С Новым 2027 годом! Автоматически открыт лист «2027» для картриджей и принтеров.",
                10000,
            )
            if self._has_google_connection_configured():
                self._start_sync(silent=True)

    def _on_broadcast_tables_config(self, parent_dlg: Optional[QWidget] = None) -> None:
        host = parent_dlg if isinstance(parent_dlg, QWidget) else self
        payload_lan = self.config.export_tables_registry(include_credentials=True)
        sent_peers = self._lan_chat.broadcast_tables_config_async(self._online_peers, payload_lan)

        cloud_queued = False
        main_tbl = self.config.get_main_table()
        if main_tbl:
            payload_cloud = {
                k: v
                for k, v in payload_lan.items()
                if k not in ("credentials_json_text", "credentials_filename")
            }
            self.cache_db.enqueue_op(
                op_type="sync_tables_registry",
                file_id=main_tbl["spreadsheet_id"],
                file_name=main_tbl["name"],
                sheet_name="Настройки",
                local_record_id=0,
                payload=payload_cloud,
            )
            cloud_queued = True
            self._start_sync(only_flush_queue=True, silent=True)

        msg_parts = [f"Отправлено по локальной сети (включая ключ доступа): {sent_peers} ПК."]
        if cloud_queued:
            msg_parts.append("Реестр таблиц также поставлен на сохранение в облако (выключенные ПК подхватят при запуске).")
        msg_parts.append("Профили коллег, аватарки, чаты и масштаб экрана не затрагиваются.")
        QMessageBox.information(host, "Рассылка настроек таблиц", "\n\n".join(msg_parts))

    def _on_remote_tables_config(self, data: Dict[str, Any]) -> None:
        sender_uid = str(data.get("sender_uid") or "").strip()
        if sender_uid and sender_uid == str(self.config.get_user_id() or ""):
            return
        reg = data.get("registry")
        if not isinstance(reg, dict):
            return
        if not self.config.apply_tables_registry(reg, force=True):
            return
        self.sheets.reset_client()
        try:
            active_cart_ids = [str(t.get("spreadsheet_id") or "") for t in self.config.get_tables() if t.get("spreadsheet_id")]
            prn_t = self.config.get_printers_table()
            prn_id = str(prn_t.get("spreadsheet_id") or "") if prn_t else ""
            comp_t = self.config.get_computers_table()
            comp_id = str(comp_t.get("spreadsheet_id") or "") if comp_t else ""
            self.cache_db.purge_disconnected_tables(active_cart_ids, printers_file_id=prn_id, computers_file_id=comp_id)
        except Exception:
            pass
        self._sync_cache_archive_flags()
        self._rebuild_tabs()
        self._dirty_tabs.update({"search_cartridges", "search_printers", "reports", "price", "typo"})
        self._refresh_widget_from_cache(self.pages_stack.currentWidget())
        self._refresh_workload_indicator()
        self._update_status_indicators()
        sender_nm = str(data.get("sender_name") or "Администратор")
        self.statusBar().showMessage(
            f"{sender_nm} обновил настройки таблиц — ваш ПК переключён автоматически (профиль и чаты сохранены).",
            9000,
        )
        if self._has_google_connection_configured():
            self._start_sync(silent=True)

    def _open_settings(self) -> None:
        from app.settings_dialog import SettingsDialog
        dlg = SettingsDialog(self.config, self.cache_db, self.sheets, parent=self)
        dlg.archives_loaded.connect(self._on_archives_updated_from_settings)
        if hasattr(dlg, "trash_restored"):
            dlg.trash_restored.connect(self._on_trash_restored_from_settings)
        dlg.toners_updated.connect(self._on_toners_updated_from_settings)
        dlg.typo_services_updated.connect(self._on_typo_services_updated_from_settings)
        dlg.price_updated.connect(self._on_price_updated_from_settings)
        dlg.update_downloaded.connect(self._on_update_ready)
        dlg.update_install_requested.connect(self._install_update_from_path)
        dlg.open_user_admin_requested.connect(lambda d=dlg: self._open_user_admin_dialog(parent_widget=d, skip_password=d.is_admin_unlocked()))
        dlg.broadcast_tables_requested.connect(lambda d=dlg: self._on_broadcast_tables_config(parent_dlg=d))
        self._restore_dialog_geometry(dlg, "settings_dialog_geometry", min_w=720, min_h=460)
        res = dlg.exec()
        self._save_dialog_geometry(dlg, "settings_dialog_geometry")
        if getattr(dlg, "restart_requested", False):
            self._restart_for_ui_scale()
            return
        if res or dlg.catalog_was_modified:
            self._sync_cache_archive_flags()
            self._configure_sync_timer()
            self._populate_masters()
            self._rebuild_tabs()
            self._dirty_tabs.update({"search_cartridges", "search_printers", "reports"})
            self._refresh_widget_from_cache(self.pages_stack.currentWidget())
            self._refresh_typo_unread_state()
            self._update_status_indicators()
            if dlg.catalog_was_modified and self._has_google_connection_configured():
                self._start_sync(only_flush_queue=True, silent=True)
            if res and self._has_google_connection_configured():
                if str(self.config.get("sync_mode", "lazy") or "lazy") == "periodic":
                    self._start_sync()
                else:
                    self._startup_lazy_sync()

    def _on_toners_updated_from_settings(self) -> None:
        self._push_lists_async()
        for tab in self.employee_tabs.values():
            tab.reload_autocomplete()
        if self.printers_tab is not None:
            self.printers_tab.reload_autocomplete()
        if self.computers_tab is not None:
            self.computers_tab.reload_autocomplete()

    def _on_typo_services_updated_from_settings(self) -> None:
        self.typo_tab.refresh_all()
        self._on_typo_services_changed()

    def _on_price_updated_from_settings(self) -> None:
        self.price_tab.refresh_all()
        self._on_price_changed()

    def _on_trash_restored_from_settings(self) -> None:
        for tab in self.employee_tabs.values():
            tab.reload_table(scroll_to_bottom=False)
        if self.printers_tab is not None:
            self.printers_tab.reload_table(scroll_to_bottom=False)
        if self.computers_tab is not None:
            self.computers_tab.reload_table(scroll_to_bottom=False)
        self._dirty_tabs.update({"search_cartridges", "search_printers", "reports"})
        self._update_status_indicators()
        if self._has_google_connection_configured():
            self._start_sync(only_flush_queue=True, silent=True)

    def _on_archives_updated_from_settings(self) -> None:
        self._refresh_filter_combos()
        self._run_search()
        self.price_tab.refresh_all()
        self.typo_tab.refresh_all()
        self.reports_tab.refresh_if_unlocked()
        for tab in self.employee_tabs.values():
            tab.reload_autocomplete()
            tab.refresh_sheet_combo()
            tab.reload_table(scroll_to_bottom=False)
        if self.printers_tab is not None:
            self.printers_tab.reload_autocomplete()
            self.printers_tab.refresh_sheet_combo()
            self.printers_tab.reload_table(scroll_to_bottom=False)
        if self.computers_tab is not None:
            self.computers_tab.reload_autocomplete()
            self.computers_tab.refresh_sheet_combo()
            self.computers_tab.reload_table(scroll_to_bottom=False)
        self.printers_search_tab.refresh_filters()
        self.printers_search_tab.run_search()
        self._update_status_indicators()

    def _on_background_tick(self) -> None:
        if str(self.config.get("sync_mode", "lazy") or "lazy") != "periodic":
            self._bg_timer.stop()
            return
        if not self._has_google_connection_configured():
            return
        self._start_sync(silent=True)

    def _trigger_daily_backup(self) -> None:
        from app.backup import DailyBackupThread
        w = DailyBackupThread(self.cache_db, self.config, force=False)
        w.backup_created.connect(
            lambda p: self.statusBar().showMessage(f"Создан ежедневный бэкап: {p}", 6000)
        )
        self._track_worker(w)
        w.start()

    def _start_sync(
        self,
        target_file_id: str = "",
        only_flush_queue: bool = False,
        silent: bool = False,
        include_shared: bool = True,
        force_shared: bool = False,
    ) -> None:
        if only_flush_queue and self.cache_db.count_pending_ops() == 0:
            return
        if not self._has_google_connection_configured():
            return
        if self._sync_busy:
            if only_flush_queue:
                self._resync_flush_needed = True
            elif target_file_id:
                if target_file_id not in self._pending_sync_targets:
                    self._pending_sync_targets.append(target_file_id)
                self._pending_sync_target = target_file_id
            return
        self._sync_busy = True
        if not silent:
            self.progress_bar.setVisible(True)

        was_full = not only_flush_queue
        worker = SyncWorker(
            self.sheets,
            self.config,
            self.cache_db,
            target_file_id=target_file_id,
            only_flush_queue=only_flush_queue,
            include_shared=include_shared,
            force_shared=force_shared,
        )
        worker.progress.connect(self.statusBar().showMessage)
        worker.finished_ok.connect(
            lambda msg, online, meta, wf=was_full: self._on_sync_done(msg, online, meta=meta, was_full_sync=wf)
        )
        worker.failed.connect(lambda err, offline: self._on_sync_error(err, offline, silent=silent))
        self._track_worker(worker)
        worker.start()

    def _on_sync_done(
        self,
        msg: str,
        online: bool,
        meta: Optional[Dict[str, Any]] = None,
        was_full_sync: bool = True,
    ) -> None:
        self._sync_busy = False
        self._is_online = online
        self.progress_bar.setVisible(False)

        info = meta or {}
        changed_ids = set(info.get("changed") or ())
        flushed_ids = set(info.get("flushed") or ())
        synced_ids = set(info.get("synced") or ())
        typo_synced = bool(info.get("typo"))
        now_ts = time.monotonic()
        ts_label = datetime.now().strftime("%d.%m %H:%M")
        prn_tbl_ts = self.config.get_printers_table()
        prn_sid_ts = str(prn_tbl_ts.get("spreadsheet_id") or "") if prn_tbl_ts else ""
        comp_tbl_ts = self.config.get_computers_table()
        comp_sid_ts = str(comp_tbl_ts.get("spreadsheet_id") or "") if comp_tbl_ts else ""
        for sid in synced_ids:
            self._last_file_sync_ts[sid] = now_ts
            if prn_sid_ts and sid == prn_sid_ts:
                self.cache_db.set_tab_last_sync("printers", ts_label)
                self.cache_db.set_tab_last_sync("search_printers", ts_label)
                self._tab_sync_ts_cache["printers"] = ts_label
                self._tab_sync_ts_cache["search_printers"] = ts_label
            elif comp_sid_ts and sid == comp_sid_ts:
                self.cache_db.set_tab_last_sync("computers", ts_label)
                self.cache_db.set_tab_last_sync("search_printers", ts_label)
                self._tab_sync_ts_cache["computers"] = ts_label
                self._tab_sync_ts_cache["search_printers"] = ts_label
            else:
                self.cache_db.set_tab_last_sync(sid, ts_label)
                self.cache_db.set_tab_last_sync("search_cartridges", ts_label)
                self._tab_sync_ts_cache[sid] = ts_label
                self._tab_sync_ts_cache["search_cartridges"] = ts_label
        if bool(info.get("unfinished_synced")):
            self._refresh_unfinished_marks_views()
        if typo_synced:
            self.cache_db.set_tab_last_sync("typo", ts_label)
            self._tab_sync_ts_cache["typo"] = ts_label
        if synced_ids or typo_synced:
            self.cache_db.set_tab_last_sync("reports", ts_label)
            self._tab_sync_ts_cache["reports"] = ts_label

        touched_ids = changed_ids | flushed_ids
        if bool(info.get("registry_updated")):
            self._sync_cache_archive_flags()
            self.sheets.reset_client()
            self._rebuild_tabs()
            self._dirty_tabs.update({"search_cartridges", "search_printers", "reports", "price", "typo"})
            self.statusBar().showMessage("Настройки таблиц автоматически обновлены из облачного реестра.", 7000)

        if was_full_sync and (changed_ids or typo_synced):
            self._populate_masters()

        # Mark ONLY affected tabs as dirty; refresh ONLY the currently visible tab (zero background UI freezes!)
        prn_tbl = self.config.get_printers_table()
        prn_sid = str(prn_tbl.get("spreadsheet_id") or "") if prn_tbl else ""
        comp_tbl = self.config.get_computers_table()
        comp_sid = str(comp_tbl.get("spreadsheet_id") or "") if comp_tbl else ""

        for sid in touched_ids:
            if sid in self.employee_tabs:
                self._dirty_tabs.add(sid)
                self._dirty_tabs.add("search_cartridges")
                self._dirty_tabs.add("reports")
            elif prn_sid and sid == prn_sid:
                self._dirty_tabs.add("printers")
                self._dirty_tabs.add("search_printers")
                self._dirty_tabs.add("reports")
            elif comp_sid and sid == comp_sid:
                self._dirty_tabs.add("computers")
                self._dirty_tabs.add("search_printers")
                self._dirty_tabs.add("reports")

        if bool(info.get("price")):
            self._dirty_tabs.add("price")
            self.cache_db.set_tab_last_sync("price", ts_label)
            self._tab_sync_ts_cache["price"] = ts_label
            if (
                self.pages_stack.currentWidget() is self.price_tab
                and self.price_tab._loaded
                and not self.price_tab.search_edit.hasFocus()
            ):
                self._dirty_tabs.discard("price")
                self.price_tab.refresh_all(preserve_state=True)
        if bool(info.get("catalogs")):
            cur_w_now = self.pages_stack.currentWidget() if self.pages_stack.count() > 0 else None
            for sid_k, tab in self.employee_tabs.items():
                if tab is cur_w_now:
                    tab.reload_autocomplete()
                    tab.reload_table(scroll_to_bottom=False)
                else:
                    self._catalogs_dirty_tabs.add(sid_k)
                    self._dirty_tabs.add(sid_k)
            if self.printers_tab is not None:
                if self.printers_tab is cur_w_now:
                    self.printers_tab.reload_autocomplete()
                    self.printers_tab.reload_table(scroll_to_bottom=False)
                else:
                    self._catalogs_dirty_tabs.add("printers")
                    self._dirty_tabs.add("printers")
            if self.computers_tab is not None:
                if self.computers_tab is cur_w_now:
                    self.computers_tab.reload_autocomplete()
                    self.computers_tab.reload_table(scroll_to_bottom=False)
                else:
                    self._catalogs_dirty_tabs.add("computers")
                    self._dirty_tabs.add("computers")
            self._dirty_tabs.add("search_cartridges")
            self._dirty_tabs.add("search_printers")
            self._dirty_tabs.add("reports")
        if typo_synced:
            self._dirty_tabs.add("typo")
            try:
                cur_typo_uids = self.cache_db.get_active_typo_order_uids()
                if self._initial_sync_done:
                    my_uid = str(self.config.get_user_id() or "")
                    brand_new = sorted(cur_typo_uids - self._known_typo_order_uids - self._typo_alerted_uids)
                    for n_uid in brand_new:
                        self._typo_alerted_uids.add(n_uid)
                        ord_rec = self.cache_db.get_typo_order(n_uid)
                        if ord_rec and str(ord_rec.get("created_by_uid") or "") != my_uid:
                            self._notify_new_typo_order(
                                ord_rec,
                                sender=str(ord_rec.get("created_by_name") or "Коллега"),
                            )
                self._known_typo_order_uids |= cur_typo_uids
                self._refresh_typo_unread_state()
            except Exception:
                pass

        if was_full_sync and online:
            self._initial_sync_done = True
            if self._arcade_window is not None and self._arcade_window.isVisible():
                self._arcade_window.refresh_leaderboard()

        # Notify LAN colleagues immediately when THIS PC flushed sheet edits to Google (instant multi-PC sync!)
        if online and flushed_ids and self._online_peers:
            self._broadcast_sheet_sync_hint(sorted(flushed_ids))

        cur_w = self.pages_stack.currentWidget() if self.pages_stack.count() > 0 else None
        cur_key = self._tab_key_for_widget(cur_w) if cur_w is not None else ""
        if cur_key and cur_key in self._dirty_tabs:
            self._refresh_widget_from_cache(cur_w)

        self._update_status_indicators()
        self.statusBar().showMessage(msg, 5000)

        if self._resync_flush_needed or (online and self.cache_db.count_pending_ops() > 0):
            self._resync_flush_needed = False
            QTimer.singleShot(180, lambda: self._start_sync(only_flush_queue=True, silent=True))
        elif self._pending_sync_targets:
            nxt = self._pending_sync_targets.pop(0)
            self._pending_sync_target = self._pending_sync_targets[0] if self._pending_sync_targets else ""
            QTimer.singleShot(180, lambda fid=nxt: self._start_sync(target_file_id=fid, silent=True, include_shared=False))
        elif self._pending_sync_target:
            nxt = self._pending_sync_target
            self._pending_sync_target = ""
            QTimer.singleShot(180, lambda fid=nxt: self._start_sync(target_file_id=fid, silent=True, include_shared=False))

    def _on_sync_error(self, err: str, offline_likely: bool, silent: bool = False) -> None:
        self._sync_busy = False
        self._is_online = not offline_likely
        self.progress_bar.setVisible(False)
        self._update_status_indicators()
        self._log.warning("Ошибка синхронизации (offline=%s): %s", offline_likely, err)
        err_low = str(err or "").lower()
        if "429" in err_low or "quota exceeded" in err_low:
            self.statusBar().showMessage("Лимит Google API (429) — пауза 20 сек., повторим автоматически", 18000)
            if self.cache_db.count_pending_ops() > 0:
                QTimer.singleShot(20000, lambda: self._start_sync(only_flush_queue=True, silent=True))
        else:
            short_err = (err or "Нет связи с Google").splitlines()[0]
            self.statusBar().showMessage(f"Офлайн / ошибка связи: {short_err}")
        if not silent and self.cache_db.count_pending_ops() == 0:
            QMessageBox.warning(
                self,
                "Нет связи с Google",
                f"Не удалось связаться с Google Таблицей (программа продолжает работать в офлайн-режиме):\n\n{err}",
            )

    def _reserve_numbers_async(self) -> None:
        if not self.config.get_main_table():
            return
        w = ReserveNumbersWorker(self.sheets, self.config)
        w.finished_ok.connect(self._on_reserve_done)
        w.failed.connect(lambda _err: self._on_reserve_failed())
        self._track_worker(w)
        w.start()

    def _on_reserve_done(self, start_n: int, end_n: int) -> None:
        self._is_online = True
        self._update_status_indicators()
        self.statusBar().showMessage(f"Забронирован запас номеров: {start_n}–{end_n}")

    def _on_reserve_failed(self) -> None:
        self._is_online = False
        self._update_status_indicators()

    def _push_lists_async(self) -> None:
        main_tbl = self.config.get_main_table()
        if not main_tbl:
            return
        w = PushListsWorker(self.sheets, main_tbl)
        sid = str(main_tbl.get("spreadsheet_id") or "")
        if sid:
            w.finished.connect(lambda s=sid: self._broadcast_sheet_sync_hint([s]))
        self._track_worker(w)
        w.start()

    def _jump_to_global_history(self, number: str) -> None:
        if self.search_page not in self._left_widgets:
            QMessageBox.information(
                self,
                "Поиск скрыт",
                "Вкладка «Поиск: Картриджи» отключена в Настройках → Рабочее место.",
            )
            return
        self._activate_tab_widget(self.search_page, persist=True)
        self.file_filter_combo.setCurrentIndex(0)
        self.sheet_filter_combo.setCurrentIndex(0)
        self.chk_only_comments.setChecked(False)
        self.chk_only_unbilled.setChecked(False)
        self.search_edit.setText(number)
        self._run_search()

    def _jump_to_printer_serial_history(self, serial: str) -> None:
        if self.printers_search_tab not in self._left_widgets:
            QMessageBox.information(
                self,
                "Поиск скрыт",
                "Вкладка «Поиск: Техника» отключена в Настройках → Рабочее место.",
            )
            return
        self._activate_tab_widget(self.printers_search_tab, persist=True)
        self.printers_search_tab.search_serial(serial)

    def _on_printers_data_changed(self) -> None:
        cur = self.pages_stack.currentWidget()
        if cur is self.printers_search_tab:
            self.printers_search_tab.refresh_filters()
            self.printers_search_tab.run_search()
        else:
            self._dirty_tabs.add("search_printers")
        if cur is self.reports_tab:
            self.reports_tab.refresh_if_unlocked()
        else:
            self._dirty_tabs.add("reports")
        self._update_status_indicators()

    def _on_printer_search_record_edited(self, updated: Dict[str, Any]) -> None:
        if self.printers_tab is not None:
            orig = self.cache_db.resolve_printer_record(
                record_id=int(updated.get("id") or 0),
                file_id=str(updated.get("file_id") or ""),
                sheet_name=str(updated.get("sheet_name") or ""),
                row_num=int(updated.get("row_num") or 0),
            ) or dict(updated)
            self.printers_tab._apply_record_edit(orig, updated)
            return
        rec_id = int(updated.get("id") or 0)
        if rec_id <= 0:
            return
        updated["pending"] = True
        actual_id = self.cache_db.update_printer_record_local(rec_id, updated)
        if actual_id > 0:
            rec_id = actual_id
            updated["id"] = actual_id
        self.cache_db.enqueue_op(
            op_type="edit_printer_record",
            file_id=str(updated.get("file_id") or ""),
            file_name=str(updated.get("file_name") or "Принтеры"),
            sheet_name=str(updated.get("sheet_name") or self.config.get_printers_active_sheet()),
            local_record_id=rec_id,
            payload=updated,
        )
        self._on_printers_data_changed()
        self._start_sync(only_flush_queue=True, silent=True)

    def _on_printer_search_record_deleted(self, rec: Dict[str, Any]) -> None:
        if self.printers_tab is not None:
            self.printers_tab._delete_records([rec])
            return
        rec_id = int(rec.get("id") or 0)
        if rec_id <= 0:
            return
        snap = self.cache_db.delete_local_printer_record(rec_id)
        if snap:
            self.cache_db.remove_pending_ops_for_record(rec_id)
            rn = int(snap.get("row_num") or 0)
            if (not snap.get("_was_offline_only")) and 2 <= rn < 1_000_000:
                self.cache_db.enqueue_op(
                    op_type="delete_printer_record",
                    file_id=str(snap.get("file_id") or ""),
                    file_name=str(snap.get("file_name") or "Принтеры"),
                    sheet_name=str(snap.get("sheet_name") or self.config.get_printers_active_sheet()),
                    local_record_id=rec_id,
                    payload={
                        "row_num": rn,
                        "expected": snap.get("_cloud_expected") or {
                            "client": str(snap.get("client") or "").strip(),
                            "device": str(snap.get("device") or "").strip(),
                            "serial": str(snap.get("serial") or "").strip(),
                            "work": str(snap.get("work") or "").strip(),
                            "date_str": normalize_date_str(str(snap.get("date_str") or "")),
                        },
                    },
                )
        self._on_printers_data_changed()
        self._start_sync(only_flush_queue=True, silent=True)

    def _on_computers_data_changed(self) -> None:
        cur = self.pages_stack.currentWidget()
        if cur is self.printers_search_tab:
            self.printers_search_tab.refresh_filters()
            self.printers_search_tab.run_search()
        else:
            self._dirty_tabs.add("search_printers")
        if cur is self.reports_tab:
            self.reports_tab.refresh_if_unlocked()
        else:
            self._dirty_tabs.add("reports")
        self._update_status_indicators()

    def _on_computer_search_record_edited(self, updated: Dict[str, Any]) -> None:
        if self.computers_tab is not None:
            orig = self.cache_db.resolve_computer_record(
                record_id=int(updated.get("id") or 0),
                file_id=str(updated.get("file_id") or ""),
                sheet_name=str(updated.get("sheet_name") or ""),
                row_num=int(updated.get("row_num") or 0),
            ) or dict(updated)
            self.computers_tab._apply_record_edit(orig, updated)
            return
        rec_id = int(updated.get("id") or 0)
        if rec_id <= 0:
            return
        updated["pending"] = True
        actual_id = self.cache_db.update_computer_record_local(rec_id, updated)
        if actual_id > 0:
            rec_id = actual_id
            updated["id"] = actual_id
        self.cache_db.enqueue_op(
            op_type="edit_computer_record",
            file_id=str(updated.get("file_id") or ""),
            file_name=str(updated.get("file_name") or "Компьютеры"),
            sheet_name=str(updated.get("sheet_name") or self.config.get_computers_active_sheet()),
            local_record_id=rec_id,
            payload=updated,
        )
        self._on_computers_data_changed()
        self._start_sync(only_flush_queue=True, silent=True)

    def _on_computer_search_record_deleted(self, rec: Dict[str, Any]) -> None:
        if self.computers_tab is not None:
            self.computers_tab._delete_records([rec])
            return
        rec_id = int(rec.get("id") or 0)
        if rec_id <= 0:
            return
        snap = self.cache_db.delete_local_computer_record(rec_id)
        if snap:
            self.cache_db.remove_pending_ops_for_record(rec_id)
            rn = int(snap.get("row_num") or 0)
            if (not snap.get("_was_offline_only")) and 2 <= rn < 1_000_000:
                self.cache_db.enqueue_op(
                    op_type="delete_computer_record",
                    file_id=str(snap.get("file_id") or ""),
                    file_name=str(snap.get("file_name") or "Компьютеры"),
                    sheet_name=str(snap.get("sheet_name") or self.config.get_computers_active_sheet()),
                    local_record_id=rec_id,
                    payload={
                        "row_num": rn,
                        "expected": snap.get("_cloud_expected") or {
                            "client": str(snap.get("client") or "").strip(),
                            "device": str(snap.get("device") or "").strip(),
                            "serial": str(snap.get("serial") or "").strip(),
                            "work": str(snap.get("work") or "").strip(),
                            "date_str": normalize_date_str(str(snap.get("date_str") or "")),
                        },
                    },
                )
        self._on_computers_data_changed()
        self._start_sync(only_flush_queue=True, silent=True)

    def _selected_search_records(self) -> List[Dict[str, Any]]:
        sel = self.search_table.selectionModel()
        if not sel:
            return []
        idxs = sorted({i.row() for i in sel.selectedRows()})
        return [r for r in (self.search_model.row_at(i) for i in idxs) if r]

    def _on_search_cell_clicked(self, index: QModelIndex) -> None:
        rec = self.search_model.row_at(index.row())
        if rec and index.column() == 3 and str(rec.get("comment") or "").strip():
            self._open_search_info_for(rec)

    def _on_search_double_click(self, index: QModelIndex) -> None:
        rec = self.search_model.row_at(index.row())
        if rec:
            self._open_search_info_for(rec)

    def _open_selected_search_info(self) -> None:
        recs = self._selected_search_records()
        if not recs:
            QMessageBox.information(self, "Инфо", "Выберите строку в таблице поиска.")
            return
        self._open_search_info_for(recs[0])

    def _open_search_info_for(self, rec: Dict[str, Any]) -> None:
        can_edit = not bool(rec.get("is_archive"))
        audit_events = self.cache_db.get_audit_for_record(rec, limit=8)
        from app.info_dialog import InfoDialog
        dlg = InfoDialog(rec, self.config, can_edit=can_edit, audit_events=audit_events, cache_db=self.cache_db, parent=self)
        dlg.show_history_requested.connect(self._jump_to_global_history)
        dlg.record_edited.connect(lambda upd, orig=dict(rec): self._on_search_record_edited(upd, original=orig))
        dlg.delete_requested.connect(self._on_search_record_deleted)
        dlg.exec()

    def _on_search_record_deleted(self, rec: Dict[str, Any]) -> None:
        fid = str(rec.get("file_id") or "")
        tab = self.employee_tabs.get(fid)
        if tab:
            tab._delete_records([rec])
            return
        rec_id = int(rec.get("id") or 0)
        if rec_id <= 0:
            return
        snap = self.cache_db.delete_local_record(rec_id)
        if snap:
            self.cache_db.remove_pending_ops_for_record(rec_id)
            if not snap.get("_was_offline_only") and 2 <= int(snap.get("row_num") or 0) < 1_000_000:
                self.cache_db.enqueue_op(
                    op_type="delete_record",
                    file_id=fid,
                    file_name=str(snap.get("file_name") or ""),
                    sheet_name=str(snap.get("sheet_name") or self.config.get("active_year", "2027")),
                    local_record_id=rec_id,
                    payload={
                        "row_num": int(snap["row_num"]),
                        "expected": snap.get("_cloud_expected") or {
                            "org": str(snap.get("org") or "").strip(),
                            "cartridge": str(snap.get("cartridge") or "").strip(),
                            "number": str(snap.get("number") or "").strip(),
                            "work": str(snap.get("work") or "").strip(),
                            "date_str": normalize_date_str(str(snap.get("date_str") or "")),
                        },
                    },
                )
        self._on_any_data_changed()
        self._start_sync(only_flush_queue=True, silent=True)

    def _on_search_record_edited(self, updated: Dict[str, Any], original: Optional[Dict[str, Any]] = None) -> None:
        rec_id = int(updated.get("id") or 0)
        if rec_id <= 0:
            return
        orig_snap = dict(original) if isinstance(original, dict) else (self.cache_db.get_record_by_id(rec_id) or {})
        was_pending = bool(orig_snap.get("pending"))
        updated["pending"] = True
        actual_id = self.cache_db.update_record_local(rec_id, updated)
        if actual_id > 0:
            rec_id = actual_id
            updated["id"] = actual_id
        prof = self.config.get_user_profile()
        ev = self.cache_db.add_audit_event(
            file_id=str(updated.get("file_id") or ""),
            sheet_name=str(updated.get("sheet_name") or self.config.get("active_year", "2027")),
            row_num=int(updated.get("row_num") or 0),
            record_key=make_audit_record_key(updated),
            local_record_id=rec_id,
            action="Изменил запись",
            user_name=prof["user_name"],
            user_avatar=prof["user_avatar"],
        )
        main_tbl = self.config.get_main_table()
        if main_tbl:
            self.cache_db.enqueue_op(
                op_type="add_audit",
                file_id=main_tbl["spreadsheet_id"],
                file_name=main_tbl["name"],
                sheet_name="_История",
                local_record_id=0,
                payload={"events": [ev]},
            )
        if not (was_pending and self.cache_db.update_pending_add_payload(rec_id, updated)):
            edit_pl = dict(updated)
            if orig_snap:
                edit_pl["expected"] = {
                    "org": str(orig_snap.get("org") or "").strip(),
                    "cartridge": str(orig_snap.get("cartridge") or "").strip(),
                    "number": str(orig_snap.get("number") or "").strip(),
                    "work": str(orig_snap.get("work") or "").strip(),
                    "date_str": normalize_date_str(str(orig_snap.get("date_str") or "")),
                }
            self.cache_db.enqueue_op(
                op_type="edit_record",
                file_id=str(updated.get("file_id") or ""),
                file_name=str(updated.get("file_name") or ""),
                sheet_name=str(updated.get("sheet_name") or self.config.get("active_year", "2027")),
                local_record_id=rec_id,
                payload=edit_pl,
            )
        self._on_any_data_changed()
        for tab in self.employee_tabs.values():
            tab.reload_table(scroll_to_bottom=False)
        self._start_sync(only_flush_queue=True, silent=True)

    def _show_search_context_menu(self, pos: QPoint) -> None:
        index = self.search_table.indexAt(pos)
        if not index.isValid() or self.search_model.is_day_header_row(index.row()):
            return
        sm = self.search_table.selectionModel()
        sel_rows = {i.row() for i in sm.selectedRows()} if sm else set()
        if index.row() not in sel_rows:
            self.search_table.selectRow(index.row())
        recs = self._selected_search_records()
        if not recs:
            return
        menu = QMenu(self)
        act_bill = menu.addAction("Счёт (закрасить весь блок клиента)")
        act_bill.triggered.connect(lambda: self._mark_search_selected_billed(True))
        act_unbill = menu.addAction("Снять счёт (весь блок клиента)")
        act_unbill.triggered.connect(lambda: self._mark_search_selected_billed(False))
        menu.addSeparator()
        act_info = menu.addAction("ℹ Инфо / Редактировать")
        act_info.triggered.connect(self._open_selected_search_info)
        menu.exec(self.search_table.viewport().mapToGlobal(pos))

    def _mark_search_selected_billed(self, billed: bool) -> None:
        sel = self.search_table.selectionModel()
        if not sel:
            return
        selected_indices = sorted({idx.row() for idx in sel.selectedRows()})
        if not selected_indices:
            QMessageBox.information(self, "Счёт", "Выделите одну или несколько строк в таблице поиска.")
            return

        expanded_rows = set()
        for r_idx in selected_indices:
            for batch_r in self.search_model.client_batch_row_indices(r_idx):
                expanded_rows.add(batch_r)
        all_recs = [r for r in (self.search_model.row_at(i) for i in sorted(expanded_rows)) if r]
        if not all_recs:
            return

        active_year = str(self.config.get("active_year", "2027") or "2027")
        editable_recs = [
            r for r in all_recs
            if not bool(r.get("is_archive")) and str(r.get("sheet_name") or "") == active_year
        ]
        skipped_arch = len(all_recs) - len(editable_recs)
        if not editable_recs:
            QMessageBox.information(
                self,
                "Архивный лист",
                "Выбранные строки находятся в архивном листе (только чтение).\n"
                "Отмечать «Счёт» можно только для записей активного года.",
            )
            return

        by_scope: Dict[Tuple[str, str, str], List[Dict[str, Any]]] = {}
        for r in editable_recs:
            k = (str(r.get("file_id") or ""), str(r.get("file_name") or ""), str(r.get("sheet_name") or active_year))
            by_scope.setdefault(k, []).append(r)

        prof = self.config.get_user_profile()
        action_txt = "Выставил счёт" if billed else "Снял счёт"
        audit_events: List[Dict[str, Any]] = []
        affected_fids = set()

        for (fid, fname, sh_name), recs_grp in by_scope.items():
            rec_ids = [int(r["id"]) for r in recs_grp if int(r.get("id") or 0) > 0]
            row_nums = [int(r["row_num"]) for r in recs_grp if 2 <= int(r.get("row_num") or 0) < 1_000_000 and not r.get("pending")]
            if not rec_ids:
                continue
            self.cache_db.set_records_billed_local(rec_ids, billed)
            row_fps = {
                str(int(r["row_num"])): {
                    "org": str(r.get("org") or "").strip(),
                    "cartridge": str(r.get("cartridge") or "").strip(),
                    "number": str(r.get("number") or "").strip(),
                    "work": str(r.get("work") or "").strip(),
                    "date_str": normalize_date_str(str(r.get("date_str") or "")),
                }
                for r in recs_grp
                if 2 <= int(r.get("row_num") or 0) < 1_000_000 and not r.get("pending")
            }
            self.cache_db.enqueue_op(
                op_type="set_billed",
                file_id=fid,
                file_name=fname,
                sheet_name=sh_name,
                local_record_id=0,
                payload={"billed": bool(billed), "record_ids": rec_ids, "row_nums": row_nums, "row_fingerprints": row_fps},
            )
            affected_fids.add(fid)
            for r in recs_grp:
                ev = self.cache_db.add_audit_event(
                    file_id=fid,
                    sheet_name=sh_name,
                    row_num=int(r.get("row_num") or 0),
                    record_key=make_audit_record_key(r),
                    local_record_id=int(r.get("id") or 0),
                    action=action_txt,
                    user_name=prof["user_name"],
                    user_avatar=prof["user_avatar"],
                )
                audit_events.append(ev)

        main_tbl = self.config.get_main_table()
        if audit_events and main_tbl:
            self.cache_db.enqueue_op(
                op_type="add_audit",
                file_id=main_tbl["spreadsheet_id"],
                file_name=main_tbl["name"],
                sheet_name="_История",
                local_record_id=0,
                payload={"events": audit_events},
            )

        prev_scroll = self.search_table.verticalScrollBar().value()
        self._run_search()
        QTimer.singleShot(30, lambda v=prev_scroll: self.search_table.verticalScrollBar().setValue(v))
        for fid in affected_fids:
            tab = self.employee_tabs.get(fid)
            if tab is not None:
                tab.reload_table(scroll_to_bottom=False)
        self._dirty_tabs.add("reports")
        self._update_status_indicators()
        self._start_sync(only_flush_queue=True, silent=True)
        note_arch = f" (пропущено архивных: {skipped_arch})" if skipped_arch > 0 else ""
        self.statusBar().showMessage(
            f"{action_txt}: обработано записей — {len(editable_recs)}{note_arch}",
            6000,
        )

    def _print_search_results(self) -> None:
        rows = self._selected_search_records()
        if not rows:
            rows = self.search_model.all_rows()
        if not rows:
            QMessageBox.information(self, "Печать", "Нет строк для печати.")
            return
        from app.print_dialog import PrintPreviewDialog
        dlg = PrintPreviewDialog(rows, price_items=self.cache_db.get_price_items(), parent=self)
        dlg.exec()

    def _on_reports_billed_changed(self) -> None:
        for tab in self.employee_tabs.values():
            tab.reload_table(scroll_to_bottom=False)
        if self.printers_tab is not None:
            self.printers_tab.reload_table(scroll_to_bottom=False)
        if self.computers_tab is not None:
            self.computers_tab.reload_table(scroll_to_bottom=False)
        self._dirty_tabs.update({"search_cartridges", "search_printers"})
        self._update_status_indicators()
        self._start_sync(only_flush_queue=True, silent=True)

    def _on_price_changed(self) -> None:
        main_tbl = self.config.get_main_table()
        if main_tbl:
            self.cache_db.replace_pending_price_sync(main_tbl["spreadsheet_id"], main_tbl["name"])
        self._update_status_indicators()
        self._start_sync(only_flush_queue=True, silent=True)

    def _broadcast_sheet_sync_hint(self, file_ids: List[str]) -> None:
        clean_ids = [str(fid or "").strip() for fid in (file_ids or []) if str(fid or "").strip()]
        if not clean_ids or not self._online_peers:
            return
        prof = self.config.get_user_profile()
        payload = {
            "kind": "sheet_sync_hint",
            "file_ids": clean_ids,
            "sender_uid": prof["user_id"],
            "sender_name": prof["user_name"],
            "ts": time.time(),
        }
        self._lan_chat.broadcast_typo_event_async(self._online_peers, payload)

    def _on_remote_sheet_sync_hint(self, event_data: Dict[str, Any]) -> None:
        sender_uid = str(event_data.get("sender_uid") or "").strip()
        if sender_uid and sender_uid == str(self.config.get_user_id() or ""):
            return
        if not self._has_google_connection_configured():
            return

        known_ids = {str(t.get("spreadsheet_id") or "") for t in self.config.get_tables()}
        prn = self.config.get_printers_table()
        if prn and str(prn.get("spreadsheet_id") or "") != "LOCAL_PRINTERS_TEST":
            known_ids.add(str(prn.get("spreadsheet_id") or ""))
        comp = self.config.get_computers_table()
        if comp and str(comp.get("spreadsheet_id") or "") != "LOCAL_COMPUTERS_TEST":
            known_ids.add(str(comp.get("spreadsheet_id") or ""))
        sys_t = self.config.get_system_table()
        if sys_t and str(sys_t.get("spreadsheet_id") or "").strip():
            known_ids.add(str(sys_t.get("spreadsheet_id") or "").strip())
        main_t = self.config.get_main_table()
        if main_t and str(main_t.get("spreadsheet_id") or "").strip():
            known_ids.add(str(main_t.get("spreadsheet_id") or "").strip())

        active_w = self.pages_stack.currentWidget() if self.pages_stack.count() > 0 else None
        active_sid = ""
        if isinstance(active_w, EmployeeTab):
            active_sid = str(active_w.table_cfg.get("spreadsheet_id") or "")
        elif active_w is self.printers_tab and self.printers_tab is not None:
            active_sid = str(self.printers_tab.table_cfg.get("spreadsheet_id") or "")
        elif active_w is self.computers_tab and self.computers_tab is not None:
            active_sid = str(self.computers_tab.table_cfg.get("spreadsheet_id") or "")
        on_search_cart = active_w is self.search_page
        on_search_prn = active_w is self.printers_search_tab
        cart_sids = {str(t.get("spreadsheet_id") or "") for t in self.config.get_tables()}
        prn_sid = str(prn.get("spreadsheet_id") or "") if (prn and str(prn.get("spreadsheet_id") or "") != "LOCAL_PRINTERS_TEST") else ""
        comp_sid = str(comp.get("spreadsheet_id") or "") if (comp and str(comp.get("spreadsheet_id") or "") != "LOCAL_COMPUTERS_TEST") else ""
        shared_sids = set()
        if sys_t and str(sys_t.get("spreadsheet_id") or "").strip():
            shared_sids.add(str(sys_t.get("spreadsheet_id") or "").strip())
        if main_t and str(main_t.get("spreadsheet_id") or "").strip():
            shared_sids.add(str(main_t.get("spreadsheet_id") or "").strip())

        added = False
        has_shared = False
        for raw_fid in (event_data.get("file_ids") or []):
            fid = str(raw_fid or "").strip()
            if not fid or fid not in known_ids:
                continue
            is_shared_fid = fid in shared_sids
            is_visible_fid = (
                (fid == active_sid)
                or (on_search_cart and fid in cart_sids)
                or (on_search_prn and fid in (prn_sid, comp_sid))
            )
            if is_shared_fid or is_visible_fid:
                if fid not in self._lan_hint_queue:
                    self._lan_hint_queue.append(fid)
                    added = True
                if is_shared_fid:
                    has_shared = True
            else:
                # Tab is NOT open right now -> zero Google API reads now!
                # Mark stale so switching to that tab pulls fresh rows immediately via _maybe_lazy_sync_tab.
                self._last_file_sync_ts[fid] = 0.0
        if added:
            jitter_ms = random.randint(1400, 3800) if has_shared else random.randint(600, 2200)
            self._lan_sync_hint_timer.start(jitter_ms)

    def _flush_lan_sync_hints(self) -> None:
        if not self._lan_hint_queue:
            return
        queued = list(self._lan_hint_queue)
        self._lan_hint_queue.clear()
        first = queued[0]
        for rest in queued[1:]:
            if rest not in self._pending_sync_targets:
                self._pending_sync_targets.append(rest)
        main_tbl = self.config.get_main_table()
        main_sid = str(main_tbl.get("spreadsheet_id") or "") if main_tbl else ""
        want_shared = bool(main_sid and main_sid in queued)
        self._start_sync(target_file_id=first, silent=True, include_shared=want_shared)

    def _on_typo_orders_changed(self, event_payload: Dict[str, Any]) -> None:
        if isinstance(event_payload, dict):
            ord_obj = event_payload.get("order") if isinstance(event_payload.get("order"), dict) else event_payload
            ouid = str(ord_obj.get("order_uid") or "").strip()
            if ouid:
                self._known_typo_order_uids.add(ouid)
                self._typo_alerted_uids.add(ouid)
        self._lan_chat.broadcast_typo_event_async(self._online_peers, event_payload)
        self._refresh_typo_unread_state()
        self._update_status_indicators()
        self._start_sync(only_flush_queue=True, silent=True)

    def _refresh_unfinished_marks_views(self) -> None:
        if self.printers_tab is not None:
            self.printers_tab.refresh_unfinished_marks()
        if self.computers_tab is not None:
            self.computers_tab.refresh_unfinished_marks()
        if getattr(self, "printers_search_tab", None) is not None:
            self.printers_search_tab.refresh_unfinished_marks()

    def _on_local_unfinished_marks_changed(self, payload: Dict[str, Any]) -> None:
        self._refresh_unfinished_marks_views()
        if self._online_peers:
            prof = self.config.get_user_profile()
            lan_msg = {
                "kind": "unfinished_marks_sync",
                "payload": payload,
                "sender_uid": str(prof.get("user_id") or ""),
                "sender_name": str(prof.get("user_name") or ""),
            }
            self._lan_chat.broadcast_typo_event_async(self._online_peers, lan_msg)
        main_tbl = self.config.get_main_table()
        if main_tbl and self._has_google_connection_configured():
            self.cache_db.enqueue_op(
                op_type="sync_unfinished_marks",
                file_id=main_tbl["spreadsheet_id"],
                file_name=main_tbl["name"],
                sheet_name="Настройки",
                local_record_id=0,
                payload=payload,
            )
            self._start_sync(only_flush_queue=True, silent=True)

    def _on_typo_services_changed(self) -> None:
        self._update_status_indicators()
        self._start_sync(only_flush_queue=True, silent=True)

    def _on_typo_download_file_requested(
        self,
        order_uid: str,
        file_uid: str,
        file_name: str,
        owner_uid: str,
    ) -> None:
        # Prioritize the peer who owns the file, then try any other online colleague (in case they already downloaded it!)
        candidates = []
        others = []
        for p in self._online_peers:
            ip = str(p.get("ip") or "").strip()
            port = int(p.get("chat_port") or DEFAULT_CHAT_PORT)
            if not ip or port <= 0:
                continue
            if str(p.get("uid") or "") == str(owner_uid or ""):
                candidates.append((ip, port))
            else:
                others.append((ip, port))
        candidates.extend(others)
        ord_obj = self.cache_db.get_typo_order(order_uid)
        dest_dir = self.typo_tab.get_order_dir_for_order(ord_obj, fallback_uid=order_uid)
        self._lan_chat.download_typo_file_async(candidates, order_uid, file_uid, file_name, dest_dir=dest_dir)

    def _on_typo_remote_event(self, event_data: Dict[str, Any]) -> None:
        if isinstance(event_data, dict) and str(event_data.get("kind") or "") == "sheet_sync_hint":
            self._on_remote_sheet_sync_hint(event_data)
            return
        if isinstance(event_data, dict) and str(event_data.get("kind") or "") == "unfinished_marks_sync":
            if self.cache_db.merge_remote_unfinished_tech_marks(event_data.get("payload"), force=False):
                self._refresh_unfinished_marks_views()
            return

        ord_in = event_data.get("order") if isinstance(event_data, dict) and isinstance(event_data.get("order"), dict) else (event_data or {})
        in_uid = str(ord_in.get("order_uid") or "").strip()
        existed_before = self.cache_db.get_typo_order(in_uid) if in_uid else None

        saved, action_txt = self.typo_tab.on_remote_order_event(event_data)
        if not saved:
            return
        saved_uid = str(saved.get("order_uid") or in_uid).strip()
        num = int(saved.get("order_num") or 0)
        client = str(saved.get("client") or "")
        st_lbl = TYPO_STATUS_LABELS.get(str(saved.get("status") or "new"), "Новый")
        sender = str(event_data.get("sender_name") or "Коллега")

        if saved_uid:
            self._known_typo_order_uids.add(saved_uid)

        if saved.get("deleted"):
            self._refresh_typo_unread_state()
            self.statusBar().showMessage(f"Типография: {sender} удалил заказ №{num}", 6000)
            return

        is_new_order = (existed_before is None) and (saved_uid not in self._typo_alerted_uids)
        my_uid = str(self.config.get_user_id() or "")
        if is_new_order and str(saved.get("created_by_uid") or "") != my_uid:
            if saved_uid:
                self._typo_alerted_uids.add(saved_uid)
            self._notify_new_typo_order(saved, sender=sender)
        else:
            self._refresh_typo_unread_state()
            note = action_txt or f"Статус «{st_lbl}»"
            self.statusBar().showMessage(f"Типография: Заказ №{num} ({client}) — {note} ({sender})", 7500)
            notify_mode = self._typo_notify_mode()
            is_my_order = str(saved.get("created_by_uid") or "") == my_uid
            is_reply_event = (
                "срок" in note.lower()
                or "время готовности" in note.lower()
                or str(saved.get("status") or "") == "done"
            )
            if notify_mode != "off" and is_my_order and is_reply_event:
                self._play_typo_new_order_sound(urgent=False)
                self._show_tray_notification(
                    title=f"Типография: заказ №{num} ({client or 'Клиент'})",
                    message=f"{note} ({sender})",
                    kind="typo",
                )

    def _on_update_timer_tick(self) -> None:
        if not self._update_busy:
            self._start_update_check(manual=False)

    def _start_update_check(self, manual: bool = False) -> None:
        if self._update_busy:
            return
        self._update_busy = True
        checker = UpdateCheckerThread(
            manual=manual,
            already_downloaded_version=self._pending_update_version,
        )
        checker.download_progress.connect(self._on_update_downloading)
        checker.update_ready.connect(self._on_update_ready)
        checker.up_to_date.connect(self._on_update_up_to_date)
        checker.check_failed.connect(self._on_update_check_failed)
        self._track_worker(checker)
        checker.start()

    def _on_update_up_to_date(self, _ver: str) -> None:
        self._update_busy = False
        if self._remote_update_requested_by:
            initiator = self._remote_update_requested_by
            # If the latest update is already downloaded on disk (banner was hanging), install it now!
            if (
                self._pending_update_path
                and os.path.exists(self._pending_update_path)
                and self._pending_update_version
                and parse_version(self._pending_update_version) > parse_version(APP_VERSION)
            ):
                self._show_remote_update_countdown(
                    self._pending_update_version,
                    self._pending_update_path,
                    initiator,
                )
                return
            self._remote_update_requested_by = ""
            self.statusBar().showMessage(f"У вас уже установлена актуальная версия v{APP_VERSION}.", 6000)

    def _on_update_check_failed(self, err: str) -> None:
        self._update_busy = False
        if self._remote_update_requested_by:
            self._log.warning("Удалённое обновление не удалось: %s", err)
            self._remote_update_requested_by = ""

    def _on_update_downloading(self, new_ver: str, pct: int) -> None:
        self.update_label.setText(f"Обнаружена новая версия X-Сервис v{new_ver} — скачивание: {pct}%...")
        self.btn_apply_upd.setVisible(False)
        self.update_banner.setVisible(True)

    def _handle_remote_update_command(self, initiator: str, target_ver: str = "") -> None:
        self._log.info("Получена команда удалённого обновления от: %s (целевая версия: %s)", initiator, target_ver or "latest")
        self._remote_update_requested_by = initiator or "Администратор"
        self.statusBar().showMessage(
            f"{self._remote_update_requested_by} запустил обновление X-Сервис — проверка и загрузка последней версии...",
            9000,
        )
        # If an update is already downloaded AND is at least as new as the admin's version, install it right away.
        # Otherwise, force a fresh GitHub check so an older cached banner never blocks a newer release!
        has_cached = bool(self._pending_update_path and os.path.exists(self._pending_update_path))
        cached_ver = str(self._pending_update_version or "").strip()
        if (
            has_cached
            and cached_ver
            and parse_version(cached_ver) > parse_version(APP_VERSION)
            and (not target_ver or parse_version(cached_ver) >= parse_version(target_ver))
        ):
            self._show_remote_update_countdown(cached_ver, self._pending_update_path, self._remote_update_requested_by)
            return
        if not self._update_busy:
            # Clear stale cached version so UpdateCheckerThread downloads the newest release over the old banner
            self._pending_update_version = ""
            self._start_update_check(manual=True)

    def _show_remote_update_countdown(self, new_ver: str, file_path: str, initiator: str) -> None:
        if self._remote_update_countdown_dlg is not None:
            try:
                if self._remote_update_countdown_dlg.isVisible():
                    return
            except RuntimeError:
                pass
        self._pending_update_path = file_path
        self._remote_update_requested_by = ""

        # Ensure app is visible or notify via tray so colleague sees the 10-second warning
        if self.isHidden() or self.isMinimized():
            self._show_tray_notification(
                f"Обновление X-Сервис v{new_ver}",
                f"{initiator} запустил обновление. Перезапуск через 10 секунд.",
            )

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Обновление {APP_NAME} до v{new_ver}")
        dlg.setWindowFlags(dlg.windowFlags() | Qt.WindowType.WindowStaysOnTopHint)
        dlg.setModal(False)
        dlg.setFixedWidth(440)
        self._remote_update_countdown_dlg = dlg

        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)

        lbl_info = QLabel(
            f"<b>{escape(initiator)}</b> запустил обновление <b>{APP_NAME}</b> до версии <b>v{escape(str(new_ver))}</b>.<br><br>"
            "Завершите текущий ввод — данные и черновики не пропадут."
        )
        lbl_info.setWordWrap(True)
        lay.addWidget(lbl_info)

        secs_left = [10]
        lbl_cnt = QLabel("Автоматический перезапуск через <b>10 сек.</b>")
        lbl_cnt.setStyleSheet("QLabel { color: #922B21; font-size: 10.5pt; }")
        lay.addWidget(lbl_cnt)

        bar = QProgressBar()
        bar.setRange(0, 10)
        bar.setValue(10)
        bar.setFixedHeight(16)
        lay.addWidget(bar)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_delay = QPushButton("Отложить на 1 мин")
        btn_now = QPushButton("Обновить сейчас")
        btn_now.setObjectName("PrimaryBtn")
        btn_row.addWidget(btn_delay)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_now)
        lay.addLayout(btn_row)

        timer = QTimer(dlg)
        timer.setInterval(1000)

        def _do_now() -> None:
            timer.stop()
            dlg.close()
            self._remote_update_countdown_dlg = None
            self._apply_update()

        def _do_delay() -> None:
            timer.stop()
            dlg.close()
            self._remote_update_countdown_dlg = None
            self.statusBar().showMessage(
                f"Обновление до v{new_ver} отложено на 1 минуту.",
                8000,
            )
            QTimer.singleShot(
                60000,
                lambda v=new_ver, fp=file_path, ini=initiator: self._show_remote_update_countdown(v, fp, ini),
            )

        def _on_tick() -> None:
            secs_left[0] -= 1
            if secs_left[0] <= 0:
                _do_now()
            else:
                bar.setValue(secs_left[0])
                lbl_cnt.setText(f"Автоматический перезапуск через <b>{secs_left[0]} сек.</b>")

        timer.timeout.connect(_on_tick)
        btn_now.clicked.connect(_do_now)
        btn_delay.clicked.connect(_do_delay)
        dlg.rejected.connect(timer.stop)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        timer.start()

    def _on_update_ready(self, new_ver: str, file_path: str) -> None:
        self._update_busy = False
        self._pending_update_path = file_path
        self._pending_update_version = str(new_ver or "")
        self.update_label.setText(
            f"Доступна новая версия X-Сервис v{new_ver} — обновление загружено и готово к установке."
        )
        self.btn_apply_upd.setVisible(True)
        self.update_banner.setVisible(True)
        if self._remote_update_requested_by:
            self._show_remote_update_countdown(new_ver, file_path, self._remote_update_requested_by)

    def _install_update_from_path(self, file_path: str) -> None:
        self._pending_update_path = file_path
        self._apply_update()

    def _apply_update(self) -> None:
        ok, msg = apply_update_and_restart(self._pending_update_path)
        if ok:
            self._restart_triggered = True
            self._really_quit = True
            try:
                self.close()
            except Exception:
                pass
            QApplication.quit()
            QTimer.singleShot(450, lambda: os._exit(0))
        else:
            QMessageBox.information(self, "Обновление", msg)

    def _track_worker(self, worker: QThread) -> None:
        self._workers.append(worker)
        worker.finished.connect(lambda: self._workers.remove(worker) if worker in self._workers else None)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if getattr(self, "_geom_ready", False) and not self.isMinimized():
            self._geom_save_timer.start()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if getattr(self, "_geom_ready", False) and not self.isMinimized() and not self.isMaximized():
            self._geom_save_timer.start()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and getattr(self, "_geom_ready", False):
            if not self.isMinimized():
                self._geom_save_timer.start()
        if (
            event.type() == QEvent.Type.ActivationChange
            and self.isActiveWindow()
            and self.pages_stack.currentWidget() is self.typo_tab
            and self._typo_unread_count > 0
        ):
            self._clear_typo_alert()

    def has_active_tray(self) -> bool:
        return bool(self._tray_icon is not None and self._tray_icon.isVisible())

    def _setup_tray_icon(self) -> None:
        try:
            if not QSystemTrayIcon.isSystemTrayAvailable():
                return
            icon = self._base_app_icon if not self._base_app_icon.isNull() else self.windowIcon()
            tray = QSystemTrayIcon(icon, self)
            tray.setToolTip(f"{APP_NAME} v{APP_VERSION}")

            menu = QMenu(self)
            act_open = menu.addAction("Открыть Х-Сервис")
            f_bold = act_open.font()
            f_bold.setBold(True)
            act_open.setFont(f_bold)
            act_open.triggered.connect(self.restore_from_tray)

            act_sync = menu.addAction("Синхронизировать сейчас")
            act_sync.triggered.connect(lambda: self._start_sync(silent=False))

            menu.addSeparator()
            act_quit = menu.addAction("Выход")
            act_quit.triggered.connect(self.quit_application)

            tray.setContextMenu(menu)
            tray.activated.connect(self._on_tray_activated)
            tray.messageClicked.connect(self._on_tray_message_clicked)
            tray.show()

            self._tray_menu = menu
            self._tray_icon = tray

            app_inst = QApplication.instance()
            if app_inst is not None:
                app_inst.setQuitOnLastWindowClosed(False)
                if hasattr(app_inst, "commitDataRequest"):
                    try:
                        app_inst.commitDataRequest.connect(lambda _sm: setattr(self, "_really_quit", True))
                    except Exception:
                        pass
            self._refresh_tray_visual()
        except Exception as exc:
            self._log.warning("Не удалось инициализировать системный трей: %s", exc)
            self._tray_icon = None

    def _refresh_tray_visual(self) -> None:
        if self._tray_icon is None or not self._tray_icon.isVisible():
            return
        total = int(self._chat_unread_total or 0) + int(self._typo_unread_count or 0)
        ic = self._alert_app_icon if (total > 0 and not self._alert_app_icon.isNull()) else self._base_app_icon
        if not ic.isNull():
            self._tray_icon.setIcon(ic)
        parts = [f"{APP_NAME} v{APP_VERSION}"]
        if self._chat_unread_total > 0:
            parts.append(f"Чат: {self._chat_unread_total}")
        if self._typo_unread_count > 0:
            parts.append(f"Типография: {self._typo_unread_count}")
        if total == 0:
            parts.append("Онлайн" if self._is_online else "Офлайн")
        self._tray_icon.setToolTip("  •  ".join(parts))

    def _show_tray_notification(
        self,
        title: str,
        message: str,
        kind: str = "",
        peer_uid: str = "",
        avatar_id: str = "",
        urgent: bool = False,
    ) -> None:
        self._last_tray_alert_kind = kind
        self._last_tray_alert_peer_uid = peer_uid
        try:
            if self._tray_toast is None:
                self._tray_toast = _SilentTrayToast(parent=None)
                self._tray_toast.toast_clicked.connect(self._on_silent_toast_clicked)

            pix: Optional[QPixmap] = None
            if avatar_id:
                try:
                    pix = render_avatar_icon(avatar_id, size=34).pixmap(34, 34)
                except Exception:
                    pix = None
            if (pix is None or pix.isNull()) and not self._base_app_icon.isNull():
                pix = self._base_app_icon.pixmap(34, 34)

            self._tray_toast.show_toast(
                title=title,
                message=message,
                pixmap=pix,
                kind=kind,
                peer_uid=peer_uid,
                urgent=urgent,
                timeout_ms=6000 if urgent else 5200,
            )
        except Exception as exc:
            self._log.debug("Ошибка показа всплывающего уведомления: %s", exc)

    def _on_silent_toast_clicked(self, kind: str, peer_uid: str) -> None:
        self._last_tray_alert_kind = kind
        self._last_tray_alert_peer_uid = peer_uid
        if kind == "chat":
            if peer_uid:
                for p in self._online_peers:
                    if str(p.get("uid") or "") == peer_uid:
                        self._open_chat_with_peer(dict(p), online=True)
                        return
            self._open_first_unread_chat()
        elif kind == "typo":
            self.restore_from_tray()
            self._open_typo_from_alert()
        elif kind == "motivation":
            return
        else:
            self.restore_from_tray()

    def _play_motivation_chime(self) -> None:
        if not bool(self.config.get("chat_sound_enabled", True)):
            return
        if sys.platform.startswith("win"):
            try:
                import winsound

                winsound.MessageBeep(winsound.MB_OK)
            except Exception:
                pass

    def _check_motivation_tick(self) -> None:
        if not bool(self.config.get("motivation_enabled", True)):
            return
        now = datetime.now()
        today_str = now.strftime("%Y-%m-%d")
        meta_key = f"motivation_fired:{today_str}"
        if self._motivation_plan_date != today_str:
            self._motivation_plan_date = today_str
            my_uid = str(self.config.get_user_id() or "")
            self._motivation_schedule = plan_daily_motivation_minutes(now.date(), seed_salt=my_uid)
            # Load already-fired slots for today from SQLite so restarts never duplicate or lose schedule
            saved_fired: Set[int] = set()
            try:
                raw_s = self.cache_db.get_meta(meta_key, "")
                if raw_s:
                    saved_fired = {int(x) for x in json.loads(raw_s)}
            except Exception:
                saved_fired = set()
            self._motivation_fired_today = saved_fired
            # Skip slots that passed more than 30 minutes before app launch
            cur_min = now.hour * 60 + now.minute
            for slot in self._motivation_schedule:
                if slot < cur_min - 30:
                    self._motivation_fired_today.add(slot)

        cur_min = now.hour * 60 + now.minute
        for slot in self._motivation_schedule:
            if slot in self._motivation_fired_today:
                continue
            if cur_min >= slot:
                self._motivation_fired_today.add(slot)
                try:
                    self.cache_db.set_meta(meta_key, json.dumps(sorted(self._motivation_fired_today)))
                except Exception:
                    pass
                idx, icon_key, msg_txt = pick_motivation_message(self._motivation_used_indices)
                self._motivation_used_indices.append(idx)
                if len(self._motivation_used_indices) >= 24:
                    self._motivation_used_indices = self._motivation_used_indices[-8:]
                try:
                    if self._motivation_card is None:
                        self._motivation_card = _MotivationCard(parent=None)
                    pix = render_motivation_icon(icon_key, size=42)
                    prof = self.config.get_user_profile()
                    uname = str(prof.get("user_name") or "").strip()
                    title = f"{uname}, минутка настроения" if uname else "Х-Сервис — минутка настроения"
                    btn_txt = motivation_confirm_label(icon_key, msg_txt)
                    self._play_motivation_chime()
                    self._motivation_card.show_message(title, msg_txt, pix, confirm_text=btn_txt)
                except Exception:
                    pass
                break

    def _on_tray_activated(self, reason) -> None:
        act_ns = getattr(QSystemTrayIcon, "ActivationReason", QSystemTrayIcon)
        trigger_v = getattr(act_ns, "Trigger", None)
        dbl_v = getattr(act_ns, "DoubleClick", None)
        if reason in (trigger_v, dbl_v):
            self.restore_from_tray()

    def _on_tray_message_clicked(self) -> None:
        self.restore_from_tray()
        if self._last_tray_alert_kind == "chat":
            uid = self._last_tray_alert_peer_uid
            if uid:
                for p in self._online_peers:
                    if str(p.get("uid") or "") == uid:
                        self._open_chat_with_peer(dict(p), online=True)
                        return
            self._open_first_unread_chat()
        elif self._last_tray_alert_kind == "typo":
            self._open_typo_from_alert()

    def restore_from_tray(self) -> None:
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def quit_application(self) -> None:
        self._really_quit = True
        self.close()
        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.quit()

    def closeEvent(self, event) -> None:
        # Minimize to system tray on X button if enabled (unless exiting via tray menu, restart, or OS shutdown)
        if (
            not self._really_quit
            and not self._restart_triggered
            and bool(self.config.get("minimize_to_tray", True))
            and self.has_active_tray()
        ):
            self._save_window_geometry_now(autosave=True)
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self._show_tray_notification(
                    APP_NAME,
                    "Программа свернулась в системный трей и продолжает принимать сообщения и заказы.",
                )
            return

        if not self._restart_triggered:
            try:
                pending_cnt = int(self.cache_db.count_pending_ops() or 0)
            except Exception:
                pending_cnt = 0
            if pending_cnt > 0:
                box = QMessageBox(self)
                box.setWindowTitle("Неотправленные записи в Google")
                box.setIcon(getattr(getattr(QMessageBox, "Icon", QMessageBox), "Warning"))
                box.setText(
                    f"В очереди отправки в Google ещё осталось записей: {pending_cnt} шт.\n\n"
                    f"Они надёжно сохранены на диске и отправятся при следующем запуске, "
                    f"но коллеги увидят их в таблице только после отправки."
                )
                btn_wait = box.addButton("Дождаться отправки", QMessageBox.ButtonRole.AcceptRole)
                btn_quit = box.addButton("Всё равно закрыть", QMessageBox.ButtonRole.DestructiveRole)
                btn_cancel = box.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
                box.setDefaultButton(btn_wait)
                box.exec()
                clicked = box.clickedButton()
                if clicked is btn_wait:
                    event.ignore()
                    self._really_quit = False
                    if self._has_google_connection_configured():
                        self._start_sync(only_flush_queue=True, silent=False)
                    self.statusBar().showMessage(f"Отправка очереди ({pending_cnt} шт.) в Google...", 6000)
                    return
                if clicked is not btn_quit:
                    event.ignore()
                    self._really_quit = False
                    return

        if getattr(self, "_lan_presence", None) is not None:
            self._lan_presence.stop()
        if getattr(self, "_lan_chat", None) is not None:
            self._lan_chat.stop()
        try:
            stop_local_bypass_proxy()
        except Exception:
            pass
        for cw in list(getattr(self, "_chat_windows", {}).values()):
            try:
                cw.close()
            except Exception:
                pass

        # Wait briefly for any in-flight sync/network QThread so pending_ops & cache.db never get half-written
        for w in list(self._workers):
            try:
                if w is not None and w.isRunning():
                    w.wait(4000)
            except Exception:
                pass

        if self._tray_toast is not None:
            try:
                self._tray_toast.hide()
                self._tray_toast.close()
            except Exception:
                pass
        if self._motivation_card is not None:
            try:
                self._motivation_card.hide()
                self._motivation_card.close()
            except Exception:
                pass
        if self._arcade_window is not None:
            try:
                self._arcade_window.close()
            except Exception:
                pass
        if self._workload_window is not None:
            try:
                self._workload_window.close()
            except Exception:
                pass
        if self._tray_icon is not None:
            try:
                self._tray_icon.hide()
            except Exception:
                pass

        # Flush any pending column-width debounces across all tables & Price tab
        search_flush = getattr(self.search_table.horizontalHeader(), "_flush_column_widths", None)
        if callable(search_flush):
            search_flush()
        for tab in self.employee_tabs.values():
            tab.flush_ui_state()
        if self.printers_tab is not None:
            self.printers_tab.flush_ui_state()
        if self.computers_tab is not None:
            self.computers_tab.flush_ui_state()
        self.printers_search_tab.flush_ui_state()
        self.price_tab.flush_ui_state()

        # Save normal window rectangle + maximized flag + active tab
        self._geom_save_timer.stop()
        self._save_window_geometry_now(autosave=False)
        cur_tab_key = self._tab_key_for_widget(self.pages_stack.currentWidget())
        if cur_tab_key:
            self.config.set("last_active_tab", cur_tab_key, autosave=False)
        self.config.save()

        # If an update was already downloaded in background, silently swap the .exe on exit
        if self._pending_update_path and not self._restart_triggered:
            apply_update_silently_on_exit(self._pending_update_path)
        event.accept()
        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.quit()
