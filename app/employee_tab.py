from datetime import datetime
from html import escape
import json
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QAbstractTableModel, QDate, QEvent, QModelIndex, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QStackedWidget,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.cache_db import OFFLINE_ROW_BASE, CacheDB, is_individual_client, make_audit_record_key
from app.config import AppConfig
from app.date_utils import date_sort_key, normalize_date_str
from app.info_dialog import InfoDialog
from app.print_dialog import PrintPreviewDialog
from app.table_prefs import DENSITY_ROW_HEIGHT
from app.table_settings_dialog import TableSettingsDialog
from app.themes import get_theme_palette
from app.ui_scale import fit_dialog_to_screen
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
    ArrowTabNavigator,
    CalendarJumpButton,
    FlowLayout,
    InlineNumberPopup,
    LiveSearchBox,
    RepairPopupButton,
    StarWearSelector,
    StyledTableDelegate,
    TableGearOverlay,
    UnifiedDatePicker,
    UnifiedSelectBox,
    format_russian_day_banner,
    make_alert_icon,
    make_toolbar_gear_button,
    parse_flexible_date,
    setup_persistent_header,
)


def resolve_ctrl_shortcut_key(vk: int, scan_code: int, qt_key: int, text: str) -> str:
    """
    Layout-independent shortcut resolver for EN and RU Windows keyboards.
    Returns one of 'd', 'c', 'v', 'p', 'z', or ''.
    """
    t = (text or "").lower()
    if vk == 0x44 or scan_code == 32 or qt_key in (Qt.Key.Key_D, 0x0412, 0x0432) or t in ("d", "в", "\x04"):
        return "d"
    if vk == 0x43 or scan_code == 46 or qt_key in (Qt.Key.Key_C, 0x0421, 0x0441) or t in ("c", "с", "\x03"):
        return "c"
    if vk == 0x56 or scan_code == 47 or qt_key in (Qt.Key.Key_V, 0x041C, 0x043C) or t in ("v", "м", "\x16"):
        return "v"
    if vk == 0x50 or scan_code == 25 or qt_key in (Qt.Key.Key_P, 0x0417, 0x0437) or t in ("p", "з", "\x10"):
        return "p"
    if vk == 0x5A or scan_code == 44 or qt_key in (Qt.Key.Key_Z, 0x042F, 0x044F) or t in ("z", "я", "\x1a"):
        return "z"
    return ""


def _norm_org_key(org: str) -> str:
    s = (org or "").strip()
    if is_individual_client(s):
        return "__fl__"
    return s.lower()


def _make_record_fingerprint(rec: Dict[str, Any]) -> Dict[str, str]:
    return {
        "org": str(rec.get("org") or "").strip(),
        "cartridge": str(rec.get("cartridge") or "").strip(),
        "number": str(rec.get("number") or "").strip(),
        "work": str(rec.get("work") or "").strip(),
        "date_str": normalize_date_str(str(rec.get("date_str") or "")),
    }


