from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.avatars import AVATAR_BY_ID, AVATAR_CATALOG, render_avatar_icon, render_avatar_pixmap
from app.cache_db import CacheDB
from app.config import AppConfig
from app.updater import parse_version
from app.version import APP_VERSION

DEFAULT_MASTER_ADMIN_PASSWORD = "55555"
MIN_REMOTE_UPDATE_VERSION = (0, 1, 72)


def verify_master_admin_password(config: AppConfig, parent: Optional[QWidget] = None, skip_prompt: bool = False) -> bool:
    """Prompts for the Master-Admin password (default: 55555)."""
    if skip_prompt:
        return True
    expected = str(config.get("master_admin_password", DEFAULT_MASTER_ADMIN_PASSWORD) or DEFAULT_MASTER_ADMIN_PASSWORD).strip() or DEFAULT_MASTER_ADMIN_PASSWORD
    pwd, ok = QInputDialog.getText(
        parent,
        "Доступ Мастер-админа",
        "Введите пароль Мастер-админа для управления пользователями:",
        QLineEdit.EchoMode.Password,
    )
    if not ok:
        return False
    if pwd != expected:
        QMessageBox.warning(parent, "Неверный пароль", "Пароль Мастер-админа не подходит.")
        return False
    return True


class _AdminEditUserDialog(QDialog):
    """Allows Master-Admin to rename any user and assign any avatar."""

    def __init__(self, user_row: Dict[str, Any], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(f"Редактировать пользователя — {user_row.get('user_name') or ''}")
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
        self.setMinimumWidth(520)

        self._selected_avatar: str = str(user_row.get("user_avatar") or "cap_master")
        if self._selected_avatar not in AVATAR_BY_ID:
            self._selected_avatar = AVATAR_CATALOG[0]["id"]
        self._avatar_buttons: Dict[str, QToolButton] = {}
        self._result_name: str = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.preview_lbl = QLabel()
        self.preview_lbl.setFixedSize(48, 48)
        self.preview_lbl.setStyleSheet("QLabel { background: transparent; border: none; }")
        top.addWidget(self.preview_lbl)

        col = QVBoxLayout()
        col.setSpacing(4)
        lbl_n = QLabel("Имя пользователя:")
        lbl_n.setStyleSheet("QLabel { font-weight: 700; color: #145A32; background: transparent; border: none; }")
        self.name_edit = QLineEdit(str(user_row.get("user_name") or ""))
        self.name_edit.setFixedHeight(28)
        col.addWidget(lbl_n)
        col.addWidget(self.name_edit)
        top.addLayout(col, 1)
        root.addLayout(top)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedHeight(270)
        scroll.setFrameShape(QFrame.Shape.StyledPanel)
        grid_host = QWidget()
        grid_host.setObjectName("AdminAvGridHost")
        grid_host.setStyleSheet("QWidget#AdminAvGridHost { background: #FFFFFF; }")
        gl = QGridLayout(grid_host)
        gl.setContentsMargins(8, 8, 8, 8)
        gl.setSpacing(6)

        cols = 6
        for idx, av in enumerate(AVATAR_CATALOG):
            aid = av["id"]
            btn = QToolButton()
            btn.setCheckable(True)
            btn.setChecked(aid == self._selected_avatar)
            btn.setIcon(render_avatar_icon(aid, size=40))
            btn.setIconSize(QSize(40, 40))
            btn.setFixedSize(56, 54)
            btn.setToolTip(f"{av['name']} ({av['category']})")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(
                "QToolButton { background: #FFFFFF; border: 2px solid transparent; border-radius: 9px; padding: 2px; }"
                "QToolButton:hover { background: #F2FAF5; border-color: #A9DFBF; }"
                "QToolButton:checked { background: #E6F7EC; border: 2px solid #198744; }"
            )
            btn.clicked.connect(lambda _=False, a_id=aid: self._pick(a_id))
            self._avatar_buttons[aid] = btn
            gl.addWidget(btn, idx // cols, idx % cols, Qt.AlignmentFlag.AlignCenter)

        scroll.setWidget(grid_host)
        root.addWidget(scroll)

        bot = QHBoxLayout()
        bot.addStretch(1)
        b_cancel = QPushButton("Отмена")
        b_cancel.setFixedHeight(28)
        b_cancel.clicked.connect(self.reject)
        b_ok = QPushButton("Сохранить")
        b_ok.setObjectName("PrimaryBtn")
        b_ok.setFixedHeight(28)
        b_ok.setMinimumWidth(110)
        b_ok.clicked.connect(self._on_ok)
        bot.addWidget(b_cancel)
        bot.addWidget(b_ok)
        root.addLayout(bot)

        self._update_preview()

    def _pick(self, aid: str) -> None:
        self._selected_avatar = aid
        for k, b in self._avatar_buttons.items():
            b.setChecked(k == aid)
        self._update_preview()

    def _update_preview(self) -> None:
        self.preview_lbl.setPixmap(render_avatar_pixmap(self._selected_avatar, size=46))

    def _on_ok(self) -> None:
        nm = self.name_edit.text().strip()
        if not nm:
            QMessageBox.warning(self, "Проверка", "Укажите имя пользователя.")
            return
        self._result_name = nm
        self.accept()

    def result_profile(self) -> Dict[str, str]:
        return {"user_name": self._result_name, "user_avatar": self._selected_avatar}


class UserAdminDialog(QDialog):
    """
    Master-Admin dialog (password 55555) to view, edit, delete workstation user profiles,
    monitor installed X-Service versions across the office, and trigger remote LAN updates
    (with a 10-second colleague warning countdown).
    """

    profile_updated = Signal(dict)        # {user_id, user_name, user_avatar}
    profile_deleted = Signal(str)         # user_id
    refresh_requested = Signal()
    remote_update_requested = Signal(object)  # List[str] of target UIDs

    def __init__(
        self,
        config: AppConfig,
        cache_db: CacheDB,
        online_peers_provider: Optional[Callable[[], List[Dict[str, Any]]]] = None,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.config = config
        self.cache_db = cache_db
        self._online_peers_provider = online_peers_provider
        self._rows: List[Dict[str, Any]] = []

        self.setWindowTitle(f"Мастер-админ — Управление пользователями и версиями (ваш ПК: v{APP_VERSION})")
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
        self.resize(800, 480)
        self.setMinimumSize(680, 410)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        hint = QLabel(
            "Все пользователи из локальной сети и Google-таблицы «_Профили». "
            "Видна версия X-Сервис на каждом ПК; можно удалённо запустить обновление на выбранном ПК "
            "или сразу у всех коллег в сети (с предупреждением 10 секунд перед перезапуском)."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("QLabel { color: #2C3E50; font-size: 9pt; background: transparent; border: none; }")
        root.addWidget(hint)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Пользователь", "Статус / IP", "Версия", "Сетевой ID", "Обновлён"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.table.setIconSize(QSize(32, 32))
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.table.doubleClicked.connect(lambda _idx: self._edit_selected())
        root.addWidget(self.table, 1)

        # Row 1: Remote version updates across office LAN
        upd_frame = QFrame()
        upd_frame.setObjectName("AdminRemoteUpdBar")
        upd_frame.setStyleSheet(
            "QFrame#AdminRemoteUpdBar { background: #EBF5FB; border: 1px solid #AED6F1; border-radius: 7px; }"
        )
        upd_row = QHBoxLayout(upd_frame)
        upd_row.setContentsMargins(10, 7, 10, 7)
        upd_row.setSpacing(8)

        self.lbl_upd_summary = QLabel("")
        self.lbl_upd_summary.setStyleSheet(
            "QLabel { color: #1B4F72; font-size: 8.9pt; font-weight: 600; background: transparent; border: none; }"
        )

        self.btn_upd_one = QPushButton("Обновить выбранного")
        self.btn_upd_one.setFixedHeight(29)
        self.btn_upd_one.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_upd_one.setToolTip(
            "Отправить команду обновления на выбранный онлайн-ПК (у коллеги появится предупреждение на 10 сек)"
        )
        self.btn_upd_one.clicked.connect(self._update_selected)

        self.btn_upd_all = QPushButton("Обновить всех (онлайн)")
        self.btn_upd_all.setObjectName("PrimaryBtn")
        self.btn_upd_all.setFixedHeight(29)
        self.btn_upd_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_upd_all.setToolTip(
            "Отправить команду обновления всем онлайн-коллегам по локальной сети (с предупреждением 10 сек)"
        )
        self.btn_upd_all.clicked.connect(self._update_all_online)

        upd_row.addWidget(self.lbl_upd_summary, 1)
        upd_row.addWidget(self.btn_upd_one)
        upd_row.addWidget(self.btn_upd_all)
        root.addWidget(upd_frame)

        # Row 2: Profile management actions
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.btn_refresh = QPushButton("Обновить список")
        self.btn_refresh.setFixedHeight(30)
        self.btn_refresh.clicked.connect(self._on_refresh_clicked)

        self.btn_edit = QPushButton("Изменить имя / иконку...")
        self.btn_edit.setFixedHeight(30)
        self.btn_edit.clicked.connect(self._edit_selected)

        self.btn_delete = QPushButton("Удалить пользователя")
        self.btn_delete.setFixedHeight(30)
        self.btn_delete.setStyleSheet(
            "QPushButton { background: #FDEDEC; color: #922B21; border: 1px solid #F5B7B1; border-radius: 5px; padding: 0px 12px; font-weight: 600; }"
            "QPushButton:hover { background: #FADBD8; }"
        )
        self.btn_delete.clicked.connect(self._delete_selected)

        btn_close = QPushButton("Закрыть")
        btn_close.setFixedHeight(30)
        btn_close.clicked.connect(self.accept)

        btn_row.addWidget(self.btn_refresh)
        btn_row.addWidget(self.btn_edit)
        btn_row.addWidget(self.btn_delete)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_close)
        root.addLayout(btn_row)

        self.reload_users()

    def _on_refresh_clicked(self) -> None:
        self.refresh_requested.emit()
        self.reload_users()

    def _read_cached_peer_version(self, uid: str) -> str:
        try:
            return str(self.cache_db.get_meta(f"peer_ver:{uid}", "") or "").strip()
        except Exception:
            return ""

    def reload_users(self) -> None:
        sel_u = self._selected_user()
        sel_uid = str(sel_u.get("user_id") or "") if sel_u else ""

        my_prof = self.config.get_user_profile()
        my_uid = str(my_prof.get("user_id") or "").strip()
        my_ver_tuple = parse_version(APP_VERSION)

        merged: Dict[str, Dict[str, Any]] = {}
        for row in self.cache_db.get_all_profiles():
            uid = str(row.get("user_id") or "").strip()
            if not uid:
                continue
            is_me = uid == my_uid
            merged[uid] = {
                "user_id": uid,
                "user_name": str(row.get("user_name") or "").strip() or "Без имени",
                "user_avatar": str(row.get("user_avatar") or "cap_master").strip(),
                "updated_at": str(row.get("updated_at") or "").strip(),
                "online": is_me,
                "ip": "Этот ПК" if is_me else "",
                "version": APP_VERSION if is_me else self._read_cached_peer_version(uid),
                "is_self": is_me,
            }

        if my_uid and my_uid not in merged:
            merged[my_uid] = {
                "user_id": my_uid,
                "user_name": str(my_prof.get("user_name") or "").strip() or "Вы",
                "user_avatar": str(my_prof.get("user_avatar") or "cap_master").strip(),
                "updated_at": "",
                "online": True,
                "ip": "Этот ПК",
                "version": APP_VERSION,
                "is_self": True,
            }

        peers = self._online_peers_provider() if self._online_peers_provider else []
        for p in peers:
            uid = str(p.get("uid") or "").strip()
            if not uid or uid == my_uid:
                continue
            cur = merged.get(uid) or {}
            p_ver = str(p.get("ver") or p.get("version") or "").strip()
            if not p_ver:
                p_ver = str(cur.get("version") or self._read_cached_peer_version(uid) or "")
            merged[uid] = {
                "user_id": uid,
                "user_name": str(p.get("name") or cur.get("user_name") or "Сотрудник").strip(),
                "user_avatar": str(p.get("avatar") or cur.get("user_avatar") or "cap_master").strip(),
                "updated_at": str(cur.get("updated_at") or ""),
                "online": True,
                "ip": str(p.get("ip") or ""),
                "version": p_ver,
                "is_self": False,
            }

        self._rows = sorted(
            merged.values(),
            key=lambda x: (0 if x["is_self"] else (1 if x["online"] else 2), x["user_name"].lower(), x["user_id"]),
        )

        online_others = [u for u in self._rows if u["online"] and not u["is_self"]]
        outdated_online = [
            u for u in online_others if u["version"] and parse_version(u["version"]) < my_ver_tuple
        ]
        if not online_others:
            self.lbl_upd_summary.setText("Удалённое обновление: сейчас нет других ПК в сети")
        elif outdated_online:
            self.lbl_upd_summary.setText(
                f"В сети коллег: {len(online_others)} · требуют обновления (< v{APP_VERSION}): {len(outdated_online)}"
            )
        else:
            self.lbl_upd_summary.setText(
                f"В сети коллег: {len(online_others)} · версии актуальны (v{APP_VERSION})"
            )
        self.btn_upd_all.setEnabled(len(online_others) > 0)

        self.table.setRowCount(len(self._rows))
        restore_row = -1
        for r_i, u in enumerate(self._rows):
            if sel_uid and u["user_id"] == sel_uid:
                restore_row = r_i

            name_disp = f"{u['user_name']} (Вы)" if u["is_self"] else u["user_name"]
            it0 = QTableWidgetItem(render_avatar_icon(u["user_avatar"], size=32, online_dot=u["online"]), name_disp)
            self.table.setItem(r_i, 0, it0)

            if u["is_self"]:
                st_txt = "● В сети (этот ПК)"
            elif u["online"]:
                st_txt = f"● В сети ({u['ip']})" if u["ip"] else "● В сети"
            else:
                st_txt = "○ Не в сети"
            self.table.setItem(r_i, 1, QTableWidgetItem(st_txt))

            ver_raw = str(u.get("version") or "").strip().lstrip("vV")
            if ver_raw:
                vt = parse_version(ver_raw)
                if vt >= my_ver_tuple:
                    it_ver = QTableWidgetItem(f"v{ver_raw}")
                    it_ver.setForeground(QBrush(QColor("#145A32")))
                    it_ver.setToolTip("Актуальная версия")
                else:
                    it_ver = QTableWidgetItem(f"v{ver_raw} ⬆")
                    fnt = it_ver.font()
                    fnt.setBold(True)
                    it_ver.setFont(fnt)
                    if vt < MIN_REMOTE_UPDATE_VERSION:
                        it_ver.setForeground(QBrush(QColor("#922B21")))
                        it_ver.setToolTip(
                            f"Устаревшая версия (актуальная v{APP_VERSION}). "
                            "Удалённое обновление поддерживается начиная с v0.1.72."
                        )
                    else:
                        it_ver.setForeground(QBrush(QColor("#B9770E")))
                        it_ver.setToolTip(
                            f"Устаревшая версия (актуальная v{APP_VERSION}) — можно обновить удалённо!"
                        )
            else:
                it_ver = QTableWidgetItem("—")
                it_ver.setForeground(QBrush(QColor("#7F8C8D")))
                it_ver.setToolTip("Версия станет видна, когда компьютер выйдет в сеть")
            it_ver.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(r_i, 2, it_ver)

            self.table.setItem(r_i, 3, QTableWidgetItem(u["user_id"]))
            self.table.setItem(r_i, 4, QTableWidgetItem(u["updated_at"] or "—"))

        if restore_row >= 0:
            self.table.selectRow(restore_row)

    def _selected_user(self) -> Optional[Dict[str, Any]]:
        row = self.table.currentRow()
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def _update_selected(self) -> None:
        u = self._selected_user()
        if not u:
            QMessageBox.information(self, "Выбор", "Выберите онлайн-пользователя в таблице.")
            return
        if u["is_self"]:
            QMessageBox.information(
                self,
                "Обновление этого ПК",
                "Для обновления своего ПК используйте «Настройки → Рабочее место → Проверить обновления».",
            )
            return
        if not u["online"]:
            QMessageBox.information(
                self,
                "Пользователь не в сети",
                f"Компьютер «{u['user_name']}» сейчас не в сети. "
                "Удалённую команду обновления можно отправить только онлайн-ПК.",
            )
            return

        ver_raw = str(u.get("version") or "").strip().lstrip("vV")
        old_warn = ""
        if ver_raw and parse_version(ver_raw) < MIN_REMOTE_UPDATE_VERSION:
            old_warn = (
                f"\n\nВнимание: на этом ПК сейчас стоит v{ver_raw} (старше v0.1.72) — "
                "приём удалённых команд появился в v0.1.72, поэтому до v0.1.72 его нужно обновить вручную или батником."
            )

        ans = QMessageBox.question(
            self,
            "Удалённое обновление ПК",
            f"Отправить команду обновления на компьютер «{u['user_name']}» ({u['ip'] or 'LAN'})?\n\n"
            "Программа скачает последнюю версию с GitHub, покажет коллеге предупреждение на 10 секунд "
            "(с возможностью отложить на 1 минуту) и перезапустится." + old_warn,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self.remote_update_requested.emit([u["user_id"]])
        QMessageBox.information(
            self,
            "Команда отправлена",
            f"Команда обновления отправлена на ПК «{u['user_name']}».",
        )

    def _update_all_online(self) -> None:
        my_ver_tuple = parse_version(APP_VERSION)
        online_others = [u for u in self._rows if u["online"] and not u["is_self"]]
        if not online_others:
            QMessageBox.information(self, "Нет коллег в сети", "Сейчас в локальной сети нет других открытых ПК.")
            return

        outdated = [u for u in online_others if (not u["version"]) or parse_version(u["version"]) < my_ver_tuple]
        if outdated:
            target_list = outdated
            scope_note = f"устаревшие онлайн-ПК ({len(outdated)} из {len(online_others)})"
        else:
            target_list = online_others
            scope_note = f"все онлайн-ПК ({len(online_others)} шт., чтобы подтянуть новый релиз с GitHub)"

        names_preview = ", ".join(
            f"{u['user_name']} (v{u['version']})" if u["version"] else u["user_name"]
            for u in target_list[:10]
        )
        if len(target_list) > 10:
            names_preview += f" и ещё {len(target_list) - 10}"

        ans = QMessageBox.question(
            self,
            "Массовое обновление офиса",
            f"Запустить удалённое обновление на {scope_note}?\n\n"
            f"Получатели: {names_preview}\n\n"
            "На каждом ПК программа скачает последний релиз с GitHub, покажет коллеге "
            "предупреждение с отсчётом 10 секунд и перезапустится.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        uids = [u["user_id"] for u in target_list]
        self.remote_update_requested.emit(uids)
        QMessageBox.information(
            self,
            "Команда отправлена",
            f"Команда удалённого обновления отправлена на {len(uids)} ПК.",
        )

    def _edit_selected(self) -> None:
        u = self._selected_user()
        if not u:
            QMessageBox.information(self, "Выбор", "Выберите пользователя в таблице.")
            return
        dlg = _AdminEditUserDialog(u, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        res = dlg.result_profile()
        payload = {
            "user_id": u["user_id"],
            "user_name": res["user_name"],
            "user_avatar": res["user_avatar"],
        }
        self.profile_updated.emit(payload)
        self.reload_users()

    def _delete_selected(self) -> None:
        u = self._selected_user()
        if not u:
            QMessageBox.information(self, "Выбор", "Выберите пользователя для удаления.")
            return
        extra = (
            "\n\nЭтот пользователь сейчас В СЕТИ — его компьютер сразу получит сброс профиля "
            "и попросит выбрать новое имя и свободную аватарку."
            if u["online"] and not u["is_self"]
            else (
                "\n\nВнимание: вы удаляете свой собственный профиль на этом ПК!"
                if u["is_self"]
                else ""
            )
        )
        ans = QMessageBox.warning(
            self,
            "Удалить пользователя",
            f"Удалить пользователя «{u['user_name']}» (ID: {u['user_id']}) из базы и Google «_Профили»?{extra}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self.profile_deleted.emit(u["user_id"])
        self.reload_users()
