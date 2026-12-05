import re
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QDate, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from app.cache_db import CacheDB, is_individual_client
from app.config import AppConfig
from app.widgets import (
    FL_DISPLAY,
    LiveSearchBox,
    ThemedCalendarWidget,
    apply_rounded_popup_mask,
    make_nav_chevron_icon,
)
from app.workload_engine import (
    DRAG_GRACE_SECONDS,
    WORKLOAD_ADMIN_PASSWORD,
    drag_remaining_seconds,
    CalendarFetchThread,
    ProductionCalendarCache,
    WorkloadStore,
    build_day_power_segments,
    check_slot_availability,
    collect_month_grid,
    collect_two_weeks_weekdays,
    compute_day_free_gaps,
    compute_day_overview_info,
    compute_schedule,
    fmt_hhmm,
    format_date_long_ru,
    format_day_column_title,
    format_month_year_ru,
    format_short_day_ru,
    get_day_hour_statuses,
    load_workload_settings,
    parse_iso_date,
    save_workload_settings,
)


def _qdate_to_date(qd: QDate) -> date:
    return date(qd.year(), qd.month(), qd.day())


def _date_to_qdate(d: date) -> QDate:
    return QDate(d.year, d.month, d.day)


def _make_calendar_icon(size: int = 16, color_hex: str = "#145A32") -> QIcon:
    S = max(32, int(size) * 2)
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(S / 100.0, S / 100.0)
    col = QColor(color_hex)
    p.setPen(QPen(col, 6.0))
    p.setBrush(QColor("#FFFFFF"))
    p.drawRoundedRect(QRectF(12, 20, 76, 68), 12, 12)
    p.setBrush(col)
    p.drawRoundedRect(QRectF(12, 20, 76, 20), 10, 10)
    p.setPen(QPen(col, 7.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawLine(QPointF(32, 10), QPointF(32, 24))
    p.drawLine(QPointF(68, 10), QPointF(68, 24))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#2E8B57"))
    for rx in (28, 50, 72):
        for ry in (54, 72):
            p.drawEllipse(QPointF(rx, ry), 4.5, 4.5)
    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def _make_view_mode_icon(size: int = 15, color_hex: str = "#145A32") -> QIcon:
    """Clean 2x2 rounded grid icon for the cyclic overview scale button."""
    S = max(32, int(size) * 2)
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(S / 100.0, S / 100.0)
    col = QColor(color_hex)
    p.setPen(QPen(col, 6.5))
    p.setBrush(QColor("#DDF4E6"))
    p.drawRoundedRect(QRectF(12, 12, 32, 32), 7, 7)
    p.drawRoundedRect(QRectF(56, 12, 32, 32), 7, 7)
    p.setBrush(QColor("#FDEBD0"))
    p.drawRoundedRect(QRectF(12, 56, 32, 32), 7, 7)
    p.setBrush(QColor("#FFFFFF"))
    p.drawRoundedRect(QRectF(56, 56, 32, 32), 7, 7)
    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


def _make_gear_icon(size: int = 16, color_hex: str = "#4D6257") -> QIcon:
    S = max(32, int(size) * 2)
    pix = QPixmap(S, S)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(S / 100.0, S / 100.0)
    col = QColor(color_hex)
    p.setPen(QPen(col, 8.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(50, 50), 22, 22)
    p.setPen(QPen(col, 10.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for i in range(8):
        p.save()
        p.translate(50, 50)
        p.rotate(i * 45)
        p.drawLine(QPointF(0, -30), QPointF(0, -40))
        p.restore()
    p.end()
    return QIcon(pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))


# ==================== MODERN ROUNDED VARIANT-B CALENDAR POPUP ====================
class _DateJumpPopup(QDialog):
    """
    Soft, rounded calendar popup using ThemedCalendarWidget with Variant B heat-map cell fills
    and hover tooltips ("Можем взять ещё ~N шт.").
    """

    date_picked = Signal(object)  # datetime.date

    def __init__(
        self,
        current_date: date,
        day_info_provider: Optional[Callable[[date], Optional[Dict[str, Any]]]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("WorkloadCalPopup")
        self.setStyleSheet("QDialog#WorkloadCalPopup { background: #FFFFFF; border: none; }")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self._cal = ThemedCalendarWidget(
            header_hex="#1E6F43",
            accent_hex="#198744",
            sel_hex="#D4EFDF",
            show_today_button=True,
            parent=self,
        )
        if day_info_provider is not None:
            self._cal.set_day_info_provider(day_info_provider)
        qd = _date_to_qdate(current_date)
        self._cal.setSelectedDate(qd)
        self._cal.setCurrentPage(current_date.year, current_date.month)
        self._cal.clicked.connect(self._on_clicked)
        lay.addWidget(self._cal)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        apply_rounded_popup_mask(self, 12.0)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_rounded_popup_mask(self, 12.0)

    def show_below(self, anchor_widget: QWidget) -> None:
        self.adjustSize()
        apply_rounded_popup_mask(self, 12.0)
        pos = anchor_widget.mapToGlobal(QPoint(0, anchor_widget.height() + 4))
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = min(pos.x(), avail.right() - self.width() - 6)
            y = pos.y()
            if y + self.height() > avail.bottom() - 6:
                y = anchor_widget.mapToGlobal(QPoint(0, 0)).y() - self.height() - 4
            self.move(max(avail.left() + 6, x), max(avail.top() + 6, y))
        else:
            self.move(pos)
        self.exec()

    def _on_clicked(self, qd: QDate) -> None:
        self.date_picked.emit(_qdate_to_date(qd))
        self.accept()


# ==================== SETTINGS DIALOG (Protected by Admin Password 55555) ====================
class WorkloadSettingsDialog(QDialog):
    def __init__(self, settings: Dict[str, Any], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._settings = dict(settings)
        self.setWindowTitle("Параметры расчёта загруженности")
        self.setFixedWidth(440)
        self.setObjectName("WorkloadSettingsDlg")
        self.setStyleSheet(
            "QDialog#WorkloadSettingsDlg { background: #F5F9F6; }"
            "QFrame#SettingsCard { background: #FFFFFF; border: 1px solid #CFDCD4; border-radius: 8px; }"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        card = QFrame()
        card.setObjectName("SettingsCard")
        form = QFormLayout(card)
        form.setContentsMargins(14, 12, 14, 12)
        form.setSpacing(9)

        self.sp_start_h = QSpinBox()
        self.sp_start_h.setRange(7, 12)
        self.sp_start_h.setSuffix(":00")
        self.sp_start_h.setFixedHeight(28)
        self.sp_start_h.setMinimumWidth(94)
        self.sp_start_h.setValue(int(self._settings["work_start_min"]) // 60)

        self.sp_end_h = QSpinBox()
        self.sp_end_h.setRange(15, 22)
        self.sp_end_h.setSuffix(":00")
        self.sp_end_h.setFixedHeight(28)
        self.sp_end_h.setMinimumWidth(94)
        self.sp_end_h.setValue(int(self._settings["work_end_min"]) // 60)

        hrs_row = QHBoxLayout()
        hrs_row.setSpacing(8)
        hrs_row.addWidget(QLabel("с"))
        hrs_row.addWidget(self.sp_start_h)
        hrs_row.addWidget(QLabel("до"))
        hrs_row.addWidget(self.sp_end_h)
        hrs_row.addStretch(1)

        self.sp_green = QSpinBox()
        self.sp_green.setRange(10, 300)
        self.sp_green.setSuffix(" шт./день")
        self.sp_green.setFixedHeight(28)
        self.sp_green.setMinimumWidth(120)
        self.sp_green.setValue(int(self._settings.get("green_day_limit", 60)))

        self.sp_orange = QSpinBox()
        self.sp_orange.setRange(15, 400)
        self.sp_orange.setSuffix(" шт./день")
        self.sp_orange.setFixedHeight(28)
        self.sp_orange.setMinimumWidth(120)
        self.sp_orange.setValue(int(self._settings.get("orange_day_limit", 80)))

        self.sp_red = QSpinBox()
        self.sp_red.setRange(20, 500)
        self.sp_red.setSuffix(" шт./день")
        self.sp_red.setFixedHeight(28)
        self.sp_red.setMinimumWidth(120)
        self.sp_red.setValue(int(self._settings.get("red_day_limit", 100)))

        self.sp_hard = QSpinBox()
        self.sp_hard.setRange(25, 600)
        self.sp_hard.setSuffix(" шт./день")
        self.sp_hard.setFixedHeight(28)
        self.sp_hard.setMinimumWidth(120)
        self.sp_hard.setValue(int(self._settings.get("hard_day_limit", 120)))

        self.sp_lunch_drop = QSpinBox()
        self.sp_lunch_drop.setRange(0, 75)
        self.sp_lunch_drop.setSingleStep(5)
        self.sp_lunch_drop.setSuffix(" %")
        self.sp_lunch_drop.setFixedHeight(28)
        self.sp_lunch_drop.setMinimumWidth(120)
        drop_pct = int(round((1.0 - float(self._settings["lunch_speed_factor"])) * 100.0))
        self.sp_lunch_drop.setValue(max(0, min(75, drop_pct)))

        form.addRow("Рабочие часы:", hrs_row)
        form.addRow("Норма (зелёный):", self.sp_green)
        form.addRow("Плотно (оранжевый):", self.sp_orange)
        form.addRow("Согласование (красный):", self.sp_red)
        form.addRow("Потолок дня (стоп):", self.sp_hard)
        form.addRow("Снижение в обед (12–13, 14–15):", self.sp_lunch_drop)
        root.addWidget(card)

        note = QLabel(
            "Пороги автоматически пересчитываются на любое окно времени с учётом обеда (-25%). "
            "Заказы на 09:00 ставятся на выполнение на предыдущий рабочий день до 18:00."
        )
        note.setWordWrap(True)
        note.setStyleSheet("QLabel { color: #566573; font-size: 8.3pt; background: transparent; border: none; }")
        root.addWidget(note)

        btns = QHBoxLayout()
        btns.addStretch(1)
        b_cancel = QPushButton("Отмена")
        b_cancel.setFixedHeight(28)
        b_cancel.clicked.connect(self.reject)
        b_save = QPushButton("Сохранить")
        b_save.setObjectName("PrimaryBtn")
        b_save.setFixedHeight(28)
        b_save.clicked.connect(self._on_save)
        btns.addWidget(b_cancel)
        btns.addWidget(b_save)
        root.addLayout(btns)

    def _on_save(self) -> None:
        st_h = self.sp_start_h.value()
        en_h = self.sp_end_h.value()
        if en_h <= st_h + 2:
            QMessageBox.warning(self, "Проверка", "Конец рабочего дня должен быть минимум на 3 часа позже начала.")
            return
        g = self.sp_green.value()
        o = self.sp_orange.value()
        r = self.sp_red.value()
        h = self.sp_hard.value()
        if not (g < o < r < h):
            QMessageBox.warning(
                self,
                "Проверка порогов",
                "Пороги должны идти строго по возрастанию: Норма < Плотно < Согласование < Потолок.",
            )
            return
        self._settings["work_start_min"] = st_h * 60
        self._settings["work_end_min"] = en_h * 60
        self._settings["green_day_limit"] = g
        self._settings["orange_day_limit"] = o
        self._settings["red_day_limit"] = r
        self._settings["hard_day_limit"] = h
        self._settings["lunch_speed_factor"] = max(0.25, min(1.0, 1.0 - self.sp_lunch_drop.value() / 100.0))
        self.accept()

    def result_settings(self) -> Dict[str, Any]:
        return dict(self._settings)


# ==================== ADD / EDIT ENTRY DIALOG ====================
class WorkloadEntryDialog(QDialog):
    """
    Clean add/edit popup for a cartridge batch:
    - Client (LiveSearchBox from org catalog + Физ. лицо)
    - Quantity (QSpinBox + wide +1/+2/+5/+10 buttons)
    - Variant-B Calendar Picker + TWO editable dropdown fields [ Hours ▼ ] : [ Minutes ▼ ]
    - Live validation: 09:00 -> prev workday 18:00; immovable agreed orders; >100 -> "НАДО СОГЛАСОВАТЬ!"; >120 -> blocked!
    """

    def __init__(
        self,
        cache_db: CacheDB,
        cal: ProductionCalendarCache,
        settings: Dict[str, Any],
        all_entries: List[Dict[str, Any]],
        initial_date: date,
        initial_min: int,
        initial_qty: int = 5,
        edit_entry: Optional[Dict[str, Any]] = None,
        day_info_provider: Optional[Callable[[date], Optional[Dict[str, Any]]]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._cache_db = cache_db
        self._cal = cal
        self._settings = settings
        self._all_entries = list(all_entries or [])
        self._edit_entry = dict(edit_entry) if edit_entry else None
        self._exclude_uid = str(self._edit_entry.get("entry_uid") or "") if self._edit_entry else ""
        self._day_info_provider = day_info_provider
        self._selected_date: date = initial_date
        self._suggested_date: date = initial_date
        self._suggested_min: int = initial_min
        self._last_check: Dict[str, Any] = {}
        self._updating_time_ui: bool = False
        self.deleted_requested: bool = False

        self.setWindowTitle("Редактировать запись" if self._edit_entry else "Добавить партию картриджей")
        self.setFixedWidth(492)
        self.setObjectName("WorkloadEntryDlg")
        self.setStyleSheet(
            "QDialog#WorkloadEntryDlg { background: #F5F9F6; }"
            "QFrame#EntryCard { background: #FFFFFF; border: 1px solid #CFDCD4; border-radius: 9px; }"
        )

        self._build_ui(initial_min, initial_qty)
        self._refresh_hour_dropdown_badges()
        self._recompute_hint()

    def _build_ui(self, initial_min: int, initial_qty: int) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        card = QFrame()
        card.setObjectName("EntryCard")
        form = QFormLayout(card)
        form.setContentsMargins(14, 12, 14, 12)
        form.setSpacing(9)

        self.client_box = LiveSearchBox(
            placeholder="Организация или Физ. лицо...",
            pinned_items=[FL_DISPLAY],
            select_all_on_focus=True,
            open_on_empty_click=True,
        )
        try:
            self.client_box.set_items(self._cache_db.get_all_orgs(by_frequency=True), keep_text=False)
        except Exception:
            pass
        if self._edit_entry:
            cl = str(self._edit_entry.get("client") or "")
            self.client_box.setText(FL_DISPLAY if is_individual_client(cl) else cl)
        form.addRow("Клиент:", self.client_box)

        qty_row = QHBoxLayout()
        qty_row.setSpacing(6)
        self.sp_qty = QSpinBox()
        self.sp_qty.setRange(1, 500)
        self.sp_qty.setFixedHeight(28)
        self.sp_qty.setMinimumWidth(86)
        self.sp_qty.setSuffix(" шт.")
        start_q = int(self._edit_entry.get("qty") or 5) if self._edit_entry else max(1, int(initial_qty or 5))
        self.sp_qty.setValue(start_q)
        self.sp_qty.valueChanged.connect(self._on_qty_changed)
        qty_row.addWidget(self.sp_qty)

        for step in (1, 2, 5, 10):
            b = QPushButton(f"+{step}")
            b.setFixedHeight(27)
            b.setMinimumWidth(46)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background: #F0F5F2; color: #145A32; border: 1px solid #C5D8CD; "
                "border-radius: 5px; font-weight: 700; padding: 0 7px; }"
                "QPushButton:hover { background: #D4EFDF; border-color: #198744; }"
            )
            b.clicked.connect(lambda _c=False, s=step: self.sp_qty.setValue(min(500, self.sp_qty.value() + s)))
            qty_row.addWidget(b)
        qty_row.addStretch(1)
        form.addRow("Количество:", qty_row)

        dt_row = QHBoxLayout()
        dt_row.setSpacing(6)
        self.btn_date = QPushButton(format_date_long_ru(self._selected_date))
        self.btn_date.setIcon(_make_calendar_icon(15))
        self.btn_date.setIconSize(QSize(15, 15))
        self.btn_date.setFixedHeight(28)
        self.btn_date.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_date.setStyleSheet(
            "QPushButton { background: #FFFFFF; color: #1C2833; border: 1px solid #BDCAC2; border-radius: 5px; padding: 0 10px; font-weight: 600; text-align: left; }"
            "QPushButton:hover { background: #F0F6F2; border-color: #198744; }"
        )
        self.btn_date.clicked.connect(self._open_date_popup)

        ws_h = int(self._settings["work_start_min"]) // 60
        we_h = int(self._settings["work_end_min"]) // 60
        init_h = max(ws_h, min(we_h, int(initial_min) // 60))
        init_m = 0 if init_h in (ws_h, we_h) else (int(initial_min) % 60)

        combo_qss = (
            "QComboBox { background: #FFFFFF; color: #145A32; border: 1px solid #BDCAC2; "
            "border-radius: 5px; padding: 0 6px; font-weight: 700; font-size: 9.2pt; }"
            "QComboBox:hover, QComboBox:focus { border-color: #198744; }"
        )

        self.hour_combo = QComboBox()
        self.hour_combo.setEditable(True)
        self.hour_combo.setInsertPolicy(getattr(getattr(QComboBox, "InsertPolicy", QComboBox), "NoInsert"))
        self.hour_combo.setFixedHeight(28)
        self.hour_combo.setFixedWidth(68)
        self.hour_combo.setStyleSheet(combo_qss)
        self.hour_combo.setMaxVisibleItems(12)
        if self.hour_combo.view() is not None:
            self.hour_combo.view().setMinimumWidth(168)
        for hr in range(ws_h, we_h + 1):
            self.hour_combo.addItem(f"{hr:02d}", hr)
        self.hour_combo.setCurrentIndex(max(0, init_h - ws_h))
        self.hour_combo.setEditText(f"{init_h:02d}")
        self.hour_combo.activated.connect(self._on_hour_activated)
        self.hour_combo.editTextChanged.connect(self._on_time_text_edited)

        colon_lbl = QLabel(":")
        colon_lbl.setStyleSheet("QLabel { font-weight: 800; font-size: 10.5pt; color: #145A32; background: transparent; border: none; }")

        self.min_combo = QComboBox()
        self.min_combo.setEditable(True)
        self.min_combo.setInsertPolicy(getattr(getattr(QComboBox, "InsertPolicy", QComboBox), "NoInsert"))
        self.min_combo.setFixedHeight(28)
        self.min_combo.setFixedWidth(66)
        self.min_combo.setStyleSheet(combo_qss)
        for mv in (0, 15, 30, 45):
            self.min_combo.addItem(f"{mv:02d}", mv)
        self.min_combo.setEditText(f"{init_m:02d}")
        self.min_combo.activated.connect(self._on_min_activated)
        self.min_combo.editTextChanged.connect(self._on_time_text_edited)

        lbl_k = QLabel("к:")
        lbl_k.setStyleSheet("QLabel { color: #3E564A; font-weight: 600; background: transparent; border: none; }")

        dt_row.addWidget(self.btn_date, 1)
        dt_row.addWidget(lbl_k)
        dt_row.addWidget(self.hour_combo)
        dt_row.addWidget(colon_lbl)
        dt_row.addWidget(self.min_combo)
        form.addRow("Дата и время:", dt_row)

        self.ed_comment = QLineEdit(str(self._edit_entry.get("comment") or "") if self._edit_entry else "")
        self.ed_comment.setFixedHeight(28)
        self.ed_comment.setPlaceholderText("Необязательно (например: цветные, с ремонтом)...")
        form.addRow("Примечание:", self.ed_comment)

        root.addWidget(card)

        self.prev_day_banner = QLabel("")
        self.prev_day_banner.setWordWrap(True)
        self.prev_day_banner.setVisible(False)
        self.prev_day_banner.setStyleSheet(
            "QLabel { background: #EBF5FB; color: #1B4F72; border: 1px solid #AED6F1; "
            "border-radius: 7px; padding: 6px 10px; font-size: 8.5pt; font-weight: 600; }"
        )
        root.addWidget(self.prev_day_banner)

        self.hint_frame = QFrame()
        self.hint_frame.setObjectName("SlotHintFrame")
        h_lay = QHBoxLayout(self.hint_frame)
        h_lay.setContentsMargins(10, 7, 10, 7)
        h_lay.setSpacing(8)
        self.hint_lbl = QLabel("")
        self.hint_lbl.setWordWrap(True)
        self.hint_lbl.setStyleSheet("QLabel { font-size: 8.6pt; font-weight: 600; background: transparent; border: none; }")
        self.btn_take_slot = QPushButton("")
        self.btn_take_slot.setFixedHeight(26)
        self.btn_take_slot.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_take_slot.setVisible(False)
        self.btn_take_slot.setStyleSheet(
            "QPushButton { background: #E67E22; color: #FFFFFF; border: none; border-radius: 5px; padding: 0 10px; font-weight: 700; font-size: 8.3pt; }"
            "QPushButton:hover { background: #CA6F1E; }"
        )
        self.btn_take_slot.clicked.connect(self._apply_suggested_slot)
        h_lay.addWidget(self.hint_lbl, 1)
        h_lay.addWidget(self.btn_take_slot)
        root.addWidget(self.hint_frame)

        btns = QHBoxLayout()
        btns.setSpacing(8)
        if self._edit_entry:
            b_del = QPushButton("Удалить")
            b_del.setFixedHeight(30)
            b_del.setCursor(Qt.CursorShape.PointingHandCursor)
            b_del.setStyleSheet(
                "QPushButton { background: #FDEDEC; color: #922B21; border: 1px solid #F5B7B1; border-radius: 6px; padding: 0 12px; font-weight: 600; }"
                "QPushButton:hover { background: #FADBD8; }"
            )
            b_del.clicked.connect(self._on_delete)
            btns.addWidget(b_del)

        btns.addStretch(1)
        b_cancel = QPushButton("Отмена")
        b_cancel.setFixedHeight(30)
        b_cancel.clicked.connect(self.reject)
        self.btn_ok = QPushButton("Сохранить" if self._edit_entry else "Добавить")
        self.btn_ok.setObjectName("PrimaryBtn")
        self.btn_ok.setFixedHeight(30)
        self.btn_ok.setMinimumWidth(116)
        self.btn_ok.clicked.connect(self._on_accept)
        btns.addWidget(b_cancel)
        btns.addWidget(self.btn_ok)
        root.addLayout(btns)

    def _parsed_hour_min(self) -> Tuple[int, int]:
        ws_h = int(self._settings["work_start_min"]) // 60
        we_h = int(self._settings["work_end_min"]) // 60
        h_raw = re.sub(r"[^0-9]", "", str(self.hour_combo.currentText() or "").split()[0])
        m_raw = re.sub(r"[^0-9]", "", str(self.min_combo.currentText() or ""))
        try:
            hr = int(h_raw[:2]) if h_raw else ws_h
        except ValueError:
            hr = ws_h
        hr = max(ws_h, min(we_h, hr))
        try:
            mv = int(m_raw[:2]) if m_raw else 0
        except ValueError:
            mv = 0
        mv = max(0, min(59, mv))
        if hr in (ws_h, we_h):
            mv = 0
        return hr, mv

    def _set_hour_min_ui(self, minutes_total: int) -> None:
        ws_h = int(self._settings["work_start_min"]) // 60
        we_h = int(self._settings["work_end_min"]) // 60
        hr = max(ws_h, min(we_h, int(minutes_total) // 60))
        mv = 0 if hr in (ws_h, we_h) else max(0, min(59, int(minutes_total) % 60))
        self._updating_time_ui = True
        try:
            self.hour_combo.setEditText(f"{hr:02d}")
            self.min_combo.setEditText(f"{mv:02d}")
            self.min_combo.setEnabled(hr not in (ws_h, we_h))
        finally:
            self._updating_time_ui = False

    def _refresh_hour_dropdown_badges(self) -> None:
        ws_h = int(self._settings["work_start_min"]) // 60
        we_h = int(self._settings["work_end_min"]) // 60
        qty = int(self.sp_qty.value())
        statuses = get_day_hour_statuses(
            picked_date=self._selected_date,
            qty=qty,
            entries=self._all_entries,
            cal=self._cal,
            settings=self._settings,
            exclude_uid=self._exclude_uid,
        )
        cur_txt = self.hour_combo.currentText()
        self._updating_time_ui = True
        try:
            for idx, hr in enumerate(range(ws_h, we_h + 1)):
                st = statuses.get(hr, "green")
                if hr == ws_h:
                    lbl = f"{hr:02d}  (на пред. день)"
                    col = QColor("#1B4F72")
                elif st == "green":
                    lbl = f"{hr:02d}"
                    col = QColor("#145A32")
                elif st == "orange":
                    lbl = f"{hr:02d}  (плотно)"
                    col = QColor("#B9770E")
                elif st == "red_agree":
                    lbl = f"{hr:02d}  (перегруз!)"
                    col = QColor("#C0392B")
                else:
                    lbl = f"{hr:02d}  (занято)"
                    col = QColor("#922B21")
                self.hour_combo.setItemText(idx, lbl)
                self.hour_combo.setItemData(idx, col, Qt.ItemDataRole.ForegroundRole)
            digits = re.sub(r"[^0-9]", "", str(cur_txt or "").split()[0])
            if digits:
                self.hour_combo.setEditText(digits[:2].zfill(2))
        finally:
            self._updating_time_ui = False

    def _on_hour_activated(self, idx: int) -> None:
        hr_val = self.hour_combo.itemData(idx)
        if hr_val is None:
            return
        ws_h = int(self._settings["work_start_min"]) // 60
        we_h = int(self._settings["work_end_min"]) // 60
        hr = int(hr_val)
        self._updating_time_ui = True
        try:
            self.hour_combo.setEditText(f"{hr:02d}")
            if hr in (ws_h, we_h):
                self.min_combo.setEditText("00")
                self.min_combo.setEnabled(False)
            else:
                self.min_combo.setEnabled(True)
        finally:
            self._updating_time_ui = False
        self._recompute_hint()

    def _on_min_activated(self, idx: int) -> None:
        mv_val = self.min_combo.itemData(idx)
        if mv_val is None:
            return
        self._updating_time_ui = True
        try:
            self.min_combo.setEditText(f"{int(mv_val):02d}")
        finally:
            self._updating_time_ui = False
        self._recompute_hint()

    def _on_time_text_edited(self, _txt: str) -> None:
        if self._updating_time_ui:
            return
        ws_h = int(self._settings["work_start_min"]) // 60
        we_h = int(self._settings["work_end_min"]) // 60
        hr, _mv = self._parsed_hour_min()
        if hr in (ws_h, we_h):
            self._updating_time_ui = True
            try:
                self.min_combo.setEditText("00")
                self.min_combo.setEnabled(False)
            finally:
                self._updating_time_ui = False
        else:
            self.min_combo.setEnabled(True)
        self._recompute_hint()

    def _on_qty_changed(self, _v: int) -> None:
        self._refresh_hour_dropdown_badges()
        self._recompute_hint()

    def _open_date_popup(self) -> None:
        pop = _DateJumpPopup(
            self._selected_date,
            day_info_provider=self._day_info_provider,
            parent=self,
        )
        pop.date_picked.connect(self._set_selected_date)
        pop.show_below(self.btn_date)

    def _set_selected_date(self, d: date) -> None:
        self._selected_date = d
        self.btn_date.setText(format_date_long_ru(d))
        self._refresh_hour_dropdown_badges()
        self._recompute_hint()

    def _apply_suggested_slot(self) -> None:
        self._selected_date = self._suggested_date
        self.btn_date.setText(format_date_long_ru(self._selected_date))
        self._set_hour_min_ui(self._suggested_min)
        self._refresh_hour_dropdown_badges()
        self._recompute_hint()

    def _recompute_hint(self) -> None:
        hr, mv = self._parsed_hour_min()
        cur_min = hr * 60 + mv
        qty = int(self.sp_qty.value())
        info = check_slot_availability(
            req_date=self._selected_date,
            req_min=cur_min,
            qty=qty,
            entries=self._all_entries,
            cal=self._cal,
            settings=self._settings,
            exclude_uid=self._exclude_uid,
        )
        self._last_check = info
        self._suggested_date = info["suggested_date"]
        self._suggested_min = info["suggested_min"]

        today = date.today()
        if info.get("rolled_to_prev_day"):
            ex_d = info["exec_date"]
            ex_m = info["exec_due_min"]
            self.prev_day_banner.setText(
                f"Заказ к 09:00 → выполнение ставится на предыдущий рабочий день: {format_day_column_title(ex_d, today)} до {fmt_hhmm(ex_m)}."
            )
            self.prev_day_banner.setVisible(True)
        else:
            self.prev_day_banner.setVisible(False)

        st = info["status"]
        base_ok_lbl = "Сохранить" if self._edit_entry else "Добавить"

        if st == "green":
            self.hint_frame.setStyleSheet(
                "QFrame#SlotHintFrame { background: #EAFAF1; border: 1px solid #82E0AA; border-radius: 7px; }"
            )
            self.hint_lbl.setStyleSheet(
                "QLabel { color: #145A32; font-size: 8.6pt; font-weight: 600; background: transparent; border: none; }"
            )
            self.hint_lbl.setText(info["reason"])
            self.btn_take_slot.setVisible(False)
            self.btn_ok.setEnabled(True)
            self.btn_ok.setText(base_ok_lbl)
            self.btn_ok.setStyleSheet("")
        elif st == "orange":
            self.hint_frame.setStyleSheet(
                "QFrame#SlotHintFrame { background: #FEF5E7; border: 1px solid #F5B041; border-radius: 7px; }"
            )
            self.hint_lbl.setStyleSheet(
                "QLabel { color: #9A5B06; font-size: 8.6pt; font-weight: 600; background: transparent; border: none; }"
            )
            self.hint_lbl.setText(info["reason"])
            self.btn_take_slot.setVisible(False)
            self.btn_ok.setEnabled(True)
            self.btn_ok.setText(base_ok_lbl)
            self.btn_ok.setStyleSheet("")
        elif st == "red_agree":
            self.hint_frame.setStyleSheet(
                "QFrame#SlotHintFrame { background: #FDEDEC; border: 1.5px solid #E74C3C; border-radius: 7px; }"
            )
            self.hint_lbl.setStyleSheet(
                "QLabel { color: #922B21; font-size: 8.6pt; font-weight: 700; background: transparent; border: none; }"
            )
            self.hint_lbl.setText(info["reason"])
            sug_d = info["suggested_date"]
            sug_m = info["suggested_min"]
            if sug_d != info["exec_date"] or sug_m != info["exec_due_min"]:
                self.btn_take_slot.setText(f"Взять {fmt_hhmm(sug_m)}")
                self.btn_take_slot.setVisible(True)
            else:
                self.btn_take_slot.setVisible(False)
            self.btn_ok.setEnabled(True)
            self.btn_ok.setText("Сохранить (соглас.)" if self._edit_entry else "Добавить (согласовано)")
            self.btn_ok.setStyleSheet(
                "QPushButton { background: #C0392B; color: #FFFFFF; border: 1px solid #922B21; "
                "border-radius: 6px; padding: 0 12px; font-weight: 700; }"
                "QPushButton:hover { background: #A93226; }"
            )
        else:
            self.hint_frame.setStyleSheet(
                "QFrame#SlotHintFrame { background: #FDEDEC; border: 1.5px solid #E74C3C; border-radius: 7px; }"
            )
            self.hint_lbl.setStyleSheet(
                "QLabel { color: #922B21; font-size: 8.6pt; font-weight: 700; background: transparent; border: none; }"
            )
            sug_d = info["suggested_date"]
            sug_m = info["suggested_min"]
            sug_day = format_day_column_title(sug_d, today)
            self.hint_lbl.setText(f"{info['reason']} Ближайшее окно: {sug_day} к {fmt_hhmm(sug_m)}.")
            self.btn_take_slot.setText(f"Взять {fmt_hhmm(sug_m)}")
            self.btn_take_slot.setVisible(True)
            self.btn_ok.setEnabled(False)
            self.btn_ok.setText(base_ok_lbl)
            self.btn_ok.setStyleSheet("")

    def _on_delete(self) -> None:
        ans = QMessageBox.question(
            self,
            "Удалить запись",
            "Удалить эту запись со шкалы загруженности?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.deleted_requested = True
            self.accept()

    def _on_accept(self) -> None:
        if not self._last_check.get("can_submit", False):
            return
        raw_cl = self.client_box.text().strip()
        if not raw_cl:
            raw_cl = FL_DISPLAY
        elif is_individual_client(raw_cl):
            raw_cl = FL_DISPLAY

        exec_d = self._last_check.get("exec_date", self._selected_date)
        exec_m = int(self._last_check.get("exec_due_min", self._parsed_hour_min()[0] * 60 + self._parsed_hour_min()[1]))
        comment = self.ed_comment.text().strip()
        if self._last_check.get("rolled_to_prev_day"):
            tag = f"к 09:00 {format_day_column_title(self._selected_date, date.today())}"
            if "09:00" not in comment:
                comment = f"{tag}; {comment}" if comment else tag

        self._final_date = exec_d
        self._final_min = exec_m
        self._final_client = raw_cl
        self._final_qty = int(self.sp_qty.value())
        self._final_comment = comment
        self.accept()

    def result_payload(self) -> Dict[str, Any]:
        return {
            "work_date": self._final_date,
            "start_min": self._final_min,
            "client": self._final_client,
            "qty": self._final_qty,
            "comment": self._final_comment,
        }


# ==================== 5-DAY VERTICAL BOARD (09:00 TOP -> 18:00 BOTTOM, SCALES WITH WINDOW!) ====================
class WorkloadBoardWidget(QWidget):
    """
    Minimalist 5-day vertical workload canvas (QPainter):
    - Time axis runs naturally TOP-TO-BOTTOM: 09:00 at top -> 18:00 at bottom
    - Expands smoothly to 100% of available height & width when window is resized/maximized
    - Fresh orders (< 5 min after creation) can be dragged with LMB to another day/time with live preview
    - Older orders (> 5 min) are protected from accidental dragging (editable via click)
    """

    free_slot_clicked = Signal(object, int, int)       # date, due_min, approx_qty
    entry_clicked = Signal(str)                        # entry_uid
    entry_drag_dropped = Signal(str, object, int, dict)  # entry_uid, picked_date, picked_min, slot_info
    pan_days_requested = Signal(int)                   # delta working days (-1 or +1)

    AXIS_W = 54
    PAD_TOP = 4
    PAD_RIGHT = 6
    PAD_BOTTOM = 6
    HEADER_H = 34
    COL_GAP = 10

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(760, 420)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._days: List[date] = []
        self._center_highlight_date: Optional[date] = None
        self._segments_by_date: Dict[date, List[Dict[str, Any]]] = {}
        self._gaps_by_date: Dict[date, List[Dict[str, Any]]] = {}
        self._all_entries: List[Dict[str, Any]] = []
        self._cal: Optional[ProductionCalendarCache] = None
        self._settings: Dict[str, Any] = {}

        self._order_hit_rects: List[Tuple[QRectF, Dict[str, Any], date]] = []
        self._gap_hit_rects: List[Tuple[QRectF, Dict[str, Any], date]] = []
        self._hover_gap_key: Optional[Tuple[date, float]] = None
        self._hover_entry_uid: str = ""

        # Pan-by-drag state (empty space only)
        self._drag_start_x: Optional[int] = None
        self._drag_accum_x: float = 0.0
        self._did_pan_drag: bool = False

        # Order Drag & Drop state (fresh < 5 min entries only)
        self._press_pos: Optional[QPoint] = None
        self._pressed_order: Optional[Dict[str, Any]] = None
        self._pressed_order_date: Optional[date] = None
        self._drag_locked_notified: bool = False
        self._drag_order: Optional[Dict[str, Any]] = None
        self._drag_origin_date: Optional[date] = None
        self._drag_preview_date: Optional[date] = None
        self._drag_preview_min: int = 0
        self._drag_preview_info: Optional[Dict[str, Any]] = None

    def sizeHint(self) -> QSize:
        return QSize(940, 560)

    def set_board_data(
        self,
        days: List[date],
        segments_by_date: Dict[date, List[Dict[str, Any]]],
        cal: ProductionCalendarCache,
        settings: Dict[str, Any],
        center_highlight_date: Optional[date] = None,
        all_entries: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        self._days = list(days or [])
        self._segments_by_date = segments_by_date or {}
        self._all_entries = list(all_entries or [])
        self._cal = cal
        self._settings = dict(settings)
        self._center_highlight_date = center_highlight_date
        self._cancel_order_drag(redraw=False)
        now_dt = datetime.now()
        self._gaps_by_date = {
            d: compute_day_free_gaps(d, self._segments_by_date.get(d, []), cal, self._settings, now_dt=now_dt)
            for d in self._days
        }
        self.update()

    def _cancel_order_drag(self, redraw: bool = True) -> None:
        self._press_pos = None
        self._pressed_order = None
        self._pressed_order_date = None
        self._drag_locked_notified = False
        self._drag_order = None
        self._drag_origin_date = None
        self._drag_preview_date = None
        self._drag_preview_min = 0
        self._drag_preview_info = None
        if redraw:
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()

    def _y_for_minute(self, m: float, body_top: float, body_bottom: float) -> float:
        """09:00 at top (body_top) -> 18:00 at bottom (body_bottom)."""
        ws = float(self._settings.get("work_start_min", 540))
        we = float(self._settings.get("work_end_min", 1080))
        span = max(60.0, we - ws)
        ratio = max(0.0, min(1.0, (float(m) - ws) / span))
        return body_top + ratio * (body_bottom - body_top)

    def _minute_for_y(self, y: float, body_top: float, body_bottom: float, allow_start: bool = False) -> int:
        ws = float(self._settings.get("work_start_min", 540))
        we = float(self._settings.get("work_end_min", 1080))
        h = max(1.0, body_bottom - body_top)
        ratio = max(0.0, min(1.0, (float(y) - body_top) / h))
        raw_m = ws + ratio * (we - ws)
        snapped = int(round(raw_m / 15.0) * 15)
        lo = int(ws) if allow_start else (int(ws) + 15)
        return max(lo, min(int(we), snapped))

    def _layout_geometry(self) -> Tuple[float, float, float, float]:
        col_count = max(1, len(self._days))
        avail_w = max(200.0, float(self.width()) - self.AXIS_W - self.PAD_RIGHT - self.COL_GAP * (col_count - 1))
        col_w = avail_w / col_count
        card_top = float(self.PAD_TOP)
        body_top = card_top + self.HEADER_H + 6.0
        body_bottom = float(self.height()) - self.PAD_BOTTOM - 6.0
        return col_w, card_top, body_top, body_bottom

    def _column_date_for_x(self, x: float) -> Optional[date]:
        if not self._days:
            return None
        col_w, _ct, _bt, _bb = self._layout_geometry()
        for idx, d in enumerate(self._days):
            cx = float(self.AXIS_W) + idx * (col_w + self.COL_GAP)
            if (cx - self.COL_GAP * 0.5) <= x <= (cx + col_w + self.COL_GAP * 0.5):
                return d
        return None

    def _column_rect_for_date(self, target_d: date) -> Optional[Tuple[float, float]]:
        if target_d not in self._days:
            return None
        col_w, _ct, _bt, _bb = self._layout_geometry()
        idx = self._days.index(target_d)
        cx = float(self.AXIS_W) + idx * (col_w + self.COL_GAP)
        return cx + 6.0, max(20.0, col_w - 12.0)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#EDF5F0"))

        self._order_hit_rects = []
        self._gap_hit_rects = []

        if not self._days:
            p.end()
            return

        col_w, card_top, body_top, body_bottom = self._layout_geometry()
        ws = int(self._settings.get("work_start_min", 540))
        we = int(self._settings.get("work_end_min", 1080))
        today = date.today()
        now_dt = datetime.now()
        now_m = now_dt.hour * 60.0 + now_dt.minute

        body_h = max(200.0, body_bottom - body_top)
        scale_f = max(1.0, min(1.22, body_h / 460.0))

        # 1. Left vertical time axis (09:00 at top -> 18:00 at bottom)
        axis_x = float(self.AXIS_W) - 8.0
        p.setPen(QPen(QColor("#8AA396"), 1.2))
        p.drawLine(QPointF(axis_x, body_top), QPointF(axis_x, body_bottom))

        f_axis = QFont("Segoe UI", round(8.5 * scale_f, 1))
        p.setFont(f_axis)
        start_hr = ws // 60
        end_hr = we // 60
        for hr in range(start_hr, end_hr + 1):
            y = self._y_for_minute(hr * 60.0, body_top, body_bottom)
            p.setPen(QPen(QColor("#8AA396"), 1.2))
            p.drawLine(QPointF(axis_x - 5.0, y), QPointF(axis_x, y))
            p.setPen(QColor("#3E564A"))
            p.drawText(QRectF(2, y - 10, axis_x - 9, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{hr:02d}:00")
            if hr < end_hr:
                y_half = self._y_for_minute(hr * 60.0 + 30.0, body_top, body_bottom)
                p.setPen(QPen(QColor("#B6C9BF"), 1.0))
                p.drawLine(QPointF(axis_x - 3.0, y_half), QPointF(axis_x, y_half))

        card_h = (body_bottom + 6.0) - card_top
        f_hdr = QFont("Segoe UI", round(9.5 * min(1.12, scale_f), 1))
        f_hdr.setBold(True)
        f_blk = QFont("Segoe UI", round(8.8 * scale_f, 1))
        f_blk.setBold(True)
        f_sub = QFont("Segoe UI", round(7.8 * scale_f, 1))
        f_now = QFont("Segoe UI", 8.0)
        f_now.setBold(True)

        sev_palette = {
            "green": ("#43A062", "#31804C"),
            "orange": ("#F08B23", "#D17112"),
            "red": ("#E05252", "#BD3838"),
        }

        drag_uid = str(self._drag_order.get("entry_uid") or "") if self._drag_order is not None else ""

        for idx, d in enumerate(self._days):
            cx = float(self.AXIS_W) + idx * (col_w + self.COL_GAP)
            card_rect = QRectF(cx, card_top, col_w, card_h)
            is_today = (d == today)
            is_center_hi = (self._center_highlight_date is not None and d == self._center_highlight_date)
            is_drag_col = (self._drag_order is not None and self._drag_preview_date == d)

            border_col = QColor("#198744") if (is_today or is_center_hi or is_drag_col) else QColor("#C6D8CE")
            border_w = 1.8 if is_drag_col else (1.6 if (is_today or is_center_hi) else 1.2)
            p.setPen(QPen(border_col, border_w))
            p.setBrush(QColor("#FAFEFB") if is_drag_col else QColor("#FFFFFF"))
            p.drawRoundedRect(card_rect, 9, 9)

            hdr_rect = QRectF(cx + 0.8, card_top + 0.8, col_w - 1.6, self.HEADER_H)
            hdr_bg = QColor("#D5E9DC") if (is_today or is_drag_col) else (QColor("#DFEFE5") if is_center_hi else QColor("#EBF3EE"))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(hdr_bg)
            p.drawRoundedRect(hdr_rect, 8, 8)
            p.drawRect(QRectF(hdr_rect.left(), hdr_rect.bottom() - 8, hdr_rect.width(), 8))

            p.setPen(QPen(QColor("#D0DFD6"), 1.0))
            p.drawLine(QPointF(cx + 1, card_top + self.HEADER_H), QPointF(cx + col_w - 1, card_top + self.HEADER_H))

            p.setFont(f_hdr)
            p.setPen(QColor("#145A32") if (is_today or is_center_hi or is_drag_col) else QColor("#243B30"))
            title_txt = format_day_column_title(d, today)
            if self._cal is not None and self._cal.is_short_day(d):
                title_txt += " · сокр."
            p.drawText(hdr_rect.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignCenter, title_txt)

            p.setPen(QPen(QColor("#F0F5F2"), 1.0))
            for hr in range(start_hr + 1, end_hr):
                gy = self._y_for_minute(hr * 60.0, body_top, body_bottom)
                p.drawLine(QPointF(cx + 5, gy), QPointF(cx + col_w - 5, gy))

            inner_x = cx + 6.0
            inner_w = max(20.0, col_w - 12.0)

            if self._cal is not None and self._cal.is_short_day(d):
                p_segs = build_day_power_segments(d, self._cal, self._settings)
                if p_segs and p_segs[-1][1] < we:
                    y_cut = self._y_for_minute(p_segs[-1][1], body_top, body_bottom)
                    if body_bottom > y_cut + 2:
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(QColor("#F4F6F5"))
                        p.drawRoundedRect(QRectF(inner_x, y_cut + 2.0, inner_w, body_bottom - y_cut - 2.0), 6, 6)

            for gap in self._gaps_by_date.get(d, []):
                y_top = self._y_for_minute(gap["start_min"], body_top, body_bottom)
                y_bot = self._y_for_minute(gap["end_min"], body_top, body_bottom)
                gh = y_bot - y_top
                if gh >= 6.0:
                    grect = QRectF(inner_x, y_top + 1.5, inner_w, max(4.0, gh - 3.0))
                    self._gap_hit_rects.append((grect, gap, d))
                    if self._drag_order is None and self._hover_gap_key == (d, float(gap["start_min"])):
                        p.setPen(QPen(QColor("#A3D9B5"), 1.2, Qt.PenStyle.DashLine))
                        p.setBrush(QColor("#F2FBF5"))
                        p.drawRoundedRect(grect, 6, 6)

            if is_today and now_m > ws + 1.0:
                clamped_now = min(float(we), now_m)
                y_top = self._y_for_minute(ws, body_top, body_bottom)
                y_bot = self._y_for_minute(clamped_now, body_top, body_bottom)
                ph = y_bot - y_top
                if ph >= 6.0:
                    past_rect = QRectF(inner_x, y_top + 1.5, inner_w, max(4.0, ph - 3.0))
                    p.setPen(QPen(QColor("#BFC9C4"), 1.0))
                    p.setBrush(QColor("#CFD7D3"))
                    p.drawRoundedRect(past_rect, 7, 7)

            for seg in self._segments_by_date.get(d, []):
                y_top = self._y_for_minute(seg["start_min"], body_top, body_bottom)
                y_bot = self._y_for_minute(seg["end_min"], body_top, body_bottom)
                raw_h = y_bot - y_top
                bh = max(4.0, raw_h - 3.0)
                brect = QRectF(inner_x, y_top + 1.5, inner_w, bh)
                self._order_hit_rects.append((brect, seg, d))

                is_being_dragged = bool(drag_uid and str(seg.get("entry_uid") or "") == drag_uid)
                is_past_blk = (d < today) or (is_today and float(seg["due_min"]) <= now_m)
                if is_past_blk:
                    bg_hex, bd_hex = "#A5B2AC", "#8E9C96"
                else:
                    bg_hex, bd_hex = sev_palette.get(str(seg.get("severity") or "green"), ("#43A062", "#31804C"))

                is_hov = bool(self._drag_order is None and self._hover_entry_uid and seg.get("entry_uid") == self._hover_entry_uid)
                fill_c = QColor(bg_hex).lighter(108) if is_hov else QColor(bg_hex)
                rad = min(7.0, bh / 2.0)

                if is_being_dragged:
                    fill_c.setAlpha(75)
                    p.setPen(QPen(QColor(bd_hex), 1.4, Qt.PenStyle.DashLine))
                    p.setBrush(fill_c)
                    p.drawRoundedRect(brect, rad, rad)
                else:
                    p.setPen(QPen(QColor("#145A32") if is_hov else QColor(bd_hex), 1.6 if is_hov else 1.1))
                    p.setBrush(fill_c)
                    p.drawRoundedRect(brect, rad, rad)

                main_lbl = f"{seg['client']} ({seg['qty_total']} шт.)"
                p.setFont(f_blk)
                txt_col = QColor("#FFFFFF")
                if is_being_dragged:
                    txt_col.setAlpha(150)
                p.setPen(txt_col)
                fm_b = QFontMetrics(f_blk)
                rem_drag = drag_remaining_seconds(str(seg.get("created_at") or ""), now_dt=now_dt)
                right_pad = 16 if (is_hov and rem_drag > 0 and bh >= 18.0) else 7
                elided = fm_b.elidedText(main_lbl, Qt.TextElideMode.ElideRight, int(max(12, inner_w - 7 - right_pad)))

                if bh >= 36.0 and seg.get("comment"):
                    p.drawText(brect.adjusted(7, 5, -right_pad, -16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, elided)
                    p.setFont(f_sub)
                    p.setPen(QColor("#EEF7F1"))
                    fm_s = QFontMetrics(f_sub)
                    c_el = fm_s.elidedText(str(seg["comment"]), Qt.TextElideMode.ElideRight, int(max(12, inner_w - 7 - right_pad)))
                    p.drawText(brect.adjusted(7, 22, -right_pad, -3), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, c_el)
                elif bh >= 15.0:
                    p.drawText(brect.adjusted(7, 0, -right_pad, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)

                # Subtle 3-dot drag handle on hover ONLY for freshly created orders (< 5 min)
                if is_hov and rem_drag > 0 and bh >= 18.0:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(255, 255, 255, 200))
                    gx = brect.right() - 8.5
                    gy_mid = brect.center().y()
                    for dy in (-4.5, 0.0, 4.5):
                        p.drawEllipse(QPointF(gx, gy_mid + dy), 1.4, 1.4)

            if is_today and ws <= now_m <= we:
                y_now = self._y_for_minute(now_m, body_top, body_bottom)
                p.setPen(QPen(QColor("#D94A4A"), 2.0))
                p.drawLine(QPointF(inner_x - 2, y_now), QPointF(inner_x + inner_w + 2, y_now))
                p.setBrush(QColor("#D94A4A"))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QPointF(inner_x - 2, y_now), 3.2, 3.2)

                now_tag = f"Сейчас {fmt_hhmm(now_m)}"
                p.setFont(f_now)
                fm_n = QFontMetrics(f_now)
                tw = fm_n.horizontalAdvance(now_tag) + 10
                badge_y = y_now + 3.0 if (y_now + 20.0 <= body_bottom) else (y_now - 18.0)
                tag_rect = QRectF(inner_x + 2, badge_y, min(inner_w - 4, tw), 16.0)
                p.setBrush(QColor(255, 255, 255, 225))
                p.setPen(QPen(QColor("#E5A3A3"), 0.9))
                p.drawRoundedRect(tag_rect, 4, 4)
                p.setPen(QColor("#B03A2E"))
                p.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, now_tag)

        # ---- LIVE DRAG & DROP PREVIEW OVERLAY ----
        if (
            self._drag_order is not None
            and self._drag_preview_date is not None
            and self._drag_preview_info is not None
        ):
            self._paint_drag_preview(p, body_top, body_bottom, today, f_blk)

        p.end()

    def _paint_drag_preview(
        self,
        p: QPainter,
        body_top: float,
        body_bottom: float,
        today: date,
        f_blk: QFont,
    ) -> None:
        assert self._drag_order is not None
        assert self._drag_preview_date is not None
        assert self._drag_preview_info is not None

        info = self._drag_preview_info
        picked_d = self._drag_preview_date
        picked_m = self._drag_preview_min
        exec_d = info.get("exec_date", picked_d)
        exec_m = int(info.get("exec_due_min", picked_m))
        st = str(info.get("status") or "blocked")

        # Choose colors matching status
        if st == "green":
            fill_c, bd_c, pill_bg, pill_fg = QColor(46, 204, 113, 185), QColor("#145A32"), QColor("#145A32"), QColor("#FFFFFF")
            st_txt = "Свободно"
            pen_style = Qt.PenStyle.SolidLine
        elif st == "orange":
            fill_c, bd_c, pill_bg, pill_fg = QColor(243, 156, 18, 195), QColor("#9A5B06"), QColor("#B9770E"), QColor("#FFFFFF")
            st_txt = "Плотно (выше нормы)"
            pen_style = Qt.PenStyle.SolidLine
        elif st == "red_agree":
            fill_c, bd_c, pill_bg, pill_fg = QColor(231, 76, 60, 195), QColor("#922B21"), QColor("#C0392B"), QColor("#FFFFFF")
            st_txt = "НАДО СОГЛАСОВАТЬ!"
            pen_style = Qt.PenStyle.SolidLine
        else:
            fill_c, bd_c, pill_bg, pill_fg = QColor(149, 165, 166, 160), QColor("#C0392B"), QColor("#922B21"), QColor("#FFFFFF")
            st_txt = "Занято / невозможно"
            pen_style = Qt.PenStyle.DashLine

        # Ghost block drawn on execution day column (or picked column if blocked / rolled day off-screen)
        draw_d = exec_d if (exec_d in self._days and info.get("can_submit")) else picked_d
        col_geom = self._column_rect_for_date(draw_d)
        if col_geom is None:
            return
        gx, gw = col_geom

        if info.get("can_submit"):
            ps = float(info.get("place_start", max(540, exec_m - 45)))
            pe = float(info.get("place_end", exec_m))
            if pe <= ps + 5.0:
                ps = max(float(self._settings.get("work_start_min", 540)), pe - 35.0)
            y_top = self._y_for_minute(ps, body_top, body_bottom)
            y_bot = self._y_for_minute(pe, body_top, body_bottom)
        else:
            y_bot = self._y_for_minute(float(picked_m), body_top, body_bottom)
            y_top = max(body_top, y_bot - 30.0)

        bh = max(14.0, (y_bot - y_top) - 2.0)
        grect = QRectF(gx, y_top + 1.0, gw, bh)

        p.setPen(QPen(bd_c, 2.0, pen_style))
        p.setBrush(fill_c)
        p.drawRoundedRect(grect, 7.0, 7.0)

        # Crisp ghost client label inside
        lbl = f"{self._drag_order['client']} ({self._drag_order['qty_total']} шт.)"
        p.setFont(f_blk)
        p.setPen(QColor("#FFFFFF"))
        fm_b = QFontMetrics(f_blk)
        el = fm_b.elidedText(lbl, Qt.TextElideMode.ElideRight, int(max(16, gw - 12)))
        if bh >= 16.0:
            p.drawText(grect.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, el)

        # Crisp target deadline guide line across column
        y_line = self._y_for_minute(float(exec_m if (draw_d == exec_d and info.get("can_submit")) else picked_m), body_top, body_bottom)
        p.setPen(QPen(bd_c, 2.2))
        p.drawLine(QPointF(gx - 3, y_line), QPointF(gx + gw + 3, y_line))

        # Floating time + status pill badge (anchored on picked_d column, clamped cleanly inside widget!)
        p_col = self._column_rect_for_date(picked_d) or (gx, gw)
        px, pw = p_col
        day_lbl = format_day_column_title(picked_d, today)
        if info.get("rolled_to_prev_day"):
            ex_lbl = format_day_column_title(exec_d, today)
            line1 = f"{day_lbl} 09:00 → {ex_lbl} до {fmt_hhmm(exec_m)}"
        else:
            line1 = f"{day_lbl} · к {fmt_hhmm(picked_m)}"

        f_pill = QFont("Segoe UI", 8.4)
        f_pill.setBold(True)
        f_pill_s = QFont("Segoe UI", 7.8)
        fm1 = QFontMetrics(f_pill)
        fm2 = QFontMetrics(f_pill_s)
        pill_w = max(fm1.horizontalAdvance(line1), fm2.horizontalAdvance(st_txt)) + 20.0
        pill_h = 36.0
        pill_x = px + (pw - pill_w) / 2.0
        pill_x = max(float(self.AXIS_W) + 4.0, min(float(self.width()) - pill_w - 8.0, pill_x))
        pill_y = y_top - pill_h - 6.0
        if pill_y < body_top + 2.0:
            pill_y = min(body_bottom - pill_h - 2.0, y_bot + 6.0)

        pill_rect = QRectF(pill_x, pill_y, pill_w, pill_h)
        p.setPen(QPen(QColor("#FFFFFF"), 1.5))
        p.setBrush(pill_bg)
        p.drawRoundedRect(pill_rect, 7.0, 7.0)

        p.setFont(f_pill)
        p.setPen(pill_fg)
        p.drawText(QRectF(pill_x + 8, pill_y + 3, pill_w - 16, 16), Qt.AlignmentFlag.AlignCenter, line1)
        p.setFont(f_pill_s)
        p.setPen(QColor("#F4FAF6"))
        p.drawText(QRectF(pill_x + 8, pill_y + 18, pill_w - 16, 15), Qt.AlignmentFlag.AlignCenter, st_txt)

    def _hit_test(self, pos: QPoint) -> Tuple[str, Any, Optional[date]]:
        pt = QPointF(pos)
        for rect, seg, d in reversed(self._order_hit_rects):
            if rect.contains(pt):
                return "order", seg, d
        for rect, gap, d in self._gap_hit_rects:
            if rect.contains(pt):
                return "gap", gap, d
        return "", None, None

    def mouseMoveEvent(self, event) -> None:
        # 1. Active or pending order drag
        if self._drag_order is not None or self._pressed_order is not None:
            if self._drag_order is None and self._pressed_order is not None and self._press_pos is not None:
                dist = abs(event.pos().x() - self._press_pos.x()) + abs(event.pos().y() - self._press_pos.y())
                if dist < 9:
                    return
                rem = drag_remaining_seconds(str(self._pressed_order.get("created_at") or ""))
                if rem <= 0:
                    if not self._drag_locked_notified:
                        self._drag_locked_notified = True
                        QToolTip.showText(
                            self.mapToGlobal(event.pos()),
                            "Перетаскивание заблокировано (прошло > 5 мин) — нажмите для редактирования",
                            self,
                        )
                    return
                self._drag_order = self._pressed_order
                self._drag_origin_date = self._pressed_order_date
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                QToolTip.hideText()

            if self._drag_order is not None and self._cal is not None:
                target_d = self._column_date_for_x(float(event.pos().x()))
                _cw, _ct, body_top, body_bottom = self._layout_geometry()
                target_m = self._minute_for_y(float(event.pos().y()), body_top, body_bottom, allow_start=True)
                if target_d is not None:
                    if target_d != self._drag_preview_date or target_m != self._drag_preview_min or self._drag_preview_info is None:
                        self._drag_preview_date = target_d
                        self._drag_preview_min = target_m
                        self._drag_preview_info = check_slot_availability(
                            req_date=target_d,
                            req_min=target_m,
                            qty=int(self._drag_order.get("qty_total") or 1),
                            entries=self._all_entries,
                            cal=self._cal,
                            settings=self._settings,
                            exclude_uid=str(self._drag_order.get("entry_uid") or ""),
                        )
                else:
                    self._drag_preview_date = None
                    self._drag_preview_info = None
                self.update()
            return

        # 2. Horizontal board panning (started on empty space)
        if self._drag_start_x is not None:
            dx = event.pos().x() - self._drag_start_x
            self._drag_start_x = event.pos().x()
            self._drag_accum_x += dx
            step_px = max(70.0, self.width() / 7.5)
            if abs(self._drag_accum_x) >= step_px:
                delta = -1 if self._drag_accum_x > 0 else 1
                self._drag_accum_x = 0.0
                self._did_pan_drag = True
                self.pan_days_requested.emit(delta)
            return

        # 3. Normal hover tooltips
        kind, obj, d = self._hit_test(event.pos())
        new_gap_key = (d, float(obj["start_min"])) if (kind == "gap" and d is not None) else None
        new_uid = str(obj.get("entry_uid") or "") if kind == "order" else ""

        if new_gap_key != self._hover_gap_key or new_uid != self._hover_entry_uid:
            self._hover_gap_key = new_gap_key
            self._hover_entry_uid = new_uid
            self.update()

        if kind == "order" and obj is not None:
            rem = drag_remaining_seconds(str(obj.get("created_at") or ""))
            self.setCursor(Qt.CursorShape.OpenHandCursor if rem > 0 else Qt.CursorShape.PointingHandCursor)
            lines = [
                f"{obj['client']} — {obj['qty_total']} шт.",
                f"Готово к: {fmt_hhmm(obj['due_min'])}  (участок {fmt_hhmm(obj['start_min'])} – {fmt_hhmm(obj['end_min'])})",
            ]
            if obj.get("comment"):
                lines.append(f"Примечание: {obj['comment']}")
            if rem > 0:
                mins_left = max(1, (rem + 59) // 60)
                lines.append(f"Можно перетащить мышкой (ещё ~{mins_left} мин)")
            lines.append("Нажмите для редактирования или удаления")
            QToolTip.showText(self.mapToGlobal(event.pos()), "\n".join(lines), self)
        elif kind == "gap" and obj is not None:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            q = int(obj.get("approx_qty") or 0)
            gap_dur = float(obj["end_min"]) - float(obj["start_min"])
            t1, t2 = fmt_hhmm(obj["start_min"]), fmt_hhmm(obj["end_min"])
            if gap_dur <= 95.0:
                tip = f"Можно взять ~{q} шт. ({t1} – {t2})\nНажмите, чтобы добавить запись к {t2}"
            else:
                tip = f"Можно взять ~{q} шт. ({t1} – {t2})\nНажмите на нужное время, чтобы добавить запись"
            QToolTip.showText(self.mapToGlobal(event.pos()), tip, self)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)
            QToolTip.hideText()

    def leaveEvent(self, event) -> None:
        if self._drag_order is None:
            if self._hover_gap_key is not None or self._hover_entry_uid:
                self._hover_gap_key = None
                self._hover_entry_uid = ""
                self.update()
            QToolTip.hideText()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus()
            kind, obj, d = self._hit_test(event.pos())
            if kind == "order" and obj is not None and d is not None:
                self._press_pos = QPoint(event.pos())
                self._pressed_order = dict(obj)
                self._pressed_order_date = d
                self._drag_locked_notified = False
                self._drag_start_x = None
            else:
                self._press_pos = None
                self._pressed_order = None
                self._pressed_order_date = None
                self._drag_start_x = event.pos().x()
                self._drag_accum_x = 0.0
                self._did_pan_drag = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            # Case A: Finished an active order drag
            if self._drag_order is not None:
                drag_ord = dict(self._drag_order)
                orig_d = self._drag_origin_date
                targ_d = self._drag_preview_date
                targ_m = self._drag_preview_min
                info = dict(self._drag_preview_info) if self._drag_preview_info is not None else None
                self._cancel_order_drag(redraw=True)
                if targ_d is not None and info is not None:
                    exec_d = info.get("exec_date", targ_d)
                    exec_m = int(info.get("exec_due_min", targ_m))
                    orig_m = int(round(float(drag_ord.get("due_min") or 0)))
                    if exec_d != orig_d or abs(exec_m - orig_m) >= 2:
                        self.entry_drag_dropped.emit(str(drag_ord.get("entry_uid") or ""), targ_d, targ_m, info)
                event.accept()
                return

            # Case B: Clicked an order without dragging (or attempted drag on >5min locked order)
            if self._pressed_order is not None:
                po = dict(self._pressed_order)
                was_locked = self._drag_locked_notified
                self._cancel_order_drag(redraw=False)
                if not was_locked:
                    self.entry_clicked.emit(str(po.get("entry_uid") or ""))
                event.accept()
                return

            # Case C: Clicked empty space / white gap (or finished panning)
            was_pan = self._did_pan_drag
            self._drag_start_x = None
            self._drag_accum_x = 0.0
            self._did_pan_drag = False
            if not was_pan:
                kind, obj, d = self._hit_test(event.pos())
                if kind == "gap" and obj is not None and d is not None:
                    g_start = float(obj["start_min"])
                    g_end = float(obj["end_min"])
                    gap_dur = g_end - g_start
                    cap_q = max(1, int(obj.get("approx_qty") or 5))
                    if gap_dur <= 95.0:
                        picked_due = int(round(g_end))
                        preset_q = min(5, cap_q)
                    else:
                        _cw, _ct, body_top, body_bottom = self._layout_geometry()
                        clicked_m = self._minute_for_y(event.pos().y(), body_top, body_bottom)
                        min_usable = int(((int(round(g_start)) + 29) // 15) * 15)
                        picked_due = max(min_usable, min(int(round(g_end)), clicked_m))
                        preset_q = min(5, cap_q)
                    self.free_slot_clicked.emit(d, picked_due, preset_q)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and (self._drag_order is not None or self._pressed_order is not None):
            self._cancel_order_drag(redraw=True)
            event.accept()
            return
        super().keyPressEvent(event)

    def wheelEvent(self, event) -> None:
        if self._drag_order is not None:
            event.accept()
            return
        dy = event.angleDelta().y()
        if dy != 0:
            self.pan_days_requested.emit(-1 if dy > 0 else 1)
            event.accept()
            return
        super().wheelEvent(event)


# ==================== 2-WEEK & MONTH VISUAL COLOR OVERVIEW (VARIANT B) ====================
class WorkloadOverviewWidget(QWidget):
    """
    Clean color-coded Variant-B overview canvas for:
      - '2w' (2 weeks: 2 rows x 5 Mon-Fri large rounded cards)
      - 'month' (current month: 6 rows x 7 Mon-Sun rounded tiles)
    Hover shows exact remaining capacity ("Можем взять ещё ~N шт.").
    Clicking any workday jumps immediately back to the 5-day detailed view centered on that date.
    """

    day_clicked = Signal(object)  # datetime.date
    pan_requested = Signal(int)   # -1 or +1

    _WEEKDAYS_5 = ("Понедельник", "Вторник", "Среда", "Четверг", "Пятница")
    _WEEKDAYS_7 = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(760, 420)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._mode: str = "2w"
        self._grid_rows: List[List[date]] = []
        self._focus_month: int = date.today().month
        self._focus_year: int = date.today().year
        self._info_by_date: Dict[date, Dict[str, Any]] = {}
        self._tile_rects: List[Tuple[QRectF, date, Dict[str, Any]]] = []
        self._hover_date: Optional[date] = None

    def set_overview_data(
        self,
        mode: str,
        grid_rows: List[List[date]],
        info_by_date: Dict[date, Dict[str, Any]],
        focus_year: int = 0,
        focus_month: int = 0,
    ) -> None:
        self._mode = mode if mode in ("2w", "month") else "2w"
        self._grid_rows = list(grid_rows or [])
        self._info_by_date = dict(info_by_date or {})
        self._focus_year = int(focus_year or date.today().year)
        self._focus_month = int(focus_month or date.today().month)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#EDF5F0"))

        self._tile_rects = []
        if not self._grid_rows:
            p.end()
            return

        rows_n = len(self._grid_rows)
        cols_n = len(self._grid_rows[0]) if self._grid_rows else 5
        pad_x = 10.0
        pad_top = 6.0
        pad_bot = 8.0
        wd_h = 28.0
        gap = 10.0 if self._mode == "2w" else 7.0

        avail_w = max(240.0, float(self.width()) - pad_x * 2.0 - gap * (cols_n - 1))
        avail_h = max(200.0, float(self.height()) - pad_top - pad_bot - wd_h - 6.0 - gap * (rows_n - 1))
        col_w = avail_w / float(cols_n)
        row_h = avail_h / float(rows_n)

        # Weekday header labels
        f_wd = QFont("Segoe UI", 9.4 if self._mode == "2w" else 9.0)
        f_wd.setBold(True)
        p.setFont(f_wd)
        labels = self._WEEKDAYS_5 if cols_n == 5 else self._WEEKDAYS_7
        for c_i in range(cols_n):
            rx = pad_x + c_i * (col_w + gap)
            p.setPen(QColor("#C86D63") if (cols_n == 7 and c_i >= 5) else QColor("#2D523E"))
            p.drawText(QRectF(rx, pad_top, col_w, wd_h), Qt.AlignmentFlag.AlignCenter, labels[c_i])

        today = date.today()
        grid_top = pad_top + wd_h + 6.0

        f_day_big = QFont("Segoe UI", 11.5 if self._mode == "2w" else 10.2)
        f_day_big.setBold(True)
        f_sub = QFont("Segoe UI", 9.0 if self._mode == "2w" else 8.2)
        f_sub_b = QFont("Segoe UI", 9.2 if self._mode == "2w" else 8.4)
        f_sub_b.setBold(True)

        for r_i, row_dates in enumerate(self._grid_rows):
            for c_i, d in enumerate(row_dates):
                tx = pad_x + c_i * (col_w + gap)
                ty = grid_top + r_i * (row_h + gap)
                rect = QRectF(tx, ty, col_w, row_h)
                info = self._info_by_date.get(d) or {
                    "is_workday": True,
                    "qty": 0,
                    "can_take_norm": 60,
                    "severity": "free",
                    "bg": "#FFFFFF",
                    "fg": "#1E3127",
                    "border": "#D5E2DA",
                    "muted": False,
                    "tooltip": "",
                }
                self._tile_rects.append((rect, d, info))

                in_month = (self._mode != "month") or (d.month == self._focus_month and d.year == self._focus_year)
                is_today = (d == today)
                is_hov = (self._hover_date is not None and d == self._hover_date)
                is_work = bool(info.get("is_workday", True))

                bg_c = QColor(str(info.get("bg") or "#FFFFFF"))
                fg_c = QColor(str(info.get("fg") or "#1E3127"))
                bd_c = QColor(str(info.get("border") or "#D0DFD6"))

                if not in_month:
                    bg_c = QColor("#F6FAF7")
                    fg_c = QColor("#B2C0B8")
                    bd_c = QColor("#E2EAE5")
                elif is_hov and is_work:
                    bg_c = bg_c.darker(103) if bg_c != QColor("#FFFFFF") else QColor("#F2FBF5")
                    bd_c = QColor("#198744")

                border_w = 2.2 if is_today else (1.7 if (is_hov and is_work) else 1.1)
                if is_today:
                    bd_c = QColor("#198744")

                p.setPen(QPen(bd_c, border_w))
                p.setBrush(bg_c)
                p.drawRoundedRect(rect, 11.0 if self._mode == "2w" else 8.5, 11.0 if self._mode == "2w" else 8.5)

                # Date label inside tile
                if self._mode == "2w":
                    day_lbl = f"Сегодня, {format_short_day_ru(d)}" if is_today else format_short_day_ru(d)
                    p.setFont(f_day_big)
                    p.setPen(QColor("#145A32") if is_today else fg_c)
                    p.drawText(rect.adjusted(12, 10, -12, -10), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, day_lbl)

                    if not is_work:
                        p.setFont(f_sub)
                        p.setPen(QColor("#B5837E"))
                        p.drawText(rect.adjusted(12, 34, -12, -10), Qt.AlignmentFlag.AlignCenter, "Выходной")
                    else:
                        qty = int(info.get("qty") or 0)
                        if qty > 0:
                            p.setFont(f_sub_b)
                            p.setPen(fg_c)
                            p.drawText(rect.adjusted(12, 34, -12, -12), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, f"{qty} шт.")
                        if info.get("is_short_day"):
                            p.setFont(f_sub)
                            p.setPen(QColor("#6E8579"))
                            p.drawText(rect.adjusted(12, 12, -12, -10), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, "сокр.")
                else:
                    # Month tile: clean day number top-left + subtle qty bottom-right only if > 0
                    p.setFont(f_day_big)
                    p.setPen(QColor("#145A32") if (is_today and in_month) else fg_c)
                    p.drawText(rect.adjusted(9, 6, -8, -6), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, str(d.day))

                    if is_today and in_month:
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(QColor("#198744"))
                        p.drawEllipse(QPointF(rect.right() - 11.0, rect.top() + 12.0), 3.6, 3.6)

                    if in_month and is_work:
                        qty = int(info.get("qty") or 0)
                        if qty > 0 and row_h >= 44.0:
                            p.setFont(f_sub_b)
                            p.setPen(fg_c)
                            p.drawText(rect.adjusted(8, 22, -9, -6), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom, f"{qty} шт.")

        p.end()

    def _hit_tile(self, pos: QPoint) -> Tuple[Optional[date], Optional[Dict[str, Any]]]:
        pt = QPointF(pos)
        for rect, d, info in self._tile_rects:
            if rect.contains(pt):
                return d, info
        return None, None

    def mouseMoveEvent(self, event) -> None:
        d, info = self._hit_tile(event.pos())
        if d != self._hover_date:
            self._hover_date = d
            self.update()
        if d is not None and info is not None:
            is_work = bool(info.get("is_workday", True))
            self.setCursor(Qt.CursorShape.PointingHandCursor if is_work else Qt.CursorShape.ArrowCursor)
            tip = str(info.get("tooltip") or "").strip()
            if tip:
                QToolTip.showText(self.mapToGlobal(event.pos()), tip, self)
            else:
                QToolTip.hideText()
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)
            QToolTip.hideText()

    def leaveEvent(self, event) -> None:
        if self._hover_date is not None:
            self._hover_date = None
            self.update()
        QToolTip.hideText()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            d, info = self._hit_tile(event.pos())
            if d is not None and info is not None and info.get("is_workday", True):
                self.day_clicked.emit(d)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event) -> None:
        dy = event.angleDelta().y()
        if dy != 0:
            self.pan_requested.emit(-1 if dy > 0 else 1)
            event.accept()
            return
        super().wheelEvent(event)


# ==================== MAIN WORKLOAD WINDOW ====================
class WorkloadDialog(QDialog):
    """
    Calm, minimalist workshop load board («Загруженность мастерской»):
    - Time scale 09:00 TOP -> 18:00 BOTTOM
    - Cyclic overview scale button (left of calendar): Обзор: 5 дн. -> Обзор: 2 нед. -> Обзор: Месяц
    - Modern rounded Variant-B calendar popup with soft color heat-map & hover tooltips
    - Crisp symmetric vector arrows (< >) everywhere
    - Fixed-deadline 60/80/100/120 model, 09:00 prev-day rollover, password 55555 on Settings
    """

    workload_changed = Signal()
    entry_mutated = Signal(dict)

    _VIEW_MODES = ("5d", "2w", "month")
    _VIEW_MODE_LABELS = {
        "5d": "Обзор: 5 дн.",
        "2w": "Обзор: 2 нед.",
        "month": "Обзор: Месяц",
    }

    def __init__(
        self,
        config: AppConfig,
        cache_db: CacheDB,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.config = config
        self.cache_db = cache_db
        self._settings = load_workload_settings(config)
        self._cal = ProductionCalendarCache(cache_db)
        self._store = WorkloadStore(cache_db)
        self._entries: List[Dict[str, Any]] = []
        self._cal_worker: Optional[CalendarFetchThread] = None

        self._view_mode: str = "5d"
        self._anchor_mode: str = "left"
        self._anchor_date: date = self._cal.next_workday(date.today(), include_self=True)
        self._month_year: int = date.today().year
        self._month_num: int = date.today().month

        self.setWindowTitle("Загруженность мастерской — X-Сервис")
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.resize(1040, 670)
        self.setMinimumSize(880, 520)
        self.setObjectName("WorkloadRootDialog")
        self.setStyleSheet(
            """
            QDialog#WorkloadRootDialog {
                background-color: #EDF5F0;
                color: #1C2833;
            }
            """
        )

        self._build_ui()
        self.refresh_board()
        self._fetch_calendar_background(force=False)

        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(60_000)
        self._clock_timer.timeout.connect(self._on_clock_tick)
        self._clock_timer.start()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)

        # ---- Fixed-height Top Bar ----
        top_bar = QWidget()
        top_bar.setObjectName("WorkloadTopBar")
        top_bar.setStyleSheet("QWidget#WorkloadTopBar { background: transparent; }")
        top_bar.setFixedHeight(38)
        top = QHBoxLayout(top_bar)
        top.setContentsMargins(2, 0, 2, 0)
        top.setSpacing(7)

        lbl_title = QLabel("Загруженность мастерской")
        lbl_title.setStyleSheet(
            "QLabel { font-size: 13pt; font-weight: 700; color: #145A32; background: transparent; border: none; }"
        )
        top.addWidget(lbl_title)
        top.addStretch(1)

        # Cyclic Scale Button LEFT of Calendar: Обзор: 5 дн. -> Обзор: 2 нед. -> Обзор: Месяц
        self.btn_view_mode = QPushButton(self._VIEW_MODE_LABELS["5d"])
        self.btn_view_mode.setIcon(_make_view_mode_icon(15))
        self.btn_view_mode.setIconSize(QSize(15, 15))
        self.btn_view_mode.setFixedHeight(30)
        self.btn_view_mode.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_view_mode.setToolTip("Переключить масштаб: 5 дней → 2 недели → Месяц")
        self.btn_view_mode.setStyleSheet(
            "QPushButton { background: #FFFFFF; color: #145A32; border: 1px solid #B7D3C2; "
            "border-radius: 7px; padding: 0 11px; font-weight: 700; font-size: 9pt; }"
            "QPushButton:hover { background: #E6F7EC; border-color: #198744; }"
        )
        self.btn_view_mode.clicked.connect(self._cycle_view_mode)

        self.btn_date_jump = QPushButton("")
        self.btn_date_jump.setIcon(_make_calendar_icon(16))
        self.btn_date_jump.setIconSize(QSize(16, 16))
        self.btn_date_jump.setFixedHeight(30)
        self.btn_date_jump.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_date_jump.setToolTip("Открыть календарь загруженности (выбранный день встанет по центру)")
        self.btn_date_jump.setStyleSheet(
            "QPushButton { background: #FFFFFF; color: #1C2833; border: 1px solid #C2D4CA; border-radius: 7px; padding: 0 12px; font-weight: 600; font-size: 9.2pt; }"
            "QPushButton:hover { background: #F2FAF5; border-color: #198744; }"
        )
        self.btn_date_jump.clicked.connect(self._open_calendar_jump)

        btn_prev = QToolButton()
        btn_prev.setIcon(make_nav_chevron_icon(left=True, color_hex="#145A32", size=14))
        btn_prev.setIconSize(QSize(14, 14))
        btn_prev.setFixedSize(30, 30)
        btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_prev.setToolTip("Назад")
        btn_prev.setStyleSheet(
            "QToolButton { background: #FFFFFF; border: 1px solid #C2D4CA; border-radius: 7px; }"
            "QToolButton:hover { background: #E6F7EC; border-color: #198744; }"
        )
        btn_prev.clicked.connect(lambda: self._pan_current_view(-1))

        btn_next = QToolButton()
        btn_next.setIcon(make_nav_chevron_icon(left=False, color_hex="#145A32", size=14))
        btn_next.setIconSize(QSize(14, 14))
        btn_next.setFixedSize(30, 30)
        btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_next.setToolTip("Вперёд")
        btn_next.setStyleSheet(
            "QToolButton { background: #FFFFFF; border: 1px solid #C2D4CA; border-radius: 7px; }"
            "QToolButton:hover { background: #E6F7EC; border-color: #198744; }"
        )
        btn_next.clicked.connect(lambda: self._pan_current_view(1))

        self.btn_today = QPushButton("Сегодня")
        self.btn_today.setFixedHeight(30)
        self.btn_today.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_today.setStyleSheet(
            "QPushButton { background: #FFFFFF; color: #145A32; border: 1px solid #C2D4CA; border-radius: 7px; padding: 0 10px; font-weight: 600; }"
            "QPushButton:hover { background: #E6F7EC; border-color: #198744; }"
        )
        self.btn_today.clicked.connect(self._jump_to_today)

        top.addWidget(self.btn_view_mode)
        top.addWidget(self.btn_date_jump)
        top.addWidget(btn_prev)
        top.addWidget(btn_next)
        top.addWidget(self.btn_today)
        top.addStretch(1)

        btn_cfg = QToolButton()
        btn_cfg.setIcon(_make_gear_icon(16))
        btn_cfg.setIconSize(QSize(16, 16))
        btn_cfg.setFixedSize(30, 30)
        btn_cfg.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cfg.setToolTip("Настройки расчёта (пароль главного админа)")
        btn_cfg.setStyleSheet(
            "QToolButton { background: #FFFFFF; border: 1px solid #C2D4CA; border-radius: 7px; }"
            "QToolButton:hover { background: #E6F7EC; border-color: #198744; }"
        )
        btn_cfg.clicked.connect(self._open_settings)

        self.btn_add = QPushButton("+ Добавить")
        self.btn_add.setFixedHeight(32)
        self.btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add.setStyleSheet(
            "QPushButton { background: #2E8B57; color: #FFFFFF; border: 1px solid #1E6B40; "
            "border-radius: 16px; padding: 0 16px; font-size: 9.5pt; font-weight: 700; }"
            "QPushButton:hover { background: #247347; }"
        )
        self.btn_add.clicked.connect(lambda: self._open_add_dialog())

        top.addWidget(btn_cfg)
        top.addWidget(self.btn_add)
        root.addWidget(top_bar, 0)

        # ---- Expanding Center Stack (Page 0: 5-Day Board, Page 1: 2-Week / Month Overview) ----
        mid = QHBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        mid.setSpacing(2)

        btn_side_l = QToolButton()
        btn_side_l.setIcon(make_nav_chevron_icon(left=True, color_hex="#6D8A7B", size=16))
        btn_side_l.setIconSize(QSize(16, 16))
        btn_side_l.setFixedSize(26, 44)
        btn_side_l.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_side_l.setToolTip("Назад")
        btn_side_l.setStyleSheet(
            "QToolButton { background: transparent; border: none; border-radius: 7px; }"
            "QToolButton:hover { background: #DCECE2; }"
        )
        btn_side_l.clicked.connect(lambda: self._pan_current_view(-1))

        self.view_stack = QStackedWidget()
        self.view_stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self.board = WorkloadBoardWidget()
        self.board.free_slot_clicked.connect(self._on_free_slot_clicked)
        self.board.entry_clicked.connect(self._on_entry_clicked)
        self.board.entry_drag_dropped.connect(self._on_entry_drag_dropped)
        self.board.pan_days_requested.connect(self._pan_days)

        self.overview_widget = WorkloadOverviewWidget()
        self.overview_widget.day_clicked.connect(self._on_overview_day_clicked)
        self.overview_widget.pan_requested.connect(self._pan_current_view)

        self.view_stack.addWidget(self.board)
        self.view_stack.addWidget(self.overview_widget)

        btn_side_r = QToolButton()
        btn_side_r.setIcon(make_nav_chevron_icon(left=False, color_hex="#6D8A7B", size=16))
        btn_side_r.setIconSize(QSize(16, 16))
        btn_side_r.setFixedSize(26, 44)
        btn_side_r.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_side_r.setToolTip("Вперёд")
        btn_side_r.setStyleSheet(
            "QToolButton { background: transparent; border: none; border-radius: 7px; }"
            "QToolButton:hover { background: #DCECE2; }"
        )
        btn_side_r.clicked.connect(lambda: self._pan_current_view(1))

        mid.addWidget(btn_side_l, 0, Qt.AlignmentFlag.AlignVCenter)
        mid.addWidget(self.view_stack, 1)
        mid.addWidget(btn_side_r, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(mid, 1)

    def _fetch_calendar_background(self, force: bool = False) -> None:
        yr = date.today().year
        years = [yr, yr + 1]
        if not force and all(self._cal.has_cached_year(y) for y in years):
            return
        w = CalendarFetchThread(self._cal, years=years, force=force, parent=self)
        w.calendar_updated.connect(lambda _cnt: self.refresh_board())
        self._cal_worker = w
        w.start()

    def _calendar_day_info_provider(self, d: date) -> Dict[str, Any]:
        # Load entries covering requested date if outside currently loaded window
        min_d = d - timedelta(days=45)
        max_d = d + timedelta(days=45)
        entries_for_cal = self._store.list_entries(min_date=min_d, max_date=max_d)
        return compute_day_overview_info(d, entries_for_cal, self._cal, self._settings)

    def _make_cached_cal_provider(self) -> Callable[[date], Dict[str, Any]]:
        """Fast per-popup cached provider so hovering across 42 calendar tiles has zero DB lag."""
        all_near = self._store.list_entries(
            min_date=date.today() - timedelta(days=90),
            max_date=date.today() + timedelta(days=365),
        )
        cache: Dict[date, Dict[str, Any]] = {}
        now_snap = datetime.now()

        def _get(d: date) -> Dict[str, Any]:
            if d not in cache:
                cache[d] = compute_day_overview_info(d, all_near, self._cal, self._settings, now_dt=now_snap)
            return cache[d]

        return _get

    def _visible_days(self) -> List[date]:
        if self._anchor_mode == "center":
            return self._cal.collect_workdays_centered(self._anchor_date, before=2, after=2)
        return self._cal.collect_workdays_from(self._anchor_date, count=5)

    def _cycle_view_mode(self) -> None:
        idx = self._VIEW_MODES.index(self._view_mode) if self._view_mode in self._VIEW_MODES else 0
        nxt = self._VIEW_MODES[(idx + 1) % len(self._VIEW_MODES)]
        self._set_view_mode(nxt)

    def _set_view_mode(self, mode: str) -> None:
        self._view_mode = mode if mode in self._VIEW_MODES else "5d"
        self.btn_view_mode.setText(self._VIEW_MODE_LABELS[self._view_mode])
        if self._view_mode == "month":
            self._month_year = self._anchor_date.year
            self._month_num = self._anchor_date.month
        self.view_stack.setCurrentIndex(0 if self._view_mode == "5d" else 1)
        self.refresh_board()

    def refresh_board(self) -> None:
        today = date.today()
        now_dt = datetime.now()

        if self._view_mode == "5d":
            vis_days = self._visible_days()
            min_d = min(vis_days[0], today) - timedelta(days=14)
            max_d = max(vis_days[-1], today) + timedelta(days=21)
            self._entries = self._store.list_entries(min_date=min_d, max_date=max_d)
            segs_by_date, _spans = compute_schedule(self._entries, self._cal, self._settings)

            center_hi = self._cal.next_workday(self._anchor_date, include_self=True) if self._anchor_mode == "center" else None
            self.board.set_board_data(
                days=vis_days,
                segments_by_date=segs_by_date,
                cal=self._cal,
                settings=self._settings,
                center_highlight_date=center_hi,
                all_entries=self._entries,
            )

            if self._anchor_mode == "center":
                self.btn_date_jump.setText(format_date_long_ru(center_hi or self._anchor_date))
            else:
                self.btn_date_jump.setText(f"Сегодня: {format_date_long_ru(today)}")
            return

        if self._view_mode == "2w":
            grid = collect_two_weeks_weekdays(self._anchor_date)
            d_first = grid[0][0]
            d_last = grid[-1][-1]
            self._entries = self._store.list_entries(min_date=d_first - timedelta(days=7), max_date=d_last + timedelta(days=7))
            info_map: Dict[date, Dict[str, Any]] = {}
            for row in grid:
                for d in row:
                    info_map[d] = compute_day_overview_info(d, self._entries, self._cal, self._settings, now_dt=now_dt)
            self.overview_widget.set_overview_data(
                mode="2w",
                grid_rows=grid,
                info_by_date=info_map,
            )
            self.btn_date_jump.setText(f"{format_short_day_ru(d_first)} – {format_short_day_ru(d_last)} {d_last.year}")
            return

        # Month overview
        grid = collect_month_grid(self._month_year, self._month_num)
        d_first = grid[0][0]
        d_last = grid[-1][-1]
        self._entries = self._store.list_entries(min_date=d_first - timedelta(days=7), max_date=d_last + timedelta(days=7))
        info_map = {}
        for row in grid:
            for d in row:
                info_map[d] = compute_day_overview_info(d, self._entries, self._cal, self._settings, now_dt=now_dt)
        self.overview_widget.set_overview_data(
            mode="month",
            grid_rows=grid,
            info_by_date=info_map,
            focus_year=self._month_year,
            focus_month=self._month_num,
        )
        self.btn_date_jump.setText(format_month_year_ru(self._month_year, self._month_num))

    def _on_clock_tick(self) -> None:
        if self.isVisible():
            self.refresh_board()
        self.workload_changed.emit()

    def _pan_days(self, delta: int) -> None:
        self._anchor_date = self._cal.shift_workdays(self._anchor_date, int(delta))
        self.refresh_board()

    def _pan_current_view(self, delta: int) -> None:
        step = -1 if int(delta) < 0 else 1
        if self._view_mode == "5d":
            self._pan_days(step)
        elif self._view_mode == "2w":
            self._anchor_date = self._anchor_date + timedelta(days=7 * step)
            self.refresh_board()
        else:
            m = self._month_num + step
            y = self._month_year
            if m < 1:
                m = 12
                y -= 1
            elif m > 12:
                m = 1
                y += 1
            self._month_year = y
            self._month_num = m
            self._anchor_date = date(y, m, 1)
            self.refresh_board()

    def _jump_to_today(self) -> None:
        td = date.today()
        self._anchor_mode = "left"
        self._anchor_date = self._cal.next_workday(td, include_self=True)
        self._month_year = td.year
        self._month_num = td.month
        if self._view_mode != "5d":
            self._set_view_mode("5d")
        else:
            self.refresh_board()

    def _open_calendar_jump(self) -> None:
        cur_d = date(self._month_year, self._month_num, 1) if self._view_mode == "month" else self._anchor_date
        pop = _DateJumpPopup(
            cur_d,
            day_info_provider=self._make_cached_cal_provider(),
            parent=self,
        )
        pop.date_picked.connect(self._on_calendar_date_picked)
        pop.show_below(self.btn_date_jump)

    def _on_calendar_date_picked(self, picked: date) -> None:
        if picked == date.today():
            self._jump_to_today()
            return
        self._anchor_mode = "center"
        self._anchor_date = self._cal.next_workday(picked, include_self=True)
        self._month_year = picked.year
        self._month_num = picked.month
        self._set_view_mode("5d")

    def _on_overview_day_clicked(self, picked: date) -> None:
        if picked == date.today():
            self._jump_to_today()
            return
        self._anchor_mode = "center"
        self._anchor_date = self._cal.next_workday(picked, include_self=True)
        self._set_view_mode("5d")

    def _open_settings(self) -> None:
        pwd, ok = QInputDialog.getText(
            self,
            "Доступ главного администратора",
            "Введите пароль главного администратора:",
            QLineEdit.EchoMode.Password,
        )
        if not ok:
            return
        if str(pwd or "").strip() != WORKLOAD_ADMIN_PASSWORD:
            QMessageBox.warning(self, "Доступ запрещён", "Неверный пароль главного администратора.")
            return

        dlg = WorkloadSettingsDialog(self._settings, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._settings = dlg.result_settings()
            save_workload_settings(self.config, self._settings)
            self.refresh_board()
            self.workload_changed.emit()

    def _default_next_free_slot(self) -> Tuple[date, int]:
        now_dt = datetime.now()
        today_wd = self._cal.next_workday(now_dt.date(), include_self=True)
        ws = int(self._settings["work_start_min"])
        if today_wd == now_dt.date():
            probe_m = max(ws + 60, ((now_dt.hour * 60 + now_dt.minute + 74) // 15) * 15)
        else:
            probe_m = ws + 60
        info = check_slot_availability(
            req_date=today_wd,
            req_min=probe_m,
            qty=5,
            entries=self._entries,
            cal=self._cal,
            settings=self._settings,
            now_dt=now_dt,
        )
        return info["suggested_date"], info["suggested_min"]

    def _open_add_dialog(
        self,
        preset_date: Optional[date] = None,
        preset_min: Optional[int] = None,
        preset_qty: int = 5,
    ) -> None:
        if preset_date is None or preset_min is None:
            d0, m0 = self._default_next_free_slot()
        else:
            d0, m0 = preset_date, int(preset_min)
        dlg = WorkloadEntryDialog(
            cache_db=self.cache_db,
            cal=self._cal,
            settings=self._settings,
            all_entries=self._entries,
            initial_date=d0,
            initial_min=m0,
            initial_qty=preset_qty,
            edit_entry=None,
            day_info_provider=self._make_cached_cal_provider(),
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            p = dlg.result_payload()
            saved = self._store.add_entry(
                work_date=p["work_date"],
                start_min=p["start_min"],
                client=p["client"],
                qty=p["qty"],
                comment=p["comment"],
            )
            self.refresh_board()
            self.workload_changed.emit()
            if saved:
                self.entry_mutated.emit(saved)

    def _on_free_slot_clicked(self, d: date, due_min: int, approx_qty: int) -> None:
        self._open_add_dialog(preset_date=d, preset_min=due_min, preset_qty=approx_qty)

    def _on_entry_clicked(self, entry_uid: str) -> None:
        target = next((e for e in self._entries if str(e.get("entry_uid") or "") == entry_uid), None)
        if not target:
            return
        d0 = parse_iso_date(str(target.get("work_date") or "")) or date.today()
        m0 = int(target.get("start_min") or self._settings["work_end_min"])
        dlg = WorkloadEntryDialog(
            cache_db=self.cache_db,
            cal=self._cal,
            settings=self._settings,
            all_entries=self._entries,
            initial_date=d0,
            initial_min=m0,
            initial_qty=int(target.get("qty") or 5),
            edit_entry=target,
            day_info_provider=self._make_cached_cal_provider(),
            parent=self,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            mutated = None
            if dlg.deleted_requested:
                mutated = self._store.delete_entry(entry_uid)
            else:
                p = dlg.result_payload()
                mutated = self._store.update_entry(
                    entry_uid=entry_uid,
                    work_date=p["work_date"],
                    start_min=p["start_min"],
                    client=p["client"],
                    qty=p["qty"],
                    comment=p["comment"],
                )
            self.refresh_board()
            self.workload_changed.emit()
            if mutated:
                self.entry_mutated.emit(mutated)

    def _on_entry_drag_dropped(
        self,
        entry_uid: str,
        picked_date: date,
        picked_min: int,
        info: Dict[str, Any],
    ) -> None:
        target = next((e for e in self._entries if str(e.get("entry_uid") or "") == entry_uid), None)
        if not target:
            return
        if not info.get("can_submit", False):
            QMessageBox.warning(
                self,
                "Перенос невозможен",
                str(info.get("reason") or "Выбранное время занято или превышен предел дня."),
            )
            return

        today = date.today()
        exec_d = info.get("exec_date", picked_date)
        exec_m = int(info.get("exec_due_min", picked_min))
        exec_lbl = format_day_column_title(exec_d, today)
        cl_lbl = f"«{target.get('client') or 'Физ. лицо'} ({int(target.get('qty') or 1)} шт.)»"

        extra_lines: List[str] = []
        if info.get("rolled_to_prev_day"):
            p_lbl = format_day_column_title(picked_date, today)
            extra_lines.append(f"Выдача: {p_lbl} к 09:00 → выполнение ставится на {exec_lbl} до {fmt_hhmm(exec_m)}.")

        st = str(info.get("status") or "green")
        if st == "red_agree":
            dlg_title = "Требуется согласование переноса"
            body = f"⚠ НАДО СОГЛАСОВАТЬ!\n\nПеренести {cl_lbl} на {exec_lbl} к {fmt_hhmm(exec_m)}?"
            if info.get("reason"):
                extra_lines.append(str(info["reason"]))
        elif st == "orange":
            dlg_title = "Подтверждение переноса"
            body = f"Перенести {cl_lbl} на {exec_lbl} к {fmt_hhmm(exec_m)}?"
            extra_lines.append("Внимание: плотная загрузка (выше нормы).")
        else:
            dlg_title = "Подтверждение переноса"
            body = f"Перенести {cl_lbl} на {exec_lbl} к {fmt_hhmm(exec_m)}?"

        if extra_lines:
            body = body + "\n\n" + "\n".join(extra_lines)

        ans = QMessageBox.question(
            self,
            dlg_title,
            body,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        comment = str(target.get("comment") or "").strip()
        if info.get("rolled_to_prev_day"):
            tag = f"к 09:00 {format_day_column_title(picked_date, today)}"
            if "09:00" not in comment:
                comment = f"{tag}; {comment}" if comment else tag

        mutated = self._store.update_entry(
            entry_uid=entry_uid,
            work_date=exec_d,
            start_min=exec_m,
            client=str(target.get("client") or "Физ. лицо"),
            qty=int(target.get("qty") or 1),
            comment=comment,
        )
        self.refresh_board()
        self.workload_changed.emit()
        if mutated:
            self.entry_mutated.emit(mutated)

    def closeEvent(self, event) -> None:
        if self._cal_worker is not None and self._cal_worker.isRunning():
            self._cal_worker.wait(1500)
        super().closeEvent(event)
