import json
import os
import shutil
import subprocess
import sys
import uuid
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QPoint, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.cache_db import CacheDB, is_individual_client
from app.config import AppConfig
from app.paths import get_typo_order_dir
from app.typo_data import (
    TYPO_CATEGORIES,
    TYPO_DEADLINE_PRESETS,
    TYPO_STATUS_LABELS,
    TYPO_STATUS_STYLE,
    calc_order_total,
    format_file_size,
    format_order_works_summary,
    format_rub,
    inspect_typo_file,
    is_order_deadline_unconfirmed,
    normalize_typo_status,
    parse_json_list,
    sanitize_typo_filename,
)
from app.widgets import FL_DISPLAY, FlowLayout, LiveSearchBox

_PRIMARY_BTN_QSS = (
    "QPushButton { background-color: #198744; border: 1px solid #145A32; border-radius: 6px; "
    "color: #FFFFFF; font-weight: 700; padding: 0px 14px; }"
    "QPushButton:hover { background-color: #145A32; }"
    "QPushButton:pressed { background-color: #0E4325; }"
    "QPushButton:disabled { background-color: #A9DFBF; border-color: #82E0AA; color: #FFFFFF; }"
)
_BLUE_BTN_QSS = (
    "QPushButton { background-color: #EBF5FB; border: 1px solid #85C1E9; border-radius: 6px; "
    "color: #1B4F72; font-weight: 600; padding: 0px 12px; }"
    "QPushButton:hover { background-color: #D6EAF8; }"
)
_SECONDARY_BTN_QSS = (
    "QPushButton { background-color: #FFFFFF; border: 1px solid #C8D6CE; border-radius: 6px; "
    "color: #2C3E50; font-weight: 600; padding: 0px 10px; }"
    "QPushButton:hover { background-color: #F2F7F4; border-color: #95B8A2; }"
)


def _open_local_path(path_str: str) -> None:
    p = Path(path_str)
    if not p.exists():
        return
    if sys.platform.startswith("win"):
        try:
            os.startfile(str(p))
            return
        except Exception:
            pass
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))


def _reveal_local_path(path_str: str) -> None:
    p = Path(path_str)
    if not p.exists():
        return
    if sys.platform.startswith("win"):
        try:
            subprocess.Popen(["explorer", "/select,", str(p)])
            return
        except Exception:
            pass
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.parent if p.is_file() else p)))


def _resolve_order_folder(order: Optional[Dict[str, Any]], fallback_uid: str = "", create: bool = True) -> Path:
    if isinstance(order, dict) and order:
        ouid = str(order.get("order_uid") or fallback_uid or "order")
        onum = int(order.get("order_num") or 0)
        for f in parse_json_list(order.get("files_json")):
            lp = str(f.get("local_path") or "").strip()
            if lp and Path(lp).is_file():
                par = Path(lp).parent
                if not par.name.startswith("_черновик_"):
                    return par
        return get_typo_order_dir(
            ouid,
            order_num=onum,
            client=str(order.get("client") or ""),
            phone=str(order.get("phone") or ""),
            created_at=str(order.get("created_at") or ""),
            create=create,
        )
    return get_typo_order_dir(fallback_uid or "order", create=create)


def _copy_file_into_order_dir(
    src_path: str,
    order_uid: str,
    dest_dir: Optional[Path] = None,
) -> Optional[Tuple[Path, str, int]]:
    src = Path(src_path)
    if not src.exists() or not src.is_file():
        return None
    target_dir = dest_dir if dest_dir is not None else get_typo_order_dir(order_uid)
    target_dir.mkdir(parents=True, exist_ok=True)
    clean_name = sanitize_typo_filename(src.name)
    if src.parent.resolve() == target_dir.resolve():
        return src, src.name, int(src.stat().st_size)

    target = target_dir / clean_name
    if target.exists():
        stem = target.stem
        suf = target.suffix
        target = target_dir / f"{stem}_{uuid.uuid4().hex[:5]}{suf}"
    shutil.copy2(src, target)
    return target, clean_name, int(target.stat().st_size)


def _relocate_draft_files_to_final_dir(
    files: List[Dict[str, Any]],
    final_dir: Path,
) -> List[Dict[str, Any]]:
    final_dir.mkdir(parents=True, exist_ok=True)
    dirs_to_cleanup: Set[Path] = set()
    updated: List[Dict[str, Any]] = []
    for f in files:
        fc = dict(f)
        lp = str(fc.get("local_path") or "").strip()
        if lp:
            src = Path(lp)
            if src.is_file():
                try:
                    if src.parent.resolve() != final_dir.resolve() and src.parent.name.startswith("_черновик_"):
                        dest = final_dir / src.name
                        if dest.exists():
                            dest = final_dir / f"{src.stem}_{uuid.uuid4().hex[:5]}{src.suffix}"
                        old_parent = src.parent
                        shutil.move(str(src), str(dest))
                        fc["local_path"] = str(dest)
                        dirs_to_cleanup.add(old_parent)
                except Exception:
                    pass
        updated.append(fc)

    for d in dirs_to_cleanup:
        try:
            if d.is_dir() and not any(d.iterdir()):
                d.rmdir()
        except Exception:
            pass
    return updated


class _TypoServiceEditDialog(QDialog):
    """Add / edit a single service in the Typography services catalog."""

    def __init__(self, item: Optional[Dict[str, Any]], categories: List[str], parent=None):
        super().__init__(parent)
        self.orig_item = dict(item) if item else None
        self.setWindowTitle("Редактировать услугу" if item else "Новая услуга типографии")
        self.setMinimumWidth(460)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)

        cats_pool = list(categories)
        for c in TYPO_CATEGORIES:
            if c not in cats_pool:
                cats_pool.append(c)

        self.cat_edit = LiveSearchBox(placeholder="Например: Фотопечать, Печать документов...")
        self.cat_edit.set_items(cats_pool, keep_text=False)
        self.cat_edit.setText(str((item or {}).get("category") or cats_pool[0]))

        self.name_edit = QLineEdit(str((item or {}).get("name") or ""))
        self.name_edit.setFixedHeight(28)
        self.name_edit.setPlaceholderText("Например: Фото 10×15 глянцевая")

        self.unit_edit = QLineEdit(str((item or {}).get("unit") or "шт"))
        self.unit_edit.setFixedHeight(28)
        self.unit_edit.setMaximumWidth(120)
        self.unit_edit.setPlaceholderText("шт / стр. / лист")

        self.price_spin = QSpinBox()
        self.price_spin.setRange(0, 500000)
        self.price_spin.setSingleStep(5)
        self.price_spin.setSuffix(" ₽")
        self.price_spin.setFixedSize(130, 28)
        self.price_spin.setValue(int((item or {}).get("price") or 0))

        form.addRow("Категория:", self.cat_edit)
        form.addRow("Название услуги:", self.name_edit)
        form.addRow("Ед. измерения:", self.unit_edit)
        form.addRow("Цена за единицу:", self.price_spin)
        root.addLayout(form)

        btns = QHBoxLayout()
        btns.addStretch()
        b_cancel = QPushButton("Отмена")
        b_cancel.setFixedHeight(28)
        b_cancel.clicked.connect(self.reject)
        b_ok = QPushButton("Сохранить")
        b_ok.setStyleSheet(_PRIMARY_BTN_QSS)
        b_ok.setFixedHeight(28)
        b_ok.clicked.connect(self._validate)
        btns.addWidget(b_cancel)
        btns.addWidget(b_ok)
        root.addLayout(btns)

    def _validate(self) -> None:
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Проверка", "Укажите название услуги.")
            return
        self.accept()

    def build_service(self) -> Dict[str, Any]:
        return {
            "id": int((self.orig_item or {}).get("id") or 0),
            "category": self.cat_edit.text().strip() or "Печать документов",
            "name": self.name_edit.text().strip(),
            "unit": self.unit_edit.text().strip() or "шт",
            "price": int(self.price_spin.value()),
        }


class TypoServiceCatalogDialog(QDialog):
    """Editable catalog of Typography services (add / edit / delete)."""

    services_modified = Signal()

    def __init__(self, cache_db: CacheDB, parent=None):
        super().__init__(parent)
        self.cache_db = cache_db
        self.modified = False
        self._rows: List[Dict[str, Any]] = []

        self.setWindowTitle("Справочник услуг типографии")
        self.resize(720, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(6)
        self.search_edit = QLineEdit()
        self.search_edit.setFixedHeight(28)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setPlaceholderText("Поиск услуги или категории...")
        self.search_edit.textChanged.connect(self._reload)

        btn_add = QPushButton("+ Добавить услугу")
        btn_add.setStyleSheet(_PRIMARY_BTN_QSS)
        btn_add.setFixedHeight(28)
        btn_add.clicked.connect(self._add_service)

        btn_edit = QPushButton("Изменить")
        btn_edit.setFixedHeight(28)
        btn_edit.clicked.connect(self._edit_selected)

        btn_del = QPushButton("Удалить")
        btn_del.setFixedHeight(28)
        btn_del.setStyleSheet(
            "QPushButton { background: #FDEDEC; color: #922B21; border: 1px solid #F5B7B1; border-radius: 5px; padding: 0px 10px; }"
            "QPushButton:hover { background: #FADBD8; }"
        )
        btn_del.clicked.connect(self._delete_selected)

        top.addWidget(self.search_edit, 1)
        top.addWidget(btn_add)
        top.addWidget(btn_edit)
        top.addWidget(btn_del)
        root.addLayout(top)

        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["Категория", "Услуга", "Ед.", "Цена"])
        self.tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.doubleClicked.connect(self._edit_selected)

        hdr = self.tbl.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.tbl, 1)

        bot = QHBoxLayout()
        self.cnt_lbl = QLabel("")
        self.cnt_lbl.setStyleSheet("color: #566573; font-size: 9pt;")
        btn_close = QPushButton("Закрыть")
        btn_close.setFixedHeight(28)
        btn_close.clicked.connect(self.accept)
        bot.addWidget(self.cnt_lbl)
        bot.addStretch()
        bot.addWidget(btn_close)
        root.addLayout(bot)

        self._reload()

    def _reload(self) -> None:
        self._rows = self.cache_db.get_typo_services(query=self.search_edit.text().strip())
        self.tbl.setRowCount(len(self._rows))
        for r, item in enumerate(self._rows):
            self.tbl.setItem(r, 0, QTableWidgetItem(str(item.get("category") or "")))
            self.tbl.setItem(r, 1, QTableWidgetItem(str(item.get("name") or "")))
            u_it = QTableWidgetItem(str(item.get("unit") or "шт"))
            u_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl.setItem(r, 2, u_it)
            p_it = QTableWidgetItem(format_rub(int(item.get("price") or 0)))
            p_it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tbl.setItem(r, 3, p_it)
        self.cnt_lbl.setText(f"Услуг в справочнике: {len(self._rows)}")

    def _selected_service(self) -> Optional[Dict[str, Any]]:
        row = self.tbl.currentRow()
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def _add_service(self) -> None:
        cats = self.cache_db.get_typo_service_categories()
        dlg = _TypoServiceEditDialog(None, cats, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.cache_db.upsert_typo_service(dlg.build_service())
            self.modified = True
            self.services_modified.emit()
            self._reload()

    def _edit_selected(self) -> None:
        item = self._selected_service()
        if not item:
            return
        cats = self.cache_db.get_typo_service_categories()
        dlg = _TypoServiceEditDialog(item, cats, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.cache_db.upsert_typo_service(dlg.build_service())
            self.modified = True
            self.services_modified.emit()
            self._reload()

    def _delete_selected(self) -> None:
        item = self._selected_service()
        if not item:
            return
        ans = QMessageBox.question(
            self,
            "Удалить услугу",
            f"Удалить «{item.get('name', '')}» из справочника?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.cache_db.delete_typo_service(int(item.get("id") or 0))
            self.modified = True
            self.services_modified.emit()
            self._reload()


class TypoServicePickerDialog(QDialog):
    """Fast searchable multi-select service picker for adding works to an order."""

    def __init__(self, cache_db: CacheDB, parent=None):
        super().__init__(parent)
        self.cache_db = cache_db
        self._active_cat = "Все"
        self._selected: List[Dict[str, Any]] = []
        self._rows: List[Dict[str, Any]] = []

        self.setWindowTitle("Выбрать услуги из справочника")
        self.resize(680, 490)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        self.search_edit = QLineEdit()
        self.search_edit.setFixedHeight(30)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setPlaceholderText("Поиск услуги (например: 10×15, А3, ламинирование, визитки)...")
        self.search_edit.textChanged.connect(self._reload_table)
        root.addWidget(self.search_edit)

        cat_row = QHBoxLayout()
        cat_row.setSpacing(5)
        self.cat_grp = QButtonGroup(self)
        self.cat_grp.setExclusive(True)
        cats = ["Все"] + self.cache_db.get_typo_service_categories()
        for c in cats:
            b = QPushButton(c)
            b.setCheckable(True)
            b.setFixedHeight(26)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                """
                QPushButton {
                    background: #FFFFFF; border: 1px solid #C8D6CE; border-radius: 9px;
                    padding: 0px 10px; font-size: 8.8pt; font-weight: 600; color: #34495E;
                }
                QPushButton:hover:!checked { background: #EEF8F1; }
                QPushButton:checked { background: #198744; border-color: #198744; color: #FFFFFF; }
                """
            )
            if c == "Все":
                b.setChecked(True)
            b.clicked.connect(lambda _=False, cat=c: self._pick_cat(cat))
            self.cat_grp.addButton(b)
            cat_row.addWidget(b)
        cat_row.addStretch()
        root.addLayout(cat_row)

        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["Категория", "Услуга", "Ед.", "Цена"])
        self.tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.doubleClicked.connect(self._accept_selected)

        hdr = self.tbl.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.tbl, 1)

        bot = QHBoxLayout()
        qty_lbl = QLabel("Количество:")
        self.qty_spin = QSpinBox()
        self.qty_spin.setRange(1, 99999)
        self.qty_spin.setValue(1)
        self.qty_spin.setFixedSize(85, 28)

        bot.addWidget(qty_lbl)
        bot.addWidget(self.qty_spin)
        bot.addStretch()

        b_cancel = QPushButton("Отмена")
        b_cancel.setFixedHeight(28)
        b_cancel.clicked.connect(self.reject)
        b_add = QPushButton("Добавить выбранные")
        b_add.setStyleSheet(_PRIMARY_BTN_QSS)
        b_add.setFixedHeight(28)
        b_add.clicked.connect(self._accept_selected)
        bot.addWidget(b_cancel)
        bot.addWidget(b_add)
        root.addLayout(bot)

        self._reload_table()

    def _pick_cat(self, cat: str) -> None:
        self._active_cat = cat
        self._reload_table()

    def _reload_table(self) -> None:
        self._rows = self.cache_db.get_typo_services(
            category=self._active_cat,
            query=self.search_edit.text().strip(),
        )
        self.tbl.setRowCount(len(self._rows))
        for r, it in enumerate(self._rows):
            self.tbl.setItem(r, 0, QTableWidgetItem(str(it.get("category") or "")))
            self.tbl.setItem(r, 1, QTableWidgetItem(str(it.get("name") or "")))
            u_it = QTableWidgetItem(str(it.get("unit") or "шт"))
            u_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl.setItem(r, 2, u_it)
            p_it = QTableWidgetItem(format_rub(int(it.get("price") or 0)))
            p_it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.tbl.setItem(r, 3, p_it)
        if self._rows:
            self.tbl.selectRow(0)

    def _accept_selected(self) -> None:
        sel_rows = sorted({idx.row() for idx in self.tbl.selectionModel().selectedRows()})
        if not sel_rows:
            return
        qty = int(self.qty_spin.value())
        out = []
        for r in sel_rows:
            if 0 <= r < len(self._rows):
                s = self._rows[r]
                out.append(
                    {
                        "item_uid": uuid.uuid4().hex[:10],
                        "name": str(s.get("name") or ""),
                        "qty": qty,
                        "unit": str(s.get("unit") or "шт"),
                        "price": int(s.get("price") or 0),
                        "done": False,
                    }
                )
        self._selected = out
        self.accept()

    def selected_items(self) -> List[Dict[str, Any]]:
        return list(self._selected)


