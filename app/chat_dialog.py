import os
import re
import shutil
import subprocess
import sys
import uuid
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QDesktopServices,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QFontMetrics,
    QImage,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.avatars import render_avatar_pixmap
from app.cache_db import CacheDB
from app.chat_stickers import (
    STICKER_LABELS,
    AnimatedStickerWidget,
    StickerPickerBody,
    make_sticker_token,
    parse_sticker_token,
)
from app.config import AppConfig
from app.lan_chat import IMAGE_EXTS
from app.paths import get_chat_files_dir
from app.widgets import (
    _DismissablePopupFrame,
    make_bell_icon,
    make_clean_files_icon,
    make_paperclip_icon,
    make_smiley_icon,
)


_CHAT_URL_RE = re.compile(r'''(?i)((?:https?://|www\.)[^\s<>"']+)''')
_URL_TRAILING_PUNCT = ".,;:!?)\]}>'\""

_CLEAN_MENU_QSS = (
    "QMenu { background-color: #FFFFFF; color: #1C2833; border: 1px solid #BDC3C7; padding: 4px 0px; }"
    "QMenu::item { padding: 5px 22px 5px 14px; background-color: transparent; }"
    "QMenu::item:selected { background-color: #E6F7EC; color: #145A32; }"
    "QMenu::item:disabled { color: #95A5A6; }"
    "QMenu::separator { height: 1px; background: #E5ECE8; margin: 4px 8px; }"
)


def _linkify_chat_text(raw_text: str) -> str:
    """Escapes HTML and converts http(s):// and www. URLs into clickable browser links."""
    s = str(raw_text or "")
    out: List[str] = []
    pos = 0
    for m in _CHAT_URL_RE.finditer(s):
        start, end = m.span()
        if start > pos:
            out.append(escape(s[pos:start]))
        url_raw = m.group(1)
        trailing = ""
        while url_raw and url_raw[-1] in _URL_TRAILING_PUNCT:
            trailing = url_raw[-1] + trailing
            url_raw = url_raw[:-1]
        if url_raw:
            href = url_raw if url_raw.lower().startswith(("http://", "https://")) else f"https://{url_raw}"
            out.append(
                f'<a href="{escape(href, quote=True)}" '
                f'style="color:#1B4F72;text-decoration:underline;">{escape(url_raw)}</a>'
            )
        if trailing:
            out.append(escape(trailing))
        pos = end
    if pos < len(s):
        out.append(escape(s[pos:]))
    return "".join(out).replace("\n", "<br>")


def _fmt_size(num_bytes: int) -> str:
    n = max(0, int(num_bytes or 0))
    if n < 1024:
        return f"{n} Б"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} КБ"
    return f"{n / (1024 * 1024):.1f} МБ"


def _open_local_file(path_str: str) -> None:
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


def _reveal_in_folder(path_str: str) -> None:
    p = Path(path_str)
    if not p.exists():
        return
    if sys.platform.startswith("win"):
        try:
            subprocess.Popen(["explorer", "/select,", str(p)])
            return
        except Exception:
            pass
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.parent)))


class _ChatInputEdit(QTextEdit):
    """Multi-line chat input: Enter sends, Shift+Enter newline, Esc cancels edit, Ctrl+V pastes screenshots, Russian RMB menu."""

    send_requested = Signal()
    cancel_edit_requested = Signal()
    image_pasted = Signal(QImage)
    files_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setPlaceholderText("Написать сообщение... (Enter — отправить, Ctrl+V — скриншот, файлы можно перетащить)")
        self.setFixedHeight(58)
        self.setAcceptRichText(False)
        self.setStyleSheet(
            """
            QTextEdit {
                background: #FFFFFF;
                border: 1px solid #BDC3C7;
                border-radius: 7px;
                padding: 5px 8px;
                font-size: 9.8pt;
            }
            QTextEdit:focus {
                border: 1.5px solid #198744;
            }
            """
        )

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(_CLEAN_MENU_QSS)
        doc = self.document()
        cursor = self.textCursor()
        has_sel = cursor.hasSelection()
        has_text = bool(self.toPlainText())

        a_undo = QAction("Отменить\tCtrl+Z", menu)
        a_undo.setEnabled(bool(doc and doc.isUndoAvailable()))
        a_undo.triggered.connect(self.undo)
        menu.addAction(a_undo)

        a_redo = QAction("Повторить\tCtrl+Y", menu)
        a_redo.setEnabled(bool(doc and doc.isRedoAvailable()))
        a_redo.triggered.connect(self.redo)
        menu.addAction(a_redo)

        menu.addSeparator()

        a_cut = QAction("Вырезать\tCtrl+X", menu)
        a_cut.setEnabled(has_sel)
        a_cut.triggered.connect(self.cut)
        menu.addAction(a_cut)

        a_copy = QAction("Копировать\tCtrl+C", menu)
        a_copy.setEnabled(has_sel)
        a_copy.triggered.connect(self.copy)
        menu.addAction(a_copy)

        a_paste = QAction("Вставить\tCtrl+V", menu)
        a_paste.triggered.connect(self._paste_smart)
        menu.addAction(a_paste)

        a_del = QAction("Удалить", menu)
        a_del.setEnabled(has_sel)
        a_del.triggered.connect(lambda: self.textCursor().removeSelectedText())
        menu.addAction(a_del)

        menu.addSeparator()

        a_all = QAction("Выделить всё\tCtrl+A", menu)
        a_all.setEnabled(has_text)
        a_all.triggered.connect(self.selectAll)
        menu.addAction(a_all)

        menu.exec(event.globalPos())

    def _paste_smart(self) -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            img = cb.image()
            if not img.isNull():
                self.image_pasted.emit(img)
                return
        self.paste()

    def keyPressEvent(self, event) -> None:
        key = event.key()
        mods = event.modifiers()
        if key == Qt.Key.Key_Escape:
            self.cancel_edit_requested.emit()
            return
        if (mods & Qt.KeyboardModifier.ControlModifier) and (
            event.nativeVirtualKey() == 0x56 or key in (Qt.Key.Key_V, 0x041C, 0x043C)
        ):
            cb = QApplication.clipboard()
            if cb is not None:
                img = cb.image()
                if not img.isNull():
                    self.image_pasted.emit(img)
                    return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (mods & Qt.KeyboardModifier.ShiftModifier):
            self.send_requested.emit()
            return
        super().keyPressEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        md = event.mimeData()
        if md is not None and (md.hasUrls() or md.hasImage()):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        md = event.mimeData()
        if md is not None and (md.hasUrls() or md.hasImage()):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        md = event.mimeData()
        if md is not None and md.hasUrls():
            paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
            if paths:
                self.files_dropped.emit(paths)
                event.acceptProposedAction()
                return
        if md is not None and md.hasImage():
            img = md.imageData()
            if isinstance(img, QImage) and not img.isNull():
                self.image_pasted.emit(img)
                event.acceptProposedAction()
                return
        super().dropEvent(event)


