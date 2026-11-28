import json
from typing import Any, Dict, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.config import AppConfig
from app.widgets import WEAR_LABELS, WearSelectorWidget, make_alert_icon, make_wear_icon


class InfoDialog(QDialog):
    """Stage 2 `ℹ Инфо` card dialog with details, wear, comment, history jump, and edit."""

    show_history_requested = Signal(str)
    record_edited = Signal(dict)

    def __init__(
        self,
        record: Dict[str, Any],
        config: AppConfig,
        can_edit: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self.record = dict(record)
        self.config = config
        self.can_edit = can_edit and not bool(record.get("is_archive"))

        self.details: Dict[str, Any] = {}
        if record.get("details_json"):
            try:
                self.details = json.loads(record["details_json"])
            except Exception:
                self.details = {}

        num_title = f"№ {record.get('number')}" if record.get("number") else "без №"
        self.setWindowTitle(f"Инфо — {record.get('cartridge') or 'Запись'} ({num_title})")
        self.resize(540, 440)

        root = QVBoxLayout(self)
        root.setSpacing(10)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_view_page())
        self.stack.addWidget(self._build_edit_page())
        root.addWidget(self.stack, 1)

    def _build_view_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        # Top badge strip (Location + Billing + Sync)
        top_strip = QHBoxLayout()
        loc_lbl = QLabel(
            f"<b>{self.record.get('file_name') or ''}</b> / лист <b>{self.record.get('sheet_name') or ''}</b> "
            f"(строка {self.record.get('row_num') or '?'})"
        )
        loc_lbl.setStyleSheet("color: #566573;")
        top_strip.addWidget(loc_lbl, 1)

        if self.record.get("billed"):
            bill_lbl = QLabel("Счёт выставлен")
            bill_lbl.setStyleSheet(
                "background: #92D050; color: #145A32; font-weight: 600; padding: 2px 8px; border-radius: 4px;"
            )
            top_strip.addWidget(bill_lbl)

        if self.record.get("pending"):
            pend_lbl = QLabel("Ожидает отправки")
            pend_lbl.setStyleSheet(
                "background: #FEF5E7; color: #B9770E; border: 1px solid #F5B041; "
                "font-weight: 600; padding: 2px 8px; border-radius: 4px;"
            )
            top_strip.addWidget(pend_lbl)

        lay.addLayout(top_strip)

        # Main info card
        card = QFrame()
        card.setObjectName("FormCard")
        form = QFormLayout(card)
        form.setSpacing(8)
        form.setContentsMargins(14, 12, 14, 12)

        dtype = "Струйный (без №)" if self.details.get("type") == "inkjet" else "Лазерный"
        org_txt = self.record.get("org") or "—"
        if org_txt.lower() == "фл":
            org_txt = "Физ. лицо (фл)"

        form.addRow("Клиент:", self._val_label(f"<b>{org_txt}</b>"))
        form.addRow(
            "Картридж:",
            self._val_label(
                f"<b>{self.record.get('cartridge') or '—'}</b>  •  "
                f"№ <b>{self.record.get('number') or 'без №'}</b>  ({dtype})"
            ),
        )
        form.addRow("Выполненная работа:", self._val_label(self.record.get("work") or "—", wrap=True))
        form.addRow(
            "Сотрудник и дата:",
            self._val_label(f"{self.record.get('master') or '—'}  •  {self.record.get('date_str') or '—'}"),
        )

        # Engineer-only materials block
        mat_lines = []
        if self.details.get("toner"):
            mat_lines.append(f"Тонер: <b>{self.details['toner']}</b>")
        if self.details.get("ink_type"):
            ml_txt = f", {self.details['ink_ml']} мл" if self.details.get("ink_ml") else ""
            mat_lines.append(f"Чернила: <b>{self.details['ink_type']}{ml_txt}</b>")
        if self.details.get("parts"):
            mat_lines.append(f"Заменённые детали: <b>{', '.join(self.details['parts'])}</b>")

        if mat_lines:
            form.addRow("Для инженера:", self._val_label("<br>".join(mat_lines), wrap=True))

        # Wear state row with visual 3-bar icon
        wear = int(self.record.get("wear") or 0)
        wear_row = QHBoxLayout()
        wear_row.setContentsMargins(0, 0, 0, 0)
        wear_row.setSpacing(8)
        if wear in (1, 2, 3):
            icon_lbl = QLabel()
            icon_lbl.setPixmap(make_wear_icon(wear).pixmap(42, 16))
            wear_row.addWidget(icon_lbl)
        wear_row.addWidget(QLabel(WEAR_LABELS.get(wear, "Не указано")))
        wear_row.addStretch()
        wear_container = QWidget()
        wear_container.setLayout(wear_row)
        form.addRow("Износ картриджа:", wear_container)

        lay.addWidget(card)

        # Highlighted Client Comment block
        comment = str(self.record.get("comment") or "").strip()
        if comment:
            c_frame = QFrame()
            c_frame.setStyleSheet(
                "QFrame { background: #FEF5E7; border: 1.5px solid #F36F21; border-radius: 6px; }"
            )
            c_lay = QHBoxLayout(c_frame)
            c_lay.setContentsMargins(10, 8, 10, 8)
            c_lay.setSpacing(10)
            ico = QLabel()
            ico.setPixmap(make_alert_icon(24).pixmap(24, 24))
            c_txt = QLabel(f"<b>Важный комментарий для клиента:</b><br>{comment}")
            c_txt.setWordWrap(True)
            c_txt.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            c_txt.setStyleSheet("color: #7E3507; border: none; background: transparent;")
            c_lay.addWidget(ico, 0, Qt.AlignmentFlag.AlignTop)
            c_lay.addWidget(c_txt, 1)
            lay.addWidget(c_frame)

        lay.addStretch()

        # Bottom action buttons
        btn_row = QHBoxLayout()
        if self.record.get("number"):
            btn_hist = QPushButton(f"Вся история № {self.record['number']}")
            btn_hist.clicked.connect(self._jump_history)
            btn_row.addWidget(btn_hist)

        if self.can_edit:
            btn_edit = QPushButton("Редактировать запись")
            btn_edit.clicked.connect(lambda: self.stack.setCurrentIndex(1))
            btn_row.addWidget(btn_edit)

        btn_row.addStretch()
        btn_close = QPushButton("Закрыть")
        btn_close.setObjectName("PrimaryBtn")
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        lay.addLayout(btn_row)
        return page

    def _build_edit_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        card = QFrame()
        card.setObjectName("FormCard")
        form = QFormLayout(card)
        form.setSpacing(8)
        form.setContentsMargins(14, 12, 14, 12)

        self.ed_org = QLineEdit(str(self.record.get("org") or ""))
        self.ed_cart = QLineEdit(str(self.record.get("cartridge") or ""))
        self.ed_num = QLineEdit(str(self.record.get("number") or ""))
        self.ed_work = QLineEdit(str(self.record.get("work") or ""))
        self.ed_master = QComboBox()
        self.ed_master.setEditable(True)
        self.ed_master.addItems(list(self.config.get("masters") or ["Костя", "Дэн"]))
        self.ed_master.setCurrentText(str(self.record.get("master") or ""))
        self.ed_date = QLineEdit(str(self.record.get("date_str") or ""))

        self.ed_toner = QComboBox()
        self.ed_toner.setEditable(True)
        self.ed_toner.addItem("")
        self.ed_toner.addItems(list(self.config.get("toners") or []))
        self.ed_toner.setCurrentText(str(self.details.get("toner") or ""))

        self.ed_wear = WearSelectorWidget()
        self.ed_wear.set_value(int(self.record.get("wear") or 0))

        self.ed_comment = QLineEdit(str(self.record.get("comment") or ""))
        self.ed_comment.setPlaceholderText("Комментарий для клиента (необязательно)")

        form.addRow("Клиент:", self.ed_org)
        form.addRow("Картридж:", self.ed_cart)
        form.addRow("№:", self.ed_num)
        form.addRow("Вып. работа:", self.ed_work)
        form.addRow("Тонер (инж.):", self.ed_toner)
        form.addRow("Сотрудник:", self.ed_master)
        form.addRow("Дата:", self.ed_date)
        form.addRow("Износ:", self.ed_wear)
        form.addRow("Комментарий (!):", self.ed_comment)

        lay.addWidget(card)
        lay.addStretch()

        btn_row = QHBoxLayout()
        btn_back = QPushButton("Отмена")
        btn_back.clicked.connect(lambda: self.stack.setCurrentIndex(0))
        btn_save = QPushButton("Сохранить изменения")
        btn_save.setObjectName("PrimaryBtn")
        btn_save.clicked.connect(self._save_edits)
        btn_row.addStretch()
        btn_row.addWidget(btn_back)
        btn_row.addWidget(btn_save)
        lay.addLayout(btn_row)
        return page

    @staticmethod
    def _val_label(html: str, wrap: bool = False) -> QLabel:
        lbl = QLabel(html)
        lbl.setWordWrap(wrap)
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return lbl

    def _jump_history(self) -> None:
        num = str(self.record.get("number") or "").strip()
        if num:
            self.show_history_requested.emit(num)
            self.accept()

    def _save_edits(self) -> None:
        org = self.ed_org.text().strip()
        cart = self.ed_cart.text().strip()
        work = self.ed_work.text().strip()
        if not org or not cart or not work:
            QMessageBox.warning(self, "Проверка", "Поля Клиент, Картридж и Вып. работа не могут быть пустыми.")
            return

        new_details = dict(self.details)
        toner_val = self.ed_toner.currentText().strip()
        if toner_val:
            new_details["toner"] = toner_val
        else:
            new_details.pop("toner", None)

        updated = dict(self.record)
        updated["org"] = org
        updated["cartridge"] = cart
        updated["number"] = self.ed_num.text().strip()
        updated["work"] = work
        updated["master"] = self.ed_master.currentText().strip()
        updated["date_str"] = self.ed_date.text().strip()
        updated["wear"] = self.ed_wear.value()
        updated["comment"] = self.ed_comment.text().strip()
        updated["details_json"] = json.dumps(new_details, ensure_ascii=False)

        self.record_edited.emit(updated)
        self.accept()