class _DropFilesFrame(QFrame):
    """Drag-and-drop frame for attaching customer files from flash drive / folder."""

    files_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.files_dropped.emit(paths)
        event.acceptProposedAction()


class _TypoCustomDeadlineDialog(QDialog):
    """Compact dialog allowing the executor to propose/set their own ready time for a Typography order."""

    def __init__(self, order_num: int, requested: str = "", current_val: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Время готовности — Заказ №{order_num}")
        self.setMinimumWidth(420)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        req_txt = requested or "не указан"
        info = QLabel(
            f"Запрошенный срок: <b>{escape(req_txt)}</b><br>"
            f"<span style='color:#566573;font-size:8.8pt;'>Выберите готовый вариант или впишите точное время готовности:</span>"
        )
        info.setWordWrap(True)
        root.addWidget(info)

        presets_row = QHBoxLayout()
        presets_row.setSpacing(5)
        for preset in ("Через 30 мин", "Через 1 час", "Сегодня к 17:00", "Завтра к 12:00"):
            pb = QPushButton(preset)
            pb.setFixedHeight(26)
            pb.setCursor(Qt.CursorShape.PointingHandCursor)
            pb.setStyleSheet(_BLUE_BTN_QSS)
            pb.clicked.connect(lambda _=False, p=preset: self.time_edit.setText(p))
            presets_row.addWidget(pb)
        root.addLayout(presets_row)

        self.time_edit = QLineEdit(current_val or requested or "")
        self.time_edit.setFixedHeight(30)
        self.time_edit.setPlaceholderText("Например: Сегодня к 18:30 или 04.12 к 11:00...")
        self.time_edit.returnPressed.connect(self._validate)
        root.addWidget(self.time_edit)

        btns = QHBoxLayout()
        btns.addStretch(1)
        b_cancel = QPushButton("Отмена")
        b_cancel.setFixedHeight(28)
        b_cancel.clicked.connect(self.reject)
        b_ok = QPushButton("Сохранить время")
        b_ok.setStyleSheet(_PRIMARY_BTN_QSS)
        b_ok.setFixedHeight(28)
        b_ok.clicked.connect(self._validate)
        btns.addWidget(b_cancel)
        btns.addWidget(b_ok)
        root.addLayout(btns)

        self.time_edit.setFocus()
        self.time_edit.selectAll()

    def _validate(self) -> None:
        if not self.time_edit.text().strip():
            QMessageBox.warning(self, "Срок готовности", "Укажите время готовности заказа.")
            return
        self.accept()

    def deadline_text(self) -> str:
        return self.time_edit.text().strip()


class _TypoFileChip(QFrame):
    """
    Compact 1-click file chip:
    - Green tint if file is already on this PC (1 click opens immediately)
    - Blue tint if file is on colleague's PC (1 click downloads over LAN & opens)
    - Small 'x' button to remove, right-click for Open / Folder / Remove
    """

    open_requested = Signal()
    reveal_requested = Signal()
    remove_requested = Signal()

    def __init__(
        self,
        filename: str,
        size_bytes: int,
        meta_badge: str,
        has_local: bool,
        is_downloading: bool,
        owner_name: str = "",
        peer_online: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.setObjectName("TypoFileChip")
        self.setFixedHeight(32)
        self._has_local = has_local

        if is_downloading:
            bg, bd, fg = "#FEF5E7", "#F5B041", "#9A5B06"
            action_tag = "Скачивание..."
            tip = "Файл скачивается с компьютера коллеги по локальной сети..."
        elif has_local:
            bg, bd, fg = "#EAFAF1", "#82E0AA", "#145A32"
            action_tag = "↗"
            tip = "Нажмите, чтобы открыть файл (ПКМ — показать в папке)"
        else:
            bg, bd, fg = "#EBF5FB", "#85C1E9", "#1B4F72"
            action_tag = "⬇ Открыть" if peer_online else f"⬇ У {owner_name or 'коллеги'}"
            tip = "Нажмите, чтобы скачать с компьютера коллеги и сразу открыть"

        self.setStyleSheet(
            f"QFrame#TypoFileChip {{ background-color: {bg}; border: 1px solid {bd}; border-radius: 7px; }}"
            f"QFrame#TypoFileChip:hover {{ border: 1.5px solid {fg}; }}"
        )

        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 2, 4, 2)
        lay.setSpacing(4)

        short_nm = filename if len(filename) <= 30 else (filename[:20] + "..." + filename[-7:])
        meta_part = f" • {meta_badge}" if meta_badge else ""
        sz_part = f" ({format_file_size(size_bytes)}{meta_part})" if size_bytes > 0 else (f" ({meta_badge})" if meta_badge else "")

        btn_main = QPushButton(f"{short_nm}{sz_part}  {action_tag}")
        btn_main.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_main.setToolTip(tip)
        btn_main.setEnabled(not is_downloading)
        btn_main.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; color: {fg}; "
            f"font-size: 8.8pt; font-weight: 700; padding: 0px 4px; text-align: left; }}"
        )
        btn_main.clicked.connect(self.open_requested.emit)
        lay.addWidget(btn_main)

        btn_rm = QToolButton()
        btn_rm.setText("×")
        btn_rm.setFixedSize(20, 20)
        btn_rm.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_rm.setToolTip("Убрать файл из заказа")
        btn_rm.setStyleSheet(
            "QToolButton { background: transparent; color: #7F8C8D; border: none; font-size: 11pt; font-weight: 700; }"
            "QToolButton:hover { color: #C0392B; }"
        )
        btn_rm.clicked.connect(self.remove_requested.emit)
        lay.addWidget(btn_rm)

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_menu)

    def _show_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        a_open = QAction("Открыть файл", menu)
        a_open.triggered.connect(self.open_requested.emit)
        menu.addAction(a_open)
        if self._has_local:
            a_dir = QAction("Показать в папке", menu)
            a_dir.triggered.connect(self.reveal_requested.emit)
            menu.addAction(a_dir)
        menu.addSeparator()
        a_del = QAction("Убрать из заказа", menu)
        a_del.triggered.connect(self.remove_requested.emit)
        menu.addAction(a_del)
        menu.exec(self.mapToGlobal(pos))


