import json
from html import escape
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.avatars import render_avatar_pixmap
from app.cache_db import CacheDB, is_individual_client
from app.config import AppConfig
from app.widgets import (
    FL_DISPLAY,
    WEAR_LABELS,
    FlowLayout,
    LiveSearchBox,
    StarWearSelector,
    make_alert_icon,
    make_stars_icon,
)


class InfoDialog(QDialog):
    """`ℹ Инфо` card with view mode, Delete button (moved from toolbar!), and full work/repair editor."""

    show_history_requested = Signal(str)
    record_edited = Signal(dict)
    delete_requested = Signal(dict)

    def __init__(
        self,
        record: Dict[str, Any],
        config: AppConfig,
        can_edit: bool = True,
        audit_events: Optional[List[Dict[str, Any]]] = None,
        cache_db: Optional[CacheDB] = None,
        parent=None,
        start_in_edit: bool = False,
    ):
        super().__init__(parent)
        self.record = dict(record)
        self.config = config
        self.cache_db = cache_db
        self.can_edit = can_edit and not bool(record.get("is_archive"))
        self.audit_events: List[Dict[str, Any]] = list(audit_events or [])

        self.details: Dict[str, Any] = {}
        if record.get("details_json"):
            try:
                self.details = json.loads(record["details_json"])
            except Exception:
                self.details = {}

        num_title = f"№ {record.get('number')}" if record.get("number") else "без №"
        self.setWindowTitle(f"Инфо — {record.get('cartridge') or 'Запись'} ({num_title})")
        self.resize(660, 520)

        root = QVBoxLayout(self)
        root.setSpacing(10)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_view_page())
        self.stack.addWidget(self._build_edit_page())
        root.addWidget(self.stack, 1)
        if start_in_edit and self.can_edit:
            self.stack.setCurrentIndex(1)

    def _build_view_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        top_strip = QHBoxLayout()
        loc_lbl = QLabel(
            f"<b>{self.record.get('file_name') or ''}</b> / лист <b>{self.record.get('sheet_name') or ''}</b> "
            f"(строка {self.record.get('row_num') or '?'})"
        )
        loc_lbl.setStyleSheet("color: #566573;")
        top_strip.addWidget(loc_lbl, 1)

        if self.record.get("is_archive"):
            ro_lbl = QLabel("Только чтение (архив)")
            ro_lbl.setStyleSheet(
                "background: #EAECEE; color: #566573; font-weight: 600; padding: 2px 8px; border-radius: 4px;"
            )
            top_strip.addWidget(ro_lbl)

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

        card = QFrame()
        card.setObjectName("FormCard")
        form = QFormLayout(card)
        form.setSpacing(8)
        form.setContentsMargins(14, 12, 14, 12)

        dtype = "Струйный (без №)" if self.details.get("type") == "inkjet" else "Лазерный"
        org_txt = str(self.record.get("org") or "—")
        if is_individual_client(org_txt):
            org_txt = FL_DISPLAY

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

        mat_lines = []
        if self.details.get("toner"):
            mat_lines.append(f"Тонер: <b>{self.details['toner']}</b>")
        if self.details.get("ink_type"):
            ml_txt = f", {self.details['ink_ml']} мл" if self.details.get("ink_ml") else ""
            mat_lines.append(f"Чернила: <b>{self.details['ink_type']}{ml_txt}</b>")
        if self.details.get("parts"):
            mat_lines.append(f"Детали ремонта: <b>{', '.join(self.details['parts'])}</b>")

        if mat_lines:
            form.addRow("Для инженера:", self._val_label("<br>".join(mat_lines), wrap=True))

        wear = int(self.record.get("wear") or 0)
        wear_row = QHBoxLayout()
        wear_row.setContentsMargins(0, 0, 0, 0)
        wear_row.setSpacing(8)
        if wear in (1, 2, 3):
            icon_lbl = QLabel()
            icon_lbl.setPixmap(make_stars_icon(wear, star_size=16, gap=3).pixmap(58, 20))
            wear_row.addWidget(icon_lbl)
        wear_row.addWidget(QLabel(WEAR_LABELS.get(wear, "Не указано")))
        wear_row.addStretch()
        wear_container = QWidget()
        wear_container.setLayout(wear_row)
        form.addRow("Износ картриджа:", wear_container)

        rec_parts_view = [str(p).strip() for p in (self.details.get("recommended_parts") or []) if str(p).strip()]
        if rec_parts_view:
            rec_lbl = self._val_label(
                f"<span style='color:#9A5B06;'><b>{escape(', '.join(rec_parts_view))}</b></span>",
                wrap=True,
            )
            form.addRow("Рекомендуется заменить:", rec_lbl)

        lay.addWidget(card)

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
            c_txt = QLabel(f"<b>Комментарий для клиента:</b><br>{comment}")
            c_txt.setWordWrap(True)
            c_txt.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            c_txt.setStyleSheet("color: #7E3507; border: none; background: transparent;")
            c_lay.addWidget(ico, 0, Qt.AlignmentFlag.AlignTop)
            c_lay.addWidget(c_txt, 1)
            lay.addWidget(c_frame)

        # ---- Last Changes / Audit Log with User Avatars ----
        if self.audit_events:
            a_frame = QFrame()
            a_frame.setObjectName("AuditCard")
            a_frame.setStyleSheet(
                "QFrame#AuditCard { background: #F8FBFA; border: 1px solid #D5E2DA; border-radius: 7px; }"
            )
            a_lay = QVBoxLayout(a_frame)
            a_lay.setContentsMargins(12, 8, 12, 9)
            a_lay.setSpacing(6)

            a_hdr = QLabel("Последние изменения")
            a_hdr.setStyleSheet(
                "QLabel { font-size: 9pt; font-weight: 700; color: #145A32; background: transparent; border: none; }"
            )
            a_lay.addWidget(a_hdr)

            for ev in self.audit_events[:6]:
                row_w = QWidget()
                row_w.setStyleSheet("background: transparent;")
                r_lay = QHBoxLayout(row_w)
                r_lay.setContentsMargins(0, 1, 0, 1)
                r_lay.setSpacing(8)

                av_lbl = QLabel()
                av_lbl.setFixedSize(24, 24)
                av_lbl.setPixmap(render_avatar_pixmap(str(ev.get("user_avatar") or "cap_master"), size=24))
                av_lbl.setToolTip(str(ev.get("user_name") or ""))

                uname = escape(str(ev.get("user_name") or "Сотрудник"))
                act = escape(str(ev.get("action") or "Изменение"))
                det = escape(str(ev.get("details") or "").strip())
                det_part = f' <span style="color:#566573;">({det})</span>' if det else ""
                txt_lbl = QLabel(f"<b>{uname}</b> — {act}{det_part}")
                txt_lbl.setWordWrap(True)
                txt_lbl.setStyleSheet("QLabel { font-size: 9pt; color: #1C2833; background: transparent; border: none; }")

                ts_lbl = QLabel(str(ev.get("timestamp_str") or ""))
                ts_lbl.setStyleSheet("QLabel { font-size: 8.4pt; color: #7F8C8D; background: transparent; border: none; }")

                r_lay.addWidget(av_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
                r_lay.addWidget(txt_lbl, 1, Qt.AlignmentFlag.AlignVCenter)
                r_lay.addWidget(ts_lbl, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                a_lay.addWidget(row_w)

            lay.addWidget(a_frame)

        lay.addStretch()

        btn_row = QHBoxLayout()
        if self.record.get("number"):
            btn_hist = QPushButton(f"Вся история № {self.record['number']}")
            btn_hist.clicked.connect(self._jump_history)
            btn_row.addWidget(btn_hist)

        if self.can_edit:
            btn_edit = QPushButton("Редактировать")
            btn_edit.clicked.connect(lambda: self.stack.setCurrentIndex(1))
            btn_row.addWidget(btn_edit)

            btn_del = QPushButton("Удалить запись")
            btn_del.setStyleSheet(
                "QPushButton { background: #FDEDEC; color: #922B21; border: 1px solid #F5B7B1; font-weight: 600; }"
                "QPushButton:hover { background: #FADBD8; }"
            )
            btn_del.clicked.connect(self._request_delete)
            btn_row.addWidget(btn_del)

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
        lay.setSpacing(8)

        card = QFrame()
        card.setObjectName("FormCard")
        form = QFormLayout(card)
        form.setSpacing(7)
        form.setContentsMargins(12, 10, 12, 10)

        org_val = str(self.record.get("org") or "")
        self.ed_org = LiveSearchBox(
            placeholder="Организация или Физ. лицо...",
            pinned_items=[FL_DISPLAY],
            select_all_on_focus=True,
            open_on_empty_click=True,
        )
        self.ed_cart = LiveSearchBox(
            placeholder="Модель картриджа...",
            select_all_on_focus=True,
        )
        if self.cache_db is not None:
            self.ed_org.set_items(self.cache_db.get_all_orgs(by_frequency=True), keep_text=False)
            self.ed_cart.set_items(
                [m for m, _ink in self.cache_db.get_all_models(by_frequency=True)],
                keep_text=False,
            )
            self.ed_cart.itemSelected.connect(self._on_edit_cart_selected)
        self.ed_org.setText(FL_DISPLAY if is_individual_client(org_val) else org_val)
        _cart_init = str(self.record.get("cartridge") or "").strip()
        self.ed_cart.setText("" if _cart_init == "…" else _cart_init)
        self.ed_num = QLineEdit(str(self.record.get("number") or ""))

        type_row = QHBoxLayout()
        self.ed_rb_laser = QRadioButton("Лазерный")
        self.ed_rb_inkjet = QRadioButton("Струйный (без №)")
        is_ink = self.details.get("type") == "inkjet"
        self.ed_rb_inkjet.setChecked(is_ink)
        self.ed_rb_laser.setChecked(not is_ink)
        type_row.addWidget(self.ed_rb_laser)
        type_row.addWidget(self.ed_rb_inkjet)
        type_row.addStretch()

        work_low = str(self.record.get("work") or "").lower()
        existing_parts_low = {p.lower() for p in (self.details.get("parts") or [])}
        existing_flags_low = {f.lower() for f in (self.details.get("flags") or [])}

        self.ed_work_stack = QStackedWidget()

        # -- Laser works subwidget --
        laser_w = QWidget()
        l_lay = QVBoxLayout(laser_w)
        l_lay.setContentsMargins(0, 0, 0, 0)
        l_lay.setSpacing(5)

        l_top = QHBoxLayout()
        self.ed_l_refill = QCheckBox("Заправка")
        self.ed_l_refill.setChecked(bool(self.details.get("refill")) or ("заправка" in work_low))
        self.ed_l_toner = QComboBox()
        self.ed_l_toner.setEditable(True)
        self.ed_l_toner.addItems(list(self.config.get("toners") or ["ХБ", "Handan", "SC", "3190", "Cactus"]))
        if self.details.get("toner"):
            self.ed_l_toner.setCurrentText(str(self.details["toner"]))

        self.ed_l_chip = QCheckBox("Чип")
        self.ed_l_chip.setChecked(
            bool(self.details.get("chip")) or ("чип" in existing_parts_low) or ("чип" in work_low)
        )
        self.ed_l_full = QCheckBox("Полный")
        self.ed_l_full.setChecked(
            "полный" in existing_flags_low or "полный" in work_low or "замена полностью" in work_low
        )
        self.ed_l_new = QCheckBox("Новый")
        self.ed_l_new.setChecked("новый" in existing_flags_low or "новый" in work_low)
        self.ed_l_writeoff = QCheckBox("Списать")
        self.ed_l_writeoff.setChecked("списать" in existing_flags_low or "списать" in work_low)

        l_top.addWidget(self.ed_l_refill)
        l_top.addWidget(QLabel("Тонер:"))
        l_top.addWidget(self.ed_l_toner)
        l_top.addWidget(self.ed_l_chip)
        l_top.addSpacing(6)
        l_top.addWidget(self.ed_l_full)
        l_top.addWidget(self.ed_l_new)
        l_top.addWidget(self.ed_l_writeoff)
        l_top.addStretch()
        l_lay.addLayout(l_top)

        parts_frame = QFrame()
        parts_frame.setObjectName("SubPanel")
        parts_frame.setStyleSheet(
            "QFrame#SubPanel { background: #F8FBFA; border: 1px solid #D5E2DA; border-radius: 6px; }"
        )
        pf_lay = QVBoxLayout(parts_frame)
        pf_lay.setContentsMargins(10, 7, 10, 8)
        pf_lay.setSpacing(6)
        pf_hdr = QLabel("Ремонт / замена деталей:")
        pf_hdr.setStyleSheet(
            "QLabel { font-size: 8.5pt; font-weight: 700; color: #145A32; background: transparent; border: none; }"
        )
        pf_lay.addWidget(pf_hdr)

        p_grid = QGridLayout()
        p_grid.setContentsMargins(0, 0, 0, 0)
        p_grid.setHorizontalSpacing(14)
        p_grid.setVerticalSpacing(6)
        for _ci in range(3):
            p_grid.setColumnStretch(_ci, 1)

        self.ed_repair_cbs: List[QCheckBox] = []
        r_idx = 0
        for pname in list(self.config.get("repair_parts") or []):
            if str(pname).strip().lower() == "чип":
                continue
            cb = QCheckBox(pname)
            cb.setFixedHeight(22)
            if pname.lower() in existing_parts_low or pname.lower() in work_low:
                cb.setChecked(True)
            self.ed_repair_cbs.append(cb)
            p_grid.addWidget(cb, r_idx // 3, r_idx % 3)
            r_idx += 1
        pf_lay.addLayout(p_grid)
        l_lay.addWidget(parts_frame)

        # -- Inkjet works subwidget --
        ink_w = QWidget()
        i_lay = QVBoxLayout(ink_w)
        i_lay.setContentsMargins(0, 0, 0, 0)
        i_lay.setSpacing(5)

        i_top = QHBoxLayout()
        self.ed_i_refill = QCheckBox("Заправка чернилами")
        self.ed_i_refill.setChecked(bool(self.details.get("refill")) or ("заправка" in work_low))
        self.ed_i_grp = QButtonGroup(self)
        self.ed_i_compat = QRadioButton("Совместимые")
        self.ed_i_orig = QRadioButton("Оригинал")
        self.ed_i_grp.addButton(self.ed_i_compat)
        self.ed_i_grp.addButton(self.ed_i_orig)
        if str(self.details.get("ink_type") or "").lower() == "оригинал" or "оригинал" in work_low:
            self.ed_i_orig.setChecked(True)
        else:
            self.ed_i_compat.setChecked(True)

        self.ed_i_ml_chk = QCheckBox("Объём:")
        self.ed_i_ml_spin = QSpinBox()
        self.ed_i_ml_spin.setRange(1, 2000)
        self.ed_i_ml_spin.setSuffix(" мл")
        if self.details.get("ink_ml"):
            self.ed_i_ml_chk.setChecked(True)
            self.ed_i_ml_spin.setValue(int(self.details["ink_ml"]))
            self.ed_i_ml_spin.setEnabled(True)
        else:
            self.ed_i_ml_spin.setValue(10)
            self.ed_i_ml_spin.setEnabled(False)
        self.ed_i_ml_chk.toggled.connect(self.ed_i_ml_spin.setEnabled)

        i_top.addWidget(self.ed_i_refill)
        i_top.addWidget(self.ed_i_compat)
        i_top.addWidget(self.ed_i_orig)
        i_top.addWidget(self.ed_i_ml_chk)
        i_top.addWidget(self.ed_i_ml_spin)
        i_top.addStretch()
        i_lay.addLayout(i_top)

        i_parts_frame = QFrame()
        i_parts_frame.setObjectName("SubPanel")
        i_parts_frame.setStyleSheet(
            "QFrame#SubPanel { background: #F8FBFA; border: 1px solid #D5E2DA; border-radius: 6px; }"
        )
        ipf_lay = QVBoxLayout(i_parts_frame)
        ipf_lay.setContentsMargins(10, 7, 10, 8)
        ipf_lay.setSpacing(6)
        ipf_hdr = QLabel("Дополнительные работы (струйный):")
        ipf_hdr.setStyleSheet(
            "QLabel { font-size: 8.5pt; font-weight: 700; color: #1B4F72; background: transparent; border: none; }"
        )
        ipf_lay.addWidget(ipf_hdr)

        ip_grid = QGridLayout()
        ip_grid.setContentsMargins(0, 0, 0, 0)
        ip_grid.setHorizontalSpacing(14)
        ip_grid.setVerticalSpacing(6)
        for _ci in range(3):
            ip_grid.setColumnStretch(_ci, 1)

        self.ed_ink_cbs: List[QCheckBox] = []
        ink_widgets: List[QCheckBox] = []
        for pname in list(self.config.get("inkjet_parts") or ["Промывка", "Прокачка", "Чип"]):
            cb = QCheckBox(pname)
            cb.setFixedHeight(22)
            if pname.lower() in existing_parts_low or pname.lower() in work_low:
                cb.setChecked(True)
            self.ed_ink_cbs.append(cb)
            ink_widgets.append(cb)
        self.ed_i_new = QCheckBox("Новый")
        self.ed_i_new.setFixedHeight(22)
        self.ed_i_new.setChecked("новый" in existing_flags_low or "новый" in work_low)
        self.ed_i_writeoff = QCheckBox("Списать")
        self.ed_i_writeoff.setFixedHeight(22)
        self.ed_i_writeoff.setChecked("списать" in existing_flags_low or "списать" in work_low)
        ink_widgets.extend([self.ed_i_new, self.ed_i_writeoff])
        for idx_w, cb_w in enumerate(ink_widgets):
            ip_grid.addWidget(cb_w, idx_w // 3, idx_w % 3)
        ipf_lay.addLayout(ip_grid)
        i_lay.addWidget(i_parts_frame)

        self.ed_work_stack.addWidget(laser_w)
        self.ed_work_stack.addWidget(ink_w)
        self.ed_work_stack.setCurrentIndex(1 if is_ink else 0)
        self.ed_rb_laser.toggled.connect(
            lambda checked: (self.ed_work_stack.setCurrentIndex(0 if checked else 1), self.ed_num.setEnabled(checked))
        )
        self.ed_num.setEnabled(not is_ink)

        self.ed_extra = QLineEdit(str(self.details.get("extra") or ""))
        self.ed_extra.setPlaceholderText("Дополнительная работа (если нужна вручную)...")

        meta_row = QHBoxLayout()
        self.ed_master = QComboBox()
        self.ed_master.setEditable(True)
        self.ed_master.addItems(list(self.config.get("masters") or ["Костя", "Дэн"]))
        self.ed_master.setCurrentText(str(self.record.get("master") or ""))
        self.ed_date = QLineEdit(str(self.record.get("date_str") or ""))
        self.ed_date.setMaximumWidth(115)
        meta_row.addWidget(self.ed_master, 1)
        meta_row.addWidget(QLabel("Дата:"))
        meta_row.addWidget(self.ed_date)

        self.ed_wear = StarWearSelector()
        ed_avail_parts = [p for p in (self.config.get("repair_parts") or []) if str(p).strip().lower() != "чип"]
        self.ed_wear.set_available_parts(ed_avail_parts + ["Чип"])
        self.ed_wear.set_value(
            int(self.record.get("wear") or 0),
            list(self.details.get("recommended_parts") or []),
        )

        self.ed_comment = QLineEdit(str(self.record.get("comment") or ""))
        self.ed_comment.setPlaceholderText("Комментарий для клиента (необязательно)")

        form.addRow("Клиент:", self.ed_org)
        form.addRow("Картридж:", self.ed_cart)
        form.addRow("Тип:", type_row)
        form.addRow("№:", self.ed_num)
        form.addRow("Работы:", self.ed_work_stack)
        form.addRow("Доп. работа:", self.ed_extra)
        form.addRow("Сотрудник:", meta_row)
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

    def _request_delete(self) -> None:
        ans = QMessageBox.question(
            self,
            "Удаление записи",
            "Удалить эту запись? (Отменить можно по Ctrl+Z)",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.delete_requested.emit(dict(self.record))
            self.accept()

    def _on_edit_cart_selected(self, model_name: str) -> None:
        if self.cache_db is None:
            return
        m_type = self.cache_db.get_model_type(model_name)
        if m_type == 1:
            self.ed_rb_inkjet.setChecked(True)
        elif m_type == 0:
            self.ed_rb_laser.setChecked(True)

    def _save_edits(self) -> None:
        org_raw = self.ed_org.text().strip()
        org = FL_DISPLAY if is_individual_client(org_raw) else org_raw
        cart = self.ed_cart.text().strip()
        is_laser = self.ed_rb_laser.isChecked()
        num = self.ed_num.text().strip() if is_laser else ""

        work_parts: List[str] = []
        new_details: Dict[str, Any] = {"type": "laser" if is_laser else "inkjet"}

        if is_laser:
            if self.ed_l_refill.isChecked():
                work_parts.append("Заправка")
                new_details["refill"] = True
                toner_val = self.ed_l_toner.currentText().strip()
                if toner_val:
                    new_details["toner"] = toner_val
            if self.ed_l_chip.isChecked():
                work_parts.append("Чип")
                new_details["chip"] = True
            parts = [cb.text() for cb in self.ed_repair_cbs if cb.isChecked()]
            work_parts.extend(parts)
            new_details["parts"] = parts
            flags = []
            if self.ed_l_full.isChecked():
                flags.append("Полный")
            if self.ed_l_new.isChecked():
                flags.append("Новый")
            if self.ed_l_writeoff.isChecked():
                flags.append("Списать")
            work_parts.extend(flags)
            new_details["flags"] = flags
        else:
            if self.ed_i_refill.isChecked():
                is_orig = self.ed_i_orig.isChecked()
                ink_t = "оригинал" if is_orig else "совместимые"
                new_details["refill"] = True
                new_details["ink_type"] = ink_t
                if self.ed_i_ml_chk.isChecked():
                    ml = int(self.ed_i_ml_spin.value())
                    new_details["ink_ml"] = ml
                    if is_orig:
                        work_parts.append(f"Заправка (оригинал, {ml} мл)")
                    else:
                        work_parts.append(f"Заправка ({ml} мл)")
                else:
                    work_parts.append("Заправка (оригинал)" if is_orig else "Заправка")
            parts = [cb.text() for cb in self.ed_ink_cbs if cb.isChecked()]
            work_parts.extend(parts)
            new_details["parts"] = parts
            flags = []
            if self.ed_i_new.isChecked():
                flags.append("Новый")
            if self.ed_i_writeoff.isChecked():
                flags.append("Списать")
            work_parts.extend(flags)
            new_details["flags"] = flags

        extra = self.ed_extra.text().strip()
        if extra:
            work_parts.append(extra)
            new_details["extra"] = extra

        work_text = ", ".join(work_parts)

        if not org or not cart or not work_text:
            QMessageBox.warning(self, "Проверка", "Укажите Клиента, Картридж и хотя бы одну работу.")
            return

        updated = dict(self.record)
        orig_org_raw = str(self.record.get("org") or "").strip()
        orig_org_cmp = "__fl__" if is_individual_client(orig_org_raw) else orig_org_raw.lower()
        new_org_cmp = "__fl__" if is_individual_client(org) else org.lower()
        if orig_org_cmp != new_org_cmp:
            # Client changed explicitly: force recalculation (or explicit write for Физ. лицо) instead of keeping stale org_explicit=0!
            updated["org_explicit"] = 1 if is_individual_client(org) else -1
        updated["org"] = org
        updated["cartridge"] = cart
        updated["number"] = num
        updated["work"] = work_text
        updated["master"] = self.ed_master.currentText().strip()
        updated["date_str"] = self.ed_date.text().strip()
        wear_val = self.ed_wear.value()
        rec_parts_ed = self.ed_wear.recommended_parts()
        if wear_val in (1, 2) and rec_parts_ed:
            new_details["recommended_parts"] = rec_parts_ed
        updated["wear"] = wear_val
        updated["comment"] = self.ed_comment.text().strip()
        updated["details_json"] = json.dumps(new_details, ensure_ascii=False)
        updated["is_inkjet"] = not is_laser

        self.record_edited.emit(updated)
        self.accept()
