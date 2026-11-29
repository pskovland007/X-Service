import json
import os
import re
import socket
import struct
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from PySide6.QtCore import QObject, Signal

from app.paths import get_chat_files_dir

DEFAULT_CHAT_PORT = 48732
MAX_HEADER_BYTES = 65536
MAX_FILE_BYTES = 50 * 1024 * 1024  # 50 MB safety cap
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
        chunk = sock.recv(min(65536, remaining))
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
    send_finished = Signal(str, bool, str)  # msg_uid, ok, error_msg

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

    @property
    def port(self) -> int:
        return self._port

    def update_identity(self, user_name: str, user_avatar: str) -> None:
        self._name = (user_name or "").strip() or "Сотрудник"
        self._avatar = (user_avatar or "").strip() or "cap_master"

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
            conn.settimeout(30.0)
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
            if not isinstance(hdr, dict) or hdr.get("app") != "xservice_chat":
                return

            file_size = int(hdr.get("file_size") or 0)
            if file_size < 0 or file_size > MAX_FILE_BYTES:
                return

            saved_path = ""
            file_name = _sanitize_filename(str(hdr.get("file_name") or "")) if file_size > 0 else ""
            if file_size > 0:
                target = _unique_target_path(self._files_dir, file_name)
                remaining = file_size
                with open(target, "wb") as fp:
                    while remaining > 0:
                        chunk = conn.recv(min(65536, remaining))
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
                self.send_finished.emit(msg_uid, False, "Файл превышает ограничение 50 МБ")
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
                sock.settimeout(45.0)
                with open(fpath_obj, "rb") as fp:
                    while True:
                        buf = fp.read(65536)
                        if not buf:
                            break
                        sock.sendall(buf)

            sock.settimeout(6.0)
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