class ChatDialog(QDialog):
    """
    Modeless office mini-messenger window for direct LAN chat with a colleague:
    - Text messages, live message editing (with LAN sync), file attachments, Ctrl+V screenshots
    - Wide adaptive bubbles (~78% of window width, scales smoothly on window resize)
    - Unread incoming messages divider & highlight banner
    - Full Russian right-click menus & Win7-safe styling (zero black tooltip/menu boxes)
    """

    send_payload_requested = Signal(dict)
    edit_payload_requested = Signal(dict)
    marked_read = Signal(str)
    sound_toggled = Signal(bool)

    def __init__(
        self,
        peer: Dict[str, Any],
        config: AppConfig,
        cache_db: CacheDB,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.peer: Dict[str, Any] = dict(peer)
        self.config = config
        self.cache_db = cache_db
        self._is_online: bool = bool(peer.get("online", True))
        self._bubble_entries: List[Dict[str, Any]] = []
        self._editing_msg_uid: str = ""
        self._session_unread_uids: Set[str] = set()
        self._unread_divider_shown: bool = False
        self._geom_ready: bool = False
        self._geom_save_timer = QTimer(self)
        self._geom_save_timer.setSingleShot(True)
        self._geom_save_timer.setInterval(450)
        self._geom_save_timer.timeout.connect(self._save_chat_geometry)

        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setAcceptDrops(True)
        self.setMinimumSize(420, 440)
        self._restore_chat_geometry()

        self._build_ui()
        self.update_peer_info(peer, online=self._is_online)
        self.reload_history(preserve_unread_highlight=True)
        QTimer.singleShot(250, lambda: setattr(self, "_geom_ready", True))

    @property
    def peer_uid(self) -> str:
        return str(self.peer.get("uid") or "")

    def _restore_chat_geometry(self) -> None:
        geom = self.config.get("chat_dialog_geometry") or {}
        has_saved = isinstance(geom, dict) and bool(geom.get("width") and geom.get("height"))
        w = max(420, int(geom.get("width") or 560)) if has_saved else 560
        h = max(440, int(geom.get("height") or 600)) if has_saved else 600

        gx = int(geom["x"]) if (has_saved and "x" in geom) else None
        gy = int(geom["y"]) if (has_saved and "y" in geom) else None
        screen = None
        if gx is not None and gy is not None:
            screen = QApplication.screenAt(QPoint(gx + 40, gy + 30))
        if screen is None:
            screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            max_w = max(420, avail.width() - 24)
            max_h = max(440, avail.height() - 52)
            w = min(w, max_w)
            h = min(h, max_h)
            self.resize(w, h)
            if gx is not None and gy is not None:
                min_x = avail.left() + 6
                max_x = max(min_x, avail.right() - w - 10)
                min_y = avail.top() + 30
                max_y = max(min_y, avail.bottom() - h - 12)
                self.move(max(min_x, min(gx, max_x)), max(min_y, min(gy, max_y)))
        else:
            self.resize(w, h)

        if has_saved and geom.get("maximized"):
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

    def ensure_on_visible_screen(self) -> None:
        """Guarantees a cached chat window never remains off-screen if monitor configuration changed."""
        try:
            g = self.frameGeometry()
            center = g.center()
            if QApplication.screenAt(center) is not None:
                return
            screen = QApplication.primaryScreen()
            if screen is None:
                return
            avail = screen.availableGeometry()
            w = min(max(420, self.width()), max(420, avail.width() - 24))
            h = min(max(440, self.height()), max(440, avail.height() - 52))
            self.resize(w, h)
            x = avail.left() + max(12, (avail.width() - w) // 2)
            y = avail.top() + max(30, (avail.height() - h) // 2)
            self.move(x, y)
        except Exception:
            pass

    def _save_chat_geometry(self) -> None:
        try:
            if self.isMinimized():
                return
            is_max = bool(self.isMaximized())
            norm = self.normalGeometry()
            rect = norm if (is_max and norm.width() >= 420 and norm.height() >= 440) else self.geometry()
            if rect.width() >= 420 and rect.height() >= 440:
                self.config.set(
                    "chat_dialog_geometry",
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

    def _calc_bubble_max_width(self) -> int:
        vp = self.scroll.viewport() if hasattr(self, "scroll") else None
        vp_w = vp.width() if (vp is not None and vp.width() > 220) else max(380, self.width() - 42)
        return max(260, int(vp_w * 0.84))

    def _apply_bubble_width(self, entry: Dict[str, Any], max_w: int) -> None:
        bubble: QFrame = entry["bubble"]
        lbl: Optional[QLabel] = entry.get("label")
        kind = str(entry.get("kind") or "text")
        if lbl is not None:
            raw_text = str(entry.get("raw_text") or "")
            ts_text = str(entry.get("ts_text") or "")
            fm = QFontMetrics(lbl.font())
            adv = getattr(fm, "horizontalAdvance", None) or getattr(fm, "width", None) or (lambda s: len(str(s)) * 7)
            max_line_w = max((adv(line) for line in (raw_text.splitlines() or [""])), default=0)
            ts_w = int(adv(ts_text) * 0.88) if ts_text else 0
            nat_w = max(max_line_w, ts_w) + 34
            target_w = min(max_w, max(126, nat_w))
            bubble.setFixedWidth(target_w)
            lbl.setMaximumWidth(max(90, target_w - 22))
            bubble.updateGeometry()
        elif kind == "file":
            bubble.setMinimumWidth(min(max_w, 300))
            bubble.setMaximumWidth(max_w)
            bubble.updateGeometry()
        else:
            bubble.setMaximumWidth(max_w)
            bubble.updateGeometry()

    def _update_bubble_widths(self) -> None:
        mw = self._calc_bubble_max_width()
        alive: List[Dict[str, Any]] = []
        for entry in self._bubble_entries:
            try:
                self._apply_bubble_width(entry, mw)
                alive.append(entry)
            except RuntimeError:
                pass
        self._bubble_entries = alive
        if hasattr(self, "feed_body"):
            self.feed_body.updateGeometry()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 10)
        root.setSpacing(8)

        # ---- Top Header ----
        hdr = QFrame()
        hdr.setObjectName("ChatHeader")
        hdr.setStyleSheet(
            "QFrame#ChatHeader { background: #F4FBF6; border: 1px solid #B7DEC5; border-radius: 9px; }"
        )
        h_lay = QHBoxLayout(hdr)
        h_lay.setContentsMargins(10, 8, 10, 8)
        h_lay.setSpacing(10)

        self.av_lbl = QLabel()
        self.av_lbl.setFixedSize(36, 36)
        self.av_lbl.setStyleSheet("QLabel { background: transparent; border: none; }")
        h_lay.addWidget(self.av_lbl)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(1)
        self.name_lbl = QLabel("")
        self.name_lbl.setStyleSheet("QLabel { font-weight: 700; font-size: 10.5pt; color: #145A32; background: transparent; border: none; }")
        self.status_lbl = QLabel("")
        self.status_lbl.setStyleSheet("QLabel { font-size: 8.5pt; color: #566573; background: transparent; border: none; }")
        title_col.addWidget(self.name_lbl)
        title_col.addWidget(self.status_lbl)
        h_lay.addLayout(title_col, 1)

        self.btn_sound = QToolButton()
        self.btn_sound.setFixedSize(32, 28)
        self.btn_sound.setIconSize(QSize(18, 18))
        self.btn_sound.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sound.setStyleSheet(
            "QToolButton { background: #FFFFFF; border: 1px solid #C8D6CE; border-radius: 6px; }"
            "QToolButton:hover { background: #E6F7EC; }"
        )
        self.btn_sound.clicked.connect(self._toggle_sound)
        self._refresh_sound_btn()

        btn_clear = QToolButton()
        btn_clear.setIcon(make_clean_files_icon(size=18))
        btn_clear.setIconSize(QSize(18, 18))
        btn_clear.setToolTip("Очистить пересланные файлы этого чата (история переписки сохранится)")
        btn_clear.setFixedSize(32, 28)
        btn_clear.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_clear.setStyleSheet(
            "QToolButton { background: #FFFFFF; border: 1px solid #C8D6CE; border-radius: 6px; }"
            "QToolButton:hover { background: #FDEDEC; border-color: #F5B7B1; }"
        )
        btn_clear.clicked.connect(self._confirm_clear_files)

        h_lay.addWidget(self.btn_sound)
        h_lay.addWidget(btn_clear)
        root.addWidget(hdr)

        # ---- Scrollable Messages Feed ----
        self.scroll = QScrollArea()
        self.scroll.setObjectName("ChatScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setStyleSheet(
            "QScrollArea#ChatScroll { background: #F7F9FA; border: 1px solid #DCE4E0; border-radius: 9px; }"
        )
        self.feed_body = QWidget()
        self.feed_body.setObjectName("ChatFeedBody")
        self.feed_body.setStyleSheet("QWidget#ChatFeedBody { background: #F7F9FA; }")
        self.feed_lay = QVBoxLayout(self.feed_body)
        self.feed_lay.setContentsMargins(10, 10, 10, 10)
        self.feed_lay.setSpacing(8)
        self.feed_lay.addStretch(1)

        self.scroll.setAcceptDrops(False)
        self.scroll.viewport().setAcceptDrops(False)
        self.feed_body.setAcceptDrops(False)
        self.scroll.setWidget(self.feed_body)
        root.addWidget(self.scroll, 1)

        # ---- Visual Drag & Drop highlight banner ----
        self.drop_hint_lbl = QLabel("Отпустите файл(ы), чтобы отправить коллеге")
        self.drop_hint_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.drop_hint_lbl.setVisible(False)
        self.drop_hint_lbl.setStyleSheet(
            "QLabel { background: #E6F7EC; color: #145A32; border: 1.5px dashed #198744; "
            "border-radius: 7px; padding: 7px 10px; font-weight: 700; font-size: 9.2pt; }"
        )
        root.addWidget(self.drop_hint_lbl)

        # ---- Edit Mode Banner ----
        self.edit_banner = QFrame()
        self.edit_banner.setObjectName("ChatEditBanner")
        self.edit_banner.setVisible(False)
        self.edit_banner.setStyleSheet(
            "QFrame#ChatEditBanner { background: #FEF9E7; border: 1px solid #F4D03F; border-radius: 6px; }"
        )
        eb_lay = QHBoxLayout(self.edit_banner)
        eb_lay.setContentsMargins(9, 4, 6, 4)
        eb_lay.setSpacing(6)
        self.edit_banner_lbl = QLabel("Редактирование сообщения (Enter — сохранить, Esc — отмена)")
        self.edit_banner_lbl.setStyleSheet(
            "QLabel { color: #7D6608; font-size: 8.6pt; font-weight: 600; background: transparent; border: none; }"
        )
        btn_cancel_edit = QToolButton()
        btn_cancel_edit.setText("×")
        btn_cancel_edit.setFixedSize(22, 22)
        btn_cancel_edit.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cancel_edit.setToolTip("Отменить редактирование (Esc)")
        btn_cancel_edit.setStyleSheet(
            "QToolButton { background: transparent; color: #7D6608; border: none; font-size: 11pt; font-weight: 700; }"
            "QToolButton:hover { background: #FCF3CF; border-radius: 4px; }"
        )
        btn_cancel_edit.clicked.connect(self._cancel_editing)
        eb_lay.addWidget(self.edit_banner_lbl, 1)
        eb_lay.addWidget(btn_cancel_edit)
        root.addWidget(self.edit_banner)

        # ---- Delivery status notice (subtle) ----
        self.err_lbl = QLabel("")
        self.err_lbl.setVisible(False)
        self.err_lbl.setWordWrap(True)
        self.err_lbl.setStyleSheet(
            "QLabel { background: #FDEDEC; color: #922B21; border: 1px solid #F5B7B1; border-radius: 6px; padding: 5px 8px; font-size: 8.8pt; }"
        )
        root.addWidget(self.err_lbl)

        # ---- Bottom Composer ----
        comp = QHBoxLayout()
        comp.setSpacing(6)

        left_tools = QVBoxLayout()
        left_tools.setContentsMargins(0, 0, 0, 0)
        left_tools.setSpacing(4)

        self.btn_attach = QToolButton()
        self.btn_attach.setIcon(make_paperclip_icon(size=18))
        self.btn_attach.setIconSize(QSize(18, 18))
        self.btn_attach.setToolTip("Отправить файл или картинку (также можно перетащить файл в окно)")
        self.btn_attach.setFixedSize(34, 27)
        self.btn_attach.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_attach.setStyleSheet(
            "QToolButton { background: #FFFFFF; border: 1px solid #BDC3C7; border-radius: 6px; }"
            "QToolButton:hover { background: #EAFAF1; border-color: #198744; }"
        )
        self.btn_attach.clicked.connect(self._pick_and_send_file)

        self.btn_stickers = QToolButton()
        self.btn_stickers.setIcon(make_smiley_icon(size=18))
        self.btn_stickers.setIconSize(QSize(18, 18))
        self.btn_stickers.setToolTip("Анимированные стикеры (40 шт.)")
        self.btn_stickers.setFixedSize(34, 27)
        self.btn_stickers.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_stickers.setStyleSheet(
            "QToolButton { background: #FFFFFF; border: 1px solid #BDC3C7; border-radius: 6px; }"
            "QToolButton:hover { background: #FEF9E7; border-color: #F39C12; }"
        )
        self.btn_stickers.clicked.connect(self._toggle_sticker_picker)

        left_tools.addWidget(self.btn_attach)
        left_tools.addWidget(self.btn_stickers)

        self._sticker_popup = _DismissablePopupFrame(self)
        self._sticker_popup.setObjectName("StickerPopup")
        self._sticker_popup.setStyleSheet(
            "QFrame#StickerPopup { background: #FFFFFF; border: 1.5px solid #198744; border-radius: 10px; }"
        )
        sp_lay = QVBoxLayout(self._sticker_popup)
        sp_lay.setContentsMargins(2, 2, 2, 2)
        self._sticker_picker = StickerPickerBody(self._sticker_popup)
        self._sticker_picker.sticker_picked.connect(self._send_sticker)
        sp_lay.addWidget(self._sticker_picker)

        self.input_edit = _ChatInputEdit()
        self.input_edit.send_requested.connect(self._send_text)
        self.input_edit.cancel_edit_requested.connect(self._cancel_editing)
        self.input_edit.image_pasted.connect(self._send_pasted_image)
        self.input_edit.files_dropped.connect(self._handle_dropped_paths)

        self.btn_send = QPushButton("Отправить")
        self.btn_send.setObjectName("PrimaryBtn")
        self.btn_send.setFixedSize(98, 58)
        self.btn_send.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_send.clicked.connect(self._send_text)

        comp.addLayout(left_tools)
        comp.addWidget(self.input_edit, 1)
        comp.addWidget(self.btn_send)
        root.addLayout(comp)

    def _refresh_sound_btn(self) -> None:
        enabled = bool(self.config.get("chat_sound_enabled", True))
        self.btn_sound.setText("")
        self.btn_sound.setIcon(make_bell_icon(enabled=enabled, size=18))
        self.btn_sound.setToolTip(
            "Звук уведомлений: ВКЛ (нажмите, чтобы выключить)"
            if enabled
            else "Звук уведомлений: ВЫКЛ (нажмите, чтобы включить)"
        )

    def _toggle_sound(self) -> None:
        new_val = not bool(self.config.get("chat_sound_enabled", True))
        self.config.set("chat_sound_enabled", new_val)
        self._refresh_sound_btn()
        self.sound_toggled.emit(new_val)

    def sync_sound_state(self) -> None:
        self._refresh_sound_btn()

    def update_peer_info(self, peer: Dict[str, Any], online: bool = True) -> None:
        self.peer.update(peer)
        self._is_online = bool(online)
        name = str(self.peer.get("name") or "Сотрудник")
        av = str(self.peer.get("avatar") or "cap_master")
        ip = str(self.peer.get("ip") or "")

        self.setWindowTitle(f"Чат — {name}")
        self.av_lbl.setPixmap(render_avatar_pixmap(av, size=34, online_dot=self._is_online, dimmed=not self._is_online))
        self.name_lbl.setText(name)
        if self._is_online:
            ip_txt = f"  •  {ip}" if ip else ""
            self.status_lbl.setText(f"● В сети{ip_txt}")
            self.status_lbl.setStyleSheet("QLabel { font-size: 8.5pt; color: #198744; font-weight: 600; background: transparent; border: none; }")
        else:
            self.status_lbl.setText("○ Не в сети (история доступна для просмотра)")
            self.status_lbl.setStyleSheet("QLabel { font-size: 8.5pt; color: #7F8C8D; background: transparent; border: none; }")

    def reload_history(self, preserve_unread_highlight: bool = False) -> None:
        self._bubble_entries.clear()
        self._unread_divider_shown = False
        while self.feed_lay.count() > 1:
            it = self.feed_lay.takeAt(0)
            if it.widget():
                w = it.widget()
                w.hide()
                w.setParent(None)
                w.deleteLater()

        msgs = self.cache_db.get_chat_history(self.peer_uid, limit=250)
        if preserve_unread_highlight:
            self._session_unread_uids = {
                str(m.get("msg_uid") or "")
                for m in msgs
                if m.get("direction") == "in" and int(m.get("is_read") or 0) == 0 and str(m.get("msg_uid") or "")
            }
        else:
            self._session_unread_uids.clear()

        if not msgs:
            empty = QLabel("Напишите сообщение, вставьте скриншот (Ctrl+V)\nили перетащите файл прямо в это окно")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet("QLabel { color: #7F8C8D; font-size: 9.2pt; padding: 36px 12px; background: transparent; border: none; }")
            self.feed_lay.insertWidget(0, empty)
        else:
            for m in msgs:
                is_unr = str(m.get("msg_uid") or "") in self._session_unread_uids
                if is_unr and not self._unread_divider_shown:
                    self._insert_unread_divider()
                    self._unread_divider_shown = True
                self._insert_bubble(m, highlight_unread=is_unr)
        self._scroll_to_bottom()

    def _insert_unread_divider(self) -> None:
        div = QFrame()
        div.setObjectName("ChatUnreadDivider")
        div.setStyleSheet("QFrame#ChatUnreadDivider { background: transparent; border: none; }")
        dl = QHBoxLayout(div)
        dl.setContentsMargins(6, 4, 6, 4)
        dl.setSpacing(8)

        l1 = QFrame()
        l1.setFixedHeight(1)
        l1.setStyleSheet("QFrame { background: #52BE80; border: none; }")
        lbl = QLabel("Новые сообщения")
        lbl.setStyleSheet(
            "QLabel { background: #E6F7EC; color: #145A32; border: 1px solid #82E0AA; "
            "border-radius: 9px; padding: 1px 10px; font-size: 8pt; font-weight: 700; }"
        )
        l2 = QFrame()
        l2.setFixedHeight(1)
        l2.setStyleSheet("QFrame { background: #52BE80; border: none; }")

        dl.addWidget(l1, 1)
        dl.addWidget(lbl)
        dl.addWidget(l2, 1)
        idx = max(0, self.feed_lay.count() - 1)
        self.feed_lay.insertWidget(idx, div)

    def append_message(self, msg: Dict[str, Any]) -> None:
        # Remove placeholder label if present
        if self.feed_lay.count() == 2:
            first_w = self.feed_lay.itemAt(0).widget()
            if isinstance(first_w, QLabel):
                self.feed_lay.takeAt(0)
                first_w.hide()
                first_w.setParent(None)
                first_w.deleteLater()

        is_in = msg.get("direction") == "in"
        is_unr = is_in and (int(msg.get("is_read") or 0) == 0 or not self.isActiveWindow())
        if is_unr:
            muid = str(msg.get("msg_uid") or "")
            if muid:
                self._session_unread_uids.add(muid)
            if not self._unread_divider_shown:
                self._insert_unread_divider()
                self._unread_divider_shown = True
        self._insert_bubble(msg, highlight_unread=is_unr)
        self._scroll_to_bottom()

    def show_send_error(self, err: str) -> None:
        if err:
            self.err_lbl.setText(err)
            self.err_lbl.setVisible(True)
            QTimer.singleShot(6000, lambda: self.err_lbl.setVisible(False))
        else:
            self.err_lbl.setVisible(False)

    def _start_editing_message(self, msg_uid: str, current_text: str) -> None:
        self._editing_msg_uid = str(msg_uid or "").strip()
        if not self._editing_msg_uid:
            return
        self.edit_banner.setVisible(True)
        self.btn_send.setText("Сохранить")
        self.input_edit.setPlainText(current_text)
        cur = self.input_edit.textCursor()
        cur.movePosition(cur.MoveOperation.End) if hasattr(cur, "MoveOperation") else None
        self.input_edit.setFocus()

    def _cancel_editing(self) -> None:
        if not self._editing_msg_uid:
            return
        self._editing_msg_uid = ""
        self.edit_banner.setVisible(False)
        self.btn_send.setText("Отправить")
        self.input_edit.clear()

    def _show_message_context_menu(
        self,
        lbl: QLabel,
        pos: QPoint,
        msg_uid: str,
        raw_text: str,
        can_edit: bool,
    ) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(_CLEAN_MENU_QSS)

        sel_txt = ""
        try:
            sel_txt = str(lbl.selectedText() or "")
        except Exception:
            sel_txt = ""

        if sel_txt:
            a_copy_sel = QAction("Копировать выделенное", menu)
            a_copy_sel.triggered.connect(lambda: QApplication.clipboard().setText(sel_txt))
            menu.addAction(a_copy_sel)

        a_copy_all = QAction("Копировать сообщение", menu)
        a_copy_all.triggered.connect(lambda: QApplication.clipboard().setText(raw_text))
        menu.addAction(a_copy_all)

        if can_edit and msg_uid:
            menu.addSeparator()
            a_edit = QAction("Изменить сообщение", menu)
            a_edit.triggered.connect(lambda: self._start_editing_message(msg_uid, raw_text))
            menu.addAction(a_edit)

        menu.exec(lbl.mapToGlobal(pos))

    def _insert_bubble(self, msg: Dict[str, Any], highlight_unread: bool = False) -> None:
        is_out = msg.get("direction") == "out"
        msg_uid = str(msg.get("msg_uid") or "")
        is_edited = bool(int(msg.get("is_edited") or 0))

        row_w = QWidget()
        row_w.setObjectName("ChatMsgRow")
        row_w.setStyleSheet("QWidget#ChatMsgRow { background: transparent; }")
        row_lay = QHBoxLayout(row_w)
        row_lay.setContentsMargins(0, 0, 0, 0)
        row_lay.setSpacing(0)

        bubble = QFrame()
        bubble.setObjectName("ChatBubbleOut" if is_out else ("ChatBubbleUnread" if highlight_unread else "ChatBubbleIn"))
        bubble.setMaximumWidth(self._calc_bubble_max_width())
        bubble.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        if is_out:
            bubble.setStyleSheet(
                "QFrame#ChatBubbleOut { background: #DCF4E5; border: 1px solid #A9D9BC; border-radius: 10px; }"
            )
        elif highlight_unread:
            bubble.setStyleSheet(
                "QFrame#ChatBubbleUnread { background: #EAFBF1; border: 1.5px solid #2ECC71; border-radius: 10px; }"
            )
        else:
            bubble.setStyleSheet(
                "QFrame#ChatBubbleIn { background: #FFFFFF; border: 1px solid #D5E0DA; border-radius: 10px; }"
            )
        t_lbl_ref: Optional[QLabel] = None
        b_lay = QVBoxLayout(bubble)
        b_lay.setContentsMargins(11, 7, 11, 6)
        b_lay.setSpacing(5)

        kind = str(msg.get("kind") or "text")
        fpath = str(msg.get("file_path") or "")
        fname = str(msg.get("file_name") or "")
        fsize = int(msg.get("file_size") or 0)
        text = str(msg.get("text") or "")

        if kind == "image" and fpath and Path(fpath).exists():
            pix = QPixmap(fpath)
            if not pix.isNull():
                thumb = pix.scaled(320, 230, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                img_btn = QToolButton()
                img_btn.setIconSize(thumb.size())
                img_btn.setFixedSize(thumb.size() + QSize(4, 4))
                img_btn.setStyleSheet("QToolButton { border: none; background: transparent; padding: 0px; }")
                img_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                img_btn.setToolTip("Нажмите, чтобы открыть изображение в полном размере")
                img_lbl = QLabel(img_btn)
                img_lbl.setPixmap(thumb)
                img_lbl.setGeometry(2, 2, thumb.width(), thumb.height())
                img_lbl.setStyleSheet("QLabel { background: transparent; border: none; }")
                img_btn.clicked.connect(lambda _=False, p=fpath: _open_local_file(p))
                b_lay.addWidget(img_btn)

        if fpath and (kind == "file" or fname):
            f_card = QHBoxLayout()
            f_card.setContentsMargins(0, 0, 0, 0)
            f_card.setSpacing(6)
            disp_name = fname or Path(fpath).name
            f_lbl = QLabel(f"<b>📎 {escape(disp_name)}</b><br><span style='color:#566573;font-size:8pt;'>{_fmt_size(fsize)}</span>")
            f_lbl.setWordWrap(True)
            f_lbl.setStyleSheet("QLabel { font-size: 8.8pt; color: #1C2833; background: transparent; border: none; }")
            f_card.addWidget(f_lbl, 1)

            if Path(fpath).exists():
                b_open = QPushButton("Открыть")
                b_open.setFixedHeight(24)
                b_open.setCursor(Qt.CursorShape.PointingHandCursor)
                b_open.setStyleSheet(
                    "QPushButton { background: #FFFFFF; border: 1px solid #9EC8AE; border-radius: 5px; padding: 0px 8px; font-size: 8.5pt; color: #145A32; font-weight: 600; }"
                    "QPushButton:hover { background: #E6F7EC; }"
                )
                b_open.clicked.connect(lambda _=False, p=fpath: _open_local_file(p))

                b_dir = QPushButton("Папка")
                b_dir.setFixedHeight(24)
                b_dir.setCursor(Qt.CursorShape.PointingHandCursor)
                b_dir.setStyleSheet(
                    "QPushButton { background: #FFFFFF; border: 1px solid #C8D6CE; border-radius: 5px; padding: 0px 7px; font-size: 8.5pt; color: #34495E; }"
                    "QPushButton:hover { background: #EEF2F4; }"
                )
                b_dir.clicked.connect(lambda _=False, p=fpath: _reveal_in_folder(p))
                f_card.addWidget(b_open)
                f_card.addWidget(b_dir)
            else:
                miss = QLabel("(файл удалён)")
                miss.setStyleSheet("QLabel { color: #95A5A6; font-size: 8pt; background: transparent; border: none; }")
                f_card.addWidget(miss)

            b_lay.addLayout(f_card)

        if text:
            sticker_id = parse_sticker_token(text)
            if sticker_id:
                st_widget = AnimatedStickerWidget(sticker_id, size=68, clickable=False)
                b_lay.addWidget(st_widget, 0, Qt.AlignmentFlag.AlignCenter)
                st_cap = QLabel(STICKER_LABELS.get(sticker_id, ""))
                st_cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
                st_cap.setStyleSheet(
                    "QLabel { font-size: 8.6pt; font-weight: 700; color: #145A32; background: transparent; border: none; }"
                )
                b_lay.addWidget(st_cap)
            else:
                t_lbl = QLabel(_linkify_chat_text(text))
                t_lbl.setWordWrap(True)
                t_lbl.setTextFormat(Qt.TextFormat.RichText)
                t_lbl.setOpenExternalLinks(True)
                t_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
                t_lbl.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                can_edit_msg = bool(is_out and kind == "text" and msg_uid)
                t_lbl.customContextMenuRequested.connect(
                    lambda pos, lb=t_lbl, mu=msg_uid, rt=text, ce=can_edit_msg: self._show_message_context_menu(
                        lb, pos, mu, rt, ce
                    )
                )
                t_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
                t_lbl.setStyleSheet("QLabel { font-size: 9.6pt; color: #1C2833; background: transparent; border: none; }")
                b_lay.addWidget(t_lbl)
                t_lbl_ref = t_lbl

        ts_parts = []
        if highlight_unread:
            ts_parts.append("<b style='color:#198744;'>новое</b>")
        if is_edited:
            ts_parts.append("<i>изм.</i>")
        ts_raw = str(msg.get("timestamp_str") or "")
        if ts_raw:
            ts_parts.append(escape(ts_raw))
        ts_lbl = QLabel(" · ".join(ts_parts))
        ts_lbl.setTextFormat(Qt.TextFormat.RichText)
        ts_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        ts_lbl.setStyleSheet("QLabel { font-size: 7.8pt; color: #6E8276; background: transparent; border: none; }")
        b_lay.addWidget(ts_lbl)

        ts_plain_parts = []
        if highlight_unread:
            ts_plain_parts.append("новое")
        if is_edited:
            ts_plain_parts.append("изм.")
        if ts_raw:
            ts_plain_parts.append(ts_raw)
        entry_info: Dict[str, Any] = {
            "bubble": bubble,
            "label": t_lbl_ref,
            "raw_text": text if t_lbl_ref is not None else fname,
            "kind": "text" if t_lbl_ref is not None else kind,
            "ts_text": " · ".join(ts_plain_parts),
        }
        self._bubble_entries.append(entry_info)
        self._apply_bubble_width(entry_info, self._calc_bubble_max_width())

        if is_out:
            row_lay.addStretch(1)
            row_lay.addWidget(bubble)
        else:
            row_lay.addWidget(bubble)
            row_lay.addStretch(1)

        idx = max(0, self.feed_lay.count() - 1)
        self.feed_lay.insertWidget(idx, row_w)

    def _scroll_to_bottom(self) -> None:
        QTimer.singleShot(25, lambda: self.scroll.verticalScrollBar().setValue(self.scroll.verticalScrollBar().maximum()))

    def _send_text(self) -> None:
        txt = self.input_edit.toPlainText().strip()
        if not txt:
            return
        if self._editing_msg_uid:
            muid = self._editing_msg_uid
            self._cancel_editing()
            self.edit_payload_requested.emit(
                {
                    "peer_uid": self.peer_uid,
                    "msg_uid": muid,
                    "new_text": txt,
                    "peer_ip": str(self.peer.get("ip") or ""),
                    "peer_chat_port": int(self.peer.get("chat_port") or 0),
                }
            )
            return
        if not self._is_online:
            self.show_send_error("Сотрудник сейчас не в сети — сообщение нельзя доставить.")
            return
        self.input_edit.clear()
        self.err_lbl.setVisible(False)
        self._emit_outgoing(kind="text", text=txt)

    def _pick_and_send_file(self) -> None:
        if not self._is_online:
            self.show_send_error("Сотрудник сейчас не в сети — файл нельзя отправить.")
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "Выберите файл(ы) для отправки коллеге")
        for p in paths:
            self._send_file_path(p)

    def _send_pasted_image(self, img: QImage) -> None:
        if not self._is_online:
            self.show_send_error("Сотрудник сейчас не в сети — скриншот нельзя отправить.")
            return
        ts_name = datetime.now().strftime("screenshot_%Y%m%d_%H%M%S") + f"_{uuid.uuid4().hex[:4]}.png"
        out_path = get_chat_files_dir() / ts_name
        if img.save(str(out_path), "PNG"):
            self._emit_outgoing(kind="image", text="", file_path=str(out_path))

    def _send_file_path(self, src_path: str) -> None:
        p = Path(src_path)
        if not p.exists() or not p.is_file():
            return
        fsize = int(p.stat().st_size)
        if fsize > 1024 * 1024 * 1024:
            self.show_send_error(f"Файл «{p.name}» больше 1 ГБ.")
            return
        dest_dir = get_chat_files_dir()
        if fsize <= 50 * 1024 * 1024 and p.parent.resolve() != dest_dir.resolve():
            dest = dest_dir / f"{p.stem}_{uuid.uuid4().hex[:5]}{p.suffix}"
            try:
                shutil.copy2(p, dest)
                use_path = dest
            except Exception:
                use_path = p
        else:
            use_path = p
        kind = "image" if use_path.suffix.lower() in IMAGE_EXTS else "file"
        self._emit_outgoing(kind=kind, text="", file_path=str(use_path))

    def _emit_outgoing(self, kind: str, text: str = "", file_path: str = "") -> None:
        fpath_obj = Path(file_path) if file_path else None
        payload = {
            "msg_uid": uuid.uuid4().hex[:16],
            "peer_uid": self.peer_uid,
            "peer_name": str(self.peer.get("name") or "Сотрудник"),
            "peer_avatar": str(self.peer.get("avatar") or "cap_master"),
            "peer_ip": str(self.peer.get("ip") or ""),
            "peer_chat_port": int(self.peer.get("chat_port") or 0),
            "kind": kind,
            "text": text,
            "file_path": file_path,
            "file_name": fpath_obj.name if fpath_obj else "",
            "file_size": int(fpath_obj.stat().st_size) if (fpath_obj and fpath_obj.exists()) else 0,
            "timestamp_str": datetime.now().strftime("%d.%m.%Y %H:%M"),
        }
        self.send_payload_requested.emit(payload)

    def _toggle_sticker_picker(self) -> None:
        if self._sticker_popup.isVisible():
            self._sticker_popup.hide()
            return
        pw = 360
        ph = 344
        pos = self.btn_stickers.mapToGlobal(QPoint(0, -ph - 6))
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            pw = min(pw, max(280, avail.width() - 16))
            ph = min(ph, max(220, avail.height() - 24))
            pos = self.btn_stickers.mapToGlobal(QPoint(0, -ph - 6))
            if pos.x() + pw > avail.right():
                pos.setX(max(avail.left() + 4, avail.right() - pw - 4))
            if pos.y() < avail.top():
                pos.setY(min(avail.bottom() - ph - 4, self.btn_stickers.mapToGlobal(QPoint(0, self.btn_stickers.height() + 4)).y()))
        self._sticker_popup.setGeometry(pos.x(), pos.y(), pw, ph)
        self._sticker_popup.show()
        self._sticker_popup.raise_()

    def _send_sticker(self, sticker_id: str) -> None:
        self._sticker_popup.hide()
        if not self._is_online:
            self.show_send_error("Сотрудник сейчас не в сети — стикер нельзя доставить.")
            return
        self.err_lbl.setVisible(False)
        self._emit_outgoing(kind="text", text=make_sticker_token(sticker_id))

    def _confirm_clear_files(self) -> None:
        peer_name = str(self.peer.get("name") or "сотрудником")
        rows = self.cache_db.get_chat_received_files(self.peer_uid)
        existing = []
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
                self,
                "Очистка пересланных файлов",
                f"В чате с «{peer_name}» нет сохранённых принятых файлов на диске.\n"
                f"История переписки полностью сохранена.",
            )
            return

        ans = QMessageBox.question(
            self,
            "Очистить пересланные файлы",
            f"Удалить с диска принятые файлы из чата с «{peer_name}» ({len(existing)} шт., {_fmt_size(total_bytes)})?\n\n"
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
            self.reload_history(preserve_unread_highlight=False)

    def _handle_dropped_paths(self, paths: List[str]) -> None:
        self.drop_hint_lbl.setVisible(False)
        if not paths:
            return
        if not self._is_online:
            self.show_send_error("Сотрудник сейчас не в сети — файлы нельзя отправить.")
            return
        sent_any = False
        skipped_dirs = 0
        for raw in paths:
            p = Path(raw)
            if p.is_dir():
                skipped_dirs += 1
                continue
            if p.is_file():
                self._send_file_path(str(p))
                sent_any = True
        if skipped_dirs and not sent_any:
            self.show_send_error("Можно перетаскивать файлы (целые папки лучше сначала сжать в ZIP).")

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        md = event.mimeData()
        if md is not None and (md.hasUrls() or md.hasImage()):
            self.drop_hint_lbl.setVisible(True)
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        md = event.mimeData()
        if md is not None and (md.hasUrls() or md.hasImage()):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self.drop_hint_lbl.setVisible(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self.drop_hint_lbl.setVisible(False)
        md = event.mimeData()
        if md is not None and md.hasUrls():
            paths = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
            if paths:
                self._handle_dropped_paths(paths)
                event.acceptProposedAction()
                return
        if md is not None and md.hasImage():
            img = md.imageData()
            if isinstance(img, QImage) and not img.isNull():
                self._send_pasted_image(img)
                event.acceptProposedAction()
                return
        super().dropEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_bubble_widths()
        if getattr(self, "_geom_ready", False) and not self.isMinimized():
            self._geom_save_timer.start()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if getattr(self, "_geom_ready", False) and not self.isMinimized() and not self.isMaximized():
            self._geom_save_timer.start()

    def closeEvent(self, event) -> None:
        self._geom_save_timer.stop()
        self._save_chat_geometry()
        super().closeEvent(event)

    def hideEvent(self, event) -> None:
        self._geom_save_timer.stop()
        self._save_chat_geometry()
        super().hideEvent(event)

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.WindowStateChange and getattr(self, "_geom_ready", False):
            if not self.isMinimized():
                self._geom_save_timer.start()
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.cache_db.mark_chat_read(self.peer_uid)
            self.marked_read.emit(self.peer_uid)
        super().changeEvent(event)

    def showEvent(self, event) -> None:
        self.cache_db.mark_chat_read(self.peer_uid)
        self.marked_read.emit(self.peer_uid)
        super().showEvent(event)
        QTimer.singleShot(0, self._update_bubble_widths)
        self.input_edit.setFocus()
