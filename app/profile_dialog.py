import getpass
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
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
    First-run & profile editor dialog:
    - Lets each workstation pick a unique display name and one of 30 schematic minimalist avatars.
    - Blocks choosing an avatar or name already taken by another colleague (from LAN or Google _Профили).
    """

    def __init__(
        self,
        config: AppConfig,
        first_run: bool = False,
        taken_profiles: Optional[List[Dict[str, Any]]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.config = config
        self.first_run = first_run
        prof = config.get_user_profile()
        my_uid = prof["user_id"]

        # Build uniqueness maps from other colleagues' profiles
        self._taken_avatars: Dict[str, str] = {}  # avatar_id -> owner_name
        self._taken_names: Dict[str, str] = {}    # lower_name -> owner_name
        for tp in (taken_profiles or []):
            t_uid = str(tp.get("user_id") or tp.get("uid") or "").strip()
            if t_uid and t_uid == my_uid:
                continue
            t_name = str(tp.get("user_name") or tp.get("name") or "").strip()
            t_av = str(tp.get("user_avatar") or tp.get("avatar") or "").strip()
            if t_name:
                self._taken_names[t_name.lower()] = t_name
            if t_av and t_av in AVATAR_BY_ID:
                self._taken_avatars[t_av] = t_name or "Коллега"

        cur_av = prof["user_avatar"] if prof["user_avatar"] in AVATAR_BY_ID else AVATAR_CATALOG[0]["id"]
        if cur_av in self._taken_avatars:
            # Automatically pre-select the first free avatar
            for item in AVATAR_CATALOG:
                if item["id"] not in self._taken_avatars:
                    cur_av = item["id"]
                    break
        self._selected_avatar: str = cur_av
        self._active_category: str = "Все"
        self._avatar_buttons: Dict[str, QToolButton] = {}
        self.master_added: bool = False
        self._is_admin_state: bool = bool(config.get("user_is_admin", False))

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
            "Выберите уникальное имя и свободную иконку — коллеги в локальной сети увидят вас в шапке и истории изменений:"
            if first_run
            else "Имя и иконка должны быть уникальными — уже занятые коллегами иконки приглушены:"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("QLabel { color: #2C3E50; font-size: 9.2pt; background: transparent; border: none; }")
        name_col.addWidget(hint)

        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        lbl_n = QLabel("Ваше имя:")
        lbl_n.setStyleSheet("QLabel { font-weight: 700; color: #145A32; background: transparent; border: none; }")
        self.name_edit = QLineEdit()
        self.name_edit.setFixedHeight(30)
        self.name_edit.setPlaceholderText("Например: Костя, Андрей, Офис...")
        init_name = str(config.get("user_name") or "").strip()
        if not init_name:
            cand = str(config.get("current_master") or "").strip() or getpass.getuser()
            init_name = "" if cand.lower() in self._taken_names else cand
        self.name_edit.setText(init_name)
        name_row.addWidget(lbl_n)
        name_row.addWidget(self.name_edit, 1)
        name_col.addLayout(name_row)

        roles_row = QHBoxLayout()
        roles_row.setSpacing(14)

        self.chk_is_master = QCheckBox("Мастер")
        self.chk_is_master.setToolTip(
            "Если отмечено и такого мастера ещё нет в списке мастеров — он создастся автоматически."
        )
        self.chk_is_master.setStyleSheet("QCheckBox { font-weight: 600; color: #1C2833; background: transparent; }")
        existing_masters_low = {str(m or "").strip().lower() for m in (config.get("masters") or []) if str(m or "").strip()}
        saved_is_m = config.get("user_is_master", None)
        if saved_is_m is None:
            is_m_init = bool(init_name and init_name.lower() in existing_masters_low)
        else:
            is_m_init = bool(saved_is_m)
        self.chk_is_master.setChecked(is_m_init)

        self.chk_is_admin = QCheckBox("Админ (цены и прайс)")
        self.chk_is_admin.setToolTip(
            "Права на редактирование Прайса и отправку цен в Прайс из Справочников (требуется пароль)."
        )
        self.chk_is_admin.setStyleSheet("QCheckBox { font-weight: 600; color: #9A5B06; background: transparent; }")
        self.chk_is_admin.setChecked(self._is_admin_state)
        self.chk_is_admin.toggled.connect(self._on_admin_toggled)

        roles_row.addWidget(self.chk_is_master)
        roles_row.addWidget(self.chk_is_admin)
        roles_row.addStretch(1)
        name_col.addLayout(roles_row)

        tn_row = QHBoxLayout()
        tn_row.setSpacing(6)
        lbl_tn = QLabel("Типография:")
        lbl_tn.setStyleSheet("QLabel { font-weight: 600; color: #34495E; font-size: 8.8pt; background: transparent; border: none; }")
        self.typo_notify_combo = QComboBox()
        self.typo_notify_combo.setFixedHeight(26)
        self.typo_notify_combo.addItem("Печатник (все новые заказы)", "printer")
        self.typo_notify_combo.addItem("Приёмщик (ответы по своим заказам)", "receiver")
        self.typo_notify_combo.addItem("Уведомления выключены", "off")
        cur_tn = str(config.get("typo_notify_mode", "printer") or "printer").strip().lower()
        tn_idx = self.typo_notify_combo.findData(cur_tn)
        self.typo_notify_combo.setCurrentIndex(tn_idx if tn_idx >= 0 else 0)
        tn_row.addWidget(lbl_tn)
        tn_row.addWidget(self.typo_notify_combo, 1)
        name_col.addLayout(tn_row)

        self.avatar_caption = QLabel("")
        self.avatar_caption.setStyleSheet("QLabel { color: #5D7366; font-size: 8.8pt; font-weight: 600; background: transparent; border: none; }")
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
        self.taken_hint_lbl = QLabel("")
        self.taken_hint_lbl.setStyleSheet("QLabel { color: #7F8C8D; font-size: 8.6pt; background: transparent; border: none; }")
        cat_row.addWidget(self.taken_hint_lbl)
        self._update_taken_hint()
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

    def _update_taken_hint(self) -> None:
        cnt = len(self._taken_avatars)
        if cnt > 0:
            self.taken_hint_lbl.setText(f"Занято коллегами: {cnt}")
            self.taken_hint_lbl.setVisible(True)
        else:
            self.taken_hint_lbl.setVisible(False)

    def merge_taken_profiles(self, profiles: List[Dict[str, Any]]) -> None:
        """Merges freshly synced offline colleagues from Google _Профили live while the dialog is open."""
        my_uid = str(self.config.get_user_profile().get("user_id") or "").strip()
        changed = False
        for tp in (profiles or []):
            t_uid = str(tp.get("user_id") or tp.get("uid") or "").strip()
            if t_uid and t_uid == my_uid:
                continue
            t_name = str(tp.get("user_name") or tp.get("name") or "").strip()
            t_av = str(tp.get("user_avatar") or tp.get("avatar") or "").strip()
            if t_name and t_name.lower() not in self._taken_names:
                self._taken_names[t_name.lower()] = t_name
                changed = True
            if t_av and t_av in AVATAR_BY_ID and t_av not in self._taken_avatars:
                self._taken_avatars[t_av] = t_name or "Коллега"
                changed = True

        if not changed:
            return

        # If currently selected avatar was just discovered as taken by an offline colleague, jump to first free one
        if self._selected_avatar in self._taken_avatars:
            for item in AVATAR_CATALOG:
                if item["id"] not in self._taken_avatars:
                    self._selected_avatar = item["id"]
                    break
        self._update_taken_hint()
        self._rebuild_grid()
        self._update_preview()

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
            owner = self._taken_avatars.get(aid)
            is_taken = owner is not None

            btn = QToolButton()
            btn.setCheckable(not is_taken)
            btn.setEnabled(not is_taken)
            btn.setChecked((not is_taken) and (aid == self._selected_avatar))
            btn.setIcon(render_avatar_icon(aid, size=48, dimmed=is_taken))
            btn.setIconSize(QSize(48, 48))
            btn.setFixedSize(68, 64)

            if is_taken:
                btn.setToolTip(f"{av['name']} — ЗАНЯТО ({owner})")
                btn.setStyleSheet(
                    """
                    QToolButton {
                        background: #F4F6F7;
                        border: 1.5px dashed #CCD1D1;
                        border-radius: 10px;
                        padding: 4px;
                    }
                    """
                )
            else:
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
        if avatar_id in self._taken_avatars:
            return
        self._selected_avatar = avatar_id
        for aid, btn in self._avatar_buttons.items():
            if btn.isEnabled():
                btn.setChecked(aid == avatar_id)
        self._update_preview()

    def _update_preview(self) -> None:
        self.preview_lbl.setPixmap(
            render_avatar_pixmap(self._selected_avatar, size=60, online_dot=True)
        )
        meta = AVATAR_BY_ID.get(self._selected_avatar, AVATAR_CATALOG[0])
        self.avatar_caption.setText(f"Выбрана иконка: {meta['name']}")

    def _on_admin_toggled(self, checked: bool) -> None:
        if not checked:
            self._is_admin_state = False
            return
        if self._is_admin_state:
            return
        expected = str(self.config.get("price_password", "1234") or "1234")
        pwd, ok = QInputDialog.getText(
            self,
            "Права администратора",
            "Введите пароль для включения прав администратора (правка цен и прайса):",
            QLineEdit.EchoMode.Password,
        )
        if not ok:
            self.chk_is_admin.blockSignals(True)
            self.chk_is_admin.setChecked(False)
            self.chk_is_admin.blockSignals(False)
            return
        if pwd != expected:
            QMessageBox.warning(
                self,
                "Неверный пароль",
                "Пароль не подходит. Права администратора не включены.",
            )
            self.chk_is_admin.blockSignals(True)
            self.chk_is_admin.setChecked(False)
            self.chk_is_admin.blockSignals(False)
            return
        self._is_admin_state = True

    def _on_save(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "Имя пользователя", "Введите ваше имя (например, Костя).")
            self.name_edit.setFocus()
            return
        owner_of_name = self._taken_names.get(name.lower())
        if owner_of_name is not None:
            QMessageBox.warning(
                self,
                "Имя уже занято",
                f"Имя «{owner_of_name}» уже используется другим сотрудником.\nПожалуйста, выберите другое имя.",
            )
            self.name_edit.setFocus()
            self.name_edit.selectAll()
            return
        owner_of_av = self._taken_avatars.get(self._selected_avatar)
        if owner_of_av is not None:
            QMessageBox.warning(
                self,
                "Иконка уже занята",
                f"Эта иконка уже выбрана сотрудником «{owner_of_av}».\nПожалуйста, выберите свободную иконку.",
            )
            return
        self.config.set("typo_notify_mode", str(self.typo_notify_combo.currentData() or "printer"), autosave=False)
        self.config.set("user_is_admin", bool(self.chk_is_admin.isChecked()), autosave=False)
        is_master_now = bool(self.chk_is_master.isChecked())
        self.config.set("user_is_master", is_master_now, autosave=False)
        self.config.set_user_profile(name, self._selected_avatar)
        if is_master_now:
            existing_low = {str(m or "").strip().lower() for m in (self.config.get("masters") or []) if str(m or "").strip()}
            if name.lower() not in existing_low:
                self.config.add_unique_list_item("masters", name)
                self.master_added = True
            self.config.set("current_master", name)
        self.accept()