class EmployeeTableModel(QAbstractTableModel):
    HEADERS = ["Клиент", "Картридж", "№", "Вып. работа", "Сотрудник", "Износ"]

    def __init__(self, prefs: Dict[str, Any], parent=None):
        super().__init__(parent)
        self._raw_rows: List[Dict[str, Any]] = []
        self._rows: List[Dict[str, Any]] = []
        self._meta: List[Dict[str, Any]] = []
        self._show_every_row_meta: bool = False
        self._prefs: Dict[str, Any] = prefs

    def set_prefs(self, prefs: Dict[str, Any]) -> None:
        self._prefs = prefs
        if self._rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._rows) - 1, len(self.HEADERS) - 1))

    def set_rows(self, rows: List[Dict[str, Any]], show_every_row_meta: bool = False) -> None:
        self.beginResetModel()
        self._raw_rows = list(rows or [])
        self._show_every_row_meta = show_every_row_meta
        self._build_display_rows()
        self.endResetModel()

    def _build_display_rows(self) -> None:
        """
        Groups consecutive records by day with Printers-style day banner rows,
        while preserving 1-to-1 Google Sheets client batch rules inside each day.
        """
        display: List[Dict[str, Any]] = []
        meta: List[Dict[str, Any]] = []

        groups: List[Tuple[str, str, List[Dict[str, Any]]]] = []
        for rec in self._raw_rows:
            raw_d = normalize_date_str(str(rec.get("date_str") or ""))
            d_key = date_sort_key(raw_d) if raw_d else ""
            if groups and groups[-1][0] == d_key:
                groups[-1][2].append(rec)
            else:
                groups.append((d_key, raw_d, [rec]))

        for _d_key, d_str, grp_recs in groups:
            display.append(
                {
                    "_is_day_header": True,
                    "date_str": d_str,
                    "header_label": format_russian_day_banner(d_str),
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
                    # Explicit Column A entry starts an independent party block (for both orgs and Физ. лицо)
                    is_new_client = True
                elif c_key != prev_client:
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

    def is_new_client_row(self, row: int) -> bool:
        if 0 <= row < len(self._meta):
            return bool(self._meta[row].get("is_new_client", False))
        return False

    def client_batch_row_indices(self, row: int) -> List[int]:
        """Returns all consecutive data row indices belonging to the same client batch as `row`."""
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

    def last_data_row(self) -> Optional[Dict[str, Any]]:
        return self._raw_rows[-1] if self._raw_rows else None

    def row_at(self, row: int) -> Optional[Dict[str, Any]]:
        if 0 <= row < len(self._rows):
            r = self._rows[row]
            if r.get("_is_day_header"):
                return None
            return r
        return None

    def find_first_row_for_qdate(self, target: QDate) -> int:
        if not target or not target.isValid() or not self._rows:
            return -1
        for i, rec in enumerate(self._rows):
            qd = parse_flexible_date(str(rec.get("date_str") or ""))
            if qd and qd == target:
                return i
        best_idx = -1
        best_diff = 10**9
        for i, rec in enumerate(self._rows):
            qd = parse_flexible_date(str(rec.get("date_str") or ""))
            if qd:
                diff = abs(qd.daysTo(target))
                if diff < best_diff:
                    best_diff = diff
                    best_idx = i
        return best_idx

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
                org = str(rec.get("org") or "").strip()
                disp = FL_DISPLAY if is_individual_client(org) else org
                if not self._show_every_row_meta and not m.get("is_new_client", True):
                    return ""
                return disp
            if col == 1:
                c_txt = str(rec.get("cartridge") or "")
                return "" if (c_txt == "…" and not str(rec.get("work") or "").strip()) else c_txt
            if col == 2:
                return rec.get("number", "")
            if col == 3:
                return rec.get("work", "")
            if col == 4:
                return rec.get("master", "")
            return ""

        if role == Qt.ItemDataRole.FontRole:
            scale = max(0.85, min(1.4, float(self._prefs.get("scale_pct", 100)) / 100.0))
            pt = max(8.0, round(10.0 * scale, 1))
            family = (
                "Consolas"
                if (col == 2 and self._prefs.get("mono_number", False))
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

        if role == Qt.ItemDataRole.ForegroundRole and rec.get("pending") and col != 0:
            return QBrush(QColor("#7D6608"))

        if role == Qt.ItemDataRole.ToolTipRole:
            if col == 5:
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

class BufferBatchDialog(QDialog):
    """
    Preview & management dialog for an active 'В работе' deferred cartridge batch.
    Allows reviewing buffered cartridges, removing mistaken entries, continuing entry,
    or finalizing the entire batch as one contiguous block into the journal & Google Sheets.
    """

    def __init__(
        self,
        org_name: str,
        items: List[Dict[str, Any]],
        file_id: str,
        batch_key: str,
        cache_db: CacheDB,
        config: Optional[AppConfig] = None,
        parent=None,
        display_title: str = "",
    ):
        super().__init__(parent)
        self.org_name = org_name
        self.display_title = (display_title or "").strip() or org_name
        self.file_id = file_id
        self.batch_key = batch_key
        self.cache_db = cache_db
        self.config = config
        self.items: List[Dict[str, Any]] = list(items)
        self.result_action: str = ""  # "continue" | "finalize" | "cancel_batch"
        self.was_modified: bool = False

        self.setWindowTitle(f"В работе — {self.display_title}")

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        hdr = QLabel(
            f"<b>Отложенная партия: {self.display_title}</b><br>"
            f"<span style='color:#566573;font-size:9pt;'>"
            f"Двойной клик по строке — редактировать. Все присвоенные номера уже закреплены за этими картриджами. "
            f"Нажмите «Завершить партию», чтобы перенести весь блок целиком в журнал и Google Таблицу."
            f"</span>"
        )
        hdr.setWordWrap(True)
        root.addWidget(hdr)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["#", "Картридж", "№", "Вып. работа", "Мастер", "Комментарий"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        h_hdr = self.table.horizontalHeader()
        h_hdr.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        h_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        h_hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        h_hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        h_hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        h_hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        h_hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        self.table.doubleClicked.connect(self._on_row_double_clicked)
        root.addWidget(self.table, 1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)

        self.btn_del_sel = QPushButton("Удалить выбранные")
        self.btn_del_sel.setFixedHeight(30)
        self.btn_del_sel.clicked.connect(self._delete_selected_rows)

        self.btn_cancel_batch = QPushButton("Отменить партию")
        self.btn_cancel_batch.setFixedHeight(30)
        self.btn_cancel_batch.setStyleSheet(
            "QPushButton { background-color: #FDEDEC; color: #922B21; border: 1px solid #F1948A; }"
            "QPushButton:hover { background-color: #FADBD8; }"
        )
        self.btn_cancel_batch.clicked.connect(self._cancel_entire_batch)

        self.btn_continue = QPushButton("+ Продолжить набор")
        self.btn_continue.setFixedHeight(30)
        self.btn_continue.clicked.connect(self._on_continue)

        self.btn_finalize = QPushButton("")
        self.btn_finalize.setObjectName("PrimaryBtn")
        self.btn_finalize.setFixedHeight(30)
        self.btn_finalize.clicked.connect(self._on_finalize)

        btn_row.addWidget(self.btn_del_sel)
        btn_row.addWidget(self.btn_cancel_batch)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_continue)
        btn_row.addWidget(self.btn_finalize)
        root.addLayout(btn_row)

        self._reload_rows()
        fit_dialog_to_screen(self, 780, 440, parent=parent, min_w=580, min_h=320)

    def _reload_rows(self) -> None:
        self.items = self.cache_db.get_buffer_items(self.file_id, self.batch_key)
        self.table.setRowCount(len(self.items))
        for i, it in enumerate(self.items):
            self.table.setItem(i, 0, QTableWidgetItem(str(i + 1)))
            self.table.setItem(i, 1, QTableWidgetItem(str(it.get("cartridge") or "")))
            self.table.setItem(i, 2, QTableWidgetItem(str(it.get("number") or "—")))
            self.table.setItem(i, 3, QTableWidgetItem(str(it.get("work") or "")))
            self.table.setItem(i, 4, QTableWidgetItem(str(it.get("master") or "")))
            self.table.setItem(i, 5, QTableWidgetItem(str(it.get("comment") or "")))
        cnt = len(self.items)
        self.btn_finalize.setText(f"Завершить партию в журнал ({cnt} шт.)")
        self.btn_finalize.setEnabled(cnt > 0)
        self.btn_del_sel.setEnabled(cnt > 0)

    def _on_row_double_clicked(self, index: QModelIndex) -> None:
        row = index.row()
        if not (0 <= row < len(self.items)) or self.config is None:
            return
        item = dict(self.items[row])
        item_id = int(item.get("id") or 0)
        if item_id <= 0:
            return
        rec_for_dlg = {
            "id": item_id,
            "file_id": str(item.get("file_id") or self.file_id),
            "file_name": str(item.get("file_name") or ""),
            "sheet_name": str(item.get("sheet_name") or "В работе"),
            "row_num": row + 1,
            "is_archive": False,
            "org": str(item.get("org") or self.org_name),
            "cartridge": str(item.get("cartridge") or ""),
            "number": str(item.get("number") or ""),
            "work": str(item.get("work") or ""),
            "master": str(item.get("master") or ""),
            "date_str": str(item.get("date_str") or datetime.now().strftime("%d.%m.%Y")),
            "wear": int(item.get("wear") or 0),
            "comment": str(item.get("comment") or ""),
            "billed": False,
            "details_json": str(item.get("details_json") or ""),
            "is_inkjet": bool(item.get("is_inkjet")),
            "pending": False,
        }
        dlg = InfoDialog(
            rec_for_dlg,
            self.config,
            can_edit=True,
            audit_events=[],
            cache_db=self.cache_db,
            parent=self,
            start_in_edit=True,
        )

        def _on_buf_edited(upd: Dict[str, Any], iid: int = item_id) -> None:
            new_org = str(upd.get("org") or self.org_name).strip()
            upd_clean = dict(upd)
            upd_clean["org"] = new_org
            # Preserve this batch's own batch_key (e.g. 'агроинформ::2') unless the user moved the item to another client!
            if _norm_org_key(new_org) == _norm_org_key(self.org_name):
                upd_clean["batch_key"] = self.batch_key
            else:
                upd_clean["batch_key"] = _norm_org_key(new_org)
            if self.cache_db.update_buffer_item(iid, upd_clean):
                self.was_modified = True
                self._reload_rows()
                if not self.items:
                    self.result_action = "cancel_batch"
                    self.accept()

        def _on_buf_deleted(_target: Dict[str, Any], iid: int = item_id) -> None:
            self.cache_db.delete_buffer_items_batch([iid])
            self.was_modified = True
            self._reload_rows()
            if not self.items:
                self.result_action = "cancel_batch"
                self.accept()

        dlg.record_edited.connect(_on_buf_edited)
        dlg.delete_requested.connect(_on_buf_deleted)
        dlg.exec()

    def _delete_selected_rows(self) -> None:
        sel = self.table.selectionModel()
        if not sel:
            return
        rows = sorted({i.row() for i in sel.selectedRows()})
        if not rows:
            QMessageBox.information(self, "Удаление", "Выделите одну или несколько строк в списке.")
            return
        ids = [int(self.items[r]["id"]) for r in rows if 0 <= r < len(self.items)]
        if not ids:
            return
        if QMessageBox.question(
            self,
            "Удалить из буфера",
            f"Убрать выбранные картриджи ({len(ids)} шт.) из отложенной партии?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        self.cache_db.delete_buffer_items_batch(ids)
        self.was_modified = True
        self._reload_rows()
        if not self.items:
            self.result_action = "cancel_batch"
            self.accept()

    def _cancel_entire_batch(self) -> None:
        if QMessageBox.question(
            self,
            "Отменить партию",
            f"Удалить всю отложенную партию «{self.org_name}» ({len(self.items)} шт.) без записи в журнал?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        self.cache_db.delete_buffer_batch(self.file_id, self.batch_key)
        self.was_modified = True
        self.result_action = "cancel_batch"
        self.accept()

    def _on_continue(self) -> None:
        self.result_action = "continue"
        self.accept()

    def _on_finalize(self) -> None:
        if not self.items:
            return
        self.result_action = "finalize"
        self.accept()


class EmployeeTab(QWidget):
    """Tabbed workspace with unified controls, Excel-style Ctrl+D, 1-to-1 Физ. лицо rule, and live ⚙ settings."""

    request_flush_queue = Signal()
    request_sync_table = Signal(str)
    request_reserve_numbers = Signal()
    request_push_lists = Signal()
    request_global_history = Signal(str)
    table_prefs_changed = Signal(dict)
    status_message = Signal(str)
    data_changed = Signal()
    selection_summary_changed = Signal(int, int)

    def __init__(
        self,
        table_cfg: Dict[str, Any],
        config: AppConfig,
        cache_db: CacheDB,
        parent=None,
    ):
        super().__init__(parent)
        self.table_cfg = table_cfg
        self.config = config
        self.cache_db = cache_db
        self.active_year = str(config.get("active_year", "2027"))
        self.palette_cfg = get_theme_palette(
            table_cfg.get("theme", "mint"),
            table_cfg.get("custom_color", ""),
        )
        self._col_widths_key: str = f"emp_v3_{table_cfg['spreadsheet_id']}"
        self._table_prefs: Dict[str, Any] = config.get_table_prefs("employee", is_search=False)
        self._custom_gap_rows = set()
        self._known_models: Dict[str, int] = {}
        self._current_is_inkjet: bool = False
        self._duplicate_mode: bool = False
        self._client_explicitly_chosen: bool = True
        self._active_buffer_batch_key: str = ""
        self._undo_stack: List[Dict[str, Any]] = []
        self._clipboard_records: List[Dict[str, Any]] = []
        self._inline_num_popup: Optional[InlineNumberPopup] = None

        self._build_ui()
        self._apply_pastel_theme()
        self._setup_shortcuts()
        self._setup_keyboard_navigation()
        self.reload_autocomplete()
        self.refresh_sheet_combo()
        self.apply_table_prefs(self._table_prefs)
        self.reload_table(scroll_to_bottom=True)
        self.update_reserve_badge()
        self._refresh_buffer_bar()

        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.installEventFilter(self)

    def _is_active_sheet_selected(self) -> bool:
        return (self.sheet_combo.currentText() or self.active_year) == self.active_year

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(7)
        root.setContentsMargins(10, 8, 10, 8)

        # ==================== STRICT GRID-ALIGNED 3-ROW ENTRY CARD ====================
        self.form_card = QFrame()
        self.form_card.setObjectName("EmployeeFormCard")
        card_lay = QGridLayout(self.form_card)
        card_lay.setHorizontalSpacing(6)
        card_lay.setVerticalSpacing(7)
        card_lay.setContentsMargins(12, 9, 12, 9)
        card_lay.setColumnStretch(3, 1)

        # ---- ROW 0: Клиент | [client_box (stretches) + Новый клиент (114px)] ----
        lbl_client = QLabel("Клиент:")
        lbl_client.setFixedWidth(68)
        lbl_client.setStyleSheet("font-weight: 600;")

        self.client_box = LiveSearchBox(
            placeholder="Введите название фирмы или кликните для выбора «Физ. лицо»...",
            pinned_items=[FL_DISPLAY],
            select_all_on_focus=True,
            open_on_empty_click=True,
        )
        self.client_box.itemSelected.connect(self._on_client_explicitly_changed)
        self.client_box.textEdited.connect(self._on_client_explicitly_changed)

        self.btn_new_client = QPushButton("Новый клиент")
        self.btn_new_client.setFixedSize(114, 28)
        self.btn_new_client.setToolTip("Очистить поле клиента и начать новую партию (даже для той же организации — отдельно в журнале и в буфере «В работе»)")
        self.btn_new_client.clicked.connect(self._clear_client)

        row1_right = QHBoxLayout()
        row1_right.setContentsMargins(0, 0, 0, 0)
        row1_right.setSpacing(6)
        row1_right.addWidget(self.client_box, 1)
        row1_right.addWidget(self.btn_new_client)

        card_lay.addWidget(lbl_client, 0, 0)
        card_lay.addLayout(row1_right, 0, 1, 1, 3)

        # ---- ROW 1: Картридж | [cart_box + type_frame] | №: | [Номер ... Доп. работа (до правого края)] ----
        lbl_cart = QLabel("Картридж:")
        lbl_cart.setFixedWidth(68)
        lbl_cart.setStyleSheet("font-weight: 600;")

        cart_type_w = QWidget()
        ct_lay = QHBoxLayout(cart_type_w)
        ct_lay.setContentsMargins(0, 0, 0, 0)
        ct_lay.setSpacing(5)

        self.cart_box = LiveSearchBox(placeholder="Модель (211, 85A...)")
        self.cart_box.setMinimumWidth(148)
        self.cart_box.textChanged.connect(self._on_cartridge_changed)

        self.type_frame = QFrame()
        self.type_frame.setObjectName("TypePill")
        self.type_frame.setFixedHeight(28)
        tf_lay = QHBoxLayout(self.type_frame)
        tf_lay.setContentsMargins(5, 1, 5, 1)
        tf_lay.setSpacing(4)
        self.type_hint_lbl = QLabel("Лаз.")
        self.type_hint_lbl.setStyleSheet("font-size: 8.5pt; color: #566573; font-weight: 600;")
        self.rb_laser = QRadioButton("Лаз.")
        self.rb_inkjet = QRadioButton("Стр.")
        self.rb_laser.setChecked(True)
        self.rb_laser.toggled.connect(self._on_cart_type_toggled)
        self.rb_laser.setVisible(False)
        self.rb_inkjet.setVisible(False)
        self.btn_switch_type = QPushButton("изм.")
        self.btn_switch_type.setProperty("tinyLink", True)
        self.btn_switch_type.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_switch_type.clicked.connect(self._reveal_type_selector)
        tf_lay.addWidget(self.type_hint_lbl)
        tf_lay.addWidget(self.rb_laser)
        tf_lay.addWidget(self.rb_inkjet)
        tf_lay.addWidget(self.btn_switch_type)

        ct_lay.addWidget(self.cart_box, 1)
        ct_lay.addWidget(self.type_frame)

        # Column 2 aligns '№:' directly above the orange '!' icon -> 'Номер' starts pixel-perfect above 'Комментарий'!
        self.lbl_num = QLabel("№:")
        self.lbl_num.setFixedWidth(24)
        self.lbl_num.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_num.setStyleSheet("font-weight: 600;")

        self.row2_mode_stack = QStackedWidget()
        self.row2_mode_stack.addWidget(self._build_laser_row2())
        self.row2_mode_stack.addWidget(self._build_inkjet_row2())

        card_lay.addWidget(lbl_cart, 1, 0)
        card_lay.addWidget(cart_type_w, 1, 1)
        card_lay.addWidget(self.lbl_num, 1, 2)
        card_lay.addWidget(self.row2_mode_stack, 1, 3)

        # ---- ROW 2: Износ | [3 stars | 2 stars | 1 star] | ! | [Комментарий + В работу + Добавить (114px)] ----
        lbl_wear = QLabel("Износ:")
        lbl_wear.setFixedWidth(68)
        lbl_wear.setStyleSheet("font-weight: 600;")

        self.wear_selector = StarWearSelector()

        alert_lbl = QLabel()
        alert_lbl.setFixedWidth(24)
        alert_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        alert_lbl.setPixmap(make_alert_icon(18).pixmap(18, 18))
        alert_lbl.setToolTip("Комментарий для клиента (появится оранжевый ! рядом с моделью)")

        self.comment_edit = QLineEdit()
        self.comment_edit.setFixedHeight(28)
        self.comment_edit.setPlaceholderText("Комментарий для клиента (необязательно)...")

        self.btn_submit_buffer = QPushButton("⏳ В работу")
        self.btn_submit_buffer.setObjectName("AccentSecondaryBtn")
        self.btn_submit_buffer.setFixedSize(98, 28)
        self.btn_submit_buffer.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_submit_buffer.setToolTip(
            "Отложить картридж в буфер «В работе» для большой партии клиента — "
            "потом выгрузите всю партию целиком одним блоком"
        )
        self.btn_submit_buffer.clicked.connect(self._submit_to_buffer)

        self.btn_submit = QPushButton("Добавить")
        self.btn_submit.setObjectName("TabPrimaryBtn")
        self.btn_submit.setFixedSize(114, 28)
        self.btn_submit.clicked.connect(self._submit_record)

        row3_right = QHBoxLayout()
        row3_right.setContentsMargins(0, 0, 0, 0)
        row3_right.setSpacing(6)
        row3_right.addWidget(self.comment_edit, 1)
        row3_right.addWidget(self.btn_submit_buffer)
        row3_right.addWidget(self.btn_submit)

        card_lay.addWidget(lbl_wear, 2, 0)
        card_lay.addWidget(self.wear_selector, 2, 1)
        card_lay.addWidget(alert_lbl, 2, 2)
        card_lay.addLayout(row3_right, 2, 3)

        root.addWidget(self.form_card)

        # ==================== COMPACT "В РАБОТЕ" BUFFER BAR (hidden when empty!) ====================
        self.buffer_bar = QFrame()
        self.buffer_bar.setObjectName("WorkBufferBar")
        self.buffer_bar.setStyleSheet(
            """
            QFrame#WorkBufferBar {
                background-color: #FEF9E7;
                border: 1.5px solid #F5B041;
                border-radius: 7px;
            }
            """
        )
        bb_lay = QHBoxLayout(self.buffer_bar)
        bb_lay.setContentsMargins(10, 5, 10, 5)
        bb_lay.setSpacing(8)
        bb_title = QLabel("⏳ В работе:")
        bb_title.setStyleSheet("font-weight: 700; color: #7D6608; background: transparent; border: none;")
        self.buffer_chips_host = QWidget()
        self.buffer_chips_host.setObjectName("BufferChipsHost")
        self.buffer_chips_host.setStyleSheet("QWidget#BufferChipsHost { background: transparent; }")
        self.buffer_chips_flow = FlowLayout(self.buffer_chips_host, margin=0, h_spacing=6, v_spacing=4)
        bb_lay.addWidget(bb_title)
        bb_lay.addWidget(self.buffer_chips_host, 1)
        self.buffer_bar.setVisible(False)
        root.addWidget(self.buffer_bar)

        # ==================== TOOLBAR ABOVE TABLE ====================
        tb = QHBoxLayout()
        tb.setContentsMargins(0, 0, 13, 0)
        tb.setSpacing(6)

        tb.addWidget(QLabel("Лист:"))
        self.sheet_combo = UnifiedSelectBox(min_width=88, accent_hex=self.palette_cfg["accent"])
        self.sheet_combo.currentTextChanged.connect(self._on_sheet_changed)
        tb.addWidget(self.sheet_combo)

        self.readonly_badge = QLabel("🔒 Только чтение (архив)")
        self.readonly_badge.setStyleSheet(
            "background: #EAECEE; color: #566573; border: 1px solid #BDC3C7; "
            "font-weight: 600; padding: 2px 8px; border-radius: 4px;"
        )
        self.readonly_badge.setVisible(False)
        tb.addWidget(self.readonly_badge)

        self.cal_jump_btn = CalendarJumpButton(
            header_hex=self.palette_cfg["header"],
            accent_hex=self.palette_cfg["accent"],
            sel_hex=self.palette_cfg["selection"],
        )
        self.cal_jump_btn.date_selected.connect(self._on_calendar_date_selected)
        tb.addWidget(self.cal_jump_btn)

        self.filter_edit = QLineEdit()
        self.filter_edit.setFixedHeight(28)
        self.filter_edit.setPlaceholderText("Фильтр по листу (клиент, картридж, №, работа)...")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(lambda _: self.reload_table(scroll_to_bottom=False))
        tb.addWidget(self.filter_edit, 1)

        self.chk_unbilled = QCheckBox("Без счёта")
        self.chk_unbilled.setFixedHeight(28)
        self.chk_unbilled.toggled.connect(lambda _: self.reload_table(scroll_to_bottom=False))

        self.chk_only_comments = QCheckBox("")
        self.chk_only_comments.setFixedHeight(28)
        self.chk_only_comments.setIcon(make_alert_icon(16))
        self.chk_only_comments.setIconSize(QSize(16, 16))
        self.chk_only_comments.setToolTip("Показать только записи с комментарием (!)")
        self.chk_only_comments.toggled.connect(lambda _: self.reload_table(scroll_to_bottom=False))

        tb.addWidget(self.chk_unbilled, 0, Qt.AlignmentFlag.AlignVCenter)
        tb.addWidget(self.chk_only_comments, 0, Qt.AlignmentFlag.AlignVCenter)

        self.btn_bill = QPushButton("Счёт")
        self.btn_bill.setObjectName("BillGreenBtn")
        self.btn_bill.setFixedHeight(28)
        self.btn_bill.setToolTip("Отметить выделенные строки как «Счёт выставлен» (#92D050)")
        self.btn_bill.clicked.connect(lambda: self._mark_selected_billed(True))

        self.btn_unbill = QPushButton("Снять счёт")
        self.btn_unbill.setFixedHeight(28)
        self.btn_unbill.clicked.connect(lambda: self._mark_selected_billed(False))

        self.btn_print = QPushButton("Печать / PDF")
        self.btn_print.setFixedHeight(28)
        self.btn_print.clicked.connect(self._open_print_dialog)

        self.btn_sync = QPushButton("Обновить")
        self.btn_sync.setFixedHeight(28)
        self.btn_sync.clicked.connect(lambda: self.request_sync_table.emit(self.table_cfg["spreadsheet_id"]))

        self.btn_table_settings = make_toolbar_gear_button(self)
        self.btn_table_settings.clicked.connect(self._open_table_settings)

        tb.addWidget(self.btn_bill)
        tb.addWidget(self.btn_unbill)
        tb.addWidget(self.btn_print)
        tb.addWidget(self.btn_sync)
        tb.addWidget(self.btn_table_settings)
        root.addLayout(tb)

        # ==================== FULL SHEET TABLE + ⚙ HEADER GEAR ====================
        self.table_model = EmployeeTableModel(self._table_prefs, self)
        self.table_view = QTableView()
        self.table_view.setObjectName("EmployeeTable")
        self.table_view.setModel(self.table_model)
        self.table_view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table_view.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self.table_view.setShowGrid(False)
        self.table_view.setAlternatingRowColors(False)
        self.table_view.verticalHeader().setVisible(False)

        self.table_delegate = StyledTableDelegate(
            client_col=0,
            cart_col=1,
            wear_col=5,
            palette_cfg=self.palette_cfg,
            prefs=self._table_prefs,
            parent=self.table_view,
        )
        self.table_view.setItemDelegate(self.table_delegate)
        self.table_view.clicked.connect(self._on_cell_clicked)
        self.table_view.doubleClicked.connect(self._on_row_double_click)
        self.table_view.selectionModel().selectionChanged.connect(lambda *_: self.selection_summary_changed.emit(len(self._selected_records()), 0))
        self.table_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table_view.customContextMenuRequested.connect(self._show_table_context_menu)

        setup_persistent_header(
            self.table_view.horizontalHeader(),
            self.config,
            table_key=self._col_widths_key,
            default_widths=[250, 195, 85, 310, 95, 100],
            fallback_key="employee_table_v3",
        )

        root.addWidget(self.table_view, 1)

    def _build_laser_row2(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self.num_edit = QLineEdit()
        self.num_edit.setFixedHeight(28)
        self.num_edit.setPlaceholderText("Номер")
        self.num_edit.setFixedWidth(84)
        self.num_edit.editingFinished.connect(self._lookup_number)
        self.num_edit.returnPressed.connect(self._on_num_enter_pressed)

        self.btn_new_num = QPushButton("+ Новый №")
        self.btn_new_num.setObjectName("AccentSecondaryBtn")
        self.btn_new_num.setFixedHeight(28)
        self.btn_new_num.clicked.connect(self._assign_new_number)

        self.chk_laser_refill = QCheckBox("Заправка")
        self.chk_laser_refill.setChecked(True)
        self.chk_laser_refill.setStyleSheet("font-weight: 600;")

        # Unified Toner selector (100% matching Картридж arrow & popup!)
        self.toner_combo = UnifiedSelectBox(min_width=102, accent_hex=self.palette_cfg["accent"])
        self._populate_toners()
        self.chk_laser_refill.toggled.connect(self.toner_combo.setEnabled)

        self.chk_laser_chip = QCheckBox("Чип")
        self.chk_laser_chip.setStyleSheet("font-weight: 600;")

        self.repair_btn = RepairPopupButton("Ремонт", accent_hex=self.palette_cfg["accent"])
        self.repair_btn.add_part_requested.connect(self._add_repair_part_inline)
        self._rebuild_repair_parts()

        self.chk_flag_full = QCheckBox("Полный")
        self.chk_flag_new = QCheckBox("Новый")
        self.chk_flag_writeoff = QCheckBox("Списать")

        self.laser_extra_edit = QLineEdit()
        self.laser_extra_edit.setFixedHeight(28)
        self.laser_extra_edit.setMinimumWidth(84)
        self.laser_extra_edit.setPlaceholderText("Доп. работа...")

        lay.addWidget(self.num_edit)
        lay.addWidget(self.btn_new_num)
        lay.addSpacing(4)
        lay.addWidget(self.chk_laser_refill)
        lay.addWidget(QLabel("Тонер:"))
        lay.addWidget(self.toner_combo)
        lay.addWidget(self.chk_laser_chip)
        lay.addSpacing(2)
        lay.addWidget(self.repair_btn)
        lay.addWidget(self.chk_flag_full)
        lay.addWidget(self.chk_flag_new)
        lay.addWidget(self.chk_flag_writeoff)
        lay.addWidget(self.laser_extra_edit, 1)
        return w

    def _build_inkjet_row2(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        badge = QLabel("Струйный (без №)")
        badge.setStyleSheet(
            "background: #EBF5FB; color: #1B4F72; border: 1px solid #AED6F1; "
            "padding: 2px 7px; border-radius: 4px; font-weight: 600; font-size: 9pt;"
        )

        self.chk_ink_refill = QCheckBox("Заправка")
        self.chk_ink_refill.setChecked(True)
        self.chk_ink_refill.setStyleSheet("font-weight: 600;")

        self.ink_type_group = QButtonGroup(self)
        self.rb_ink_compat = QRadioButton("Совмест.")
        self.rb_ink_orig = QRadioButton("Оригинал")
        self.rb_ink_compat.setChecked(True)
        self.ink_type_group.addButton(self.rb_ink_compat)
        self.ink_type_group.addButton(self.rb_ink_orig)

        self.chk_ink_ml = QCheckBox("мл:")
        self.ink_ml_spin = QSpinBox()
        self.ink_ml_spin.setFixedHeight(28)
        self.ink_ml_spin.setRange(1, 2000)
        self.ink_ml_spin.setValue(10)
        self.ink_ml_spin.setSuffix(" мл")
        self.ink_ml_spin.setEnabled(False)
        self.chk_ink_ml.toggled.connect(self.ink_ml_spin.setEnabled)

        self.inkjet_works_btn = RepairPopupButton("Работы", accent_hex=self.palette_cfg["accent"])
        self.inkjet_works_btn.add_part_requested.connect(self._add_inkjet_part_inline)
        self._rebuild_inkjet_parts()

        self.chk_ink_new = QCheckBox("Новый")
        self.chk_ink_writeoff = QCheckBox("Списать")
        self.ink_extra_edit = QLineEdit()
        self.ink_extra_edit.setFixedHeight(28)
        self.ink_extra_edit.setMinimumWidth(84)
        self.ink_extra_edit.setPlaceholderText("Доп. работа...")

        lay.addWidget(badge)
        lay.addWidget(self.chk_ink_refill)
        lay.addWidget(self.rb_ink_compat)
        lay.addWidget(self.rb_ink_orig)
        lay.addWidget(self.chk_ink_ml)
        lay.addWidget(self.ink_ml_spin)
        lay.addWidget(self.inkjet_works_btn)
        lay.addWidget(self.chk_ink_new)
        lay.addWidget(self.chk_ink_writeoff)
        lay.addWidget(self.ink_extra_edit, 1)
        return w

    # ---- Layout-Independent EN + RU Shortcuts & Right-Click Context Menu ----
    def _setup_shortcuts(self) -> None:
        # Handled cleanly in eventFilter (ShortcutOverride + KeyPress) via physical VK / scan code
        # so Ctrl+D / Ctrl+C / Ctrl+V / Ctrl+P / Ctrl+Z work identically on EN and RU layouts!
        pass

    def _should_handle_ctrl_action(self, action_code: str, focus_w: QWidget) -> bool:
        if not action_code:
            return False
        in_text_input = isinstance(focus_w, (QLineEdit, QAbstractSpinBox))
        if action_code in ("c", "v"):
            # Let text inputs copy/paste text normally; outside text inputs, copy/paste table rows!
            return not in_text_input
        if action_code == "z":
            if isinstance(focus_w, QLineEdit) and focus_w.isUndoAvailable() and focus_w.text():
                return False
            return True
        # 'd' (fill down) and 'p' (duplicate to form) work anywhere inside the active tab
        return True

    def eventFilter(self, obj, event) -> bool:
        etype = event.type()
        if etype in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            if not self.isVisible():
                return super().eventFilter(obj, event)
            if not isinstance(obj, QWidget):
                return super().eventFilter(obj, event)
            focus_w = QApplication.focusWidget()
            if obj is not focus_w:
                return super().eventFilter(obj, event)
            if QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None:
                return super().eventFilter(obj, event)
            win = self.window()
            if win is None or not win.isActiveWindow():
                return super().eventFilter(obj, event)
            if obj is not self and not self.isAncestorOf(obj):
                return super().eventFilter(obj, event)

            mods = event.modifiers()
            if (mods & Qt.KeyboardModifier.ControlModifier) and not (mods & Qt.KeyboardModifier.AltModifier):
                action_code = resolve_ctrl_shortcut_key(
                    event.nativeVirtualKey(),
                    event.nativeScanCode(),
                    event.key(),
                    event.text(),
                )
                if self._should_handle_ctrl_action(action_code, obj):
                    if etype == QEvent.Type.ShortcutOverride:
                        event.accept()
                        return True
                    # Execute on KeyPress
                    if action_code == "d":
                        self._ctrl_d_fill_down()
                    elif action_code == "p":
                        self._duplicate_to_form()
                    elif action_code == "c":
                        self._copy_selected_rows()
                    elif action_code == "v":
                        self._paste_copied_rows()
                    elif action_code == "z":
                        self._undo_last_action()
                    return True
        return super().eventFilter(obj, event)

    def _show_table_context_menu(self, pos: QPoint) -> None:
        index = self.table_view.indexAt(pos)
        if index.isValid():
            sel_model = self.table_view.selectionModel()
            sel_rows = {i.row() for i in sel_model.selectedRows()} if sel_model else set()
            if index.row() not in sel_rows:
                self.table_view.selectRow(index.row())

        recs = self._selected_records()
        is_active = self._is_active_sheet_selected()

        menu = QMenu(self)
        menu.setStyleSheet(
            """
            QMenu {
                background-color: #FFFFFF;
                border: 1px solid #BDC3C7;
                border-radius: 6px;
                padding: 4px;
            }
            QMenu::item {
                padding: 6px 20px 6px 12px;
                border-radius: 4px;
            }
            QMenu::item:selected {
                background-color: #D4EFDF;
                color: #145A32;
            }
            QMenu::item:disabled {
                color: #95A5A6;
            }
            QMenu::separator {
                height: 1px;
                background: #E5E8E8;
                margin: 4px 6px;
            }
            """
        )

        if is_active:
            act_dup = QAction("Дублировать вниз (Ctrl+D)", menu)
            act_dup.setEnabled(bool(recs) or self.table_model.rowCount() > 0)
            act_dup.triggered.connect(self._ctrl_d_fill_down)
            menu.addAction(act_dup)

            act_form = QAction("Подставить в форму (Ctrl+P)", menu)
            act_form.setEnabled(bool(recs))
            act_form.triggered.connect(self._duplicate_to_form)
            menu.addAction(act_form)

            act_ins_empty = QAction("Вставить пустую строку ниже (в этого клиента)", menu)
            act_ins_empty.setEnabled(bool(recs))
            act_ins_empty.triggered.connect(self._insert_empty_row_below_selected)
            menu.addAction(act_ins_empty)

            menu.addSeparator()

            act_copy = QAction("Копировать строку (Ctrl+C)", menu)
            act_copy.setEnabled(bool(recs))
            act_copy.triggered.connect(self._copy_selected_rows)
            menu.addAction(act_copy)

            act_paste = QAction("Вставить строку (Ctrl+V)", menu)
            act_paste.setEnabled(bool(self._clipboard_records))
            act_paste.triggered.connect(self._paste_copied_rows)
            menu.addAction(act_paste)

            menu.addSeparator()

            act_bill = QAction("Счёт (закрасить всю партию)", menu)
            act_bill.setEnabled(bool(recs))
            act_bill.triggered.connect(lambda: self._mark_selected_billed(True))
            menu.addAction(act_bill)

            act_unbill = QAction("Снять счёт (вся партия)", menu)
            act_unbill.setEnabled(bool(recs))
            act_unbill.triggered.connect(lambda: self._mark_selected_billed(False))
            menu.addAction(act_unbill)

            # Party split / merge actions for the selected row
            sel_m = self.table_view.selectionModel()
            sel_r_indices = sorted({i.row() for i in sel_m.selectedRows()}) if sel_m else []
            can_split_party = False
            can_merge_party = False
            split_row_idx = -1
            if len(sel_r_indices) == 1:
                r0 = sel_r_indices[0]
                cur_r = self.table_model.row_at(r0)
                prev_r = self.table_model.row_at(r0 - 1) if r0 > 0 else None
                if cur_r and prev_r and not bool(cur_r.get("is_archive")):
                    same_day_prev = date_sort_key(str(cur_r.get("date_str") or "")) == date_sort_key(str(prev_r.get("date_str") or ""))
                    if same_day_prev:
                        if not self.table_model.is_new_client_row(r0):
                            can_split_party = True
                            split_row_idx = r0
                        elif _norm_org_key(str(cur_r.get("org") or "")) == _norm_org_key(str(prev_r.get("org") or "")):
                            can_merge_party = True
                            split_row_idx = r0

            if can_split_party:
                act_split = QAction("Отделить в новую партию (с этой строки)", menu)
                act_split.triggered.connect(lambda _chk=False, ri=split_row_idx: self._toggle_row_party_boundary(ri, split=True))
                menu.addAction(act_split)
            elif can_merge_party:
                act_merge = QAction("Объединить с партией выше", menu)
                act_merge.triggered.connect(lambda _chk=False, ri=split_row_idx: self._toggle_row_party_boundary(ri, split=False))
                menu.addAction(act_merge)

            menu.addSeparator()

            act_to_buf = QAction("⏳ Отложить партию в буфер «В работе»", menu)
            act_to_buf.setEnabled(bool(recs))
            act_to_buf.triggered.connect(self._move_selected_batch_to_buffer)
            menu.addAction(act_to_buf)

            menu.addSeparator()

            act_info = QAction("ℹ Инфо / Редактировать", menu)
            act_info.setEnabled(bool(recs))
            act_info.triggered.connect(self._open_selected_info)
            menu.addAction(act_info)

            act_del = QAction("Удалить выделенные", menu)
            act_del.setEnabled(bool(recs))
            act_del.triggered.connect(self._confirm_delete_selected)
            menu.addAction(act_del)
        else:
            act_copy = QAction("Копировать текст (Ctrl+C)", menu)
            act_copy.setEnabled(bool(recs))
            act_copy.triggered.connect(self._copy_selected_rows)
            menu.addAction(act_copy)

            act_info = QAction("ℹ Инфо (только просмотр)", menu)
            act_info.setEnabled(bool(recs))
            act_info.triggered.connect(self._open_selected_info)
            menu.addAction(act_info)

        menu.exec(self.table_view.viewport().mapToGlobal(pos))

    def _confirm_delete_selected(self) -> None:
        recs = self._selected_records()
        if not recs:
            return
        msg = (
            f"Удалить выбранную запись ({recs[0].get('cartridge', '')})?"
            if len(recs) == 1
            else f"Удалить выделенные записи ({len(recs)} шт.)?"
        )
        if QMessageBox.question(
            self,
            "Удаление",
            msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes:
            self._delete_records(recs)

    def _toggle_row_party_boundary(self, row_idx: int, split: bool = True) -> None:
        if not self._is_active_sheet_selected():
            return
        rec = self.table_model.row_at(row_idx)
        if not rec or bool(rec.get("is_archive")):
            return
        fresh = self.cache_db.resolve_record(
            record_id=int(rec.get("id") or 0),
            file_id=str(rec.get("file_id") or self.table_cfg["spreadsheet_id"]),
            sheet_name=str(rec.get("sheet_name") or self.sheet_combo.currentText() or self.active_year),
            row_num=int(rec.get("row_num") or 0),
        )
        orig = fresh or dict(rec)
        upd = dict(orig)
        upd["org_explicit"] = 1 if split else 0
        self._apply_record_edit(orig, upd, push_undo=True)
        org_disp = FL_DISPLAY if is_individual_client(str(orig.get("org") or "")) else str(orig.get("org") or "")
        if split:
            self.status_message.emit(f"Строка отделена в новую партию клиента «{org_disp}» (отмена — Ctrl+Z)")
        else:
            self.status_message.emit(f"Строка объединена с партией выше «{org_disp}» (отмена — Ctrl+Z)")

    def _open_table_settings(self) -> None:
        dlg = TableSettingsDialog(
            headers=EmployeeTableModel.HEADERS,
            current_prefs=self._table_prefs,
            is_search=False,
            parent=self,
        )
        dlg.prefs_changed.connect(self._on_table_prefs_live)
        dlg.exec()

    def _on_table_prefs_live(self, prefs: Dict[str, Any]) -> None:
        self.config.set_table_prefs("employee", prefs)
        self.apply_table_prefs(prefs)
        self.table_prefs_changed.emit(prefs)

    def apply_table_prefs(self, prefs: Dict[str, Any]) -> None:
        self._table_prefs = dict(prefs)
        col_count = len(EmployeeTableModel.HEADERS)
        self.table_model.set_prefs(self._table_prefs)
        self.table_delegate.set_prefs(self._table_prefs, total_cols=col_count)
        self.table_view.setWordWrap(bool(prefs.get("word_wrap", False)))

        hdr = self.table_view.horizontalHeader()
        hdr.setProperty("_restoring_widths", True)
        try:
            stretch_on = bool(prefs.get("stretch_to_window", False))
            for c in range(col_count):
                if stretch_on and c == 3:
                    hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch)
                else:
                    hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.Interactive)

            if not stretch_on:
                saved = self.config.get_column_widths(self._col_widths_key, fallback_key="employee_table_v3")
                if len(saved) == col_count:
                    for c, w in enumerate(saved):
                        hdr.resizeSection(c, max(30, int(w)))

            hidden = set(int(c) for c in (prefs.get("hidden_columns") or []) if 0 <= int(c) < col_count)
            for c in range(col_count):
                self.table_view.setColumnHidden(c, c in hidden)
        finally:
            hdr.setProperty("_restoring_widths", False)

        self._apply_row_heights()
        self.table_view.viewport().update()

    def flush_ui_state(self) -> None:
        hdr = self.table_view.horizontalHeader()
        flush_fn = getattr(hdr, "_flush_column_widths", None)
        if callable(flush_fn):
            flush_fn()

    def _apply_row_heights(self) -> None:
        base = DENSITY_ROW_HEIGHT.get(str(self._table_prefs.get("density", "normal")), 29)
        scale = max(0.85, min(1.4, float(self._table_prefs.get("scale_pct", 100)) / 100.0))
        row_h = max(22, int(round(base * scale)))
        if self._table_prefs.get("word_wrap", False):
            row_h = max(row_h, int(round(row_h * 1.25)))
        hdr_h = max(25, int(round(27 * scale)))

        vh = self.table_view.verticalHeader()
        vh.setDefaultSectionSize(row_h)

        self.table_view.clearSpans()
        col_cnt = self.table_model.columnCount()
        hidden = set(int(c) for c in (self._table_prefs.get("hidden_columns") or []) if 0 <= int(c) < col_cnt)
        vis_cols = [c for c in range(col_cnt) if c not in hidden]
        first_vis = vis_cols[0] if vis_cols else 0
        span_len = max(1, col_cnt - first_vis)

        row_cnt = self.table_model.rowCount()
        new_hdr_rows = {r for r in range(row_cnt) if self.table_model.is_day_header_row(r)}
        for r in self._custom_gap_rows - new_hdr_rows:
            if r < row_cnt:
                self.table_view.setRowHeight(r, row_h)
        for r in new_hdr_rows:
            self.table_view.setSpan(r, first_vis, 1, span_len)
            self.table_view.setRowHeight(r, hdr_h)
        self._custom_gap_rows = new_hdr_rows

    def _setup_keyboard_navigation(self) -> None:
        nav_order = [
            self.client_box,
            self.cart_box,
            self.num_edit,
            self.btn_new_num,
            self.chk_laser_refill,
            self.toner_combo,
            self.chk_laser_chip,
            self.repair_btn,
            self.chk_flag_full,
            self.chk_flag_new,
            self.chk_flag_writeoff,
            self.laser_extra_edit,
            *self.wear_selector.buttons_in_order(),
            self.comment_edit,
            self.btn_submit,
        ]
        for a, b in zip(nav_order, nav_order[1:]):
            w_a = ArrowTabNavigator._inner_target(a)
            w_b = ArrowTabNavigator._inner_target(b)
            self.setTabOrder(w_a, w_b)

        self._arrow_nav = ArrowTabNavigator(nav_order, parent=self)

    def _apply_pastel_theme(self) -> None:
        p = self.palette_cfg
        self.setStyleSheet(
            f"""
            EmployeeTab {{
                background-color: {p['bg']};
            }}
            QFrame#EmployeeFormCard {{
                background-color: {p['card']};
                border: 1.5px solid {p['border']};
                border-radius: 8px;
            }}
            QFrame#TypePill {{
                background-color: #FFFFFF;
                border: 1px solid {p['border']};
                border-radius: 5px;
            }}
            QPushButton#TabPrimaryBtn {{
                background-color: {p['accent']};
                color: #FFFFFF;
                border: 1px solid {p['header']};
                font-weight: 600;
            }}
            QPushButton#TabPrimaryBtn:hover {{
                background-color: {p['accent_hover']};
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
            QTableView#EmployeeTable {{
                background-color: {p['bg']};
                border: none;
                selection-background-color: {p['selection']};
                selection-color: {p['selection_text']};
            }}
            QTableView#EmployeeTable QHeaderView {{
                background-color: transparent;
                border: none;
            }}
            QTableView#EmployeeTable QHeaderView::section {{
                background-color: {p['header']};
                color: #FFFFFF;
                font-weight: 600;
                padding: 6px 8px;
                border: none;
                border-right: 1px solid {p['header_sep']};
            }}
            QTableView#EmployeeTable QHeaderView::section:first {{
                border-top-left-radius: 5px;
            }}
            QTableView#EmployeeTable QHeaderView::section:last {{
                border-top-right-radius: 5px;
                border-right: none;
            }}
            """
        )

    def _populate_toners(self) -> None:
        cur = self.toner_combo.currentText()
        self.toner_combo.clear()
        self.toner_combo.addItems(list(self.config.get("toners") or ["ХБ", "Handan", "SC", "3190", "Cactus"]))
        idx = self.toner_combo.findText(cur)
        if idx >= 0:
            self.toner_combo.setCurrentIndex(idx)

    def _rebuild_repair_parts(self) -> None:
        parts = [p for p in (self.config.get("repair_parts") or []) if str(p).strip().lower() != "чип"]
        self.repair_btn.set_parts(parts, keep_checked=True)
        ws = getattr(self, "wear_selector", None)
        if ws is not None:
            ws.set_available_parts(parts + ["Чип"])

    def _rebuild_inkjet_parts(self) -> None:
        parts = list(self.config.get("inkjet_parts") or ["Промывка", "Прокачка", "Чип"])
        self.inkjet_works_btn.set_parts(parts, keep_checked=True)

    def _add_repair_part_inline(self) -> None:
        name, ok = QInputDialog.getText(self, "Новая деталь", "Название детали / операции:")
        if ok and name.strip():
            clean = name.strip()
            if clean.lower() == "чип":
                self.chk_laser_chip.setChecked(True)
                return
            self.config.add_unique_list_item("repair_parts", clean)
            self._rebuild_repair_parts()
            self.repair_btn.check_by_name(clean)
            self.request_push_lists.emit()

    def _add_inkjet_part_inline(self) -> None:
        name, ok = QInputDialog.getText(self, "Работа для струйного", "Название операции:")
        if ok and name.strip():
            clean = name.strip()
            self.config.add_unique_list_item("inkjet_parts", clean)
            self._rebuild_inkjet_parts()
            self.inkjet_works_btn.check_by_name(clean)
            self.request_push_lists.emit()

    def _on_client_explicitly_changed(self, _text: str = "") -> None:
        self._client_explicitly_chosen = True
        self._active_buffer_batch_key = ""
        self._refresh_buffer_bar()

    def _clear_client(self) -> None:
        self._client_explicitly_chosen = True
        self._active_buffer_batch_key = ""
        self._refresh_buffer_bar()
        self.client_box.clear()
        self.client_box.setFocus()

    def _reveal_type_selector(self) -> None:
        self.type_hint_lbl.setVisible(False)
        self.btn_switch_type.setVisible(False)
        self.rb_laser.setVisible(True)
        self.rb_inkjet.setVisible(True)

    def _set_cart_type_ui(self, is_inkjet: bool, is_new_model: bool) -> None:
        self._current_is_inkjet = is_inkjet
        self.rb_laser.blockSignals(True)
        self.rb_inkjet.blockSignals(True)
        self.rb_inkjet.setChecked(is_inkjet)
        self.rb_laser.setChecked(not is_inkjet)
        self.rb_laser.blockSignals(False)
        self.rb_inkjet.blockSignals(False)

        self.row2_mode_stack.setCurrentIndex(1 if is_inkjet else 0)
        self.lbl_num.setText("" if is_inkjet else "№:")

        if is_new_model:
            self.type_hint_lbl.setText("Новый:")
            self.type_hint_lbl.setStyleSheet("font-size: 8.5pt; color: #B9770E; font-weight: 700;")
            self.type_hint_lbl.setVisible(True)
            self.rb_laser.setVisible(True)
            self.rb_inkjet.setVisible(True)
            self.btn_switch_type.setVisible(False)
            self.type_frame.setStyleSheet(
                "QFrame#TypePill { background: #FEF9E7; border: 1.5px solid #F4D03F; border-radius: 5px; }"
            )
        else:
            self.type_hint_lbl.setText("Стр." if is_inkjet else "Лаз.")
            self.type_hint_lbl.setStyleSheet("font-size: 8.5pt; color: #566573; font-weight: 600;")
            self.type_hint_lbl.setVisible(True)
            self.rb_laser.setVisible(False)
            self.rb_inkjet.setVisible(False)
            self.btn_switch_type.setVisible(True)
            self.type_frame.setStyleSheet("")

    def _on_cart_type_toggled(self) -> None:
        is_inkjet = self.rb_inkjet.isChecked()
        self._current_is_inkjet = is_inkjet
        self.row2_mode_stack.setCurrentIndex(1 if is_inkjet else 0)
        self.lbl_num.setText("" if is_inkjet else "№:")
        if is_inkjet:
            self.num_edit.clear()

    def _on_cartridge_changed(self, text: str) -> None:
        clean = (text or "").strip()
        if not clean:
            self._set_cart_type_ui(False, is_new_model=False)
            return
        key = clean.lower()
        if key in self._known_models:
            self._set_cart_type_ui(bool(self._known_models[key] == 1), is_new_model=False)
        else:
            known = self.cache_db.get_model_type(clean)
            if known is not None:
                self._known_models[key] = known
                self._set_cart_type_ui(bool(known == 1), is_new_model=False)
            else:
                self._set_cart_type_ui(self._current_is_inkjet, is_new_model=True)

    def reload_autocomplete(self) -> None:
        orgs = self.cache_db.get_all_orgs(by_frequency=True)
        models_pairs = self.cache_db.get_all_models(by_frequency=True)
        models = [m for m, _ in models_pairs]
        self._known_models = {m.lower(): int(ink) for m, ink in models_pairs}
        self.client_box.set_items(orgs, keep_text=True)
        self.cart_box.set_items(models, keep_text=True)
        self._populate_toners()
        self._rebuild_repair_parts()
        self._rebuild_inkjet_parts()

    def refresh_sheet_combo(self) -> None:
        cur = self.sheet_combo.currentText() or self.active_year
        sheets = self.cache_db.get_distinct_sheets(self.table_cfg["spreadsheet_id"])
        if self.active_year not in sheets:
            sheets = [self.active_year] + sheets
        self.sheet_combo.blockSignals(True)
        self.sheet_combo.clear()
        self.sheet_combo.addItems(sheets)
        idx = self.sheet_combo.findText(cur)
        self.sheet_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.sheet_combo.blockSignals(False)
        self._update_editable_state()

    def _on_sheet_changed(self, _sheet: str) -> None:
        self.cal_jump_btn.reset_label()
        self._update_editable_state()
        self.reload_table(scroll_to_bottom=True)

    def _update_editable_state(self) -> None:
        is_active = self._is_active_sheet_selected()
        self.form_card.setVisible(is_active)
        self.readonly_badge.setVisible(not is_active)
        self._refresh_buffer_bar()
        self.btn_bill.setEnabled(is_active)
        self.btn_unbill.setEnabled(is_active)

    def update_reserve_badge(self) -> None:
        nums = self.config.get_reserved_numbers()
        if nums:
            self.btn_new_num.setToolTip(
                f"Вставить следующий уникальный номер (в запасе {len(nums)} шт., след. {nums[0]})"
            )
        else:
            self.btn_new_num.setToolTip("Запас номеров пуст — нажмите для бронирования блока в Google.")

    def _pop_unique_number(self) -> Optional[int]:
        skipped = 0
        num = None
        for _ in range(50):
            cand = self.config.pop_reserved_number()
            if cand is None:
                break
            if self.cache_db.is_number_already_used(str(cand)):
                skipped += 1
                continue
            num = cand
            break

        if num is None:
            self.update_reserve_badge()
            self.request_reserve_numbers.emit()
            extra_note = f" (пропущено уже занятых номеров из старого запаса: {skipped})" if skipped > 0 else ""
            QMessageBox.information(
                self,
                "Бронирование номеров",
                f"Локальный запас номеров сейчас пополняется из Google{extra_note}.\n"
                "Подождите 1–2 секунды и нажмите «+ Новый №» снова.",
            )
            return None
        self.update_reserve_badge()
        if len(self.config.get_reserved_numbers()) < 3:
            self.request_reserve_numbers.emit()
        if skipped > 0:
            self.status_message.emit(
                f"Выдан свободный № {num} (автоматически пропущено занятых из старого запаса: {skipped})"
            )
        return num

    def _assign_new_number(self) -> None:
        num = self._pop_unique_number()
        if num is None:
            return
        self.num_edit.setText(str(num))
        self.num_edit.setFocus()

    def _on_num_enter_pressed(self) -> None:
        if self._duplicate_mode and self.num_edit.text().strip():
            self._submit_record()
        else:
            self._lookup_number()

    def _lookup_number(self) -> None:
        if self._current_is_inkjet:
            return
        num = self.num_edit.text().strip()
        if not num:
            return

        buf_hits = self.cache_db.find_buffer_by_number(num)
        if buf_hits:
            bh = buf_hits[0]
            self.status_message.emit(
                f"⏳ Внимание: № {num} уже в буфере «В работе» ({bh.get('org') or '—'} — {bh.get('cartridge') or '—'}, {bh.get('work') or '—'})"
            )
            return

        history = self.cache_db.find_history_by_number(num, limit=10)
        if not history:
            return

        last = history[0]
        if not self._duplicate_mode:
            if last.get("org") and not self.client_box.text().strip():
                org_disp = FL_DISPLAY if is_individual_client(last["org"]) else last["org"]
                self.client_box.setText(org_disp)
                self._client_explicitly_chosen = True
            if last.get("cartridge") and not self.cart_box.text().strip():
                self.cart_box.setText(last["cartridge"])

        last_toner = ""
        if last.get("details_json"):
            try:
                d = json.loads(last["details_json"])
                last_toner = d.get("toner", "")
            except Exception:
                pass
        toner_txt = f" | Тонер: {last_toner}" if last_toner else ""
        comm = str(last.get("comment") or "").strip()
        comm_txt = f" | ! {comm}" if comm else ""
        self.status_message.emit(
            f"№ {num}: визитов {len(history)}, посл. {last.get('date_str') or '—'} — {last.get('work') or '—'}{toner_txt}{comm_txt}"
        )

    def _build_work_payload(self) -> Tuple[str, Dict[str, Any]]:
        is_laser = not self._current_is_inkjet
        work_parts: List[str] = []
        details: Dict[str, Any] = {"type": "laser" if is_laser else "inkjet"}

        if is_laser:
            if self.chk_laser_refill.isChecked():
                work_parts.append("Заправка")
                details["refill"] = True
                details["toner"] = self.toner_combo.currentText().strip()

            if self.chk_laser_chip.isChecked():
                work_parts.append("Чип")
                details["chip"] = True

            selected_parts = self.repair_btn.selected_parts()
            work_parts.extend(selected_parts)
            details["parts"] = selected_parts

            flags = []
            if self.chk_flag_full.isChecked():
                flags.append("Полный")
            if self.chk_flag_new.isChecked():
                flags.append("Новый")
            if self.chk_flag_writeoff.isChecked():
                flags.append("Списать")
            work_parts.extend(flags)
            details["flags"] = flags

            extra = self.laser_extra_edit.text().strip()
            if extra:
                work_parts.append(extra)
                details["extra"] = extra
        else:
            if self.chk_ink_refill.isChecked():
                is_orig = self.rb_ink_orig.isChecked()
                ink_type = "оригинал" if is_orig else "совместимые"
                details["refill"] = True
                details["ink_type"] = ink_type
                if self.chk_ink_ml.isChecked():
                    ml = int(self.ink_ml_spin.value())
                    details["ink_ml"] = ml
                    if is_orig:
                        work_parts.append(f"Заправка (оригинал, {ml} мл)")
                    else:
                        work_parts.append(f"Заправка ({ml} мл)")
                else:
                    work_parts.append("Заправка (оригинал)" if is_orig else "Заправка")

            selected_parts = self.inkjet_works_btn.selected_parts()
            work_parts.extend(selected_parts)
            details["parts"] = selected_parts

            flags = []
            if self.chk_ink_new.isChecked():
                flags.append("Новый")
            if self.chk_ink_writeoff.isChecked():
                flags.append("Списать")
            work_parts.extend(flags)
            details["flags"] = flags

            extra = self.ink_extra_edit.text().strip()
            if extra:
                work_parts.append(extra)
                details["extra"] = extra

        rec_parts = self.wear_selector.recommended_parts()
        if rec_parts:
            details["recommended_parts"] = rec_parts
        return ", ".join(work_parts), details

    def _compute_org_explicit_for_new_row(self, org: str, date_str: str, force_continue_batch: bool = False) -> int:
        """
        Rule for org_explicit (1 = write client in Column A, 0 = leave Column A blank):
        - First row or new day -> always 1
        - Different client from previous row -> always 1
        - Same client on same day:
            * If force_continue_batch -> 0 (e.g. Ctrl+D / Ctrl+V continuation)
            * If user clicked 'Новый клиент' or explicitly re-selected client -> 1 (starts a separate party!)
            * If user did NOT change client -> 0 (continues the current party)
        """
        last_rec = self.cache_db.get_last_sheet_record(self.table_cfg["spreadsheet_id"], self.active_year)
        if not last_rec:
            return 1
        same_day = date_sort_key(str(last_rec.get("date_str") or "")) == date_sort_key(date_str)
        if not same_day:
            return 1
        same_client = _norm_org_key(str(last_rec.get("org") or "")) == _norm_org_key(org)
        if not same_client:
            return 1
        if force_continue_batch:
            return 0
        if self._client_explicitly_chosen:
            return 1
        return 0

    @staticmethod
    def _batch_display_labels(batches: List[Dict[str, Any]]) -> Dict[str, str]:
        """Returns clean display labels: 'Агроинформ' if single batch, or 'Агроинформ #1', 'Агроинформ #2' if >1."""
        fam_counts: Dict[str, int] = {}
        for b in batches:
            fam = _norm_org_key(str(b.get("org") or "Клиент"))
            fam_counts[fam] = fam_counts.get(fam, 0) + 1
        fam_seen: Dict[str, int] = {}
        labels: Dict[str, str] = {}
        for b in batches:
            bkey = str(b.get("batch_key") or "")
            org = str(b.get("org") or "Клиент")
            fam = _norm_org_key(org)
            if fam_counts.get(fam, 0) > 1:
                idx_num = fam_seen.get(fam, 0) + 1
                fam_seen[fam] = idx_num
                labels[bkey] = f"{org} #{idx_num}"
            else:
                labels[bkey] = org
        return labels

    def _refresh_buffer_bar(self) -> None:
        if not hasattr(self, "buffer_chips_flow"):
            return
        while self.buffer_chips_flow.count():
            it = self.buffer_chips_flow.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        if not self._is_active_sheet_selected():
            self.buffer_bar.setVisible(False)
            return

        batches = self.cache_db.get_buffer_batches(self.table_cfg["spreadsheet_id"])
        if not batches:
            self._active_buffer_batch_key = ""
            self.buffer_bar.setVisible(False)
            return

        valid_keys = {str(b.get("batch_key") or "") for b in batches}
        if self._active_buffer_batch_key and self._active_buffer_batch_key not in valid_keys:
            self._active_buffer_batch_key = ""

        disp_labels = self._batch_display_labels(batches)
        cur_active_key = "" if self._client_explicitly_chosen else self._active_buffer_batch_key

        for b in batches:
            bkey = str(b.get("batch_key") or "")
            org = str(b.get("org") or "Клиент")
            disp = disp_labels.get(bkey, org)
            cnt = int(b.get("item_count") or 0)
            is_cur = bool(cur_active_key and bkey == cur_active_key)
            chip = QPushButton(f"{disp} ({cnt} шт.)  ▸")
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setFixedHeight(26)
            if is_cur:
                chip.setStyleSheet(
                    "QPushButton { background-color: #FCF3CF; color: #5D4A04; border: 2px solid #B7791F; "
                    "border-radius: 13px; padding: 1px 12px; font-weight: 700; font-size: 9pt; }"
                    "QPushButton:hover { background-color: #F9E79F; color: #4A3A03; }"
                )
                tip_extra = " (активна — след. «⏳ В работу» добавится сюда)"
            else:
                chip.setStyleSheet(
                    "QPushButton { background-color: #FFFFFF; color: #7D6608; border: 1.5px solid #D68910; "
                    "border-radius: 13px; padding: 1px 12px; font-weight: 600; font-size: 9pt; }"
                    "QPushButton:hover { background-color: #FDEBD0; color: #5D4A04; }"
                )
                tip_extra = ""
            chip.setToolTip(
                f"Открыть отложенную партию «{disp}» ({cnt} шт.){tip_extra}: просмотр, редактирование, продолжить или завершить в журнал"
            )
            chip.clicked.connect(lambda _chk=False, k=bkey, o=org, d=disp: self._open_buffer_batch(k, o, d))
            self.buffer_chips_flow.addWidget(chip)

        self.buffer_bar.setVisible(True)

    def _collect_validated_form_entry(self) -> Optional[Dict[str, Any]]:
        raw_client = self.client_box.text().strip()
        org = FL_DISPLAY if is_individual_client(raw_client) else raw_client
        cart = self.cart_box.text().strip()
        is_inkjet = self._current_is_inkjet
        num = "" if is_inkjet else self.num_edit.text().strip()
        master = str(self.config.get("current_master", "Костя")).strip()
        date_str = datetime.now().strftime("%d.%m.%Y")
        wear = self.wear_selector.value()
        comment = self.comment_edit.text().strip()
        work_text, details = self._build_work_payload()

        if not org:
            QMessageBox.warning(self, "Проверка", "Укажите клиента (или выберите «Физ. лицо» в списке).")
            return None
        if not cart:
            QMessageBox.warning(self, "Проверка", "Укажите модель картриджа.")
            return None
        if not work_text:
            QMessageBox.warning(self, "Проверка", "Отметьте хотя бы один вид выполненной работы.")
            return None

        return {
            "org": org,
            "cartridge": cart,
            "number": num,
            "work": work_text,
            "master": master,
            "date_str": date_str,
            "wear": wear,
            "comment": comment,
            "details_json": json.dumps(details, ensure_ascii=False),
            "is_inkjet": is_inkjet,
        }

    def _submit_to_buffer(self) -> None:
        if not self._is_active_sheet_selected():
            return
        entry = self._collect_validated_form_entry()
        if not entry:
            return
        org = entry["org"]
        base_key = _norm_org_key(org)
        fid = self.table_cfg["spreadsheet_id"]

        # Continue the currently active buffer batch unless user explicitly clicked 'Новый клиент' / switched client!
        cur_bkey = self._active_buffer_batch_key
        same_family_active = bool(
            cur_bkey and (cur_bkey == base_key or cur_bkey.startswith(base_key + "::"))
        )
        if not self._client_explicitly_chosen and same_family_active:
            bkey = cur_bkey
        else:
            bkey = self.cache_db.allocate_new_buffer_batch_key(fid, org)

        item = dict(entry)
        item["file_id"] = fid
        item["file_name"] = self.table_cfg["name"]
        item["sheet_name"] = self.active_year
        item["batch_key"] = bkey

        self.cache_db.add_buffer_item(item)
        self._duplicate_mode = False
        self._client_explicitly_chosen = False
        self._active_buffer_batch_key = bkey
        self._reset_after_add()
        self.reload_autocomplete()
        self._refresh_buffer_bar()

        all_batches = self.cache_db.get_buffer_batches(fid)
        disp = self._batch_display_labels(all_batches).get(bkey, org)
        total_in_batch = len(self.cache_db.get_buffer_items(fid, bkey))
        self.status_message.emit(
            f"⏳ Отложено в буфер «{disp}» ({total_in_batch} шт.) — «Новый клиент» начнёт отдельную партию"
        )

    def _open_buffer_batch(self, batch_key: str, org_name: str, display_title: str = "") -> None:
        items = self.cache_db.get_buffer_items(self.table_cfg["spreadsheet_id"], batch_key)
        if not items:
            self._refresh_buffer_bar()
            return
        disp = (display_title or "").strip() or org_name
        dlg = BufferBatchDialog(
            org_name=org_name,
            items=items,
            file_id=self.table_cfg["spreadsheet_id"],
            batch_key=batch_key,
            cache_db=self.cache_db,
            config=self.config,
            parent=self,
            display_title=disp,
        )
        dlg.exec()
        if dlg.result_action == "continue":
            self.client_box.setText(org_name)
            self._client_explicitly_chosen = False
            self._active_buffer_batch_key = batch_key
            self._refresh_buffer_bar()
            self.cart_box.setFocus()
            self.status_message.emit(f"Продолжаем партию «{disp}» — добавляйте следующие картриджи через «⏳ В работу»")
        elif dlg.result_action == "finalize":
            self._finalize_buffer_batch(batch_key, org_name, display_title=disp)
        elif dlg.result_action == "cancel_batch":
            if self._active_buffer_batch_key == batch_key:
                self._active_buffer_batch_key = ""
        if dlg.was_modified or dlg.result_action in ("cancel_batch", "finalize"):
            self._refresh_buffer_bar()

    def _move_selected_batch_to_buffer(self) -> None:
        if not self._is_active_sheet_selected():
            return
        sel = self.table_view.selectionModel()
        if not sel:
            return
        selected_indices = sorted({idx.row() for idx in sel.selectedRows()})
        if not selected_indices:
            return

        expanded_rows = set()
        for r_idx in selected_indices:
            for batch_r in self.table_model.client_batch_row_indices(r_idx):
                expanded_rows.add(batch_r)

        batch_recs = [r for r in (self.table_model.row_at(i) for i in sorted(expanded_rows)) if r]
        if not batch_recs:
            return

        if any(bool(r.get("billed")) for r in batch_recs):
            QMessageBox.information(
                self,
                "Партия уже оплачена",
                "В выбранной партии есть строки с выставленным счётом (зелёные).\n"
                "Сначала снимите счёт, либо оставьте эту партию в журнале.",
            )
            return

        if any(bool(r.get("is_archive")) for r in batch_recs):
            QMessageBox.information(self, "Архив", "Архивные строки нельзя перенести в буфер.")
            return

        org_names = []
        for r in batch_recs:
            o = str(r.get("org") or "").strip()
            disp = FL_DISPLAY if is_individual_client(o) else o
            if disp and disp not in org_names:
                org_names.append(disp)
        title_org = org_names[0] if len(org_names) == 1 else f"{len(org_names)} клиентов"

        ans = QMessageBox.question(
            self,
            "Отложить в буфер «В работе»",
            f"Перенести партию «{title_org}» ({len(batch_recs)} шт.) в буфер «В работе»?\n\n"
            f"Все присвоенные номера, работы и комментарии сохранятся. "
            f"Строки временно уберутся из журнала, чтобы вы могли обслужить другого клиента, "
            f"а затем выгрузить всю партию целиком одним блоком.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        # 1. Copy every record into persistent work_buffer_items in original chronological order,
        # allocating a fresh independent batch_key per distinct moved journal block!
        fid = self.table_cfg["spreadsheet_id"]
        row_to_bkey: Dict[int, str] = {}
        for r_idx in sorted(expanded_rows):
            if r_idx in row_to_bkey:
                continue
            r_obj = self.table_model.row_at(r_idx)
            if not r_obj:
                continue
            org_r0 = str(r_obj.get("org") or "").strip()
            org_c0 = FL_DISPLAY if is_individual_client(org_r0) else org_r0
            alloc_k = self.cache_db.allocate_new_buffer_batch_key(fid, org_c0)
            for grp_i in self.table_model.client_batch_row_indices(r_idx):
                if grp_i in expanded_rows:
                    row_to_bkey[grp_i] = alloc_k

        for r_idx in sorted(expanded_rows):
            r = self.table_model.row_at(r_idx)
            if not r:
                continue
            org_raw = str(r.get("org") or "").strip()
            org_clean = FL_DISPLAY if is_individual_client(org_raw) else org_raw
            bkey_alloc = row_to_bkey.get(r_idx) or self.cache_db.allocate_new_buffer_batch_key(fid, org_clean)
            self.cache_db.add_buffer_item(
                {
                    "file_id": fid,
                    "file_name": self.table_cfg["name"],
                    "sheet_name": str(r.get("sheet_name") or self.active_year),
                    "batch_key": bkey_alloc,
                    "org": org_clean,
                    "cartridge": str(r.get("cartridge") or ""),
                    "number": str(r.get("number") or ""),
                    "work": str(r.get("work") or ""),
                    "master": str(r.get("master") or str(self.config.get("current_master", "Костя"))),
                    "date_str": str(r.get("date_str") or datetime.now().strftime("%d.%m.%Y")),
                    "wear": int(r.get("wear") or 0),
                    "comment": str(r.get("comment") or ""),
                    "details_json": str(r.get("details_json") or ""),
                    "is_inkjet": bool(r.get("is_inkjet")),
                }
            )

        # 2. Remove from active table & queue deletion from Google in reverse row_num order
        for r in sorted(batch_recs, key=lambda x: int(x.get("row_num") or 0), reverse=True):
            rec_id = int(r.get("id") or 0)
            if rec_id <= 0:
                continue
            snap = self.cache_db.delete_local_record(rec_id, skip_trash=True)
            if snap:
                self.cache_db.remove_pending_ops_for_record(rec_id)
                if not snap.get("_was_offline_only"):
                    row_num = int(snap.get("row_num") or 0)
                    if 2 <= row_num < OFFLINE_ROW_BASE:
                        self.cache_db.enqueue_op(
                            op_type="delete_record",
                            file_id=self.table_cfg["spreadsheet_id"],
                            file_name=self.table_cfg["name"],
                            sheet_name=str(snap.get("sheet_name") or self.active_year),
                            local_record_id=rec_id,
                            payload={"row_num": row_num, "expected": snap.get("_cloud_expected") or _make_record_fingerprint(snap)},
                        )

        self._refresh_buffer_bar()
        self.reload_table(scroll_to_bottom=False)
        self.data_changed.emit()
        self.request_flush_queue.emit()
        self.status_message.emit(
            f"⏳ Партия «{title_org}» ({len(batch_recs)} шт.) перенесена в буфер «В работе»"
        )

    def _finalize_buffer_batch(self, batch_key: str, org_name: str, display_title: str = "") -> None:
        items = self.cache_db.get_buffer_items(self.table_cfg["spreadsheet_id"], batch_key)
        if not items:
            return
        finish_date = datetime.now().strftime("%d.%m.%Y")
        created_records: List[Dict[str, Any]] = []
        disp = (display_title or "").strip() or org_name

        prev_buf_sig = None
        for idx, it in enumerate(items):
            org = str(it.get("org") or org_name).strip()
            org_exp = 1 if idx == 0 else 0
            rec = {
                "file_id": self.table_cfg["spreadsheet_id"],
                "file_name": self.table_cfg["name"],
                "sheet_name": self.active_year,
                "org": org,
                "org_explicit": org_exp,
                "cartridge": str(it.get("cartridge") or ""),
                "number": str(it.get("number") or ""),
                "work": str(it.get("work") or ""),
                "master": str(it.get("master") or str(self.config.get("current_master", "Костя"))),
                "date_str": finish_date,
                "wear": int(it.get("wear") or 0),
                "comment": str(it.get("comment") or ""),
                "billed": False,
                "details_json": str(it.get("details_json") or ""),
                "is_inkjet": bool(it.get("is_inkjet")),
            }
            if org_exp == 0 and prev_buf_sig:
                rec["batch_prev_sig"] = dict(prev_buf_sig)
            prev_buf_sig = {
                "cartridge": str(it.get("cartridge") or "").strip(),
                "number": str(it.get("number") or "").strip(),
            }
            local_id = self.cache_db.insert_local_record(rec, pending=True)
            self.cache_db.append_recovery_journal("cartridge", rec, action="buffer_finalize")
            self.cache_db.enqueue_op(
                op_type="add_record",
                file_id=self.table_cfg["spreadsheet_id"],
                file_name=self.table_cfg["name"],
                sheet_name=self.active_year,
                local_record_id=local_id,
                payload=rec,
            )
            rec_id_copy = dict(rec)
            rec_id_copy["id"] = local_id
            created_records.append(rec_id_copy)

        self.cache_db.delete_buffer_batch(self.table_cfg["spreadsheet_id"], batch_key)
        if self._active_buffer_batch_key == batch_key:
            self._active_buffer_batch_key = ""
        self._client_explicitly_chosen = True
        self._log_audit_events(created_records, f"Завершил партию ({len(created_records)} шт.)")
        self._refresh_buffer_bar()
        self.reload_autocomplete()
        self.reload_table(scroll_to_bottom=True)
        self.data_changed.emit()
        self.request_flush_queue.emit()
        self.status_message.emit(
            f"Партия «{disp}» ({len(created_records)} шт.) перенесена в журнал отдельным блоком"
        )

    def _submit_record(self) -> None:
        if not self._is_active_sheet_selected():
            return
        raw_client = self.client_box.text().strip()
        org = FL_DISPLAY if is_individual_client(raw_client) else raw_client
        cart = self.cart_box.text().strip()
        is_inkjet = self._current_is_inkjet
        num = "" if is_inkjet else self.num_edit.text().strip()
        master = str(self.config.get("current_master", "Костя")).strip()
        date_str = datetime.now().strftime("%d.%m.%Y")
        wear = self.wear_selector.value()
        comment = self.comment_edit.text().strip()
        work_text, details = self._build_work_payload()

        if not org:
            QMessageBox.warning(self, "Проверка", "Укажите клиента (или выберите «Физ. лицо» в списке).")
            return
        if not cart:
            QMessageBox.warning(self, "Проверка", "Укажите модель картриджа.")
            return
        if not work_text:
            QMessageBox.warning(self, "Проверка", "Отметьте хотя бы один вид выполненной работы.")
            return
        if num and not self._confirm_duplicate_number_today(num, date_str):
            return

        org_explicit = self._compute_org_explicit_for_new_row(org, date_str, force_continue_batch=False)
        batch_prev_sig = None
        if org_explicit == 0:
            _prev_r = self.cache_db.get_last_sheet_record(self.table_cfg["spreadsheet_id"], self.active_year)
            if _prev_r:
                batch_prev_sig = {
                    "cartridge": str(_prev_r.get("cartridge") or "").strip(),
                    "number": str(_prev_r.get("number") or "").strip(),
                }

        record = {
            "file_id": self.table_cfg["spreadsheet_id"],
            "file_name": self.table_cfg["name"],
            "sheet_name": self.active_year,
            "org": org,
            "org_explicit": org_explicit,
            "cartridge": cart,
            "number": num,
            "work": work_text,
            "master": master,
            "date_str": date_str,
            "wear": wear,
            "comment": comment,
            "billed": False,
            "details_json": json.dumps(details, ensure_ascii=False),
            "is_inkjet": is_inkjet,
        }
        if batch_prev_sig:
            record["batch_prev_sig"] = batch_prev_sig

        local_id = self.cache_db.insert_local_record(record, pending=True)
        self.cache_db.append_recovery_journal("cartridge", record, action="add")
        self.cache_db.enqueue_op(
            op_type="add_record",
            file_id=self.table_cfg["spreadsheet_id"],
            file_name=self.table_cfg["name"],
            sheet_name=self.active_year,
            local_record_id=local_id,
            payload=record,
        )

        rec_with_id = dict(record)
        rec_with_id["id"] = local_id
        self._log_audit_events([rec_with_id], "Создал запись")
        self._push_undo({"action": "add", "record_id": local_id, "snapshot": dict(record)})
        self._duplicate_mode = False
        # Mark client as continuing so subsequent cartridges stay in the same party!
        self._client_explicitly_chosen = False
        if self._active_buffer_batch_key:
            self._active_buffer_batch_key = ""
            self._refresh_buffer_bar()
        self._reset_after_add()
        self.reload_autocomplete()
        self.reload_table(scroll_to_bottom=True)
        self.data_changed.emit()
        self.request_flush_queue.emit()

    def _reset_after_add(self) -> None:
        self.num_edit.clear()
        self.cart_box.clear()
        self._set_cart_type_ui(False, is_new_model=False)

        self.chk_laser_refill.setChecked(True)
        self.chk_laser_chip.setChecked(False)
        self.repair_btn.clear_selection()
        self.chk_flag_full.setChecked(False)
        self.chk_flag_new.setChecked(False)
        self.chk_flag_writeoff.setChecked(False)
        self.laser_extra_edit.clear()

        self.chk_ink_refill.setChecked(True)
        self.chk_ink_ml.setChecked(False)
        self.inkjet_works_btn.clear_selection()
        self.chk_ink_new.setChecked(False)
        self.chk_ink_writeoff.setChecked(False)
        self.ink_extra_edit.clear()

        self.wear_selector.set_value(0, [])
        self.comment_edit.clear()
        self.cart_box.setFocus()

    def _on_calendar_date_selected(self, qdate: QDate) -> None:
        row_idx = self.table_model.find_first_row_for_qdate(qdate)
        if row_idx >= 0:
            model_idx = self.table_model.index(row_idx, 0)
            self.table_view.scrollTo(model_idx, QTableView.ScrollHint.PositionAtTop)
            self.table_view.selectRow(row_idx)
            self.table_view.setFocus()

    def reload_table(self, scroll_to_bottom: bool = False) -> None:
        sheet = self.sheet_combo.currentText() or self.active_year
        q = self.filter_edit.text().strip()
        only_unb = self.chk_unbilled.isChecked()
        only_c = self.chk_only_comments.isChecked()

        # Preserve selection & vertical scroll position; auto-follow bottom if user was already at bottom!
        vsb = self.table_view.verticalScrollBar()
        prev_scroll = vsb.value()
        prev_max = vsb.maximum()
        prev_raw_count = len(self.table_model.all_rows())
        near_tol = 45 if self.table_view.verticalScrollMode() == QAbstractItemView.ScrollMode.ScrollPerPixel else 3
        was_at_bottom = (prev_max <= 0) or (prev_scroll >= prev_max - near_tol)

        prev_sel_ids = set()
        prev_cur_id = None
        prev_cur_col = 0
        sel_model = self.table_view.selectionModel()
        if not scroll_to_bottom and sel_model is not None:
            for idx in sel_model.selectedRows():
                rec = self.table_model.row_at(idx.row())
                if rec and rec.get("id") is not None:
                    prev_sel_ids.add(rec.get("id"))
            cur_idx = sel_model.currentIndex()
            if cur_idx.isValid():
                cur_rec = self.table_model.row_at(cur_idx.row())
                if cur_rec and cur_rec.get("id") is not None:
                    prev_cur_id = cur_rec.get("id")
                    prev_cur_col = cur_idx.column()

        rows = self.cache_db.get_sheet_records(
            self.table_cfg["spreadsheet_id"],
            sheet,
            query=q,
            only_unbilled=only_unb,
            only_comments=only_c,
            chronological=True,
        )
        filtered_mode = bool(q or only_unb or only_c)
        self._custom_gap_rows.clear()
        self.table_model.set_rows(rows, show_every_row_meta=filtered_mode)
        self._apply_row_heights()
        self.cal_jump_btn.set_available_dates([str(r.get("date_str") or "") for r in rows])

        auto_follow = was_at_bottom and (len(rows) > prev_raw_count or (not prev_sel_ids and prev_raw_count > 0))
        if (scroll_to_bottom or auto_follow) and rows:
            QTimer.singleShot(25, self.table_view.scrollToBottom)
        elif rows and (prev_sel_ids or prev_cur_id is not None):
            from PySide6.QtCore import QItemSelectionModel
            sm = self.table_view.selectionModel()
            if sm is not None:
                for r_i in range(self.table_model.rowCount()):
                    r_obj = self.table_model.row_at(r_i)
                    if not r_obj:
                        continue
                    rid = r_obj.get("id")
                    if rid in prev_sel_ids:
                        sm.select(
                            self.table_model.index(r_i, 0),
                            QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
                        )
                    if prev_cur_id is not None and rid == prev_cur_id:
                        sm.setCurrentIndex(
                            self.table_model.index(r_i, min(prev_cur_col, self.table_model.columnCount() - 1)),
                            QItemSelectionModel.SelectionFlag.NoUpdate,
                        )
            self.table_view.verticalScrollBar().setValue(prev_scroll)
        elif not scroll_to_bottom:
            self.table_view.verticalScrollBar().setValue(prev_scroll)

    def _selected_records(self) -> List[Dict[str, Any]]:
        sel = self.table_view.selectionModel()
        if not sel:
            return []
        row_indices = sorted({idx.row() for idx in sel.selectedRows()})
        return [r for r in (self.table_model.row_at(i) for i in row_indices) if r]

    def _on_cell_clicked(self, index: QModelIndex) -> None:
        rec = self.table_model.row_at(index.row())
        if not rec:
            return
        if index.column() == 1 and str(rec.get("comment") or "").strip():
            self._open_info_for(rec)
            return
        if (
            index.column() == 2
            and self._is_active_sheet_selected()
            and not bool(rec.get("is_archive"))
            and not str(rec.get("number") or "").strip()
        ):
            self._open_inline_number_editor(index, rec)

    def _open_inline_number_editor(self, index: QModelIndex, rec: Dict[str, Any]) -> None:
        if self._inline_num_popup is not None:
            self._inline_num_popup.hide()
            self._inline_num_popup.deleteLater()
            self._inline_num_popup = None

        cell_rect = self.table_view.visualRect(index)
        global_pos = self.table_view.viewport().mapToGlobal(
            QPoint(cell_rect.x(), cell_rect.bottom() + 2)
        )
        popup = InlineNumberPopup(
            initial_num=str(rec.get("number") or ""),
            grab_new_number_cb=self._pop_unique_number,
            parent=self,
        )
        popup.number_confirmed.connect(lambda new_num, orig=dict(rec): self._apply_inline_number(orig, new_num))
        self._inline_num_popup = popup
        popup.show_at(global_pos)

    def _apply_inline_number(self, original: Dict[str, Any], new_num: str) -> None:
        clean = (new_num or "").strip()
        # Re-fetch freshest local row in case 40s background sync rotated SQLite IDs while popup was open
        fresh = self.cache_db.resolve_record(
            record_id=int(original.get("id") or 0),
            file_id=str(original.get("file_id") or self.table_cfg["spreadsheet_id"]),
            sheet_name=str(original.get("sheet_name") or self.sheet_combo.currentText() or self.active_year),
            row_num=int(original.get("row_num") or 0),
        )
        base = fresh or dict(original)
        if clean == str(base.get("number") or "").strip():
            return
        if clean and not self._confirm_duplicate_number_today(
            clean,
            str(base.get("date_str") or datetime.now().strftime("%d.%m.%Y")),
            exclude_id=int(base.get("id") or 0),
        ):
            return
        updated = dict(base)
        updated["number"] = clean
        self._apply_record_edit(base, updated)

    def _confirm_duplicate_number_today(self, num: str, date_str: str, exclude_id: int = 0) -> bool:
        clean = (num or "").strip()
        if not clean:
            return True
        hits = self.cache_db.find_today_records_by_number(clean, date_str, exclude_id=exclude_id)
        buf_hits = self.cache_db.find_buffer_by_number(clean)
        if not hits and not buf_hits:
            return True
        lines = []
        for h in hits[:4]:
            org_h = FL_DISPLAY if is_individual_client(str(h.get("org") or "")) else str(h.get("org") or "—")
            lines.append(f"• {h.get('file_name') or 'Журнал'}: {org_h} — {h.get('cartridge') or '—'} ({h.get('work') or '—'})")
        for b in buf_hits[:2]:
            lines.append(f"• Буфер «В работе»: {b.get('org') or '—'} — {b.get('cartridge') or '—'} ({b.get('work') or '—'})")
        ans = QMessageBox.warning(
            self,
            "Повторный номер за сегодня",
            f"Картридж с номером № {clean} уже записан сегодня ({date_str}):\n\n"
            + "\n".join(lines)
            + "\n\nВсё равно сохранить с этим номером?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return ans == QMessageBox.StandardButton.Yes

    def _insert_empty_row_below_selected(self) -> None:
        if not self._is_active_sheet_selected():
            return
        recs = self._selected_records()
        if not recs:
            return
        anchor = recs[-1]
        sheet = self.sheet_combo.currentText() or self.active_year
        anchor_rn = int(anchor.get("row_num") or 0)
        is_offline_anchor = (anchor_rn < 2) or (anchor_rn >= OFFLINE_ROW_BASE)
        insert_row_num = 0 if is_offline_anchor else (anchor_rn + 1)

        org_raw = str(anchor.get("org") or "").strip()
        org_clean = FL_DISPLAY if is_individual_client(org_raw) else org_raw
        anchor_date = normalize_date_str(str(anchor.get("date_str") or "")) or datetime.now().strftime("%d.%m.%Y")
        master = str(self.config.get("current_master", "Костя")).strip()

        record = {
            "file_id": self.table_cfg["spreadsheet_id"],
            "file_name": self.table_cfg["name"],
            "sheet_name": sheet,
            "org": org_clean,
            "org_explicit": 0,
            "cartridge": "…",
            "number": "",
            "work": "",
            "master": master,
            "date_str": anchor_date,
            "wear": 0,
            "comment": "",
            "billed": False,
            "details_json": "",
            "is_inkjet": False,
        }

        if is_offline_anchor:
            local_id = self.cache_db.insert_local_record(record, pending=True)
            self.cache_db.enqueue_op(
                op_type="add_record",
                file_id=self.table_cfg["spreadsheet_id"],
                file_name=self.table_cfg["name"],
                sheet_name=sheet,
                local_record_id=local_id,
                payload=record,
            )
        else:
            record["insert_row_num"] = insert_row_num
            local_id = self.cache_db.insert_local_record_at_row(record, insert_row_num, pending=True)
            self.cache_db.enqueue_op(
                op_type="insert_record_at",
                file_id=self.table_cfg["spreadsheet_id"],
                file_name=self.table_cfg["name"],
                sheet_name=sheet,
                local_record_id=local_id,
                payload=record,
            )

        rec_with_id = dict(record)
        rec_with_id["id"] = local_id
        rec_with_id["row_num"] = insert_row_num
        self._log_audit_events([rec_with_id], "Вставил пустую строку")
        self._push_undo({"action": "add", "record_id": local_id, "snapshot": dict(record)})
        self.reload_table(scroll_to_bottom=False)

        for r_i in range(self.table_model.rowCount()):
            r_obj = self.table_model.row_at(r_i)
            if r_obj and int(r_obj.get("id") or 0) == local_id:
                self.table_view.selectRow(r_i)
                self.table_view.scrollTo(self.table_model.index(r_i, 0))
                break

        self.data_changed.emit()
        self.request_flush_queue.emit()
        self.status_message.emit(
            f"Пустая строка вставлена в клиента «{org_clean}» ({anchor_date}) — дважды кликните по ней для редактирования"
        )

    def _on_row_double_click(self, index: QModelIndex) -> None:
        rec = self.table_model.row_at(index.row())
        if not rec:
            return
        is_empty_slot = (
            str(rec.get("cartridge") or "").strip() == "…"
            and not str(rec.get("work") or "").strip()
        )
        if is_empty_slot and self._is_active_sheet_selected():
            self._open_info_for(rec, start_in_edit=True)
            return
        if index.column() == 0 and self._is_active_sheet_selected():
            org = str(rec.get("org") or "").strip()
            if org:
                disp = FL_DISPLAY if is_individual_client(org) else org
                self.client_box.setText(disp)
                self._client_explicitly_chosen = False
                self.cart_box.setFocus()
                self.status_message.emit(f"Клиент «{disp}» подставлен в шапку — продолжайте ввод картриджей")
                return
        self._open_info_for(rec)

    def _open_selected_info(self) -> None:
        recs = self._selected_records()
        if not recs:
            QMessageBox.information(self, "Инфо", "Выберите строку в таблице.")
            return
        self._open_info_for(recs[0])

    def _log_audit_events(self, records: List[Dict[str, Any]], action: str, details: str = "") -> None:
        if not records:
            return
        prof = self.config.get_user_profile()
        sheet = self.sheet_combo.currentText() or self.active_year
        file_id = self.table_cfg["spreadsheet_id"]
        created_events: List[Dict[str, Any]] = []
        for rec in records:
            ev = self.cache_db.add_audit_event(
                file_id=str(rec.get("file_id") or file_id),
                sheet_name=str(rec.get("sheet_name") or sheet),
                row_num=int(rec.get("row_num") or 0),
                record_key=make_audit_record_key(rec),
                local_record_id=int(rec.get("id") or 0),
                action=action,
                user_name=prof["user_name"],
                user_avatar=prof["user_avatar"],
                details=details,
            )
            created_events.append(ev)

        main_tbl = self.config.get_main_table() or self.table_cfg
        if created_events and main_tbl:
            self.cache_db.enqueue_op(
                op_type="add_audit",
                file_id=main_tbl["spreadsheet_id"],
                file_name=main_tbl["name"],
                sheet_name="_История",
                local_record_id=0,
                payload={"events": created_events},
            )

    def _open_info_for(self, rec: Dict[str, Any], start_in_edit: bool = False) -> None:
        fresh = self.cache_db.resolve_record(
            record_id=int(rec.get("id") or 0),
            file_id=str(rec.get("file_id") or self.table_cfg["spreadsheet_id"]),
            sheet_name=str(rec.get("sheet_name") or self.sheet_combo.currentText() or self.active_year),
            row_num=int(rec.get("row_num") or 0),
        )
        target_rec = fresh or dict(rec)
        can_edit = self._is_active_sheet_selected() and not bool(target_rec.get("is_archive"))
        audit_events = self.cache_db.get_audit_for_record(target_rec, limit=8)
        dlg = InfoDialog(
            target_rec,
            self.config,
            can_edit=can_edit,
            audit_events=audit_events,
            cache_db=self.cache_db,
            parent=self,
            start_in_edit=start_in_edit,
        )
        dlg.show_history_requested.connect(self.request_global_history.emit)
        dlg.record_edited.connect(lambda upd, orig=dict(target_rec): self._apply_record_edit(orig, upd))
        dlg.delete_requested.connect(lambda target: self._delete_records([target]))
        dlg.exec()

    def _find_batch_records_for_edit(self, rec_id: int, row_num: int) -> List[Dict[str, Any]]:
        """Finds all consecutive records in the same visual client party as (rec_id, row_num)."""
        match_row_idx = -1
        for i in range(self.table_model.rowCount()):
            r = self.table_model.row_at(i)
            if not r:
                continue
            if (rec_id > 0 and int(r.get("id") or 0) == rec_id) or (
                row_num >= 2 and int(r.get("row_num") or 0) == row_num
            ):
                match_row_idx = i
                break
        if match_row_idx < 0:
            return []
        batch_indices = self.table_model.client_batch_row_indices(match_row_idx)
        return [r for r in (self.table_model.row_at(i) for i in batch_indices) if r and not bool(r.get("is_archive"))]

    def _apply_record_edit(self, original: Dict[str, Any], updated: Dict[str, Any], push_undo: bool = True) -> None:
        rec_id = int(updated.get("id") or original.get("id") or 0)
        file_id = str(updated.get("file_id") or original.get("file_id") or self.table_cfg["spreadsheet_id"])
        sheet_name = str(updated.get("sheet_name") or original.get("sheet_name") or self.active_year)
        row_num = int(updated.get("row_num") or original.get("row_num") or 0)
        if rec_id <= 0 and row_num < 2:
            return

        # If client changed on a row inside a multi-cartridge party (2+ rows), offer 1-click whole-party rename!
        orig_org = str(original.get("org") or "").strip()
        new_org = str(updated.get("org") or "").strip()
        if push_undo and new_org and _norm_org_key(orig_org) != _norm_org_key(new_org):
            batch_recs = self._find_batch_records_for_edit(rec_id, row_num)
            if len(batch_recs) >= 2:
                old_disp = FL_DISPLAY if is_individual_client(orig_org) else orig_org
                new_disp = FL_DISPLAY if is_individual_client(new_org) else new_org
                box = QMessageBox(self)
                box.setWindowTitle("Смена клиента в партии")
                box.setIcon(getattr(getattr(QMessageBox, "Icon", QMessageBox), "Question"))
                box.setText(
                    f"В этой партии {len(batch_recs)} шт. («{old_disp}»).\n"
                    f"Изменить клиента на «{new_disp}» для всей партии целиком или только для выбранной строки?"
                )
                btn_all = box.addButton(f"Для всей партии ({len(batch_recs)} шт.)", QMessageBox.ButtonRole.AcceptRole)
                btn_one = box.addButton("Только эту строку", QMessageBox.ButtonRole.ActionRole)
                box.setDefaultButton(btn_all)
                box.exec()
                if box.clickedButton() is btn_all:
                    undo_items: List[Dict[str, Any]] = []
                    edited_for_audit: List[Dict[str, Any]] = []
                    # Process strictly top-to-bottom so Google neighbor protection hands off cleanly between rows!
                    for b_idx, b_rec in enumerate(batch_recs):
                        b_fresh = self.cache_db.resolve_record(
                            record_id=int(b_rec.get("id") or 0),
                            file_id=str(b_rec.get("file_id") or file_id),
                            sheet_name=str(b_rec.get("sheet_name") or sheet_name),
                            row_num=int(b_rec.get("row_num") or 0),
                        )
                        b_orig = b_fresh or dict(b_rec)
                        b_id = int(b_orig.get("id") or 0)
                        b_rn = int(b_orig.get("row_num") or 0)
                        is_edited_row = (b_id > 0 and b_id == rec_id) or (b_rn >= 2 and b_rn == row_num)
                        b_upd = dict(updated) if is_edited_row else dict(b_orig)
                        b_upd["id"] = b_id
                        b_upd["file_id"] = str(b_orig.get("file_id") or file_id)
                        b_upd["sheet_name"] = str(b_orig.get("sheet_name") or sheet_name)
                        b_upd["row_num"] = b_rn
                        b_upd["org"] = new_org
                        # First row of the renamed party writes client explicitly; rows 2..N stay in the same party!
                        b_upd["org_explicit"] = 1 if b_idx == 0 else 0
                        self._apply_record_edit(b_orig, b_upd, push_undo=False)
                        undo_items.append({"record_id": int(b_upd.get("id") or b_id), "previous": dict(b_orig)})
                        edited_for_audit.append(dict(b_upd))
                    self._log_audit_events(edited_for_audit, "Изменил клиента партии", details=f"→ {new_disp}")
                    self._push_undo({"action": "multi_edit", "items": undo_items})
                    self.reload_table(scroll_to_bottom=False)
                    self.data_changed.emit()
                    self.request_flush_queue.emit()
                    self.status_message.emit(
                        f"Клиент изменён на «{new_disp}» для всей партии ({len(batch_recs)} шт.) (отмена — Ctrl+Z)"
                    )
                    return
                elif box.clickedButton() is not btn_one:
                    return

        updated["file_id"] = file_id
        updated["sheet_name"] = sheet_name
        updated["row_num"] = row_num
        was_pending = bool(original.get("pending"))
        updated["pending"] = True
        actual_id = self.cache_db.update_record_local(rec_id, updated)
        if actual_id > 0:
            updated["id"] = actual_id
            rec_id = actual_id

        if not (was_pending and self.cache_db.update_pending_add_payload(rec_id, updated)):
            edit_payload = dict(updated)
            edit_payload["expected"] = _make_record_fingerprint(original)
            self.cache_db.enqueue_op(
                op_type="edit_record",
                file_id=file_id,
                file_name=self.table_cfg["name"],
                sheet_name=sheet_name,
                local_record_id=rec_id,
                payload=edit_payload,
            )

        if push_undo:
            diff_parts = []
            if str(original.get("number") or "") != str(updated.get("number") or ""):
                diff_parts.append(f"№ {updated.get('number') or '—'}")
            if str(original.get("work") or "") != str(updated.get("work") or ""):
                diff_parts.append("работа")
            if str(original.get("comment") or "") != str(updated.get("comment") or ""):
                diff_parts.append("комментарий")
            if int(original.get("wear") or 0) != int(updated.get("wear") or 0):
                diff_parts.append("износ")
            if int(original.get("org_explicit", -1)) != int(updated.get("org_explicit", -1)):
                diff_parts.append("новая партия" if int(updated.get("org_explicit", -1)) == 1 else "объединил партию")
            self._log_audit_events([updated], "Изменил запись", details=", ".join(diff_parts))
            self._push_undo({"action": "edit", "record_id": rec_id, "previous": original})
            self.reload_table(scroll_to_bottom=False)
            self.data_changed.emit()
            self.request_flush_queue.emit()

    def _push_undo(self, entry: Dict[str, Any]) -> None:
        self._undo_stack.append(entry)
        if len(self._undo_stack) > 25:
            self._undo_stack.pop(0)

    def _delete_records(self, recs: List[Dict[str, Any]]) -> None:
        if not self._is_active_sheet_selected() or not recs:
            return
        deleted_snapshots = []
        for rec in sorted(recs, key=lambda r: int(r.get("row_num") or 0), reverse=True):
            rec_id = int(rec.get("id") or 0)
            if rec_id <= 0:
                continue
            snap = self.cache_db.delete_local_record(rec_id)
            if snap:
                deleted_snapshots.append(snap)
                self.cache_db.remove_pending_ops_for_record(rec_id)
                if not snap.get("_was_offline_only"):
                    row_num = int(snap.get("row_num") or 0)
                    if 2 <= row_num < OFFLINE_ROW_BASE:
                        self.cache_db.enqueue_op(
                            op_type="delete_record",
                            file_id=self.table_cfg["spreadsheet_id"],
                            file_name=self.table_cfg["name"],
                            sheet_name=str(snap.get("sheet_name") or self.active_year),
                            local_record_id=rec_id,
                            payload={"row_num": row_num, "expected": snap.get("_cloud_expected") or _make_record_fingerprint(snap)},
                        )

        if deleted_snapshots:
            self._push_undo({"action": "delete", "snapshots": list(reversed(deleted_snapshots))})
            self.reload_table(scroll_to_bottom=False)
            self.data_changed.emit()
            self.request_flush_queue.emit()
            self.status_message.emit("Запись удалена (отмена — Ctrl+Z)")

    def _undo_last_action(self) -> None:
        if not self._is_active_sheet_selected() or not self._undo_stack:
            return

        entry = self._undo_stack.pop()
        act = entry.get("action")

        if act == "add":
            rec_id = int(entry.get("record_id") or 0)
            cur = self.cache_db.delete_local_record(rec_id, skip_trash=True)
            if cur:
                self.cache_db.remove_pending_ops_for_record(rec_id)
                if not cur.get("_was_offline_only") and 2 <= int(cur.get("row_num") or 0) < OFFLINE_ROW_BASE:
                    self.cache_db.enqueue_op(
                        op_type="delete_record",
                        file_id=self.table_cfg["spreadsheet_id"],
                        file_name=self.table_cfg["name"],
                        sheet_name=str(cur.get("sheet_name") or self.active_year),
                        local_record_id=rec_id,
                        payload={"row_num": int(cur["row_num"]), "expected": cur.get("_cloud_expected") or _make_record_fingerprint(cur)},
                    )
        elif act == "delete":
            for snap in entry.get("snapshots") or []:
                restored = {k: v for k, v in snap.items() if not str(k).startswith("_")}
                restored["row_num"] = 0
                new_id = self.cache_db.insert_local_record(restored, pending=True)
                self.cache_db.enqueue_op(
                    op_type="add_record",
                    file_id=self.table_cfg["spreadsheet_id"],
                    file_name=self.table_cfg["name"],
                    sheet_name=self.active_year,
                    local_record_id=new_id,
                    payload=restored,
                )
        elif act == "edit":
            rec_id = int(entry.get("record_id") or 0)
            prev = dict(entry.get("previous") or {})
            if rec_id > 0 and prev:
                cur_live = self.cache_db.get_record_by_id(rec_id)
                was_pending = bool(cur_live and cur_live.get("pending"))
                prev["pending"] = True
                self.cache_db.update_record_local(rec_id, prev)
                if not (was_pending and self.cache_db.update_pending_add_payload(rec_id, prev)):
                    undo_pl = dict(prev)
                    if cur_live:
                        undo_pl["row_num"] = int(cur_live.get("row_num") or prev.get("row_num") or 0)
                        undo_pl["expected"] = _make_record_fingerprint(cur_live)
                    self.cache_db.enqueue_op(
                        op_type="edit_record",
                        file_id=self.table_cfg["spreadsheet_id"],
                        file_name=self.table_cfg["name"],
                        sheet_name=str(prev.get("sheet_name") or self.active_year),
                        local_record_id=rec_id,
                        payload=undo_pl,
                    )
        elif act == "multi_edit":
            for item in entry.get("items") or []:
                rec_id = int(item.get("record_id") or 0)
                prev = dict(item.get("previous") or {})
                if rec_id > 0 and prev:
                    cur_live = self.cache_db.get_record_by_id(rec_id)
                    was_pending = bool(cur_live and cur_live.get("pending"))
                    prev["pending"] = True
                    self.cache_db.update_record_local(rec_id, prev)
                    if not (was_pending and self.cache_db.update_pending_add_payload(rec_id, prev)):
                        undo_pl = dict(prev)
                        if cur_live:
                            undo_pl["row_num"] = int(cur_live.get("row_num") or prev.get("row_num") or 0)
                            undo_pl["expected"] = _make_record_fingerprint(cur_live)
                        self.cache_db.enqueue_op(
                            op_type="edit_record",
                            file_id=self.table_cfg["spreadsheet_id"],
                            file_name=self.table_cfg["name"],
                            sheet_name=str(prev.get("sheet_name") or self.active_year),
                            local_record_id=rec_id,
                            payload=undo_pl,
                        )
        elif act == "bill":
            prev_states = entry.get("previous") or []
            for billed_val in (True, False):
                ids = [int(x["id"]) for x in prev_states if bool(x["billed"]) is billed_val]
                rnums = [
                    int(x["row_num"])
                    for x in prev_states
                    if bool(x["billed"]) is billed_val and 2 <= int(x["row_num"]) < OFFLINE_ROW_BASE
                ]
                if ids:
                    self.cache_db.set_records_billed_local(ids, billed_val)
                    self.cache_db.enqueue_op(
                        op_type="set_billed",
                        file_id=self.table_cfg["spreadsheet_id"],
                        file_name=self.table_cfg["name"],
                        sheet_name=self.active_year,
                        local_record_id=0,
                        payload={"billed": billed_val, "record_ids": ids, "row_nums": rnums},
                    )

        self.reload_table(scroll_to_bottom=False)
        self.data_changed.emit()
        self.request_flush_queue.emit()
        self.status_message.emit("Последнее действие отменено (Ctrl+Z)")

    def _copy_selected_rows(self) -> None:
        recs = self._selected_records()
        if not recs:
            return
        self._clipboard_records = [dict(r) for r in recs]
        lines = []
        for r in recs:
            org = FL_DISPLAY if is_individual_client(str(r.get("org") or "")) else str(r.get("org") or "")
            lines.append(
                "\t".join(
                    [
                        org,
                        str(r.get("cartridge") or ""),
                        str(r.get("number") or ""),
                        str(r.get("work") or ""),
                        str(r.get("master") or ""),
                        str(r.get("date_str") or ""),
                    ]
                )
            )
        QApplication.clipboard().setText("\n".join(lines))
        self.status_message.emit(f"Скопировано строк: {len(recs)} (Ctrl+V — вставить с пустым №)")

    def _insert_cloned_records(self, source_records: List[Dict[str, Any]], label_hint: str) -> None:
        if not self._is_active_sheet_selected() or not source_records:
            return
        today = datetime.now().strftime("%d.%m.%Y")
        master = str(self.config.get("current_master", "Костя")).strip()
        active_client_raw = self.client_box.text().strip()

        for src in source_records:
            org_val = active_client_raw or str(src.get("org") or "")
            org_clean = FL_DISPLAY if is_individual_client(org_val) else org_val
            org_exp = self._compute_org_explicit_for_new_row(org_clean, today, force_continue_batch=True)
            rec = {
                "file_id": self.table_cfg["spreadsheet_id"],
                "file_name": self.table_cfg["name"],
                "sheet_name": self.active_year,
                "org": org_clean,
                "org_explicit": org_exp,
                "cartridge": src.get("cartridge", ""),
                "number": "",
                "work": src.get("work", ""),
                "master": master,
                "date_str": today,
                "wear": int(src.get("wear") or 0),
                "comment": src.get("comment", ""),
                "billed": False,
                "details_json": src.get("details_json", ""),
                "is_inkjet": bool(src.get("is_inkjet")),
            }
            new_id = self.cache_db.insert_local_record(rec, pending=True)
            self.cache_db.append_recovery_journal("cartridge", rec, action="clone")
            self.cache_db.enqueue_op(
                op_type="add_record",
                file_id=self.table_cfg["spreadsheet_id"],
                file_name=self.table_cfg["name"],
                sheet_name=self.active_year,
                local_record_id=new_id,
                payload=rec,
            )
            self._push_undo({"action": "add", "record_id": new_id, "snapshot": rec})

        self._client_explicitly_chosen = False
        self.reload_table(scroll_to_bottom=True)
        self.data_changed.emit()
        self.request_flush_queue.emit()

        last_idx = self.table_model.rowCount() - 1
        if last_idx >= 0:
            self.table_view.selectRow(last_idx)
            self.status_message.emit(label_hint)

    def _paste_copied_rows(self) -> None:
        self._insert_cloned_records(
            self._clipboard_records,
            "Вставлено с пустым № — кликните по ячейке «№», чтобы ввести вручную или выдать новый",
        )

    def _ctrl_d_fill_down(self) -> None:
        """
        Excel-style Ctrl+D:
        - If 1 row selected (or none -> uses last row): inserts a duplicate row below with empty № (like copy-paste!)
        - If 2+ rows selected: fills cartridge/work/wear/comment/details from the top selected row down into all rows below!
        """
        if not self._is_active_sheet_selected():
            return
        recs = self._selected_records()
        if not recs:
            last_row = self.table_model.last_data_row()
            if not last_row:
                return
            recs = [last_row]

        if len(recs) == 1:
            self._insert_cloned_records(
                recs,
                "Заполнено вниз (Ctrl+D) с пустым № — кликните по ячейке «№» для ввода или «+ Новый №»",
            )
            return

        # 2+ rows selected -> fill down from top selected row into all lower selected rows
        src = recs[0]
        undo_items = []
        for target in recs[1:]:
            orig = dict(target)
            upd = dict(target)
            upd["cartridge"] = src.get("cartridge", "")
            upd["work"] = src.get("work", "")
            upd["wear"] = int(src.get("wear") or 0)
            upd["comment"] = src.get("comment", "")
            upd["details_json"] = src.get("details_json", "")
            upd["is_inkjet"] = bool(src.get("is_inkjet"))
            self._apply_record_edit(orig, upd, push_undo=False)
            undo_items.append({"record_id": int(orig["id"]), "previous": orig})

        if undo_items:
            self._push_undo({"action": "multi_edit", "items": undo_items})
            self.reload_table(scroll_to_bottom=False)
            self.data_changed.emit()
            self.request_flush_queue.emit()
            self.status_message.emit(f"Ctrl+D: заполнено вниз ({len(undo_items)} строк)")

    def _duplicate_to_form(self) -> None:
        """Ctrl+P: populates the entry bar from the selected row with empty № and focuses Number field."""
        if not self._is_active_sheet_selected():
            return
        recs = self._selected_records()
        if not recs:
            return
        rec = recs[-1]

        org = str(rec.get("org") or "")
        self.client_box.setText(FL_DISPLAY if is_individual_client(org) else org)
        self._client_explicitly_chosen = False
        self.cart_box.setText(str(rec.get("cartridge") or ""))

        details = {}
        if rec.get("details_json"):
            try:
                details = json.loads(rec["details_json"])
            except Exception:
                details = {}

        work_low = str(rec.get("work") or "").lower()
        is_ink = details.get("type") == "inkjet" or bool(rec.get("is_inkjet"))
        self._set_cart_type_ui(is_ink, is_new_model=False)

        parts_low = {p.lower() for p in (details.get("parts") or [])}
        flags_low = {f.lower() for f in (details.get("flags") or [])}

        if not is_ink:
            self.chk_laser_refill.setChecked(bool(details.get("refill")) or ("заправка" in work_low))
            if details.get("toner"):
                idx = self.toner_combo.findText(str(details["toner"]))
                if idx >= 0:
                    self.toner_combo.setCurrentIndex(idx)
            self.chk_laser_chip.setChecked(
                bool(details.get("chip")) or ("чип" in parts_low) or ("чип" in work_low)
            )
            matched_parts = [
                p
                for p in (self.config.get("repair_parts") or [])
                if p.lower() != "чип" and ((p.lower() in parts_low) or (p.lower() in work_low))
            ]
            self.repair_btn.set_selected_parts(matched_parts)
            self.chk_flag_full.setChecked("полный" in flags_low or "полный" in work_low)
            self.chk_flag_new.setChecked("новый" in flags_low or "новый" in work_low)
            self.chk_flag_writeoff.setChecked("списать" in flags_low or "списать" in work_low)
            self.laser_extra_edit.setText(str(details.get("extra") or ""))
        else:
            self.chk_ink_refill.setChecked(bool(details.get("refill")) or ("заправка" in work_low))
            if str(details.get("ink_type") or "").lower() == "оригинал" or "оригинал" in work_low:
                self.rb_ink_orig.setChecked(True)
            else:
                self.rb_ink_compat.setChecked(True)
            if details.get("ink_ml"):
                self.chk_ink_ml.setChecked(True)
                self.ink_ml_spin.setValue(int(details["ink_ml"]))
            else:
                self.chk_ink_ml.setChecked(False)
            matched_ink = [
                p
                for p in (self.config.get("inkjet_parts") or [])
                if (p.lower() in parts_low) or (p.lower() in work_low)
            ]
            self.inkjet_works_btn.set_selected_parts(matched_ink)
            self.chk_ink_new.setChecked("новый" in flags_low or "новый" in work_low)
            self.chk_ink_writeoff.setChecked("списать" in flags_low or "списать" in work_low)
            self.ink_extra_edit.setText(str(details.get("extra") or ""))

        self.wear_selector.set_value(int(rec.get("wear") or 0), list(details.get("recommended_parts") or []))
        self.comment_edit.setText(str(rec.get("comment") or ""))

        self._duplicate_mode = True
        self.num_edit.clear()
        if not is_ink:
            self.num_edit.setFocus()
            self.status_message.emit("Подставлено в форму (Ctrl+P): введите № или «+ Новый №», затем Enter")
        else:
            self.btn_submit.setFocus()

    def _mark_selected_billed(self, billed: bool) -> None:
        if not self._is_active_sheet_selected():
            return
        sel = self.table_view.selectionModel()
        if not sel:
            return
        selected_indices = sorted({idx.row() for idx in sel.selectedRows()})
        if not selected_indices:
            QMessageBox.information(self, "Счёт", "Выделите одну или несколько строк в таблице.")
            return

        # Automatically expand to cover every cartridge in the selected client batch(es) down to the next client!
        expanded_rows = set()
        for r_idx in selected_indices:
            for batch_r in self.table_model.client_batch_row_indices(r_idx):
                expanded_rows.add(batch_r)
        recs = [r for r in (self.table_model.row_at(i) for i in sorted(expanded_rows)) if r]
        if not recs:
            return
        sheet = self.sheet_combo.currentText() or self.active_year
        prev_states = [
            {"id": int(r["id"]), "row_num": int(r.get("row_num") or 0), "billed": bool(r.get("billed"))}
            for r in recs
            if r.get("id")
        ]
        rec_ids = [x["id"] for x in prev_states]
        row_nums = [int(r["row_num"]) for r in recs if 2 <= int(r.get("row_num") or 0) < OFFLINE_ROW_BASE and not r.get("pending")]

        row_fps = {
            str(int(r["row_num"])): _make_record_fingerprint(r)
            for r in recs
            if 2 <= int(r.get("row_num") or 0) < OFFLINE_ROW_BASE and not r.get("pending")
        }
        self.cache_db.set_records_billed_local(rec_ids, billed)
        self.cache_db.enqueue_op(
            op_type="set_billed",
            file_id=self.table_cfg["spreadsheet_id"],
            file_name=self.table_cfg["name"],
            sheet_name=sheet,
            local_record_id=0,
            payload={"billed": billed, "record_ids": rec_ids, "row_nums": row_nums, "row_fingerprints": row_fps},
        )
        self._log_audit_events(recs, "Выставил счёт" if billed else "Снял счёт")
        self._push_undo({"action": "bill", "previous": prev_states})
        self.reload_table(scroll_to_bottom=False)
        self.data_changed.emit()
        self.request_flush_queue.emit()

    def _open_print_dialog(self) -> None:
        rows = self._selected_records()
        if not rows:
            rows = self.table_model.all_rows()
        if not rows:
            QMessageBox.information(self, "Печать", "Нет строк для печати.")
            return
        dlg = PrintPreviewDialog(rows, price_items=self.cache_db.get_price_items(), parent=self)
        dlg.exec()