class _TypoOrderCard(QFrame):
    """Compact clickable card in the left Typography orders queue (Win7 & Win11 safe symbols)."""

    clicked = Signal(str)

    def __init__(self, order: Dict[str, Any], selected: bool = False, my_uid: str = "", parent=None):
        super().__init__(parent)
        self.order_uid = str(order.get("order_uid") or "")
        st = normalize_typo_status(order.get("status"))
        st_cfg = TYPO_STATUS_STYLE.get(st, TYPO_STATUS_STYLE["new"])
        st_lbl = TYPO_STATUS_LABELS.get(st, "Новый")
        unconfirmed = is_order_deadline_unconfirmed(order, my_uid=my_uid)
        any_pending = (st != "done") and (str(order.get("deadline_status") or "").strip().lower() == "pending")

        items = parse_json_list(order.get("items_json"))
        files = parse_json_list(order.get("files_json"))
        total = calc_order_total(items)

        self.setObjectName("TypoOrderCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        if selected:
            self.setStyleSheet(
                "QFrame#TypoOrderCard { background-color: #E6F7EC; border: 1.5px solid #198744; border-radius: 8px; }"
            )
            accent_color = "#E74C3C" if unconfirmed else "#145A32"
        elif unconfirmed:
            self.setStyleSheet(
                "QFrame#TypoOrderCard { background-color: #FFF8EB; border: 1.5px solid #E67E22; border-radius: 8px; }"
                "QFrame#TypoOrderCard:hover { background-color: #FEF0D5; border-color: #D35400; }"
            )
            accent_color = "#E74C3C"
        else:
            self.setStyleSheet(
                "QFrame#TypoOrderCard { background-color: #FFFFFF; border: 1px solid #D5E2DA; border-radius: 8px; }"
                "QFrame#TypoOrderCard:hover { background-color: #F4FBF6; border-color: #A9DFBF; }"
            )
            accent_color = st_cfg["dot"]

        outer = QHBoxLayout(self)
        outer.setContentsMargins(6, 7, 10, 7)
        outer.setSpacing(8)

        accent_bar = QFrame()
        accent_bar.setFixedWidth(4)
        accent_bar.setStyleSheet(f"QFrame {{ background-color: {accent_color}; border: none; border-radius: 2px; }}")
        outer.addWidget(accent_bar)

        lay = QVBoxLayout()
        lay.setContentsMargins(0, 1, 0, 1)
        lay.setSpacing(3)

        r1 = QHBoxLayout()
        r1.setContentsMargins(0, 0, 0, 0)
        r1.setSpacing(5)

        num = int(order.get("order_num") or 0)
        client = str(order.get("client") or "Без клиента")
        if is_individual_client(client):
            client = FL_DISPLAY
        urg_part = ' <span style="color:#C0392B;font-weight:800;">[!]</span>' if order.get("urgent") else ""
        title_lbl = QLabel(f"<b>№{num}</b> {escape(client)}{urg_part}")
        title_lbl.setTextFormat(Qt.TextFormat.RichText)
        title_lbl.setStyleSheet("font-size: 9.6pt; color: #1C2833; background: transparent; border: none;")
        r1.addWidget(title_lbl, 1)

        if unconfirmed:
            ub = QLabel("! Новый")
            ub.setStyleSheet(
                "QLabel { background: #FDEDEC; color: #C0392B; border: 1px solid #E74C3C; "
                "border-radius: 8px; padding: 1px 6px; font-size: 7.8pt; font-weight: 800; }"
            )
            r1.addWidget(ub)
        else:
            badge_txt = "Ждёт срока" if (any_pending and st != "done") else st_lbl
            badge = QLabel(badge_txt)
            badge.setStyleSheet(
                f"QLabel {{ background: {st_cfg['bg']}; color: {st_cfg['text']}; "
                f"border: 1px solid {st_cfg['border']}; border-radius: 8px; "
                f"padding: 1px 7px; font-size: 7.9pt; font-weight: 700; }}"
            )
            r1.addWidget(badge)
        lay.addLayout(r1)

        sum_lbl = QLabel(format_order_works_summary(items, max_items=2))
        sum_lbl.setWordWrap(True)
        sum_lbl.setStyleSheet("font-size: 8.5pt; color: #4D5656; background: transparent; border: none;")
        lay.addWidget(sum_lbl)

        r3 = QHBoxLayout()
        r3.setContentsMargins(0, 1, 0, 0)
        r3.setSpacing(6)

        meta_parts = []
        dl_agreed = str(order.get("deadline_agreed") or "").strip()
        dl_req = str(order.get("deadline_requested") or "").strip()
        if dl_agreed:
            meta_parts.append(f"<b>{escape(dl_agreed)}</b>")
        elif dl_req:
            meta_parts.append(escape(dl_req))
        if files:
            fcnt = len(files)
            f_word = "файл" if fcnt == 1 else ("файла" if 2 <= fcnt <= 4 else "файлов")
            meta_parts.append(f"{fcnt} {f_word}")
        if total > 0:
            meta_parts.append(f"<b>{format_rub(total)}</b>")
        meta_lbl = QLabel("  •  ".join(meta_parts) if meta_parts else "—")
        meta_lbl.setTextFormat(Qt.TextFormat.RichText)
        meta_lbl.setStyleSheet(
            f"font-size: 8.3pt; color: {'#B9770E' if unconfirmed else '#145A32'}; background: transparent; border: none;"
        )

        created_at = str(order.get("created_at") or "")
        short_time = created_at[-5:] if len(created_at) >= 5 else created_at
        tm_lbl = QLabel(short_time)
        tm_lbl.setStyleSheet("font-size: 8pt; color: #7F8C8D; background: transparent; border: none;")

        r3.addWidget(meta_lbl, 1)
        r3.addWidget(tm_lbl)
        lay.addLayout(r3)

        outer.addLayout(lay, 1)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.order_uid)
        super().mousePressEvent(event)


