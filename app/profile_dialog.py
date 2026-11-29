import getpass
from typing import Dict, List, Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.avatars import AVATAR_BY_ID, AVATAR_CATALOG, AVATAR_CATEGORIES, render_avatar_icon, render_avatar_pixmap
from app.config import AppConfig


class ProfileDialog(QDialog):
    """
    Clean first-run & profile editor dialog:
    lets each workstation pick their display name and one of 30 schematic minimalist avatars.
    """

    def __init__(
        self,
        config: AppConfig,
        first_run: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.config = config
        self.first_run = first_run
        prof = config.get_user_profile()

        self._selected_avatar: str = prof["user_avatar"] if prof["user_avatar"] in AVATAR_BY_ID else AVATAR_CATALOG[0]["id"]
        self._active_category: str = "Все"
        self._avatar_buttons: Dict[str, QToolButton] = {}

        self.setWindowTitle("Знакомство — Профиль пользователя" if first_run else "Мой профиль (имя и иконка)")
        self.setMinimumWidth(560)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        # ---- Top preview + name input card ----
        top_card = QFrame()
        top_card.setObjectName("ProfileTopCard")
        top_card.setStyleSheet(
            "QFrame#ProfileTopCard { background: #F5FCF7; border: 1px solid #A9DFBF; border-radius: 10px; }"
        )
        tc_lay = QHBoxLayout(top_card)
        tc_lay.setContentsMargins(14, 12, 14, 12)
        tc_lay.setSpacing(14)

        self.preview_lbl = QLabel()
        self.preview_lbl.setFixedSize(64, 64)
        self.preview_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tc_lay.addWidget(self.preview_lbl)

        name_col = QVBoxLayout()
        name_col.setSpacing(5)
        hint = QLabel(
            "Выберите ваше имя и иконку — коллеги в локальной сети увидят вас в шапке программы и в истории изменений:"
            if first_run
            else "Имя и иконка отображаются у коллег в локальной сети и в журнале изменений «Инфо»:"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #2C3E50; font-size: 9.2pt; background: transparent;")
        name_col.addWidget(hint)

        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        lbl_n = QLabel("Ваше имя:")
        lbl_n.setStyleSheet("font-weight: 700; color: #145A32; background: transparent;")
        self.name_edit = QLineEdit()
        self.name_edit.setFixedHeight(30)
        self.name_edit.setPlaceholderText("Например: Костя, Андрей, Офис...")
        init_name = str(config.get("user_name") or "").strip()
        if not init_name:
            init_name = str(config.get("current_master") or "").strip() or getpass.getuser()
        self.name_edit.setText(init_name)
        name_row.addWidget(lbl_n)
        name_row.addWidget(self.name_edit, 1)
        name_col.addLayout(name_row)

        self.avatar_caption = QLabel("")
        self.avatar_caption.setStyleSheet("color: #5D7366; font-size: 8.8pt; font-weight: 600; background: transparent;")
        name_col.addWidget(self.avatar_caption)

        tc_lay.addLayout(name_col, 1)
        root.addWidget(top_card)

        # ---- Category filter strip ----
        cat_row = QHBoxLayout()
        cat_row.setSpacing(6)
        self.cat_group = QButtonGroup(self)
        self.cat_group.setExclusive(True)
        for cat in AVATAR_CATEGORIES:
            btn = QPushButton(cat)
            btn.setCheckable(True)
            btn.setFixedHeight(26)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                """
                QPushButton {
                    background: #FFFFFF;
                    border: 1px solid #C8D6CE;
                    border-radius: 10px;
                    padding: 0px 12px;
                    font-size: 9pt;
                    font-weight: 600;
                    color: #34495E;
                }
                QPushButton:hover:!checked { background: #EEF8F1; }
                QPushButton:checked {
                    background: #198744;
                    border-color: #198744;
                    color: #FFFFFF;
                }
                """
            )
            if cat == "Все":
                btn.setChecked(True)
            btn.clicked.connect(lambda _=False, c=cat: self._select_category(c))
            self.cat_group.addButton(btn)
            cat_row.addWidget(btn)
        cat_row.addStretch()
        root.addLayout(cat_row)

        # ---- 6x5 Avatar Picker Grid ----
        grid_frame = QFrame()
        grid_frame.setObjectName("AvatarGridCard")
        grid_frame.setStyleSheet(
            "QFrame#AvatarGridCard { background: #FFFFFF; border: 1px solid #D5DBDB; border-radius: 10px; }"
        )
        self.grid_layout = QGridLayout(grid_frame)
        self.grid_layout.setContentsMargins(12, 12, 12, 12)
        self.grid_layout.setSpacing(8)
        root.addWidget(grid_frame)

        # ---- Bottom Buttons ----
        bot = QHBoxLayout()
        bot.addStretch()
        if not first_run:
            btn_cancel = QPushButton("Отмена")
            btn_cancel.setFixedHeight(30)
            btn_cancel.setMinimumWidth(90)
            btn_cancel.clicked.connect(self.reject)
            bot.addWidget(btn_cancel)

        btn_ok = QPushButton("Сохранить профиль" if not first_run else "Начать работу")
        btn_ok.setObjectName("PrimaryBtn")
        btn_ok.setFixedHeight(30)
        btn_ok.setMinimumWidth(140)
        btn_ok.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_ok.clicked.connect(self._on_save)
        bot.addWidget(btn_ok)
        root.addLayout(bot)

        self._rebuild_grid()
        self._update_preview()
        self.adjustSize()

    def _select_category(self, category: str) -> None:
        self._active_category = category
        self._rebuild_grid()

    def _rebuild_grid(self) -> None:
        self._avatar_buttons.clear()
        while self.grid_layout.count():
            it = self.grid_layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        items: List[Dict[str, str]] = [
            a for a in AVATAR_CATALOG
            if self._active_category == "Все" or a["category"] == self._active_category
        ]
        cols = 6
        for idx, av in enumerate(items):
            aid = av["id"]
            btn = QToolButton()
            btn.setCheckable(True)
            btn.setChecked(aid == self._selected_avatar)
            btn.setIcon(render_avatar_icon(aid, size=48))
            btn.setIconSize(QSize(48, 48))
            btn.setFixedSize(68, 64)
            btn.setToolTip(f"{av['name']} ({av['category']})")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                """
                QToolButton {
                    background: #FFFFFF;
                    border: 2px solid transparent;
                    border-radius: 10px;
                    padding: 4px;
                }
                QToolButton:hover {
                    background: #F2FAF5;
                    border: 2px solid #A9DFBF;
                }
                QToolButton:checked {
                    background: #E6F7EC;
                    border: 2.5px solid #198744;
                }
                """
            )
            btn.clicked.connect(lambda _=False, a_id=aid: self._pick_avatar(a_id))
            self._avatar_buttons[aid] = btn
            self.grid_layout.addWidget(btn, idx // cols, idx % cols, Qt.AlignmentFlag.AlignCenter)

    def _pick_avatar(self, avatar_id: str) -> None:
        self._selected_avatar = avatar_id
        for aid, btn in self._avatar_buttons.items():
            btn.setChecked(aid == avatar_id)
        self._update_preview()

    def _update_preview(self) -> None:
        self.preview_lbl.setPixmap(
            render_avatar_pixmap(self._selected_avatar, size=60, online_dot=True)
        )
        meta = AVATAR_BY_ID.get(self._selected_avatar, AVATAR_CATALOG[0])
        self.avatar_caption.setText(f"Выбрана иконка: {meta['name']}")

    def _on_save(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "Имя пользователя", "Введите ваше имя (например, Костя).")
            self.name_edit.setFocus()
            return
        self.config.set_user_profile(name, self._selected_avatar)
        self.accept()
