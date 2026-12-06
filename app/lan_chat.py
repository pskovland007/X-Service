import json
import os
import re
import socket
import struct
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, Signal

from app.logger import get_logger
from app.paths import get_chat_files_dir, get_typo_files_dir, get_typo_order_dir

_LOG = get_logger("lan_chat")

DEFAULT_CHAT_PORT = 48732
MAX_HEADER_BYTES = 65536
MAX_FILE_BYTES = 1024 * 1024 * 1024  # 1 GB cap for large print-ready files/archives over LAN
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}


def _sanitize_filename(name: str) -> str:
    base = os.path.basename((name or "").strip())
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", base).strip(" .")
    if not base:
        base = "file.bin"
    return base[:140]


def _unique_target_path(directory: Path, filename: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    clean = _sanitize_filename(filename)
    stem = Path(clean).stem
    suffix = Path(clean).suffix
    cand = directory / clean
    if not cand.exists():
        return cand
    ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
    for idx in range(1, 1000):
        cand = directory / f"{stem}_{ts_tag}_{idx}{suffix}"
        if not cand.exists():
            return cand
    return directory / f"{stem}_{uuid.uuid4().hex[:6]}{suffix}"


def _recv_exact(sock: socket.socket, n: int) -> Optional[bytes]:
    chunks = []
    remaining = n
    while remaining > 0:
        chunk = sock.recv(min(262144, remaining))
        if not chunk:
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


class LanChatService(QObject):
    """
    Direct peer-to-peer LAN TCP messaging & file/screenshot transfer service.
    - Runs a background TCP server (default port 48732, ephemeral fallback if busy).
    - Sends messages/files in background worker threads so the Qt UI never blocks.
    - Zero external servers, zero Google API usage.
    """

    message_received = Signal(dict)
    message_edited = Signal(dict)
    admin_profile_command = Signal(dict)
    arcade_score_received = Signal(dict)
    workload_event_received = Signal(dict)
    tables_config_received = Signal(dict)
    send_finished = Signal(str, bool, str)  # msg_uid, ok, error_msg
    typo_event_received = Signal(dict)
    typo_file_downloaded = Signal(str, str, str, bool, str)  # order_uid, file_uid, local_path, ok, error

    def __init__(
        self,
        user_id: str,
        user_name: str,
        user_avatar: str,
        files_dir: Optional[Path] = None,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self._uid = user_id
        self._name = user_name
        self._avatar = user_avatar
        self._files_dir = files_dir or get_chat_files_dir()
        self._running = False
        self._server_sock: Optional[socket.socket] = None
        self._port: int = 0
        self._thread: Optional[threading.Thread] = None
        self._typo_file_resolver: Optional[Callable[[str, str], Optional[Path]]] = None

    @property
    def port(self) -> int:
        return self._port

    def update_identity(self, user_name: str, user_avatar: str) -> None:
        self._name = (user_name or "").strip() or "Сотрудник"
        self._avatar = (user_avatar or "").strip() or "cap_master"

    def set_typo_file_resolver(self, resolver: Optional[Callable[[str, str], Optional[Path]]]) -> None:
        self._typo_file_resolver = resolver

    def start(self) -> int:
        if self._running:
            return self._port
        self._running = True
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        bound = False
        for port_try in (DEFAULT_CHAT_PORT, 0):
            try:
                srv.bind(("0.0.0.0", port_try))
                srv.listen(16)
                srv.settimeout(0.8)
                self._port = int(srv.getsockname()[1])
                bound = True
                break
            except Exception:
                continue
        if not bound:
            try:
                srv.close()
            except Exception:
                pass
            self._running = False
            self._port = 0
            return 0

        self._server_sock = srv
        self._thread = threading.Thread(target=self._accept_loop, name="LanChatServer", daemon=True)
        self._thread.start()
        return self._port

    def stop(self) -> None:
        self._running = False
        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except Exception:
                pass
            self._server_sock = None

    def _accept_loop(self) -> None:
        while self._running and self._server_sock is not None:
            try:
                conn, addr = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            except Exception:
                continue
            t = threading.Thread(
                target=self._handle_client,
                args=(conn, addr),
                name="LanChatClient",
                daemon=True,
            )
            t.start()

    def _handle_client(self, conn: socket.socket, addr) -> None:
        try:
            conn.settimeout(60.0)
            len_raw = _recv_exact(conn, 4)
            if not len_raw:
                return
            hdr_len = struct.unpack("!I", len_raw)[0]
            if hdr_len <= 0 or hdr_len > MAX_HEADER_BYTES:
                return
            hdr_bytes = _recv_exact(conn, hdr_len)
            if not hdr_bytes:
                return
            hdr = json.loads(hdr_bytes.decode("utf-8", errors="replace"))
            if not isinstance(hdr, dict):
                return
            app_tag = hdr.get("app")

            # ---- Master-Admin Tables & Google Drive config broadcast ----
            if app_tag == "xservice_tables_config":
                try:
                    conn.sendall(b'{"ok":true}')
                except Exception:
                    pass
                self.tables_config_received.emit(dict(hdr))
                return

            # ---- Workshop Workload live office sync broadcast ----
            if app_tag == "xservice_workload_event":
                try:
                    conn.sendall(b'{"ok":true}')
                except Exception:
                    pass
                self.workload_event_received.emit(dict(hdr))
                return

            # ---- X-Arcade live office high-score broadcast ----
            if app_tag == "xservice_arcade_score":
                try:
                    conn.sendall(b'{"ok":true}')
                except Exception:
                    pass
                self.arcade_score_received.emit(dict(hdr))
                return

            # ---- Master-Admin live profile edit / delete broadcast ----
            if app_tag == "xservice_admin_profile":
                try:
                    conn.sendall(b'{"ok":true}')
                except Exception:
                    pass
                self.admin_profile_command.emit(dict(hdr))
                return

            # ---- Variant B: Real-time Typography order event push ----
            if app_tag == "xservice_typo_event":
                try:
                    conn.sendall(b'{"ok":true}')
                except Exception:
                    pass
                ev = dict(hdr)
                ev["sender_ip"] = str(addr[0]) if addr else ""
                self.typo_event_received.emit(ev)
                return

            # ---- Variant B: Direct LAN TCP pull for Typography order files ----
            if app_tag == "xservice_typo_file_req":
                self._serve_typo_file(conn, hdr)
                return

            if app_tag == "xservice_chat_edit":
                try:
                    conn.sendall(b'{"ok":true}')
                except Exception:
                    pass
                sender_uid = str(hdr.get("sender_uid") or "").strip()
                msg_uid = str(hdr.get("msg_uid") or "").strip()
                if sender_uid and msg_uid:
                    self.message_edited.emit(
                        {
                            "peer_uid": sender_uid,
                            "msg_uid": msg_uid,
                            "new_text": str(hdr.get("text") or ""),
                        }
                    )
                return

            if app_tag != "xservice_chat":
                return

            file_size = int(hdr.get("file_size") or 0)
            if file_size < 0 or file_size > MAX_FILE_BYTES:
                try:
                    conn.sendall(b'{"ok":false,"error":"limit"}')
                except Exception:
                    pass
                return

            saved_path = ""
            file_name = _sanitize_filename(str(hdr.get("file_name") or "")) if file_size > 0 else ""
            if file_size > 0:
                target = _unique_target_path(self._files_dir, file_name)
                remaining = file_size
                with open(target, "wb") as fp:
                    while remaining > 0:
                        chunk = conn.recv(min(262144, remaining))
                        if not chunk:
                            try:
                                target.unlink(missing_ok=True)
                            except Exception:
                                pass
                            return
                        fp.write(chunk)
                        remaining -= len(chunk)
                saved_path = str(target)

            # Send tiny ACK
            try:
                conn.sendall(b'{"ok":true}')
            except Exception:
                pass

            sender_uid = str(hdr.get("sender_uid") or "").strip()
            if not sender_uid:
                return

            kind = str(hdr.get("kind") or "text").strip()
            if saved_path and kind == "file":
                if Path(saved_path).suffix.lower() in IMAGE_EXTS:
                    kind = "image"

            msg = {
                "msg_uid": str(hdr.get("msg_uid") or uuid.uuid4().hex[:16]),
                "peer_uid": sender_uid,
                "peer_name": str(hdr.get("sender_name") or "Сотрудник")[:40],
                "peer_avatar": str(hdr.get("sender_avatar") or "cap_master")[:40],
                "peer_ip": str(addr[0]) if addr else "",
                "direction": "in",
                "kind": kind,
                "text": str(hdr.get("text") or ""),
                "file_name": file_name,
                "file_path": saved_path,
                "file_size": file_size,
                "timestamp_str": str(hdr.get("timestamp_str") or datetime.now().strftime("%d.%m.%Y %H:%M")),
            }
            self.message_received.emit(msg)
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def send_message_async(
        self,
        target_ip: str,
        target_port: int,
        msg_uid: str,
        kind: str = "text",
        text: str = "",
        file_path: str = "",
        timestamp_str: str = "",
    ) -> None:
        t = threading.Thread(
            target=self._send_worker,
            args=(target_ip, int(target_port or DEFAULT_CHAT_PORT), msg_uid, kind, text, file_path, timestamp_str),
            name="LanChatSend",
            daemon=True,
        )
        t.start()

    def _send_worker(
        self,
        target_ip: str,
        target_port: int,
        msg_uid: str,
        kind: str,
        text: str,
        file_path: str,
        timestamp_str: str,
    ) -> None:
        if not target_ip or target_port <= 0:
            self.send_finished.emit(msg_uid, False, "Сотрудник сейчас не в сети")
            return

        file_name = ""
        file_size = 0
        fpath_obj: Optional[Path] = None
        if file_path:
            fpath_obj = Path(file_path)
            if not fpath_obj.exists() or not fpath_obj.is_file():
                self.send_finished.emit(msg_uid, False, "Файл не найден на диске")
                return
            file_size = int(fpath_obj.stat().st_size)
            if file_size > MAX_FILE_BYTES:
                self.send_finished.emit(msg_uid, False, "Файл превышает ограничение 1 ГБ")
                return
            file_name = fpath_obj.name

        header = {
            "app": "xservice_chat",
            "msg_uid": msg_uid,
            "sender_uid": self._uid,
            "sender_name": self._name,
            "sender_avatar": self._avatar,
            "kind": kind,
            "text": text,
            "file_name": file_name,
            "file_size": file_size,
            "timestamp_str": timestamp_str or datetime.now().strftime("%d.%m.%Y %H:%M"),
        }
        hdr_bytes = json.dumps(header, ensure_ascii=False).encode("utf-8")

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.settimeout(12.0)
            sock.connect((target_ip, target_port))
            sock.sendall(struct.pack("!I", len(hdr_bytes)))
            sock.sendall(hdr_bytes)

            if fpath_obj is not None and file_size > 0:
                sock.settimeout(60.0)
                with open(fpath_obj, "rb") as fp:
                    while True:
                        buf = fp.read(262144)
                        if not buf:
                            break
                        sock.sendall(buf)

            sock.settimeout(20.0)
            ack = sock.recv(128)
            if b"true" in ack:
                self.send_finished.emit(msg_uid, True, "")
            else:
                self.send_finished.emit(msg_uid, False, "Коллега не подтвердил получение")
        except Exception as exc:
            self.send_finished.emit(msg_uid, False, f"Нет связи с компьютером коллеги ({exc})")
        finally:
            try:
                sock.close()
            except Exception:
                pass


    def send_edit_async(
        self,
        target_ip: str,
        target_port: int,
        msg_uid: str,
        new_text: str,
    ) -> None:
        if not target_ip or not msg_uid:
            return
        port = int(target_port or DEFAULT_CHAT_PORT)
        hdr = {
            "app": "xservice_chat_edit",
            "sender_uid": self._uid,
            "msg_uid": str(msg_uid),
            "text": str(new_text or ""),
        }
        hdr_bytes = json.dumps(hdr, ensure_ascii=False).encode("utf-8")

        def _worker() -> None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.settimeout(5.0)
                sock.connect((target_ip, port))
                sock.sendall(struct.pack("!I", len(hdr_bytes)))
                sock.sendall(hdr_bytes)
                try:
                    sock.recv(64)
                except Exception:
                    pass
            except Exception:
                pass
            finally:
                try:
                    sock.close()
                except Exception:
                    pass

        threading.Thread(target=_worker, name="LanChatEdit", daemon=True).start()

    # ==================== VARIANT B: TYPOGRAPHY LAN P2P EVENTS & FILE PULL ====================
    def _serve_typo_file(self, conn: socket.socket, hdr: Dict[str, Any]) -> None:
        order_uid = str(hdr.get("order_uid") or "").strip()
        file_uid = str(hdr.get("file_uid") or "").strip()
        req_name = _sanitize_filename(str(hdr.get("file_name") or ""))

        fpath: Optional[Path] = None
        if self._typo_file_resolver is not None and order_uid and file_uid:
            try:
                cand = self._typo_file_resolver(order_uid, file_uid)
                if cand is not None and Path(cand).is_file():
                    fpath = Path(cand)
            except Exception:
                fpath = None

        # Fallback: look in legacy order dir (without creating empty folder) or search typo_files
        if fpath is None and order_uid:
            odir = get_typo_order_dir(order_uid, create=False)
            if odir.is_dir():
                if req_name and (odir / req_name).is_file():
                    fpath = odir / req_name
                elif file_uid:
                    for p in odir.glob(f"{file_uid}_*"):
                        if p.is_file():
                            fpath = p
                            break
            if fpath is None and req_name:
                root_dir = get_typo_files_dir()
                try:
                    date_dirs = sorted(
                        (d for d in root_dir.iterdir() if d.is_dir()),
                        key=lambda p: p.name,
                        reverse=True,
                    )[:21]
                    for dd in date_dirs:
                        for cand in dd.rglob(req_name):
                            if cand.is_file():
                                fpath = cand
                                break
                        if fpath is not None:
                            break
                except Exception as exc:
                    _LOG.debug("Ошибка поиска файла типографии %s: %s", req_name, exc)

        if fpath is None or not fpath.is_file():
            err_hdr = json.dumps(
                {"ok": False, "error": "Файл не найден на компьютере коллеги"},
                ensure_ascii=False,
            ).encode("utf-8")
            try:
                conn.sendall(struct.pack("!I", len(err_hdr)))
                conn.sendall(err_hdr)
            except Exception:
                pass
            return

        fsize = int(fpath.stat().st_size)
        if fsize > MAX_FILE_BYTES:
            err_hdr = json.dumps(
                {"ok": False, "error": "Файл превышает лимит 1 ГБ"},
                ensure_ascii=False,
            ).encode("utf-8")
            try:
                conn.sendall(struct.pack("!I", len(err_hdr)))
                conn.sendall(err_hdr)
            except Exception:
                pass
            return

        resp_hdr = json.dumps(
            {"ok": True, "file_name": fpath.name, "file_size": fsize},
            ensure_ascii=False,
        ).encode("utf-8")
        try:
            conn.settimeout(60.0)
            conn.sendall(struct.pack("!I", len(resp_hdr)))
            conn.sendall(resp_hdr)
            with open(fpath, "rb") as fp:
                while True:
                    chunk = fp.read(262144)
                    if not chunk:
                        break
                    conn.sendall(chunk)
        except Exception:
            pass

    def broadcast_tables_config_async(
        self,
        peers: List[Dict[str, Any]],
        registry_payload: Dict[str, Any],
    ) -> int:
        """Pushes shared Google tables config & credentials.json to all online LAN peers without resetting profiles."""
        if not peers or not isinstance(registry_payload, dict):
            return 0
        targets = []
        for p in peers:
            ip = str(p.get("ip") or "").strip()
            port = int(p.get("chat_port") or DEFAULT_CHAT_PORT)
            if ip and port > 0:
                targets.append((ip, port))
        if not targets:
            return 0
        packet = {
            "app": "xservice_tables_config",
            "sender_uid": self._uid,
            "sender_name": self._name,
            "registry": dict(registry_payload),
        }
        hdr_bytes = json.dumps(packet, ensure_ascii=False).encode("utf-8")

        def _send_one(ip: str, port: int) -> None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.settimeout(4.0)
                sock.connect((ip, port))
                sock.sendall(struct.pack("!I", len(hdr_bytes)))
                sock.sendall(hdr_bytes)
                try:
                    sock.recv(64)
                except Exception:
                    pass
            except Exception:
                pass
            finally:
                try:
                    sock.close()
                except Exception:
                    pass

        for ip, port in targets:
            threading.Thread(target=_send_one, args=(ip, port), name="LanTablesConfig", daemon=True).start()
        return len(targets)

    def broadcast_workload_event_async(
        self,
        peers: List[Dict[str, Any]],
        entry: Dict[str, Any],
    ) -> None:
        if not peers or not isinstance(entry, dict) or not entry.get("entry_uid"):
            return
        targets = []
        for p in peers:
            ip = str(p.get("ip") or "").strip()
            port = int(p.get("chat_port") or DEFAULT_CHAT_PORT)
            if ip and port > 0:
                targets.append((ip, port))
        if not targets:
            return
        packet = {
            "app": "xservice_workload_event",
            "sender_uid": self._uid,
            "sender_name": self._name,
            "entry": dict(entry),
        }
        hdr_bytes = json.dumps(packet, ensure_ascii=False).encode("utf-8")

        def _send_one(ip: str, port: int) -> None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.settimeout(2.0)
                sock.connect((ip, port))
                sock.sendall(struct.pack("!I", len(hdr_bytes)))
                sock.sendall(hdr_bytes)
                try:
                    sock.recv(64)
                except Exception:
                    pass
            except Exception:
                pass
            finally:
                try:
                    sock.close()
                except Exception:
                    pass

        for ip, port in targets:
            threading.Thread(target=_send_one, args=(ip, port), name="LanWorkloadSync", daemon=True).start()

    def broadcast_arcade_score_async(
        self,
        peers: List[Dict[str, Any]],
        game_id: str,
        best_score: int,
        achieved_at: str = "",
    ) -> None:
        if not peers or not game_id or int(best_score or 0) <= 0:
            return
        targets = []
        for p in peers:
            ip = str(p.get("ip") or "").strip()
            port = int(p.get("chat_port") or DEFAULT_CHAT_PORT)
            if ip and port > 0:
                targets.append((ip, port))
        if not targets:
            return
        packet = {
            "app": "xservice_arcade_score",
            "game_id": str(game_id).strip().lower(),
            "user_id": self._uid,
            "user_name": self._name,
            "user_avatar": self._avatar,
            "best_score": int(best_score),
            "achieved_at": str(achieved_at or datetime.now().strftime("%d.%m.%Y")),
        }
        hdr_bytes = json.dumps(packet, ensure_ascii=False).encode("utf-8")

        def _send_one(ip: str, port: int) -> None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.settimeout(2.0)
                sock.connect((ip, port))
                sock.sendall(struct.pack("!I", len(hdr_bytes)))
                sock.sendall(hdr_bytes)
                try:
                    sock.recv(64)
                except Exception:
                    pass
            except Exception:
                pass
            finally:
                try:
                    sock.close()
                except Exception:
                    pass

        for ip, port in targets:
            threading.Thread(target=_send_one, args=(ip, port), name="LanArcadeScore", daemon=True).start()

    def broadcast_admin_profile_cmd_async(
        self,
        peers: List[Dict[str, Any]],
        action: str,
        target_uid: str,
        user_name: str = "",
        user_avatar: str = "",
    ) -> None:
        if not peers or not target_uid:
            return
        targets = []
        for p in peers:
            ip = str(p.get("ip") or "").strip()
            port = int(p.get("chat_port") or DEFAULT_CHAT_PORT)
            if ip and port > 0:
                targets.append((ip, port))
        if not targets:
            return
        packet = {
            "app": "xservice_admin_profile",
            "action": str(action or "").strip(),
            "target_uid": str(target_uid or "").strip(),
            "user_name": str(user_name or "").strip(),
            "user_avatar": str(user_avatar or "").strip(),
            "sender_uid": self._uid,
        }
        hdr_bytes = json.dumps(packet, ensure_ascii=False).encode("utf-8")

        def _send_one(ip: str, port: int) -> None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.settimeout(2.5)
                sock.connect((ip, port))
                sock.sendall(struct.pack("!I", len(hdr_bytes)))
                sock.sendall(hdr_bytes)
                try:
                    sock.recv(64)
                except Exception:
                    pass
            except Exception:
                pass
            finally:
                try:
                    sock.close()
                except Exception:
                    pass

        for ip, port in targets:
            threading.Thread(target=_send_one, args=(ip, port), name="LanAdminProfile", daemon=True).start()

    def broadcast_typo_event_async(self, peers: List[Dict[str, Any]], event_payload: Dict[str, Any]) -> None:
        if not peers:
            return
        targets = []
        for p in peers:
            ip = str(p.get("ip") or "").strip()
            port = int(p.get("chat_port") or DEFAULT_CHAT_PORT)
            if ip and port > 0:
                targets.append((ip, port))
        if not targets:
            return

        packet = dict(event_payload)
        packet["app"] = "xservice_typo_event"
        packet["sender_uid"] = self._uid
        packet["sender_name"] = self._name
        packet["sender_avatar"] = self._avatar
        hdr_bytes = json.dumps(packet, ensure_ascii=False).encode("utf-8")

        def _send_one(ip: str, port: int) -> None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.settimeout(1.5)
                sock.connect((ip, port))
                sock.sendall(struct.pack("!I", len(hdr_bytes)))
                sock.sendall(hdr_bytes)
                try:
                    sock.recv(64)
                except Exception:
                    pass
            except Exception:
                pass
            finally:
                try:
                    sock.close()
                except Exception:
                    pass

        for ip, port in targets:
            threading.Thread(
                target=_send_one,
                args=(ip, port),
                name="LanTypoBroadcast",
                daemon=True,
            ).start()

    def download_typo_file_async(
        self,
        candidates: List[Tuple[str, int]],
        order_uid: str,
        file_uid: str,
        file_name: str,
        dest_dir: Optional[Path] = None,
    ) -> None:
        t = threading.Thread(
            target=self._download_typo_file_worker,
            args=(list(candidates), order_uid, file_uid, file_name, dest_dir or get_typo_order_dir(order_uid)),
            name="LanTypoFilePull",
            daemon=True,
        )
        t.start()

    def _download_typo_file_worker(
        self,
        candidates: List[Tuple[str, int]],
        order_uid: str,
        file_uid: str,
        file_name: str,
        dest_dir: Path,
    ) -> None:
        if not candidates:
            self.typo_file_downloaded.emit(
                order_uid, file_uid, "", False, "Коллега с этим файлом сейчас не в сети"
            )
            return

        req_hdr = json.dumps(
            {
                "app": "xservice_typo_file_req",
                "order_uid": order_uid,
                "file_uid": file_uid,
                "file_name": file_name,
            },
            ensure_ascii=False,
        ).encode("utf-8")

        last_err = "Не удалось подключиться к компьютеру коллеги"
        for ip, port in candidates:
            if not ip or port <= 0:
                continue
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.settimeout(8.0)
                sock.connect((ip, int(port)))
                sock.sendall(struct.pack("!I", len(req_hdr)))
                sock.sendall(req_hdr)

                sock.settimeout(15.0)
                len_raw = _recv_exact(sock, 4)
                if not len_raw:
                    last_err = "Коллега разорвал соединение"
                    continue
                resp_len = struct.unpack("!I", len_raw)[0]
                if resp_len <= 0 or resp_len > MAX_HEADER_BYTES:
                    last_err = "Некорректный ответ от коллеги"
                    continue
                resp_bytes = _recv_exact(sock, resp_len)
                if not resp_bytes:
                    last_err = "Пустой ответ от коллеги"
                    continue
                resp = json.loads(resp_bytes.decode("utf-8", errors="replace"))
                if not resp.get("ok"):
                    last_err = str(resp.get("error") or "Файл не найден")
                    continue

                fsize = int(resp.get("file_size") or 0)
                if fsize < 0 or fsize > MAX_FILE_BYTES:
                    last_err = "Недопустимый размер файла"
                    continue

                clean_name = _sanitize_filename(file_name or str(resp.get("file_name") or "file.bin"))
                dest_dir.mkdir(parents=True, exist_ok=True)
                target = _unique_target_path(dest_dir, clean_name)

                sock.settimeout(60.0)
                remaining = fsize
                with open(target, "wb") as fp:
                    while remaining > 0:
                        chunk = sock.recv(min(65536, remaining))
                        if not chunk:
                            try:
                                target.unlink(missing_ok=True)
                            except Exception:
                                pass
                            raise IOError("Передача файла прервалась")
                        fp.write(chunk)
                        remaining -= len(chunk)

                self.typo_file_downloaded.emit(order_uid, file_uid, str(target), True, "")
                return
            except Exception as exc:
                last_err = f"Ошибка скачивания ({exc})"
            finally:
                try:
                    sock.close()
                except Exception:
                    pass

        self.typo_file_downloaded.emit(order_uid, file_uid, "", False, last_err)
