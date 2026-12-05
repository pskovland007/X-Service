from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QDate, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCalendarWidget,
    QDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from app.cache_db import CacheDB, is_individual_client
from app.config import AppConfig
from app.widgets import FL_DISPLAY, LiveSearchBox
from app.workload_engine import (
    CalendarFetchThread,
    ProductionCalendarCache,
    WorkloadStore,
    build_day_power_segments,
    check_slot_availability,
    compute_day_free_gaps,
    compute_schedule,
    fmt_hhmm,
    format_date_long_ru,
    format_day_column_title,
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


# ==================== POPUP CALENDAR PICKER ====================
class _DateJumpPopup(QDialog):
    """Compact calendar popup to jump directly to any date (places selected date in the center column)."""

    date_picked = Signal(object)  # datetime.date

    def __init__(self, current_date: date, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("WorkloadCalPopup")
        self.setStyleSheet(
            "QDialog#WorkloadCalPopup { background: #FFFFFF; border: 1.5px solid #A8C5B5; border-radius: 8px; }"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        self._cal = QCalendarWidget()
        self._cal.setFirstDayOfWeek(Qt.DayOfWeek.Monday)
        self._cal.setGridVisible(True)
        self._cal.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        self._cal.setSelectedDate(_date_to_qdate(current_date))
        self._cal.setStyleSheet(
            """
            QCalendarWidget QWidget#qt_calendar_navigationbar { background-color: #198744; }
            QCalendarWidget QToolButton { color: #FFFFFF; font-weight: 700; background: transparent; border: none; padding: 4px 6px; }
            QCalendarWidget QToolButton:hover { background: #146C35; border-radius: 4px; }
            QCalendarWidget QAbstractItemView:enabled {
                background: #FFFFFF;
                color: #1C2833;
                selection-background-color: #198744;
                selection-color: #FFFFFF;
            }
            """
        )
        self._cal.clicked.connect(self._on_clicked)
        lay.addWidget(self._cal)

        btn_row = QHBoxLayout()
        btn_today = QPushButton("Сегодня")
        btn_today.setFixedHeight(26)
        btn_today.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_today.setStyleSheet(
            "QPushButton { background: #EAFAF1; color: #145A32; border: 1px solid #82E0AA; border-radius: 5px; font-weight: 600; padding: 0 12px; }"
            "QPushButton:hover { background: #D4EFDF; }"
        )
        btn_today.clicked.connect(self._pick_today)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_today)
        lay.addLayout(btn_row)

    def _on_clicked(self, qd: QDate) -> None:
        self.date_picked.emit(_qdate_to_date(qd))
        self.accept()

    def _pick_today(self) -> None:
        self.date_picked.emit(date.today())
        self.accept()


# ==================== COMPACT 2-CLICK GRID TIME PICKER (NO TALL DROPDOWN!) ====================
class _CompactTimePopup(QDialog):
    """Small, tidy hour+minute grid popup (~238x156 px) — replaces tall scrolling dropdowns."""

    time_changed = Signal(int)  # minutes from midnight

    def __init__(
        self,
        current_min: int,
        start_hour: int = 9,
        end_hour: int = 18,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("CompactTimePopup")
        self.setStyleSheet(
            "QDialog#CompactTimePopup { background: #FFFFFF; border: 1.5px solid #9DC0AC; border-radius: 9px; }"
        )
        self._start_h = max(6, int(start_hour))
        self._end_h = max(self._start_h + 1, int(end_hour))
        self._sel_h = max(self._start_h, min(self._end_h - 1, int(current_min) // 60))
        raw_m = int(current_min) % 60
        self._sel_m = min((0, 15, 30, 45), key=lambda x: abs(x - raw_m))
        self._hour_btns: Dict[int, QPushButton] = {}
        self._min_btns: Dict[int, QPushButton] = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        lbl_h = QLabel("Часы")
        lbl_h.setStyleSheet("QLabel { color: #566573; font-size: 8pt; font-weight: 700; background: transparent; border: none; }")
        lay.addWidget(lbl_h)

        h_grid = QGridLayout()
        h_grid.setSpacing(4)
        hours = list(range(self._start_h, self._end_h))
        cols = 5
        for idx, hr in enumerate(hours):
            b = QPushButton(f"{hr:02d}")
            b.setFixedSize(40, 27)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, h=hr: self._pick_hour(h))
            self._hour_btns[hr] = b
            h_grid.addWidget(b, idx // cols, idx % cols)
        lay.addLayout(h_grid)

        lbl_m = QLabel("Минуты")
        lbl_m.setStyleSheet("QLabel { color: #566573; font-size: 8pt; font-weight: 700; background: transparent; border: none; }")
        lay.addWidget(lbl_m)

        m_row = QHBoxLayout()
        m_row.setSpacing(5)
        for mv in (0, 15, 30, 45):
            b = QPushButton(f":{mv:02d}")
            b.setFixedHeight(27)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _c=False, m=mv: self._pick_minute(m))
            self._min_btns[mv] = b
            m_row.addWidget(b, 1)
        lay.addLayout(m_row)

        self._refresh_styles()

    def _refresh_styles(self) -> None:
        sel_qss = (
            "QPushButton { background: #198744; color: #FFFFFF; border: 1px solid #145A32; "
            "border-radius: 5px; font-weight: 700; font-size: 9pt; }"
        )
        idle_qss = (
            "QPushButton { background: #F2F7F4; color: #1C2833; border: 1px solid #C8D9CE; "
            "border-radius: 5px; font-weight: 600; font-size: 9pt; }"
            "QPushButton:hover { background: #DDF2E5; border-color: #198744; }"
        )
        for h, b in self._hour_btns.items():
            b.setStyleSheet(sel_qss if h == self._sel_h else idle_qss)
        for m, b in self._min_btns.items():
            b.setStyleSheet(sel_qss if m == self._sel_m else idle_qss)

    def _pick_hour(self, hr: int) -> None:
        self._sel_h = hr
        self._refresh_styles()
        self.time_changed.emit(self._sel_h * 60 + self._sel_m)

    def _pick_minute(self, mv: int) -> None:
        self._sel_m = mv
        self._refresh_styles()
        self.time_changed.emit(self._sel_h * 60 + self._sel_m)
        self.accept()


class _CompactTimeButton(QPushButton):
    """Clean button displaying 'HH:MM ▾' that opens _CompactTimePopup safely within screen geometry."""

    time_changed = Signal(int)

    def __init__(
        self,
        initial_min: int,
        start_hour: int = 9,
        end_hour: int = 18,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._start_h = start_hour
        self._end_h = end_hour
        self._minutes = int(initial_min)
        self.setFixedHeight(28)
        self.setFixedWidth(84)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(
            "QPushButton { background: #FFFFFF; color: #145A32; border: 1px solid #BDCAC2; "
            "border-radius: 5px; font-weight: 700; font-size: 9.2pt; padding: 0 8px; }"
            "QPushButton:hover { background: #F0F8F3; border-color: #198744; }"
        )
        self._update_label()
        self.clicked.connect(self._open_popup)

    def minutes(self) -> int:
        return int(self._minutes)

    def set_minutes(self, m: int, emit_signal: bool = False) -> None:
        ws = self._start_h * 60
        we = self._end_h * 60
        self._minutes = max(ws, min(we - 5, int(m)))
        self._update_label()
        if emit_signal:
            self.time_changed.emit(self._minutes)

    def _update_label(self) -> None:
        self.setText(f"{fmt_hhmm(self._minutes)} ▾")

    def _open_popup(self) -> None:
        pop = _CompactTimePopup(self._minutes, start_hour=self._start_h, end_hour=self._end_h, parent=self)
        pop.time_changed.connect(lambda m: self.set_minutes(m, emit_signal=True))
        pop.adjustSize()
        gpos = self.mapToGlobal(QPoint(0, self.height() + 3))
        scr = QApplication.primaryScreen()
        if scr is not None:
            avail = scr.availableGeometry()
            x = min(gpos.x(), avail.right() - pop.width() - 8)
            y = gpos.y()
            if y + pop.height() > avail.bottom() - 8:
                y = self.mapToGlobal(QPoint(0, 0)).y() - pop.height() - 3
            pop.move(max(avail.left() + 8, x), max(avail.top() + 8, y))
        else:
            pop.move(gpos)
        pop.exec()


# ==================== SETTINGS DIALOG (Work hours, lunch -25%, norm min/cartridge) ====================
class WorkloadSettingsDialog(QDialog):
    def __init__(self, settings: Dict[str, Any], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._settings = dict(settings)
        self.setWindowTitle("Параметры расчёта загруженности")
        self.setFixedWidth(395)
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
        form.setContentsMargins(12, 12, 12, 12)
        form.setSpacing(8)

        self.sp_start_h = QSpinBox()
        self.sp_start_h.setRange(7, 12)
        self.sp_start_h.setSuffix(":00")
        self.sp_start_h.setValue(int(self._settings["work_start_min"]) // 60)

        self.sp_end_h = QSpinBox()
        self.sp_end_h.setRange(15, 22)
        self.sp_end_h.setSuffix(":00")
        self.sp_end_h.setValue(int(self._settings["work_end_min"]) // 60)

        self.sp_masters = QSpinBox()
        self.sp_masters.setRange(1, 5)
        self.sp_masters.setValue(int(self._settings["masters_count"]))

        self.sp_norm = QSpinBox()
        self.sp_norm.setRange(4, 60)
        self.sp_norm.setSuffix(" мин / шт.")
        self.sp_norm.setValue(int(round(float(self._settings["norm_min_per_cart"]))))

        self.sp_lunch_drop = QSpinBox()
        self.sp_lunch_drop.setRange(0, 75)
        self.sp_lunch_drop.setSingleStep(5)
        self.sp_lunch_drop.setSuffix(" %")
        drop_pct = int(round((1.0 - float(self._settings["lunch_speed_factor"])) * 100.0))
        self.sp_lunch_drop.setValue(max(0, min(75, drop_pct)))

        hrs_row = QHBoxLayout()
        hrs_row.setSpacing(6)
        hrs_row.addWidget(QLabel("с"))
        hrs_row.addWidget(self.sp_start_h)
        hrs_row.addWidget(QLabel("до"))
        hrs_row.addWidget(self.sp_end_h)
        hrs_row.addStretch(1)

        form.addRow("Рабочие часы:", hrs_row)
        form.addRow("Мастеров в смене:", self.sp_masters)
        form.addRow("Норма (1 мастер):", self.sp_norm)
        form.addRow("Снижение в обед (12–13, 14–15):", self.sp_lunch_drop)
        root.addWidget(card)

        note = QLabel("Один мастер выполняет одну партию клиента (1×), две партии могут идти параллельно. Обед 12–13 и 14–15 учитывается автоматически.")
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
        self._settings["work_start_min"] = st_h * 60
        self._settings["work_end_min"] = en_h * 60
        self._settings["masters_count"] = self.sp_masters.value()
        self._settings["norm_min_per_cart"] = float(self.sp_norm.value())
        self._settings["lunch_speed_factor"] = max(0.25, min(1.0, 1.0 - self.sp_lunch_drop.value() / 100.0))
        self.accept()

    def result_settings(self) -> Dict[str, Any]:
        return dict(self._settings)


# ==================== ADD / EDIT ENTRY DIALOG (Client + Qty + Compact Time Picker + Smart Hint) ====================
class WorkloadEntryDialog(QDialog):
    """
    Clean add/edit popup for a cartridge batch:
    - Client (LiveSearchBox from org catalog + Физ. лицо)
    - Quantity (QSpinBox + quick +1/+2/+5/+10)
    - Date & Compact 2-click Time Picker + live 2-stream availability check & 1-click "Взять HH:MM"
    """

    def __init__(
        self,
        cache_db: CacheDB,
        cal: ProductionCalendarCache,
        settings: Dict[str, Any],
        all_entries: List[Dict[str, Any]],
        initial_date: date,
        initial_min: int,
        edit_entry: Optional[Dict[str, Any]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._cache_db = cache_db
        self._cal = cal
        self._settings = settings
        self._all_entries = list(all_entries or [])
        self._edit_entry = dict(edit_entry) if edit_entry else None
        self._exclude_uid = str(self._edit_entry.get("entry_uid") or "") if self._edit_entry else ""
        self._selected_date: date = initial_date
        self._suggested_date: date = initial_date
        self._suggested_min: int = initial_min
        self.deleted_requested: bool = False

        self.setWindowTitle("Редактировать запись" if self._edit_entry else "Добавить партию картриджей")
        self.setFixedWidth(452)
        self.setObjectName("WorkloadEntryDlg")
        self.setStyleSheet(
            "QDialog#WorkloadEntryDlg { background: #F5F9F6; }"
            "QFrame#EntryCard { background: #FFFFFF; border: 1px solid #CFDCD4; border-radius: 9px; }"
        )

        self._build_ui(initial_min)
        self._recompute_hint()

    def _build_ui(self, initial_min: int) -> None:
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
        qty_row.setSpacing(5)
        self.sp_qty = QSpinBox()
        self.sp_qty.setRange(1, 500)
        self.sp_qty.setFixedHeight(28)
        self.sp_qty.setFixedWidth(78)
        self.sp_qty.setSuffix(" шт.")
        self.sp_qty.setValue(int(self._edit_entry.get("qty") or 5) if self._edit_entry else 5)
        self.sp_qty.valueChanged.connect(lambda _v: self._recompute_hint())
        qty_row.addWidget(self.sp_qty)

        for step in (1, 2, 5, 10):
            b = QPushButton(f"+{step}")
            b.setFixedHeight(26)
            b.setFixedWidth(38)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background: #F0F5F2; color: #145A32; border: 1px solid #C5D8CD; border-radius: 5px; font-weight: 700; }"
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
        self.time_btn = _CompactTimeButton(initial_min, start_hour=ws_h, end_hour=we_h)
        self.time_btn.time_changed.connect(lambda _m: self._recompute_hint())

        dt_row.addWidget(self.btn_date, 1)
        dt_row.addWidget(QLabel("с:"))
        dt_row.addWidget(self.time_btn)
        form.addRow("Дата и время:", dt_row)

        self.ed_comment = QLineEdit(str(self._edit_entry.get("comment") or "") if self._edit_entry else "")
        self.ed_comment.setFixedHeight(28)
        self.ed_comment.setPlaceholderText("Необязательно (например: цветные, с ремонтом)...")
        form.addRow("Примечание:", self.ed_comment)

        root.addWidget(card)

        self.hint_frame = QFrame()
        self.hint_frame.setObjectName("SlotHintFrame")
        h_lay = QHBoxLayout(self.hint_frame)
        h_lay.setContentsMargins(10, 7, 10, 7)
        h_lay.setSpacing(8)
        self.hint_lbl = QLabel("")
        self.hint_lbl.setWordWrap(True)
        self.hint_lbl.setStyleSheet("QLabel { font-size: 8.6pt; font-weight: 600; background: transparent; border: none; }")
        self.btn_take_slot = QPushButton("")
        self.btn_take_slot.setFixedHeight(25)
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
            b_del.setFixedHeight(29)
            b_del.setCursor(Qt.CursorShape.PointingHandCursor)
            b_del.setStyleSheet(
                "QPushButton { background: #FDEDEC; color: #922B21; border: 1px solid #F5B7B1; border-radius: 6px; padding: 0 12px; font-weight: 600; }"
                "QPushButton:hover { background: #FADBD8; }"
            )
            b_del.clicked.connect(self._on_delete)
            btns.addWidget(b_del)

        btns.addStretch(1)
        b_cancel = QPushButton("Отмена")
        b_cancel.setFixedHeight(29)
        b_cancel.clicked.connect(self.reject)
        b_ok = QPushButton("Сохранить" if self._edit_entry else "Добавить")
        b_ok.setObjectName("PrimaryBtn")
        b_ok.setFixedHeight(29)
        b_ok.setMinimumWidth(104)
        b_ok.clicked.connect(self._on_accept)
        btns.addWidget(b_cancel)
        btns.addWidget(b_ok)
        root.addLayout(btns)

    def _open_date_popup(self) -> None:
        pop = _DateJumpPopup(self._selected_date, parent=self)
        pop.date_picked.connect(self._set_selected_date)
        gpos = self.btn_date.mapToGlobal(QPoint(0, self.btn_date.height() + 2))
        pop.move(gpos)
        pop.exec()

    def _set_selected_date(self, d: date) -> None:
        self._selected_date = d
        self.btn_date.setText(format_date_long_ru(d))
        self._recompute_hint()

    def _apply_suggested_slot(self) -> None:
        self._selected_date = self._suggested_date
        self.btn_date.setText(format_date_long_ru(self._selected_date))
        self.time_btn.set_minutes(self._suggested_min, emit_signal=False)
        self._recompute_hint()

    def _recompute_hint(self) -> None:
        cur_min = self.time_btn.minutes()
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
        self._suggested_date = info["suggested_date"]
        self._suggested_min = info["suggested_min"]

        end_d = info["est_end_date"]
        end_m = info["est_end_min"]
        today = date.today()
        end_day_txt = format_day_column_title(end_d, today) if end_d != info["suggested_date"] else ""
        end_txt = f"{end_day_txt} к {fmt_hhmm(end_m)}".strip() if end_day_txt else f"до {fmt_hhmm(end_m)}"

        if info["is_busy"]:
            sug_d = info["suggested_date"]
            sug_day = format_day_column_title(sug_d, today)
            self.hint_frame.setStyleSheet(
                "QFrame#SlotHintFrame { background: #FEF5E7; border: 1px solid #F5B041; border-radius: 7px; }"
            )
            self.hint_lbl.setStyleSheet(
                "QLabel { color: #9A5B06; font-size: 8.5pt; font-weight: 600; background: transparent; border: none; }"
            )
            self.hint_lbl.setText(
                f"{info['reason']} Ближайшее окно: {sug_day} в {fmt_hhmm(info['suggested_min'])} ({end_txt})."
            )
            self.btn_take_slot.setText(f"Взять {fmt_hhmm(info['suggested_min'])}")
            self.btn_take_slot.setVisible(True)
        else:
            if info["overflows_day"]:
                self.hint_frame.setStyleSheet(
                    "QFrame#SlotHintFrame { background: #FDEDEC; border: 1px solid #F5B7B1; border-radius: 7px; }"
                )
                self.hint_lbl.setStyleSheet(
                    "QLabel { color: #922B21; font-size: 8.5pt; font-weight: 600; background: transparent; border: none; }"
                )
                self.hint_lbl.setText(f"Мастер свободен, но партия перейдёт на следующий день ({end_txt}).")
            else:
                self.hint_frame.setStyleSheet(
                    "QFrame#SlotHintFrame { background: #EAFAF1; border: 1px solid #82E0AA; border-radius: 7px; }"
                )
                self.hint_lbl.setStyleSheet(
                    "QLabel { color: #145A32; font-size: 8.5pt; font-weight: 600; background: transparent; border: none; }"
                )
                self.hint_lbl.setText(f"Время свободно (1 мастер): займёт {fmt_hhmm(cur_min)} – {fmt_hhmm(end_m)}.")
            self.btn_take_slot.setVisible(False)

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
        raw_cl = self.client_box.text().strip()
        if not raw_cl:
            raw_cl = FL_DISPLAY
        elif is_individual_client(raw_cl):
            raw_cl = FL_DISPLAY
        self._final_client = raw_cl
        self._final_qty = int(self.sp_qty.value())
        self._final_min = self.time_btn.minutes()
        self._final_comment = self.ed_comment.text().strip()
        self.accept()

    def result_payload(self) -> Dict[str, Any]:
        return {
            "work_date": self._selected_date,
            "start_min": self._final_min,
            "client": self._final_client,
            "qty": self._final_qty,
            "comment": self._final_comment,
        }


# ==================== 5-DAY VERTICAL "ЦЕЛЬНЫЙ СТАКАН" BOARD (QPainter) ====================
class WorkloadBoardWidget(QWidget):
    """
    Minimalist 5-day vertical "цельный стакан" workload canvas (QPainter):
    - Left time axis: 09:00 at bottom -> 18:00 at top
    - 5 full-width vertical day cards (no master column split!)
    - Past time rendered as a matching rounded grey block card + crimson "Сейчас" line
    - White free space has zero text; hover shows tooltip "Можно взять ~N шт. (HH:MM–HH:MM)"
    - Order blocks show exact real 1-master execution time on hover, click to edit/delete
    """

    free_slot_clicked = Signal(object, int)  # date, start_min
    entry_clicked = Signal(str)              # entry_uid
    pan_days_requested = Signal(int)         # delta working days (-1 or +1)

    AXIS_W = 54
    PAD_TOP = 8
    PAD_RIGHT = 10
    PAD_BOTTOM = 12
    HEADER_H = 34
    COL_GAP = 10

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(780, 440)

        self._days: List[date] = []
        self._center_highlight_date: Optional[date] = None
        self._segments_by_date: Dict[date, List[Dict[str, Any]]] = {}
        self._gaps_by_date: Dict[date, List[Dict[str, Any]]] = {}
        self._cal: Optional[ProductionCalendarCache] = None
        self._settings: Dict[str, Any] = {}

        self._order_hit_rects: List[Tuple[QRectF, Dict[str, Any], date]] = []
        self._gap_hit_rects: List[Tuple[QRectF, Dict[str, Any], date]] = []
        self._hover_gap_key: Optional[Tuple[date, float]] = None
        self._hover_entry_uid: str = ""

        self._drag_start_x: Optional[int] = None
        self._drag_accum_x: float = 0.0
        self._did_pan_drag: bool = False

    def set_board_data(
        self,
        days: List[date],
        segments_by_date: Dict[date, List[Dict[str, Any]]],
        cal: ProductionCalendarCache,
        settings: Dict[str, Any],
        center_highlight_date: Optional[date] = None,
    ) -> None:
        self._days = list(days or [])
        self._segments_by_date = segments_by_date or {}
        self._cal = cal
        self._settings = dict(settings)
        self._center_highlight_date = center_highlight_date
        now_dt = datetime.now()
        self._gaps_by_date = {
            d: compute_day_free_gaps(d, self._segments_by_date.get(d, []), cal, self._settings, now_dt=now_dt)
            for d in self._days
        }
        self.update()

    def _y_for_minute(self, m: float, body_top: float, body_bottom: float) -> float:
        ws = float(self._settings.get("work_start_min", 540))
        we = float(self._settings.get("work_end_min", 1080))
        span = max(60.0, we - ws)
        ratio = max(0.0, min(1.0, (float(m) - ws) / span))
        return body_bottom - ratio * (body_bottom - body_top)

    def _minute_for_y(self, y: float, body_top: float, body_bottom: float) -> int:
        ws = float(self._settings.get("work_start_min", 540))
        we = float(self._settings.get("work_end_min", 1080))
        h = max(1.0, body_bottom - body_top)
        ratio = max(0.0, min(1.0, (body_bottom - float(y)) / h))
        raw_m = ws + ratio * (we - ws)
        snapped = int(round(raw_m / 15.0) * 15)
        return max(int(ws), min(int(we) - 15, snapped))

    def _layout_geometry(self) -> Tuple[float, float, float, float]:
        col_count = max(1, len(self._days))
        avail_w = max(200.0, float(self.width()) - self.AXIS_W - self.PAD_RIGHT - self.COL_GAP * (col_count - 1))
        col_w = avail_w / col_count
        card_top = float(self.PAD_TOP)
        body_top = card_top + self.HEADER_H + 6.0
        body_bottom = float(self.height()) - self.PAD_BOTTOM - 6.0
        return col_w, card_top, body_top, body_bottom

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

        axis_x = float(self.AXIS_W) - 8.0
        p.setPen(QPen(QColor("#8AA396"), 1.2))
        p.drawLine(QPointF(axis_x, body_top), QPointF(axis_x, body_bottom))

        f_axis = QFont("Segoe UI", 8.5)
        p.setFont(f_axis)
        start_hr = ws // 60
        end_hr = we // 60
        for hr in range(start_hr, end_hr + 1):
            y = self._y_for_minute(hr * 60.0, body_top, body_bottom)
            p.setPen(QPen(QColor("#8AA396"), 1.2))
            p.drawLine(QPointF(axis_x - 5.0, y), QPointF(axis_x, y))
            p.setPen(QColor("#3E564A"))
            p.drawText(QRectF(2, y - 9, axis_x - 9, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{hr:02d}:00")
            if hr < end_hr:
                y_half = self._y_for_minute(hr * 60.0 + 30.0, body_top, body_bottom)
                p.setPen(QPen(QColor("#B6C9BF"), 1.0))
                p.drawLine(QPointF(axis_x - 3.0, y_half), QPointF(axis_x, y_half))

        card_h = (body_bottom + 6.0) - card_top
        f_hdr = QFont("Segoe UI", 9.5)
        f_hdr.setBold(True)
        f_blk = QFont("Segoe UI", 8.8)
        f_blk.setBold(True)
        f_sub = QFont("Segoe UI", 7.8)
        f_now = QFont("Segoe UI", 8.0)
        f_now.setBold(True)

        sev_palette = {
            "green": ("#43A062", "#31804C"),
            "orange": ("#F08B23", "#D17112"),
            "red": ("#E05252", "#BD3838"),
        }

        for idx, d in enumerate(self._days):
            cx = float(self.AXIS_W) + idx * (col_w + self.COL_GAP)
            card_rect = QRectF(cx, card_top, col_w, card_h)
            is_today = (d == today)
            is_center_hi = (self._center_highlight_date is not None and d == self._center_highlight_date)

            border_col = QColor("#198744") if (is_today or is_center_hi) else QColor("#C6D8CE")
            border_w = 1.6 if (is_today or is_center_hi) else 1.2
            p.setPen(QPen(border_col, border_w))
            p.setBrush(QColor("#FFFFFF"))
            p.drawRoundedRect(card_rect, 9, 9)

            hdr_rect = QRectF(cx + 0.8, card_top + 0.8, col_w - 1.6, self.HEADER_H)
            hdr_bg = QColor("#D5E9DC") if is_today else (QColor("#DFEFE5") if is_center_hi else QColor("#EBF3EE"))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(hdr_bg)
            p.drawRoundedRect(hdr_rect, 8, 8)
            p.drawRect(QRectF(hdr_rect.left(), hdr_rect.bottom() - 8, hdr_rect.width(), 8))

            p.setPen(QPen(QColor("#D0DFD6"), 1.0))
            p.drawLine(QPointF(cx + 1, card_top + self.HEADER_H), QPointF(cx + col_w - 1, card_top + self.HEADER_H))

            p.setFont(f_hdr)
            p.setPen(QColor("#145A32") if (is_today or is_center_hi) else QColor("#243B30"))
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
                    if y_cut > body_top + 2:
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(QColor("#F4F6F5"))
                        p.drawRoundedRect(QRectF(inner_x, body_top, inner_w, y_cut - body_top - 2), 6, 6)

            for gap in self._gaps_by_date.get(d, []):
                y_bot = self._y_for_minute(gap["start_min"], body_top, body_bottom)
                y_top = self._y_for_minute(gap["end_min"], body_top, body_bottom)
                gh = y_bot - y_top
                if gh >= 6.0:
                    grect = QRectF(inner_x, y_top + 1.5, inner_w, max(4.0, gh - 3.0))
                    self._gap_hit_rects.append((grect, gap, d))
                    if self._hover_gap_key == (d, float(gap["start_min"])):
                        p.setPen(QPen(QColor("#A3D9B5"), 1.2, Qt.PenStyle.DashLine))
                        p.setBrush(QColor("#F2FBF5"))
                        p.drawRoundedRect(grect, 6, 6)

            if is_today and now_m > ws + 1.0:
                clamped_now = min(float(we), now_m)
                y_bot = self._y_for_minute(ws, body_top, body_bottom)
                y_top = self._y_for_minute(clamped_now, body_top, body_bottom)
                ph = y_bot - y_top
                if ph >= 6.0:
                    past_rect = QRectF(inner_x, y_top + 2.0, inner_w, max(4.0, ph - 3.0))
                    p.setPen(QPen(QColor("#BFC9C4"), 1.0))
                    p.setBrush(QColor("#CFD7D3"))
                    p.drawRoundedRect(past_rect, 7, 7)

            for seg in self._segments_by_date.get(d, []):
                y_bot = self._y_for_minute(seg["start_min"], body_top, body_bottom)
                y_top = self._y_for_minute(seg["end_min"], body_top, body_bottom)
                bh = max(10.0, y_bot - y_top - 3.0)
                brect = QRectF(inner_x, y_top + 1.5, inner_w, bh)
                self._order_hit_rects.append((brect, seg, d))

                real_end = float(seg.get("real_end_min", seg["end_min"]))
                is_past_blk = (d < today) or (is_today and real_end <= now_m)
                if is_past_blk:
                    bg_hex, bd_hex = "#A5B2AC", "#8E9C96"
                else:
                    bg_hex, bd_hex = sev_palette.get(str(seg.get("severity") or "green"), ("#43A062", "#31804C"))

                is_hov = bool(self._hover_entry_uid and seg.get("entry_uid") == self._hover_entry_uid)
                fill_c = QColor(bg_hex).lighter(108) if is_hov else QColor(bg_hex)
                p.setPen(QPen(QColor("#145A32") if is_hov else QColor(bd_hex), 1.6 if is_hov else 1.1))
                p.setBrush(fill_c)
                p.drawRoundedRect(brect, 7, 7)

                qty_disp = seg["qty_part"] if (seg.get("is_continuation") or seg.get("is_continued_next")) else seg["qty_total"]
                prefix = "↳ " if seg.get("is_continuation") else ""
                suffix = " →" if seg.get("is_continued_next") else ""
                main_lbl = f"{prefix}{seg['client']} ({qty_disp} шт.){suffix}"

                p.setFont(f_blk)
                p.setPen(QColor("#FFFFFF"))
                fm_b = QFontMetrics(f_blk)
                elided = fm_b.elidedText(main_lbl, Qt.TextElideMode.ElideRight, int(max(12, inner_w - 12)))

                if bh >= 34.0 and seg.get("comment"):
                    p.drawText(brect.adjusted(6, 4, -6, -14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, elided)
                    p.setFont(f_sub)
                    p.setPen(QColor("#EEF7F1"))
                    fm_s = QFontMetrics(f_sub)
                    c_el = fm_s.elidedText(str(seg["comment"]), Qt.TextElideMode.ElideRight, int(max(12, inner_w - 12)))
                    p.drawText(brect.adjusted(6, 20, -6, -3), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, c_el)
                elif bh >= 16.0:
                    p.drawText(brect.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)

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

        p.end()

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

        kind, obj, d = self._hit_test(event.pos())
        new_gap_key = (d, float(obj["start_min"])) if (kind == "gap" and d is not None) else None
        new_uid = str(obj.get("entry_uid") or "") if kind == "order" else ""

        if new_gap_key != self._hover_gap_key or new_uid != self._hover_entry_uid:
            self._hover_gap_key = new_gap_key
            self._hover_entry_uid = new_uid
            self.update()

        if kind == "order" and obj is not None:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            rs = float(obj.get("real_start_min", obj["start_min"]))
            re_m = float(obj.get("real_end_min", obj["end_min"]))
            lines = [
                f"{obj['client']} — {obj['qty_total']} шт.",
                f"Выполнение (1 мастер): {fmt_hhmm(rs)} – {fmt_hhmm(re_m)}",
            ]
            if obj.get("is_continued_next"):
                lines.append("Часть партии переносится на следующий рабочий день")
            elif obj.get("is_continuation"):
                lines.append("Продолжение партии с предыдущего рабочего дня")
            if obj.get("comment"):
                lines.append(f"Примечание: {obj['comment']}")
            lines.append("Нажмите для редактирования или удаления")
            QToolTip.showText(self.mapToGlobal(event.pos()), "\n".join(lines), self)
        elif kind == "gap" and obj is not None:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            q = int(obj.get("approx_qty") or 0)
            t1, t2 = fmt_hhmm(obj["start_min"]), fmt_hhmm(obj["end_min"])
            tip = (
                f"Можно взять ~{q} шт. ({t1} – {t2})\nНажмите, чтобы добавить запись"
                if q > 0
                else f"Небольшое окно ({t1} – {t2})\nНажмите, чтобы добавить запись"
            )
            QToolTip.showText(self.mapToGlobal(event.pos()), tip, self)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)
            QToolTip.hideText()

    def leaveEvent(self, event) -> None:
        if self._hover_gap_key is not None or self._hover_entry_uid:
            self._hover_gap_key = None
            self._hover_entry_uid = ""
            self.update()
        QToolTip.hideText()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start_x = event.pos().x()
            self._drag_accum_x = 0.0
            self._did_pan_drag = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            was_pan = self._did_pan_drag
            self._drag_start_x = None
            self._drag_accum_x = 0.0
            self._did_pan_drag = False
            if not was_pan:
                kind, obj, d = self._hit_test(event.pos())
                if kind == "order" and obj is not None:
                    self.entry_clicked.emit(str(obj.get("entry_uid") or ""))
                elif kind == "gap" and obj is not None and d is not None:
                    _cw, _ct, body_top, body_bottom = self._layout_geometry()
                    clicked_m = self._minute_for_y(event.pos().y(), body_top, body_bottom)
                    lo = int(round(float(obj["start_min"])))
                    hi = max(lo, int(round(float(obj["end_min"]))) - 15)
                    snapped = max(lo, min(hi, clicked_m))
                    self.free_slot_clicked.emit(d, snapped)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event) -> None:
        dy = event.angleDelta().y()
        if dy != 0:
            self.pan_days_requested.emit(-1 if dy > 0 else 1)
            event.accept()
            return
        super().wheelEvent(event)


# ==================== MAIN WORKLOAD WINDOW ====================
class WorkloadDialog(QDialog):
    """
    Calm, minimalist workshop load board («Загруженность мастерской»):
    - 5 vertical workday columns ("цельный стакан"), Today on left by default or picked date centered (2+1+2)
    - Inside math: 2 independent nameless master streams (1 client = 1 master), -25% lunch speed (12-13 & 14-15)
    - Official RU production calendar (isdayoff.ru cached locally) skips weekends & holidays automatically
    - Full Stage 2 sync: emits entry_mutated(dict) for instant LAN broadcast & Google Sheet _Загруженность sync
    """

    workload_changed = Signal()
    entry_mutated = Signal(dict)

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

        self._anchor_mode: str = "left"
        self._anchor_date: date = self._cal.next_workday(date.today(), include_self=True)

        self.setWindowTitle("Загруженность мастерской — X-Сервис")
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.resize(980, 620)
        self.setMinimumSize(860, 520)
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
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)

        lbl_title = QLabel("Загруженность мастерской")
        lbl_title.setStyleSheet(
            "QLabel { font-size: 13pt; font-weight: 700; color: #145A32; background: transparent; border: none; }"
        )
        top.addWidget(lbl_title)
        top.addStretch(1)

        self.btn_date_jump = QPushButton("")
        self.btn_date_jump.setIcon(_make_calendar_icon(16))
        self.btn_date_jump.setIconSize(QSize(16, 16))
        self.btn_date_jump.setFixedHeight(30)
        self.btn_date_jump.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_date_jump.setToolTip("Выбрать дату в календаре (выбранный день встанет по центру)")
        self.btn_date_jump.setStyleSheet(
            "QPushButton { background: #FFFFFF; color: #1C2833; border: 1px solid #C2D4CA; border-radius: 7px; padding: 0 12px; font-weight: 600; font-size: 9.2pt; }"
            "QPushButton:hover { background: #F2FAF5; border-color: #198744; }"
        )
        self.btn_date_jump.clicked.connect(self._open_calendar_jump)

        btn_prev = QToolButton()
        btn_prev.setText("◀")
        btn_prev.setFixedSize(30, 30)
        btn_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_prev.setToolTip("Сдвинуть на 1 рабочий день назад")
        btn_prev.setStyleSheet(
            "QToolButton { background: #FFFFFF; color: #145A32; border: 1px solid #C2D4CA; border-radius: 7px; font-weight: 700; }"
            "QToolButton:hover { background: #E6F7EC; border-color: #198744; }"
        )
        btn_prev.clicked.connect(lambda: self._pan_days(-1))

        btn_next = QToolButton()
        btn_next.setText("▶")
        btn_next.setFixedSize(30, 30)
        btn_next.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_next.setToolTip("Сдвинуть на 1 рабочий день вперёд")
        btn_next.setStyleSheet(
            "QToolButton { background: #FFFFFF; color: #145A32; border: 1px solid #C2D4CA; border-radius: 7px; font-weight: 700; }"
            "QToolButton:hover { background: #E6F7EC; border-color: #198744; }"
        )
        btn_next.clicked.connect(lambda: self._pan_days(1))

        self.btn_today = QPushButton("Сегодня")
        self.btn_today.setFixedHeight(30)
        self.btn_today.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_today.setStyleSheet(
            "QPushButton { background: #FFFFFF; color: #145A32; border: 1px solid #C2D4CA; border-radius: 7px; padding: 0 10px; font-weight: 600; }"
            "QPushButton:hover { background: #E6F7EC; border-color: #198744; }"
        )
        self.btn_today.clicked.connect(self._jump_to_today)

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
        btn_cfg.setToolTip("Настройки графика и нормы времени")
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
        root.addLayout(top)

        mid = QHBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        mid.setSpacing(2)

        btn_side_l = QToolButton()
        btn_side_l.setText("‹")
        btn_side_l.setFixedWidth(22)
        btn_side_l.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_side_l.setToolTip("Предыдущий рабочий день")
        btn_side_l.setStyleSheet(
            "QToolButton { background: transparent; color: #7F9A8C; border: none; font-size: 22pt; font-weight: 600; }"
            "QToolButton:hover { color: #145A32; background: #DCECE2; border-radius: 6px; }"
        )
        btn_side_l.clicked.connect(lambda: self._pan_days(-1))

        self.board = WorkloadBoardWidget()
        self.board.free_slot_clicked.connect(self._on_free_slot_clicked)
        self.board.entry_clicked.connect(self._on_entry_clicked)
        self.board.pan_days_requested.connect(self._pan_days)

        btn_side_r = QToolButton()
        btn_side_r.setText("›")
        btn_side_r.setFixedWidth(22)
        btn_side_r.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_side_r.setToolTip("Следующий рабочий день")
        btn_side_r.setStyleSheet(
            "QToolButton { background: transparent; color: #7F9A8C; border: none; font-size: 22pt; font-weight: 600; }"
            "QToolButton:hover { color: #145A32; background: #DCECE2; border-radius: 6px; }"
        )
        btn_side_r.clicked.connect(lambda: self._pan_days(1))

        mid.addWidget(btn_side_l)
        mid.addWidget(self.board, 1)
        mid.addWidget(btn_side_r)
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

    def _visible_days(self) -> List[date]:
        if self._anchor_mode == "center":
            return self._cal.collect_workdays_centered(self._anchor_date, before=2, after=2)
        return self._cal.collect_workdays_from(self._anchor_date, count=5)

    def refresh_board(self) -> None:
        today = date.today()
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
        )

        if self._anchor_mode == "center":
            self.btn_date_jump.setText(format_date_long_ru(center_hi or self._anchor_date))
        else:
            self.btn_date_jump.setText(f"Сегодня: {format_date_long_ru(today)}")

    def _on_clock_tick(self) -> None:
        if self.isVisible():
            self.refresh_board()
        self.workload_changed.emit()

    def _pan_days(self, delta: int) -> None:
        self._anchor_date = self._cal.shift_workdays(self._anchor_date, int(delta))
        self.refresh_board()

    def _jump_to_today(self) -> None:
        self._anchor_mode = "left"
        self._anchor_date = self._cal.next_workday(date.today(), include_self=True)
        self.refresh_board()

    def _open_calendar_jump(self) -> None:
        pop = _DateJumpPopup(self._anchor_date, parent=self)
        pop.date_picked.connect(self._on_calendar_date_picked)
        gpos = self.btn_date_jump.mapToGlobal(QPoint(0, self.btn_date_jump.height() + 3))
        pop.move(gpos)
        pop.exec()

    def _on_calendar_date_picked(self, picked: date) -> None:
        if picked == date.today():
            self._jump_to_today()
            return
        self._anchor_mode = "center"
        self._anchor_date = self._cal.next_workday(picked, include_self=True)
        self.refresh_board()

    def _open_settings(self) -> None:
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
            now_m = max(ws, ((now_dt.hour * 60 + now_dt.minute + 14) // 15) * 15)
        else:
            now_m = ws
        info = check_slot_availability(
            req_date=today_wd,
            req_min=now_m,
            qty=5,
            entries=self._entries,
            cal=self._cal,
            settings=self._settings,
            now_dt=now_dt,
        )
        return info["suggested_date"], info["suggested_min"]

    def _open_add_dialog(self, preset_date: Optional[date] = None, preset_min: Optional[int] = None) -> None:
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
            edit_entry=None,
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

    def _on_free_slot_clicked(self, d: date, start_min: int) -> None:
        self._open_add_dialog(preset_date=d, preset_min=start_min)

    def _on_entry_clicked(self, entry_uid: str) -> None:
        target = next((e for e in self._entries if str(e.get("entry_uid") or "") == entry_uid), None)
        if not target:
            return
        d0 = parse_iso_date(str(target.get("work_date") or "")) or date.today()
        m0 = int(target.get("start_min") or self._settings["work_start_min"])
        dlg = WorkloadEntryDialog(
            cache_db=self.cache_db,
            cal=self._cal,
            settings=self._settings,
            all_entries=self._entries,
            initial_date=d0,
            initial_min=m0,
            edit_entry=target,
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

    def closeEvent(self, event) -> None:
        if self._cal_worker is not None and self._cal_worker.isRunning():
            self._cal_worker.wait(1500)
        super().closeEvent(event)