class TypographyTab(QWidget):
    """
    Variant 1 Minimal Split-Screen Typography Module («Типография»):
    - Left pane: Clean queue (Активные / Готовы / Все)
    - Right pane: Streamlined Order Detail (1 main action button, 1-click file chips, deadline confirm)
      OR Fast New/Edit Order form with 1-click popular service pills.
    """

    orders_changed = Signal(dict)
    services_changed = Signal()
    download_file_requested = Signal(str, str, str, str)
    status_message = Signal(str)

    def __init__(self, config: AppConfig, cache_db: CacheDB, parent=None):
        super().__init__(parent)
        self.config = config
        self.cache_db = cache_db

        self._status_filter: str = "active"
        self._selected_order_uid: str = ""
        self._editing_order_uid: str = ""
        self._draft_order_uid: str = ""
        self._draft_files: List[Dict[str, Any]] = []
        self._form_service_rows: List[Dict[str, Any]] = []
        self._online_peers: List[Dict[str, Any]] = []
        self._downloading_files: Set[Tuple[str, str]] = set()
        self._open_after_download: Set[Tuple[str, str]] = set()

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(150)
        self._search_timer.timeout.connect(self._rebuild_queue)

        self.cache_db.ensure_default_typo_services_seeded()
        self._build_ui()
        self._apply_styles()
        self.refresh_all()

    def get_order_dir_for_order(self, order: Optional[Dict[str, Any]], fallback_uid: str = "") -> Path:
        return _resolve_order_folder(order, fallback_uid=fallback_uid, create=True)

    def set_online_peers(self, peers: List[Dict[str, Any]]) -> None:
        self._online_peers = list(peers or [])
        if self.right_stack.currentIndex() == 1 and self._selected_order_uid:
            self._render_order_detail(self._selected_order_uid)

    def _peer_online_by_uid(self, uid: str) -> Optional[Dict[str, Any]]:
        for p in self._online_peers:
            if str(p.get("uid") or "") == str(uid or ""):
                return p
        return None

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(6)

        # ==================== LEFT PANE: ORDERS QUEUE ====================
        left_card = QFrame()
        left_card.setObjectName("TypoLeftCard")
        l_lay = QVBoxLayout(left_card)
        l_lay.setContentsMargins(10, 10, 10, 10)
        l_lay.setSpacing(7)

        top_btns = QHBoxLayout()
        top_btns.setSpacing(6)
        self.btn_new_order = QPushButton("+ Новый заказ")
        self.btn_new_order.setStyleSheet(_PRIMARY_BTN_QSS)
        self.btn_new_order.setFixedHeight(30)
        self.btn_new_order.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_new_order.clicked.connect(self._start_new_order)

        self.btn_catalog = QPushButton("Услуги")
        self.btn_catalog.setStyleSheet(_SECONDARY_BTN_QSS)
        self.btn_catalog.setFixedHeight(30)
        self.btn_catalog.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_catalog.setToolTip("Открыть и редактировать справочник услуг типографии")
        self.btn_catalog.clicked.connect(self._open_services_catalog)

        top_btns.addWidget(self.btn_new_order, 1)
        top_btns.addWidget(self.btn_catalog)
        l_lay.addLayout(top_btns)

        self.search_edit = QLineEdit()
        self.search_edit.setFixedHeight(28)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setPlaceholderText("Поиск: клиент, №, файл...")
        self.search_edit.textChanged.connect(lambda _: self._search_timer.start())
        l_lay.addWidget(self.search_edit)

        flt_row = QHBoxLayout()
        flt_row.setSpacing(4)
        self.flt_group = QButtonGroup(self)
        self.flt_group.setExclusive(True)
        self._flt_btns: Dict[str, QPushButton] = {}
        for code, lbl in [("active", "Активные"), ("done", "Готовы"), ("all", "Все")]:
            b = QPushButton(lbl)
            b.setCheckable(True)
            b.setProperty("typoFilter", True)
            b.setFixedHeight(26)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, c=code: self._set_status_filter(c))
            self.flt_group.addButton(b)
            self._flt_btns[code] = b
            flt_row.addWidget(b)
        self._flt_btns["active"].setChecked(True)
        l_lay.addLayout(flt_row)

        self.queue_scroll = QScrollArea()
        self.queue_scroll.setObjectName("TypoQueueScroll")
        self.queue_scroll.setWidgetResizable(True)
        self.queue_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.queue_body = QWidget()
        self.queue_body.setObjectName("TypoQueueBody")
        self.queue_lay = QVBoxLayout(self.queue_body)
        self.queue_lay.setContentsMargins(0, 2, 2, 4)
        self.queue_lay.setSpacing(6)
        self.queue_lay.addStretch(1)
        self.queue_scroll.setWidget(self.queue_body)
        l_lay.addWidget(self.queue_scroll, 1)

        # ==================== RIGHT PANE: DETAIL CARD / QUICK FORM ====================
        right_card = QFrame()
        right_card.setObjectName("TypoRightCard")
        r_lay = QVBoxLayout(right_card)
        r_lay.setContentsMargins(0, 0, 0, 0)
        r_lay.setSpacing(0)

        self.right_stack = QStackedWidget()
        self.right_stack.addWidget(self._build_empty_page())
        self.right_stack.addWidget(self._build_detail_page())
        self.right_stack.addWidget(self._build_form_page())
        r_lay.addWidget(self.right_stack, 1)

        self.splitter.addWidget(left_card)
        self.splitter.addWidget(right_card)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([335, 845])
        root.addWidget(self.splitter, 1)

    def _build_empty_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("TypoEmptyBody")
        lay = QVBoxLayout(page)
        lay.addStretch(1)
        lbl = QLabel("<b>Очередь типографии</b><br><br>Выберите заказ слева или создайте новый заказ.")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet("color: #566573; font-size: 10.5pt; background: transparent;")
        btn = QPushButton("+ Создать новый заказ")
        btn.setStyleSheet(_PRIMARY_BTN_QSS)
        btn.setFixedHeight(32)
        btn.setFixedWidth(210)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(self._start_new_order)
        lay.addWidget(lbl)
        lay.addSpacing(10)
        lay.addWidget(btn, 0, Qt.AlignmentFlag.AlignCenter)
        lay.addStretch(1)
        return page

    def _build_detail_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setObjectName("TypoDetailScroll")

        body = QWidget()
        body.setObjectName("TypoDetailBody")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(12)

        # ---- Single Clean Header Row (Заказ №N + СРОЧНО + Клиент/Принял + ⋯ menu) ----
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        self.det_title_lbl = QLabel("Заказ №1")
        self.det_title_lbl.setStyleSheet("font-size: 14.5pt; font-weight: 800; color: #145A32; background: transparent;")

        self.det_urgent_lbl = QLabel("СРОЧНО")
        self.det_urgent_lbl.setStyleSheet(
            "QLabel { background: #FDEDEC; color: #C0392B; border: 1px solid #F5B7B1; "
            "border-radius: 8px; padding: 2px 8px; font-size: 8.2pt; font-weight: 800; }"
        )
        self.det_urgent_lbl.setVisible(False)

        self.det_meta_lbl = QLabel("")
        self.det_meta_lbl.setWordWrap(True)
        self.det_meta_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.det_meta_lbl.setStyleSheet("font-size: 9.4pt; color: #4D5656; background: transparent;")

        self.det_more_btn = QToolButton()
        self.det_more_btn.setText("⋯")
        self.det_more_btn.setFixedSize(30, 28)
        self.det_more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.det_more_btn.setToolTip("Дополнительно: изменить, папка, история, удалить")
        self.det_more_btn.setStyleSheet(
            "QToolButton { background: #F4F7F5; color: #2C3E50; border: 1px solid #C8D6CE; "
            "border-radius: 6px; font-size: 13pt; font-weight: 700; }"
            "QToolButton:hover { background: #E6F0EA; }"
        )
        self.det_more_btn.clicked.connect(self._show_detail_more_menu)

        hdr.addWidget(self.det_title_lbl)
        hdr.addWidget(self.det_urgent_lbl)
        hdr.addWidget(self.det_meta_lbl, 1)
        hdr.addWidget(self.det_more_btn)
        lay.addLayout(hdr)

        # ---- Deadline Confirmation Strip (Actionable when pending, compact 1-line once confirmed) ----
        self.det_deadline_frame = QFrame()
        self.det_deadline_frame.setObjectName("TypoDeadlineCard")
        dl_lay = QHBoxLayout(self.det_deadline_frame)
        dl_lay.setContentsMargins(12, 8, 12, 8)
        dl_lay.setSpacing(8)

        self.det_deadline_lbl = QLabel("")
        self.det_deadline_lbl.setWordWrap(True)
        self.det_deadline_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.det_deadline_lbl.setStyleSheet("font-size: 9.4pt; background: transparent; border: none;")

        self.btn_dl_accept = QPushButton("✓ Принять срок")
        self.btn_dl_accept.setStyleSheet(_PRIMARY_BTN_QSS)
        self.btn_dl_accept.setFixedHeight(28)
        self.btn_dl_accept.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_dl_accept.clicked.connect(self._accept_order_deadline)

        self.btn_dl_custom = QPushButton("Указать своё время")
        self.btn_dl_custom.setStyleSheet(_BLUE_BTN_QSS)
        self.btn_dl_custom.setFixedHeight(28)
        self.btn_dl_custom.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_dl_custom.clicked.connect(self._set_custom_order_deadline)

        dl_lay.addWidget(self.det_deadline_lbl, 1)
        dl_lay.addWidget(self.btn_dl_accept)
        dl_lay.addWidget(self.btn_dl_custom)
        self.det_deadline_frame.setVisible(False)
        lay.addWidget(self.det_deadline_frame)

        # ---- Files Strip (Drag & Drop + 1-click clickable file chips) ----
        self.det_files_card = _DropFilesFrame()
        self.det_files_card.setObjectName("TypoFilesStrip")
        self.det_files_card.files_dropped.connect(self._attach_files_to_current_order)
        fc_lay = QVBoxLayout(self.det_files_card)
        fc_lay.setContentsMargins(0, 2, 0, 2)
        fc_lay.setSpacing(6)

        f_hdr = QHBoxLayout()
        f_hdr.setSpacing(6)
        self.det_files_title = QLabel("<b>ФАЙЛЫ</b> <span style='color:#7F8C8D;font-weight:400;'>(1 клик = открыть)</span>")
        self.det_files_title.setTextFormat(Qt.TextFormat.RichText)
        self.det_files_title.setStyleSheet("font-size: 8.8pt; color: #566573; background: transparent;")

        self.btn_det_download_all = QPushButton("⬇ Скачать все")
        self.btn_det_download_all.setStyleSheet(_BLUE_BTN_QSS)
        self.btn_det_download_all.setFixedHeight(25)
        self.btn_det_download_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_det_download_all.clicked.connect(self._download_all_missing_files)

        self.btn_det_add_files = QPushButton("+ Файл")
        self.btn_det_add_files.setStyleSheet(_SECONDARY_BTN_QSS)
        self.btn_det_add_files.setFixedHeight(25)
        self.btn_det_add_files.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_det_add_files.clicked.connect(self._pick_files_for_current_order)

        self.btn_det_open_folder = QPushButton("Папка")
        self.btn_det_open_folder.setStyleSheet(_SECONDARY_BTN_QSS)
        self.btn_det_open_folder.setFixedHeight(25)
        self.btn_det_open_folder.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_det_open_folder.clicked.connect(self._open_current_order_folder)

        f_hdr.addWidget(self.det_files_title)
        f_hdr.addStretch(1)
        f_hdr.addWidget(self.btn_det_download_all)
        f_hdr.addWidget(self.btn_det_add_files)
        f_hdr.addWidget(self.btn_det_open_folder)
        fc_lay.addLayout(f_hdr)

        self.det_files_host = QWidget()
        self.det_files_host.setObjectName("TypoFilesFlowHost")
        self.det_files_flow = FlowLayout(self.det_files_host, margin=0, h_spacing=6, v_spacing=6)
        fc_lay.addWidget(self.det_files_host)
        lay.addWidget(self.det_files_card)

        # ---- Works Checklist (flat clean rows, no heavy nested cards) ----
        w_hdr = QHBoxLayout()
        w_hdr.setSpacing(8)
        self.det_works_title = QLabel("<b>РАБОТЫ</b>")
        self.det_works_title.setStyleSheet("font-size: 8.8pt; color: #566573; background: transparent;")
        self.det_works_progress = QLabel("")
        self.det_works_progress.setStyleSheet("font-size: 8.5pt; color: #7F8C8D; background: transparent;")

        btn_add_work = QPushButton("+ Работа")
        btn_add_work.setStyleSheet(
            "QPushButton { background: #F4FBF6; color: #145A32; border: 1px solid #82E0AA; "
            "border-radius: 6px; padding: 0px 10px; font-weight: 600; }"
            "QPushButton:hover { background: #E6F7EC; }"
        )
        btn_add_work.setFixedHeight(25)
        btn_add_work.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_add_work.clicked.connect(self._add_work_to_current_order)

        w_hdr.addWidget(self.det_works_title)
        w_hdr.addWidget(self.det_works_progress)
        w_hdr.addStretch(1)
        w_hdr.addWidget(btn_add_work)
        lay.addLayout(w_hdr)

        self.det_works_list_lay = QVBoxLayout()
        self.det_works_list_lay.setContentsMargins(0, 0, 0, 0)
        self.det_works_list_lay.setSpacing(5)
        lay.addLayout(self.det_works_list_lay)

        # ---- Comment Box (only visible when non-empty) ----
        self.det_comment_frame = QFrame()
        self.det_comment_frame.setStyleSheet(
            "QFrame { background: #FEF9E7; border: 1px solid #F5B041; border-radius: 7px; }"
        )
        cm_lay = QHBoxLayout(self.det_comment_frame)
        cm_lay.setContentsMargins(10, 7, 10, 7)
        self.det_comment_lbl = QLabel("")
        self.det_comment_lbl.setWordWrap(True)
        self.det_comment_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.det_comment_lbl.setStyleSheet("color: #7E3507; font-size: 9.2pt; background: transparent; border: none;")
        cm_lay.addWidget(self.det_comment_lbl)
        self.det_comment_frame.setVisible(False)
        lay.addWidget(self.det_comment_frame)

        # ---- Single Bottom Action Bar (Total + ONE main action button) ----
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet("QFrame { color: #E5ECE8; background: #E5ECE8; max-height: 1px; border: none; }")
        lay.addWidget(sep)

        foot = QHBoxLayout()
        foot.setSpacing(10)
        self.det_total_lbl = QLabel("Итого: 0 ₽")
        self.det_total_lbl.setStyleSheet("font-size: 13pt; font-weight: 800; color: #145A32; background: transparent;")

        self.det_primary_action_btn = QPushButton("✓ Заказ готов")
        self.det_primary_action_btn.setStyleSheet(_PRIMARY_BTN_QSS)
        self.det_primary_action_btn.setFixedHeight(34)
        self.det_primary_action_btn.setMinimumWidth(175)
        self.det_primary_action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.det_primary_action_btn.clicked.connect(self._on_primary_action_clicked)

        foot.addWidget(self.det_total_lbl)
        foot.addStretch(1)
        foot.addWidget(self.det_primary_action_btn)
        lay.addLayout(foot)

        lay.addStretch(1)
        scroll.setWidget(body)
        return scroll

    def _build_form_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setObjectName("TypoFormScroll")

        body = QWidget()
        body.setObjectName("TypoFormBody")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(10)

        self.form_title_lbl = QLabel("Новый заказ")
        self.form_title_lbl.setStyleSheet("font-size: 13.5pt; font-weight: 800; color: #145A32; background: transparent;")
        lay.addWidget(self.form_title_lbl)

        # Row 1: Client + Phone + Urgent
        c_row = QHBoxLayout()
        c_row.setSpacing(8)
        self.form_client_box = LiveSearchBox(
            placeholder="Клиент (фирма или Физ. лицо)...",
            pinned_items=[FL_DISPLAY],
            select_all_on_focus=True,
            open_on_empty_click=True,
        )
        self.form_phone_edit = QLineEdit()
        self.form_phone_edit.setFixedHeight(28)
        self.form_phone_edit.setFixedWidth(155)
        self.form_phone_edit.setPlaceholderText("Телефон (необяз.)")

        self.form_urgent_chk = QCheckBox("Срочно")
        self.form_urgent_chk.setStyleSheet("font-weight: 700; color: #C0392B;")

        c_row.addWidget(QLabel("<b>Клиент:</b>"))
        c_row.addWidget(self.form_client_box, 1)
        c_row.addWidget(self.form_phone_edit)
        c_row.addWidget(self.form_urgent_chk)
        lay.addLayout(c_row)

        # Row 2: Deadline + quick chips
        dl_row = QHBoxLayout()
        dl_row.setSpacing(5)
        self.form_deadline_edit = QLineEdit()
        self.form_deadline_edit.setFixedHeight(28)
        self.form_deadline_edit.setPlaceholderText("Срок (напр.: Сегодня к 17:00)...")
        dl_row.addWidget(QLabel("<b>Срок:</b>"))
        dl_row.addWidget(self.form_deadline_edit, 1)
        for preset in TYPO_DEADLINE_PRESETS:
            pb = QPushButton(preset)
            pb.setFixedHeight(26)
            pb.setCursor(Qt.CursorShape.PointingHandCursor)
            pb.setStyleSheet(
                "QPushButton { background: #F4F7F5; color: #2C3E50; border: 1px solid #C8D6CE; "
                "border-radius: 8px; padding: 0px 8px; font-size: 8.2pt; font-weight: 600; }"
                "QPushButton:hover { background: #E6F7EC; border-color: #198744; color: #145A32; }"
            )
            pb.clicked.connect(lambda _=False, p=preset: self.form_deadline_edit.setText(p))
            dl_row.addWidget(pb)
        lay.addLayout(dl_row)

        # Row 3: Compact Drag & Drop Files Zone
        self.form_drop_zone = _DropFilesFrame()
        self.form_drop_zone.setObjectName("TypoDropZone")
        self.form_drop_zone.setStyleSheet(
            "QFrame#TypoDropZone { background: #F6FBF8; border: 1.5px dashed #82C99B; border-radius: 8px; }"
        )
        self.form_drop_zone.files_dropped.connect(self._add_draft_files)
        dz_lay = QVBoxLayout(self.form_drop_zone)
        dz_lay.setContentsMargins(10, 8, 10, 8)
        dz_lay.setSpacing(6)

        dz_top = QHBoxLayout()
        dz_hint = QLabel("<b>Файлы:</b> перетащите сюда с флешки / папки или выберите")
        dz_hint.setStyleSheet("color: #2C3E50; font-size: 9pt; background: transparent;")
        btn_pick_f = QPushButton("+ Выбрать файлы...")
        btn_pick_f.setStyleSheet(_SECONDARY_BTN_QSS)
        btn_pick_f.setFixedHeight(26)
        btn_pick_f.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pick_f.clicked.connect(self._pick_draft_files)
        dz_top.addWidget(dz_hint, 1)
        dz_top.addWidget(btn_pick_f)
        dz_lay.addLayout(dz_top)

        self.form_files_host = QWidget()
        self.form_files_host.setObjectName("TypoDraftFilesHost")
        self.form_files_flow = FlowLayout(self.form_files_host, margin=0, h_spacing=6, v_spacing=5)
        dz_lay.addWidget(self.form_files_host)
        lay.addWidget(self.form_drop_zone)

        # Row 4: Quick 1-click Popular Services Pills + Works List
        quick_hdr = QHBoxLayout()
        quick_hdr.setSpacing(6)
        quick_hdr.addWidget(QLabel("<b>Услуги (1 клик — добавить):</b>"))
        quick_hdr.addStretch(1)
        btn_pick_svc = QPushButton("+ Весь справочник")
        btn_pick_svc.setStyleSheet(
            "QPushButton { background: #EAFAF1; color: #145A32; border: 1px solid #82E0AA; "
            "border-radius: 6px; padding: 0px 10px; font-weight: 600; }"
            "QPushButton:hover { background: #D4EFDF; }"
        )
        btn_pick_svc.setFixedHeight(26)
        btn_pick_svc.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_pick_svc.clicked.connect(self._pick_services_for_form)

        btn_custom_svc = QPushButton("+ Своя")
        btn_custom_svc.setStyleSheet(_SECONDARY_BTN_QSS)
        btn_custom_svc.setFixedHeight(26)
        btn_custom_svc.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_custom_svc.clicked.connect(
            lambda: self._append_form_service_row({"name": "", "qty": 1, "unit": "шт", "price": 0, "done": False})
        )
        quick_hdr.addWidget(btn_pick_svc)
        quick_hdr.addWidget(btn_custom_svc)
        lay.addLayout(quick_hdr)

        self.quick_svcs_host = QWidget()
        self.quick_svcs_host.setObjectName("TypoQuickSvcsHost")
        self.quick_svcs_flow = FlowLayout(self.quick_svcs_host, margin=0, h_spacing=6, v_spacing=5)
        lay.addWidget(self.quick_svcs_host)

        self.form_works_lay = QVBoxLayout()
        self.form_works_lay.setContentsMargins(0, 0, 0, 0)
        self.form_works_lay.setSpacing(5)
        lay.addLayout(self.form_works_lay)

        # Row 5: Comment
        cm_row = QHBoxLayout()
        cm_row.addWidget(QLabel("<b>Комментарий:</b>"))
        self.form_comment_edit = QLineEdit()
        self.form_comment_edit.setFixedHeight(28)
        self.form_comment_edit.setPlaceholderText("Бумага, без полей, обрезать край, позвонить по готовности...")
        cm_row.addWidget(self.form_comment_edit, 1)
        lay.addLayout(cm_row)

        # Row 6: Total + Cancel + Primary Save (ALWAYS vivid green on Win7 & Win11!)
        bot = QHBoxLayout()
        bot.setSpacing(8)
        self.form_total_lbl = QLabel("Итого: 0 ₽")
        self.form_total_lbl.setStyleSheet("font-size: 12pt; font-weight: 800; color: #145A32; background: transparent;")

        btn_cancel = QPushButton("Отмена")
        btn_cancel.setStyleSheet(_SECONDARY_BTN_QSS)
        btn_cancel.setFixedHeight(32)
        btn_cancel.setMinimumWidth(90)
        btn_cancel.clicked.connect(self._cancel_form)

        self.btn_form_save = QPushButton("+ Добавить в очередь")
        self.btn_form_save.setStyleSheet(_PRIMARY_BTN_QSS)
        self.btn_form_save.setFixedHeight(32)
        self.btn_form_save.setMinimumWidth(180)
        self.btn_form_save.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_form_save.clicked.connect(self._save_form_order)

        bot.addWidget(self.form_total_lbl)
        bot.addStretch(1)
        bot.addWidget(btn_cancel)
        bot.addWidget(self.btn_form_save)
        lay.addLayout(bot)

        lay.addStretch(1)
        scroll.setWidget(body)
        return scroll

    def _apply_styles(self) -> None:
        self.setStyleSheet(
            """
            TypographyTab {
                background-color: #F0F4F2;
            }
            QFrame#TypoLeftCard, QFrame#TypoRightCard {
                background-color: #FFFFFF;
                border: 1px solid #C8D8CE;
                border-radius: 10px;
            }
            QScrollArea#TypoQueueScroll, QWidget#TypoQueueBody {
                background-color: transparent;
            }
            QScrollArea#TypoDetailScroll, QWidget#TypoDetailBody,
            QScrollArea#TypoFormScroll, QWidget#TypoFormBody,
            QWidget#TypoEmptyBody {
                background-color: #FFFFFF;
                border-radius: 10px;
            }
            QWidget#TypoFilesFlowHost, QWidget#TypoDraftFilesHost, QWidget#TypoQuickSvcsHost {
                background-color: transparent;
            }
            QPushButton[typoFilter="true"] {
                background-color: #F4F7F5;
                border: 1px solid #D0DDD5;
                border-radius: 9px;
                padding: 0px 8px;
                font-size: 8.4pt;
                font-weight: 600;
                color: #34495E;
            }
            QPushButton[typoFilter="true"]:hover:!checked {
                background-color: #E6F7EC;
            }
            QPushButton[typoFilter="true"]:checked {
                background-color: #198744;
                border-color: #198744;
                color: #FFFFFF;
            }
            """
        )

    @staticmethod
    def _clear_layout_widgets(layout) -> None:
        while layout.count():
            it = layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    # ==================== REFRESH & QUEUE ====================
    def refresh_all(self) -> None:
        self.form_client_box.set_items(self.cache_db.get_all_orgs(by_frequency=True), keep_text=True)
        self._update_filter_counts()
        self._rebuild_queue()
        if self.right_stack.currentIndex() != 2:
            if self._selected_order_uid:
                o = self.cache_db.get_typo_order(self._selected_order_uid)
                if o and not o.get("deleted"):
                    self._render_order_detail(self._selected_order_uid)
                    return
            orders = self._query_filtered_orders()
            if not orders and self._status_filter == "active":
                # If no active orders exist, fall back gently to showing the latest order if any
                all_orders = self.cache_db.get_typo_orders(status="", query=self.search_edit.text().strip())
                if all_orders:
                    self._status_filter = "all"
                    self._flt_btns["all"].setChecked(True)
                    self._rebuild_queue()
                    orders = all_orders
            if orders:
                self._selected_order_uid = str(orders[0]["order_uid"])
                self._rebuild_queue()
                self._render_order_detail(self._selected_order_uid)
            else:
                self._selected_order_uid = ""
                self.right_stack.setCurrentIndex(0)

    def _query_filtered_orders(self) -> List[Dict[str, Any]]:
        st = "" if self._status_filter == "all" else self._status_filter
        return self.cache_db.get_typo_orders(
            status=st,
            query=self.search_edit.text().strip(),
        )

    def _update_filter_counts(self) -> None:
        counts = self.cache_db.get_typo_status_counts()
        active_cnt = int(counts.get("new", 0)) + int(counts.get("in_progress", 0))
        labels = [
            ("active", "Активные", active_cnt),
            ("done", "Готовы", int(counts.get("done", 0))),
            ("all", "Все", int(counts.get("all", 0))),
        ]
        for code, lbl, cnt in labels:
            btn = self._flt_btns.get(code)
            if btn is not None:
                btn.setText(f"{lbl} ({cnt})" if cnt > 0 else lbl)

    def _set_status_filter(self, code: str) -> None:
        self._status_filter = code
        self._rebuild_queue()

    def _rebuild_queue(self) -> None:
        while self.queue_lay.count() > 1:
            it = self.queue_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        orders = self._query_filtered_orders()
        if not orders:
            empty_txt = "Активных заказов нет" if self._status_filter == "active" else "Заказов пока нет"
            empty = QLabel(empty_txt)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet("color: #7F8C8D; padding: 28px 8px; font-size: 9pt; background: transparent;")
            self.queue_lay.insertWidget(0, empty)
            return

        my_uid = str(self.config.get_user_id() or "")
        for idx, o in enumerate(orders):
            uid = str(o.get("order_uid") or "")
            card = _TypoOrderCard(o, selected=(uid == self._selected_order_uid), my_uid=my_uid)
            card.clicked.connect(self._select_order)
            self.queue_lay.insertWidget(idx, card)

    def _select_order(self, order_uid: str) -> None:
        self._selected_order_uid = order_uid
        self._rebuild_queue()
        self._render_order_detail(order_uid)

    # ==================== ORDER DETAIL VIEW (VARIANT 1) ====================
    def _render_order_detail(self, order_uid: str) -> None:
        order = self.cache_db.get_typo_order(order_uid)
        if not order or order.get("deleted"):
            self.right_stack.setCurrentIndex(0)
            return

        self.right_stack.setCurrentIndex(1)
        num = int(order.get("order_num") or 0)
        st = normalize_typo_status(order.get("status"))

        self.det_title_lbl.setText(f"Заказ №{num}")
        self.det_urgent_lbl.setVisible(bool(order.get("urgent")))

        client = str(order.get("client") or "—")
        if is_individual_client(client):
            client = FL_DISPLAY
        phone = str(order.get("phone") or "").strip()
        c_name = str(order.get("created_by_name") or "Сотрудник")
        c_at = str(order.get("created_at") or "")
        short_at = c_at[-5:] if len(c_at) >= 5 else c_at

        meta_bits = [f"<b>{escape(client)}</b>"]
        if phone:
            meta_bits.append(f"тел. {escape(phone)}")
        meta_bits.append(f"Принял: {escape(c_name)} ({escape(short_at)})")
        self.det_meta_lbl.setText("  •  ".join(meta_bits))

        # Deadline banner
        dl_st = str(order.get("deadline_status") or "").strip().lower()
        dl_req = str(order.get("deadline_requested") or "").strip()
        dl_agr = str(order.get("deadline_agreed") or "").strip()
        dl_by = str(order.get("deadline_by") or "").strip()

        if dl_st == "pending" and st != "done":
            req_show = escape(dl_req) if dl_req else "как готово"
            self.det_deadline_frame.setStyleSheet(
                "QFrame#TypoDeadlineCard { background: #FFF5E6; border: 1.5px solid #E67E22; border-radius: 8px; }"
            )
            self.det_deadline_lbl.setText(
                f"<b style='color:#C0392B;'>Подтвердите срок:</b> <b>{req_show}</b>"
            )
            btn_acc_lbl = f"✓ Принять ({dl_req})" if (dl_req and len(dl_req) <= 18) else "✓ Принять срок"
            self.btn_dl_accept.setText(btn_acc_lbl)
            self.btn_dl_accept.setVisible(True)
            self.btn_dl_custom.setText("Указать своё время")
            self.btn_dl_custom.setVisible(True)
            self.det_deadline_frame.setVisible(True)
        elif dl_st in ("accepted", "custom"):
            by_part = f" ({escape(dl_by)})" if dl_by else ""
            if dl_st == "accepted":
                self.det_deadline_frame.setStyleSheet(
                    "QFrame#TypoDeadlineCard { background: #EAFAF1; border: 1px solid #A9DFBF; border-radius: 7px; }"
                )
                self.det_deadline_lbl.setText(
                    f"<b style='color:#145A32;'>✓ Срок согласован:</b> <b>{escape(dl_agr or dl_req or 'Согласовано')}</b>"
                    f"<span style='color:#566573;'>{by_part}</span>"
                )
            else:
                self.det_deadline_frame.setStyleSheet(
                    "QFrame#TypoDeadlineCard { background: #EBF5FB; border: 1px solid #AED6F1; border-radius: 7px; }"
                )
                self.det_deadline_lbl.setText(
                    f"<b style='color:#1B4F72;'>Время готовности:</b> <b>{escape(dl_agr)}</b>"
                    f"<span style='color:#566573;'>{by_part}</span>"
                )
            self.btn_dl_accept.setVisible(False)
            self.btn_dl_custom.setText("Изменить")
            self.btn_dl_custom.setVisible(st != "done")
            self.det_deadline_frame.setVisible(True)
        elif dl_req:
            self.det_deadline_frame.setStyleSheet(
                "QFrame#TypoDeadlineCard { background: #F5FAF7; border: 1px solid #D1E7D8; border-radius: 7px; }"
            )
            self.det_deadline_lbl.setText(f"<b>Срок:</b> {escape(dl_req)}")
            self.btn_dl_accept.setVisible(False)
            self.btn_dl_custom.setText("Изменить")
            self.btn_dl_custom.setVisible(st != "done")
            self.det_deadline_frame.setVisible(True)
        else:
            self.det_deadline_frame.setVisible(False)

        # Render clickable file chips
        self._clear_layout_widgets(self.det_files_flow)
        files = parse_json_list(order.get("files_json"))
        self.det_files_title.setText(
            f"<b>ФАЙЛЫ ({len(files)})</b> <span style='color:#7F8C8D;font-weight:400;'>(1 клик = открыть)</span>"
            if files
            else "<b>ФАЙЛЫ</b> <span style='color:#7F8C8D;font-weight:400;'>(перетащите сюда или нажмите «+ Файл»)</span>"
        )
        missing_remote = 0
        for f in files:
            fuid = str(f.get("file_uid") or "")
            fname = str(f.get("name") or "file")
            fsize = int(f.get("size") or 0)
            owner_uid = str(f.get("owner_uid") or "")
            owner_name = str(f.get("owner_name") or "коллеги")
            lpath = str(f.get("local_path") or "").strip()
            has_local = bool(lpath and Path(lpath).is_file())
            is_dl = (order_uid, fuid) in self._downloading_files
            mbadge = str(f.get("meta_badge") or "").strip()
            if not mbadge and has_local:
                mbadge = str(inspect_typo_file(lpath).get("meta_badge") or "")
            if not has_local:
                missing_remote += 1

            chip = _TypoFileChip(
                filename=fname,
                size_bytes=fsize,
                meta_badge=mbadge,
                has_local=has_local,
                is_downloading=is_dl,
                owner_name=owner_name,
                peer_online=(self._peer_online_by_uid(owner_uid) is not None),
            )
            if has_local:
                chip.open_requested.connect(lambda p=lpath: _open_local_path(p))
                chip.reveal_requested.connect(lambda p=lpath: _reveal_local_path(p))
            else:
                chip.open_requested.connect(
                    lambda ou=order_uid, fu=fuid, fn=fname, ow=owner_uid: self._request_file_download(ou, fu, fn, ow, open_after=True)
                )
            chip.remove_requested.connect(lambda fu=fuid: self._remove_file_from_current_order(fu))
            self.det_files_flow.addWidget(chip)

        self.btn_det_download_all.setVisible(missing_remote > 1)
        self.det_files_host.setVisible(bool(files))

        # Render streamlined Works Checklist
        self._clear_layout_widgets(self.det_works_list_lay)
        items = parse_json_list(order.get("items_json"))
        done_cnt = sum(1 for x in items if x.get("done"))
        self.det_works_progress.setText(f"({done_cnt} из {len(items)})" if items else "")

        if not items:
            empty_w = QLabel("Работы не указаны — нажмите «+ Работа»")
            empty_w.setStyleSheet("color: #7F8C8D; font-size: 8.8pt; padding: 4px 2px; background: transparent;")
            self.det_works_list_lay.addWidget(empty_w)
        else:
            for idx, it in enumerate(items):
                is_done = bool(it.get("done"))
                nm = str(it.get("name") or "")
                qty = int(it.get("qty") or 1)
                unit = str(it.get("unit") or "шт")
                price = int(it.get("price") or 0)
                sub = qty * price

                row_w = QFrame()
                row_w.setStyleSheet(
                    "QFrame { background: #F2FAF5; border: 1px solid #C5E4D0; border-radius: 7px; }"
                    if is_done
                    else "QFrame { background: #FFFFFF; border: 1px solid #DCE6DF; border-radius: 7px; }"
                )
                rw_lay = QHBoxLayout(row_w)
                rw_lay.setContentsMargins(10, 6, 8, 6)
                rw_lay.setSpacing(8)

                cb = QCheckBox(nm)
                cb.setChecked(is_done)
                cb.setCursor(Qt.CursorShape.PointingHandCursor)
                if is_done:
                    cb.setStyleSheet(
                        "QCheckBox { font-size: 9.5pt; color: #5D7366; text-decoration: line-through; background: transparent; }"
                    )
                else:
                    cb.setStyleSheet("QCheckBox { font-size: 9.5pt; font-weight: 600; color: #1C2833; background: transparent; }")
                cb.toggled.connect(lambda checked, i=idx: self._toggle_work_item_done(i, checked))

                qty_sp = QSpinBox()
                qty_sp.setRange(1, 99999)
                qty_sp.setValue(max(1, qty))
                qty_sp.setSuffix(f" {unit}")
                qty_sp.setFixedHeight(25)
                qty_sp.setMinimumWidth(84)
                qty_sp.editingFinished.connect(lambda i=idx, sp=qty_sp: self._update_work_item_qty(i, sp.value()))

                p_lbl = QLabel(format_rub(sub) if sub > 0 else "—")
                p_lbl.setMinimumWidth(68)
                p_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                p_lbl.setStyleSheet(
                    f"font-size: 9.5pt; font-weight: 700; color: {'#5D7366' if is_done else '#145A32'}; background: transparent; border: none;"
                )

                b_rm_w = QToolButton()
                b_rm_w.setText("×")
                b_rm_w.setFixedSize(22, 22)
                b_rm_w.setCursor(Qt.CursorShape.PointingHandCursor)
                b_rm_w.setToolTip("Удалить работу")
                b_rm_w.setStyleSheet(
                    "QToolButton { background: transparent; color: #95A5A6; border: none; font-size: 11pt; font-weight: 700; }"
                    "QToolButton:hover { color: #C0392B; }"
                )
                b_rm_w.clicked.connect(lambda _=False, i=idx: self._remove_work_from_current_order(i))

                rw_lay.addWidget(cb, 1)
                rw_lay.addWidget(qty_sp)
                rw_lay.addWidget(p_lbl)
                rw_lay.addWidget(b_rm_w)
                self.det_works_list_lay.addWidget(row_w)

        comment = str(order.get("comment") or "").strip()
        if comment:
            self.det_comment_lbl.setText(f"<b>Комментарий:</b> {escape(comment)}")
            self.det_comment_frame.setVisible(True)
        else:
            self.det_comment_frame.setVisible(False)

        self.det_total_lbl.setText(f"Итого: {format_rub(calc_order_total(items))}")

        # Single main action button at bottom right
        if st == "done":
            self.det_primary_action_btn.setText("↺ Вернуть в работу")
            self.det_primary_action_btn.setStyleSheet(_SECONDARY_BTN_QSS)
        elif st == "new" and dl_st == "pending":
            self.det_primary_action_btn.setText("✓ Принять и в работу")
            self.det_primary_action_btn.setStyleSheet(_PRIMARY_BTN_QSS)
        elif st == "new":
            self.det_primary_action_btn.setText("Взять в работу")
            self.det_primary_action_btn.setStyleSheet(
                "QPushButton { background-color: #2E86C1; border: 1px solid #1B4F72; border-radius: 6px; "
                "color: #FFFFFF; font-weight: 700; padding: 0px 14px; }"
                "QPushButton:hover { background-color: #2471A3; }"
            )
        else:
            self.det_primary_action_btn.setText("✓ Заказ готов")
            self.det_primary_action_btn.setStyleSheet(_PRIMARY_BTN_QSS)

    def _show_detail_more_menu(self) -> None:
        if not self._selected_order_uid:
            return
        order = self.cache_db.get_typo_order(self._selected_order_uid)
        if not order:
            return
        menu = QMenu(self)
        a_edit = QAction("Изменить заказ", menu)
        a_edit.triggered.connect(self._edit_current_order)
        menu.addAction(a_edit)

        a_dir = QAction("Открыть папку заказа", menu)
        a_dir.triggered.connect(self._open_current_order_folder)
        menu.addAction(a_dir)

        a_hist = QAction("История действий...", menu)
        a_hist.triggered.connect(self._show_order_history_dialog)
        menu.addAction(a_hist)

        menu.addSeparator()
        a_del = QAction("Удалить заказ", menu)
        a_del.triggered.connect(self._delete_current_order)
        menu.addAction(a_del)

        pos = self.det_more_btn.mapToGlobal(QPoint(0, self.det_more_btn.height() + 2))
        menu.exec(pos)

    def _show_order_history_dialog(self) -> None:
        if not self._selected_order_uid:
            return
        order = self.cache_db.get_typo_order(self._selected_order_uid)
        if not order:
            return
        hist = parse_json_list(order.get("history_json"))
        if not hist:
            QMessageBox.information(self, "История заказа", "История действий по заказу пока пуста.")
            return
        lines = [f"• {h.get('ts', '')} — {h.get('text', '')} ({h.get('user', '')})" for h in hist]
        QMessageBox.information(self, f"История заказа №{order.get('order_num', '')}", "\n".join(lines))

    # ==================== ORDER DETAIL MUTATIONS ====================
    def _commit_order_update(self, order: Dict[str, Any], history_action: str = "") -> None:
        prof = self.config.get_user_profile()
        now_str = datetime.now().strftime("%d.%m.%Y %H:%M")
        order["updated_by_name"] = prof["user_name"]
        order["updated_at"] = now_str
        order["updated_ts"] = datetime.now().timestamp()

        if history_action:
            hist = parse_json_list(order.get("history_json"))
            hist.append({"ts": now_str[-5:], "user": prof["user_name"], "text": history_action})
            order["history_json"] = json.dumps(hist[-20:], ensure_ascii=False)

        saved = self.cache_db.upsert_typo_order(order, from_remote=False)

        main_tbl = self.config.get_main_table()
        if main_tbl:
            self.cache_db.replace_pending_typo_orders_sync(main_tbl["spreadsheet_id"], main_tbl["name"])

        self._update_filter_counts()
        self._rebuild_queue()
        if not saved.get("deleted"):
            self._render_order_detail(saved["order_uid"])
        else:
            self._selected_order_uid = ""
            self.refresh_all()

        broadcast_order = dict(saved)
        clean_files = []
        for f in parse_json_list(saved.get("files_json")):
            fc = dict(f)
            fc.pop("local_path", None)
            clean_files.append(fc)
        broadcast_order["files_json"] = json.dumps(clean_files, ensure_ascii=False)

        self.orders_changed.emit({"order": broadcast_order, "action": history_action})

    def _on_primary_action_clicked(self) -> None:
        if not self._selected_order_uid:
            return
        order = self.cache_db.get_typo_order(self._selected_order_uid)
        if not order:
            return
        cur = normalize_typo_status(order.get("status"))
        dl_st = str(order.get("deadline_status") or "").strip().lower()
        if cur == "new" and dl_st == "pending":
            self._accept_order_deadline()
            return
        if cur == "new":
            order["status"] = "in_progress"
            self._commit_order_update(order, "Взят в работу")
            return
        if cur == "in_progress":
            order["status"] = "done"
            its = parse_json_list(order.get("items_json"))
            for x in its:
                x["done"] = True
            order["items_json"] = json.dumps(its, ensure_ascii=False)
            self._commit_order_update(order, "Заказ готов")
            return
        # done -> reopen
        order["status"] = "in_progress"
        self._commit_order_update(order, "Возвращён в работу")

    def _accept_order_deadline(self) -> None:
        if not self._selected_order_uid:
            return
        order = self.cache_db.get_typo_order(self._selected_order_uid)
        if not order:
            return
        prof = self.config.get_user_profile()
        req = str(order.get("deadline_requested") or "").strip()
        agreed = req or "Согласовано"
        order["deadline_agreed"] = agreed
        order["deadline_status"] = "accepted"
        order["deadline_by"] = prof["user_name"]
        if normalize_typo_status(order.get("status")) == "new":
            order["status"] = "in_progress"
        self._commit_order_update(order, f"Срок согласован: {agreed}")

    def _set_custom_order_deadline(self) -> None:
        if not self._selected_order_uid:
            return
        order = self.cache_db.get_typo_order(self._selected_order_uid)
        if not order:
            return
        dlg = _TypoCustomDeadlineDialog(
            order_num=int(order.get("order_num") or 0),
            requested=str(order.get("deadline_requested") or ""),
            current_val=str(order.get("deadline_agreed") or ""),
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        custom_time = dlg.deadline_text()
        prof = self.config.get_user_profile()
        order["deadline_agreed"] = custom_time
        order["deadline_status"] = "custom"
        order["deadline_by"] = prof["user_name"]
        if normalize_typo_status(order.get("status")) == "new":
            order["status"] = "in_progress"
        self._commit_order_update(order, f"Новое время готовности: {custom_time}")

    def _toggle_work_item_done(self, item_idx: int, checked: bool) -> None:
        if not self._selected_order_uid:
            return
        order = self.cache_db.get_typo_order(self._selected_order_uid)
        if not order:
            return
        items = parse_json_list(order.get("items_json"))
        if not (0 <= item_idx < len(items)):
            return
        items[item_idx]["done"] = bool(checked)
        order["items_json"] = json.dumps(items, ensure_ascii=False)
        act_txt = f"{'Выполнено' if checked else 'Снято'}: {items[item_idx].get('name', '')}"
        if checked and all(bool(x.get("done")) for x in items):
            order["status"] = "done"
            if str(order.get("deadline_status") or "").strip().lower() == "pending":
                prof = self.config.get_user_profile()
                order["deadline_status"] = "accepted"
                order["deadline_agreed"] = str(order.get("deadline_requested") or "Выполнено")
                order["deadline_by"] = prof["user_name"]
            act_txt = "Все работы выполнены — Заказ готов"
        elif checked and order.get("status") == "new":
            order["status"] = "in_progress"
        elif (not checked) and order.get("status") == "done":
            order["status"] = "in_progress"
        self._commit_order_update(order, act_txt)

    def _add_work_to_current_order(self) -> None:
        if not self._selected_order_uid:
            return
        order = self.cache_db.get_typo_order(self._selected_order_uid)
        if not order:
            return
        dlg = TypoServicePickerDialog(self.cache_db, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            picked = dlg.selected_items()
            if picked:
                items = parse_json_list(order.get("items_json"))
                items.extend(picked)
                order["items_json"] = json.dumps(items, ensure_ascii=False)
                self._commit_order_update(order, f"Добавил работу ({len(picked)})")

    def _remove_work_from_current_order(self, item_idx: int) -> None:
        if not self._selected_order_uid:
            return
        order = self.cache_db.get_typo_order(self._selected_order_uid)
        if not order:
            return
        items = parse_json_list(order.get("items_json"))
        if 0 <= item_idx < len(items):
            nm = items[item_idx].get("name", "")
            items.pop(item_idx)
            order["items_json"] = json.dumps(items, ensure_ascii=False)
            self._commit_order_update(order, f"Убрал работу: {nm}")

    def _pick_files_for_current_order(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Выберите файлы для добавления в заказ")
        if paths:
            self._attach_files_to_current_order(paths)

    def _attach_files_to_current_order(self, paths: List[str]) -> None:
        if not self._selected_order_uid or not paths:
            return
        order = self.cache_db.get_typo_order(self._selected_order_uid)
        if not order:
            return
        prof = self.config.get_user_profile()
        files = parse_json_list(order.get("files_json"))
        added = 0
        order_dir = _resolve_order_folder(order, fallback_uid=self._selected_order_uid, create=True)
        for p in paths:
            copied = _copy_file_into_order_dir(p, self._selected_order_uid, dest_dir=order_dir)
            if copied is not None:
                dest_path, clean_name, fsize = copied
                info = inspect_typo_file(str(dest_path))
                files.append(
                    {
                        "file_uid": uuid.uuid4().hex[:10],
                        "name": clean_name,
                        "size": fsize,
                        "owner_uid": prof["user_id"],
                        "owner_name": prof["user_name"],
                        "local_path": str(dest_path),
                        "meta_badge": info.get("meta_badge", ""),
                        "detected_qty": int(info.get("detected_qty") or 0),
                        "unknown_qty": bool(info.get("unknown_qty")),
                    }
                )
                added += 1
        if added > 0:
            order["files_json"] = json.dumps(files, ensure_ascii=False)
            self._commit_order_update(order, f"Добавил файлов: {added}")

    def _remove_file_from_current_order(self, file_uid: str) -> None:
        if not self._selected_order_uid:
            return
        order = self.cache_db.get_typo_order(self._selected_order_uid)
        if not order:
            return
        files = parse_json_list(order.get("files_json"))
        new_files = [f for f in files if str(f.get("file_uid") or "") != file_uid]
        if len(new_files) != len(files):
            order["files_json"] = json.dumps(new_files, ensure_ascii=False)
            self._commit_order_update(order, "Удалил файл из заказа")

    def _open_current_order_folder(self) -> None:
        if not self._selected_order_uid:
            return
        order = self.cache_db.get_typo_order(self._selected_order_uid)
        d = _resolve_order_folder(order, fallback_uid=self._selected_order_uid, create=True)
        _open_local_path(str(d))

    def _delete_current_order(self) -> None:
        if not self._selected_order_uid:
            return
        order = self.cache_db.get_typo_order(self._selected_order_uid)
        if not order:
            return
        ans = QMessageBox.question(
            self,
            "Удалить заказ",
            f"Удалить заказ №{order.get('order_num', '')} ({order.get('client', '')})?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            order["deleted"] = 1
            self._commit_order_update(order, "Удалил заказ")

    # ==================== LAN P2P FILE DOWNLOAD ====================
    def _request_file_download(
        self,
        order_uid: str,
        file_uid: str,
        file_name: str,
        owner_uid: str,
        open_after: bool = False,
    ) -> None:
        key = (order_uid, file_uid)
        if key in self._downloading_files:
            return
        self._downloading_files.add(key)
        if open_after:
            self._open_after_download.add(key)
        if self._selected_order_uid == order_uid:
            self._render_order_detail(order_uid)
        self.status_message.emit(f"Скачивание «{file_name}» по локальной сети...")
        self.download_file_requested.emit(order_uid, file_uid, file_name, owner_uid)

    def _download_all_missing_files(self) -> None:
        if not self._selected_order_uid:
            return
        order = self.cache_db.get_typo_order(self._selected_order_uid)
        if not order:
            return
        for f in parse_json_list(order.get("files_json")):
            lpath = str(f.get("local_path") or "")
            if not (lpath and Path(lpath).is_file()):
                self._request_file_download(
                    self._selected_order_uid,
                    str(f.get("file_uid") or ""),
                    str(f.get("name") or "file"),
                    str(f.get("owner_uid") or ""),
                    open_after=False,
                )

    def on_file_downloaded(
        self,
        order_uid: str,
        file_uid: str,
        local_path: str,
        ok: bool,
        err: str,
    ) -> None:
        key = (order_uid, file_uid)
        self._downloading_files.discard(key)
        should_open = key in self._open_after_download
        self._open_after_download.discard(key)

        if ok and local_path:
            self.cache_db.set_typo_file_local_path(order_uid, file_uid, local_path)
            self.status_message.emit(f"Файл загружен: {Path(local_path).name}")
            if should_open:
                _open_local_path(local_path)
        else:
            self.status_message.emit(f"Типография: {err or 'не удалось скачать файл'}")
            QMessageBox.warning(
                self,
                "Скачивание файла по локальной сети",
                f"Не удалось скачать файл:\n{err or 'Компьютер коллеги недоступен.'}\n\n"
                "Убедитесь, что у коллеги открыт X-Сервис в одной локальной сети.",
            )

        if self._selected_order_uid == order_uid and self.right_stack.currentIndex() == 1:
            self._render_order_detail(order_uid)

    def resolve_local_file_for_peer(self, order_uid: str, file_uid: str) -> Optional[Path]:
        order = self.cache_db.get_typo_order(order_uid)
        if not order:
            return None
        for f in parse_json_list(order.get("files_json")):
            if str(f.get("file_uid") or "") == str(file_uid or ""):
                lp = str(f.get("local_path") or "").strip()
                if lp and Path(lp).is_file():
                    return Path(lp)
        return None

    def on_remote_order_event(self, event_data: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
        order_data = event_data.get("order")
        if not isinstance(order_data, dict) or not order_data.get("order_uid"):
            return None, ""
        saved = self.cache_db.upsert_typo_order(order_data, from_remote=True)
        action_txt = str(event_data.get("action") or "")

        self._update_filter_counts()
        self._rebuild_queue()
        if self.right_stack.currentIndex() == 1 and self._selected_order_uid == saved["order_uid"]:
            if saved.get("deleted"):
                self._selected_order_uid = ""
                self.refresh_all()
            else:
                self._render_order_detail(saved["order_uid"])
        elif self.right_stack.currentIndex() == 0 and not saved.get("deleted"):
            self._selected_order_uid = saved["order_uid"]
            self._rebuild_queue()
            self._render_order_detail(saved["order_uid"])

        return saved, action_txt

    # ==================== QUICK NEW / EDIT ORDER FORM ====================
    def _rebuild_quick_service_pills(self) -> None:
        self._clear_layout_widgets(self.quick_svcs_flow)
        all_svcs = self.cache_db.get_typo_services()
        preferred_keywords = [
            "10×15 глянц",
            "а4 ч/б (80",
            "а4 цветная (текст",
            "а3 ч/б",
            "ламинирование а4",
            "сканирование а4",
            "ксерокопия а4 ч/б",
        ]
        chosen: List[Dict[str, Any]] = []
        used_ids: Set[int] = set()
        for kw in preferred_keywords:
            for s in all_svcs:
                sid = int(s.get("id") or 0)
                if sid not in used_ids and kw in str(s.get("name") or "").lower():
                    chosen.append(s)
                    used_ids.add(sid)
                    break
        for s in all_svcs:
            if len(chosen) >= 7:
                break
            sid = int(s.get("id") or 0)
            if sid not in used_ids:
                chosen.append(s)
                used_ids.add(sid)

        for svc in chosen:
            nm = str(svc.get("name") or "").strip()
            short_nm = nm.replace("Печать ", "").replace(" (80 г/м²)", "").replace(" (текст / графика)", "")
            if len(short_nm) > 22:
                short_nm = short_nm[:20] + "…"
            pr = int(svc.get("price") or 0)
            lbl = f"{short_nm} ({pr} ₽)" if pr > 0 else short_nm
            pb = QPushButton(lbl)
            pb.setFixedHeight(26)
            pb.setCursor(Qt.CursorShape.PointingHandCursor)
            pb.setToolTip(f"Добавить в заказ: {nm} ({format_rub(pr)}/{svc.get('unit') or 'шт'})")
            pb.setStyleSheet(
                "QPushButton { background: #FFFFFF; color: #145A32; border: 1px solid #82E0AA; "
                "border-radius: 13px; padding: 0px 10px; font-size: 8.4pt; font-weight: 600; }"
                "QPushButton:hover { background: #E6F7EC; border-color: #198744; }"
            )
            pb.clicked.connect(lambda _=False, s=dict(svc): self._quick_add_service(s))
            self.quick_svcs_flow.addWidget(pb)

    def _quick_add_service(self, svc: Dict[str, Any]) -> None:
        name = str(svc.get("name") or "").strip()
        if not name:
            return
        # If same service already in form list, simply increment its qty
        for r in self._form_service_rows:
            if r["ed_name"].text().strip().lower() == name.lower():
                r["sp_qty"].setValue(int(r["sp_qty"].value()) + 1)
                return
        det_qty = self._detected_total_qty_from_draft_files()
        self._append_form_service_row(
            {
                "item_uid": uuid.uuid4().hex[:10],
                "name": name,
                "qty": max(1, det_qty),
                "unit": str(svc.get("unit") or "шт"),
                "price": int(svc.get("price") or 0),
                "done": False,
            }
        )

    def _start_new_order(self) -> None:
        self._editing_order_uid = ""
        self._draft_order_uid = uuid.uuid4().hex[:14]
        self._draft_files = []
        self._clear_form_service_rows()
        self._rebuild_quick_service_pills()

        self.form_title_lbl.setText("Новый заказ")
        self.btn_form_save.setText("+ Добавить в очередь")
        self.form_client_box.set_items(self.cache_db.get_all_orgs(by_frequency=True), keep_text=False)
        self.form_client_box.setText(FL_DISPLAY)
        self.form_phone_edit.clear()
        self.form_urgent_chk.setChecked(False)
        self.form_deadline_edit.clear()
        self.form_comment_edit.clear()
        self._rebuild_draft_files_ui()
        self._recalc_form_total()
        self.right_stack.setCurrentIndex(2)
        self.form_client_box.setFocus()

    def _edit_current_order(self) -> None:
        if not self._selected_order_uid:
            return
        order = self.cache_db.get_typo_order(self._selected_order_uid)
        if not order:
            return

        self._editing_order_uid = str(order["order_uid"])
        self._draft_order_uid = self._editing_order_uid
        self._draft_files = parse_json_list(order.get("files_json"))
        self._clear_form_service_rows()
        self._rebuild_quick_service_pills()

        self.form_title_lbl.setText(f"Редактировать заказ №{order.get('order_num', '')}")
        self.btn_form_save.setText("Сохранить изменения")
        self.form_client_box.set_items(self.cache_db.get_all_orgs(by_frequency=True), keep_text=False)
        cl = str(order.get("client") or "")
        self.form_client_box.setText(FL_DISPLAY if is_individual_client(cl) else cl)
        self.form_phone_edit.setText(str(order.get("phone") or ""))
        self.form_urgent_chk.setChecked(bool(order.get("urgent")))
        self.form_deadline_edit.setText(str(order.get("deadline_requested") or ""))
        self.form_comment_edit.setText(str(order.get("comment") or ""))

        for it in parse_json_list(order.get("items_json")):
            self._append_form_service_row(it)

        self._rebuild_draft_files_ui()
        self._recalc_form_total()
        self.right_stack.setCurrentIndex(2)

    def _cancel_form(self) -> None:
        if self._selected_order_uid:
            self._render_order_detail(self._selected_order_uid)
        else:
            self.right_stack.setCurrentIndex(0)

    def _pick_draft_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Выберите файлы клиента (с флешки, из загрузок...)")
        if paths:
            self._add_draft_files(paths)

    def _add_draft_files(self, paths: List[str]) -> None:
        prof = self.config.get_user_profile()
        existing_ord = self.cache_db.get_typo_order(self._editing_order_uid) if self._editing_order_uid else None
        dest_dir = _resolve_order_folder(existing_ord, fallback_uid=self._draft_order_uid, create=True)
        for p in paths:
            copied = _copy_file_into_order_dir(p, self._draft_order_uid, dest_dir=dest_dir)
            if copied is not None:
                dest_path, clean_name, fsize = copied
                info = inspect_typo_file(str(dest_path))
                self._draft_files.append(
                    {
                        "file_uid": uuid.uuid4().hex[:10],
                        "name": clean_name,
                        "size": fsize,
                        "owner_uid": prof["user_id"],
                        "owner_name": prof["user_name"],
                        "local_path": str(dest_path),
                        "meta_badge": info.get("meta_badge", ""),
                        "detected_qty": int(info.get("detected_qty") or 0),
                        "unknown_qty": bool(info.get("unknown_qty")),
                    }
                )
        self._rebuild_draft_files_ui()
        self._apply_detected_qty_to_form()

    def _rebuild_draft_files_ui(self) -> None:
        self._clear_layout_widgets(self.form_files_flow)
        if not self._draft_files:
            self.form_files_host.setVisible(False)
            return
        self.form_files_host.setVisible(True)
        for idx, f in enumerate(self._draft_files):
            nm = str(f.get("name") or "")
            sz = int(f.get("size") or 0)
            mbadge = str(f.get("meta_badge") or "").strip()
            lpath = str(f.get("local_path") or "").strip()
            chip = _TypoFileChip(
                filename=nm,
                size_bytes=sz,
                meta_badge=mbadge,
                has_local=bool(lpath and Path(lpath).is_file()),
                is_downloading=False,
            )
            if lpath and Path(lpath).is_file():
                chip.open_requested.connect(lambda p=lpath: _open_local_path(p))
                chip.reveal_requested.connect(lambda p=lpath: _reveal_local_path(p))
            chip.remove_requested.connect(lambda i=idx: self._remove_draft_file(i))
            self.form_files_flow.addWidget(chip)

    def _remove_draft_file(self, idx: int) -> None:
        if 0 <= idx < len(self._draft_files):
            self._draft_files.pop(idx)
            self._rebuild_draft_files_ui()

    def _clear_form_service_rows(self) -> None:
        self._form_service_rows.clear()
        self._clear_layout_widgets(self.form_works_lay)

    def _update_work_item_qty(self, item_idx: int, new_qty: int) -> None:
        if not self._selected_order_uid:
            return
        order = self.cache_db.get_typo_order(self._selected_order_uid)
        if not order:
            return
        items = parse_json_list(order.get("items_json"))
        if not (0 <= item_idx < len(items)):
            return
        new_qty = max(1, int(new_qty))
        if int(items[item_idx].get("qty") or 1) == new_qty:
            return
        items[item_idx]["qty"] = new_qty
        order["items_json"] = json.dumps(items, ensure_ascii=False)
        self._commit_order_update(order, f"Кол-во: {items[item_idx].get('name', '')} → {new_qty}")

    def _detected_total_qty_from_draft_files(self) -> int:
        return sum(max(0, int(f.get("detected_qty") or 0)) for f in self._draft_files)

    def _apply_detected_qty_to_form(self) -> None:
        det_qty = self._detected_total_qty_from_draft_files()
        if det_qty <= 1:
            return
        for r in self._form_service_rows:
            if int(r["sp_qty"].value()) == 1:
                r["sp_qty"].setValue(det_qty)

    def _pick_services_for_form(self) -> None:
        dlg = TypoServicePickerDialog(self.cache_db, parent=self)
        det_qty = self._detected_total_qty_from_draft_files()
        if det_qty > 1:
            dlg.qty_spin.setValue(det_qty)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            for item in dlg.selected_items():
                self._append_form_service_row(item)

    def _append_form_service_row(self, item: Dict[str, Any]) -> None:
        row_w = QFrame()
        row_w.setStyleSheet("QFrame { background: #FFFFFF; border: 1px solid #DCE6DF; border-radius: 6px; }")
        rl = QHBoxLayout(row_w)
        rl.setContentsMargins(6, 4, 6, 4)
        rl.setSpacing(6)

        ed_name = QLineEdit(str(item.get("name") or ""))
        ed_name.setFixedHeight(26)
        ed_name.setPlaceholderText("Название работы (например: Печать А3 ч/б)")

        sp_qty = QSpinBox()
        sp_qty.setRange(1, 99999)
        sp_qty.setValue(max(1, int(item.get("qty") or 1)))
        sp_qty.setFixedSize(72, 26)

        ed_unit = QLineEdit(str(item.get("unit") or "шт"))
        ed_unit.setFixedSize(50, 26)
        ed_unit.setAlignment(Qt.AlignmentFlag.AlignCenter)

        sp_price = QSpinBox()
        sp_price.setRange(0, 500000)
        sp_price.setSingleStep(5)
        sp_price.setSuffix(" ₽")
        sp_price.setValue(max(0, int(item.get("price") or 0)))
        sp_price.setFixedSize(92, 26)

        sub_lbl = QLabel("")
        sub_lbl.setFixedWidth(72)
        sub_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        sub_lbl.setStyleSheet("font-weight: 700; color: #145A32; border: none; background: transparent;")

        b_rm = QToolButton()
        b_rm.setText("×")
        b_rm.setFixedSize(22, 22)
        b_rm.setStyleSheet("QToolButton { border: none; color: #95A5A6; font-weight: 700; font-size: 11pt; } QToolButton:hover { color: #C0392B; }")

        row_meta = {
            "widget": row_w,
            "item_uid": str(item.get("item_uid") or uuid.uuid4().hex[:10]),
            "done": bool(item.get("done", False)),
            "ed_name": ed_name,
            "sp_qty": sp_qty,
            "ed_unit": ed_unit,
            "sp_price": sp_price,
            "sub_lbl": sub_lbl,
        }

        sp_qty.valueChanged.connect(lambda _v: self._recalc_form_total())
        sp_price.valueChanged.connect(lambda _v: self._recalc_form_total())
        b_rm.clicked.connect(lambda _=False, rm=row_meta: self._remove_form_service_row(rm))

        rl.addWidget(ed_name, 1)
        rl.addWidget(sp_qty)
        rl.addWidget(ed_unit)
        rl.addWidget(sp_price)
        rl.addWidget(sub_lbl)
        rl.addWidget(b_rm)

        self._form_service_rows.append(row_meta)
        self.form_works_lay.addWidget(row_w)
        self._recalc_form_total()

    def _remove_form_service_row(self, row_meta: Dict[str, Any]) -> None:
        if row_meta in self._form_service_rows:
            self._form_service_rows.remove(row_meta)
        w = row_meta.get("widget")
        if w is not None:
            self.form_works_lay.removeWidget(w)
            w.hide()
            w.setParent(None)
            w.deleteLater()
        self._recalc_form_total()

    def _recalc_form_total(self) -> None:
        total = 0
        for r in self._form_service_rows:
            sub = int(r["sp_qty"].value()) * int(r["sp_price"].value())
            r["sub_lbl"].setText(format_rub(sub) if sub > 0 else "—")
            total += sub
        self.form_total_lbl.setText(f"Итого: {format_rub(total)}")

    def _save_form_order(self) -> None:
        raw_client = self.form_client_box.text().strip()
        client = FL_DISPLAY if is_individual_client(raw_client) else raw_client
        if not client:
            QMessageBox.warning(self, "Проверка", "Укажите клиента (или выберите «Физ. лицо»).")
            self.form_client_box.setFocus()
            return

        items_out: List[Dict[str, Any]] = []
        for r in self._form_service_rows:
            nm = r["ed_name"].text().strip()
            if not nm:
                continue
            items_out.append(
                {
                    "item_uid": r["item_uid"],
                    "name": nm,
                    "qty": int(r["sp_qty"].value()),
                    "unit": r["ed_unit"].text().strip() or "шт",
                    "price": int(r["sp_price"].value()),
                    "done": bool(r["done"]),
                }
            )

        if not items_out and not self._draft_files:
            QMessageBox.warning(
                self,
                "Проверка",
                "Добавьте хотя бы одну услугу или прикрепите файл клиента.",
            )
            return

        prof = self.config.get_user_profile()
        now_str = datetime.now().strftime("%d.%m.%Y %H:%M")

        if self._editing_order_uid:
            existing = self.cache_db.get_typo_order(self._editing_order_uid) or {}
            order = dict(existing)
            order["order_uid"] = self._editing_order_uid
            order["client"] = client
            order["phone"] = self.form_phone_edit.text().strip()
            order["urgent"] = 1 if self.form_urgent_chk.isChecked() else 0
            order["items_json"] = json.dumps(items_out, ensure_ascii=False)
            order["files_json"] = json.dumps(self._draft_files, ensure_ascii=False)
            new_req = self.form_deadline_edit.text().strip()
            if new_req != str(existing.get("deadline_requested") or "").strip():
                order["deadline_requested"] = new_req
                order["deadline_status"] = "pending"
                order["deadline_agreed"] = ""
                order["deadline_by"] = ""
            order["comment"] = self.form_comment_edit.text().strip()
            self._selected_order_uid = self._editing_order_uid
            self._commit_order_update(order, "Изменил заказ")
        else:
            onum = self.cache_db.next_typo_order_num()
            phone_val = self.form_phone_edit.text().strip()
            final_dir = get_typo_order_dir(
                self._draft_order_uid,
                order_num=onum,
                client=client,
                phone=phone_val,
                created_at=now_str,
                create=bool(self._draft_files),
            )
            if self._draft_files:
                self._draft_files = _relocate_draft_files_to_final_dir(self._draft_files, final_dir)
            order = {
                "order_uid": self._draft_order_uid,
                "order_num": onum,
                "client": client,
                "phone": phone_val,
                "urgent": 1 if self.form_urgent_chk.isChecked() else 0,
                "status": "new",
                "items_json": json.dumps(items_out, ensure_ascii=False),
                "files_json": json.dumps(self._draft_files, ensure_ascii=False),
                "comment": self.form_comment_edit.text().strip(),
                "created_by_uid": prof["user_id"],
                "created_by_name": prof["user_name"],
                "created_by_avatar": prof["user_avatar"],
                "created_at": now_str,
                "history_json": "[]",
                "deleted": 0,
                "deadline_requested": self.form_deadline_edit.text().strip(),
                "deadline_agreed": "",
                "deadline_status": "pending",
                "deadline_by": "",
            }
            if self._status_filter == "done":
                self._status_filter = "active"
                self._flt_btns["active"].setChecked(True)
            self._selected_order_uid = self._draft_order_uid
            self._commit_order_update(order, "Создал заказ")

    # ==================== SERVICES CATALOG ====================
    def _open_services_catalog(self) -> None:
        dlg = TypoServiceCatalogDialog(self.cache_db, parent=self)
        dlg.exec()
        if dlg.modified:
            main_tbl = self.config.get_main_table()
            if main_tbl:
                self.cache_db.replace_pending_typo_services_sync(main_tbl["spreadsheet_id"], main_tbl["name"])
            self._rebuild_quick_service_pills()
            self.services_changed.emit()
