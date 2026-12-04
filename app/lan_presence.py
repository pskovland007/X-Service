import json
import socket
import threading
import time
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QObject, QTimer, Signal

LAN_DISCOVERY_PORT = 48731
HEARTBEAT_INTERVAL_MS = 4000
PEER_TIMEOUT_SEC = 14.0


class LanPresenceService(QObject):
    """
    Lightweight LAN UDP broadcast presence tracker (Wi-Fi / Ethernet, same subnet).
    Zero Google API usage — discovers all running X-Service instances on the office network
    within seconds and emits `peers_changed` whenever colleagues join, leave, or change icon/name.
    """

    peers_changed = Signal(list)

    def __init__(
        self,
        user_id: str,
        user_name: str,
        user_avatar: str,
        app_version: str = "",
        chat_port: int = 0,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self._uid = user_id
        self._name = user_name
        self._avatar = user_avatar
        self._version = app_version
        self._chat_port = int(chat_port or 0)

        self._lock = threading.Lock()
        self._peers: Dict[str, Dict[str, Any]] = {}
        self._last_emitted_sig: str = ""
        self._running = False
        self._recv_sock: Optional[socket.socket] = None
        self._send_sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None

        self._timer = QTimer(self)
        self._timer.setInterval(HEARTBEAT_INTERVAL_MS)
        self._timer.timeout.connect(self._on_tick)

    def set_chat_port(self, port: int) -> None:
        self._chat_port = int(port or 0)
        if self._running:
            self._send_packet("hello")

    def update_identity(self, user_name: str, user_avatar: str) -> None:
        self._name = (user_name or "").strip() or "Сотрудник"
        self._avatar = (user_avatar or "").strip() or "cap_master"
        if self._running:
            self._send_packet("hello")
            QTimer.singleShot(350, lambda: self._send_packet("hello") if self._running else None)

    def start(self) -> None:
        if self._running:
            return
        self._running = True

        # Prepare broadcast sender socket
        try:
            ss = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            ss.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            ss.settimeout(1.0)
            self._send_sock = ss
        except Exception:
            self._send_sock = None

        # Prepare listener socket (SO_REUSEADDR allows multiple tests / quick restart)
        try:
            rs = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            rs.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                try:
                    rs.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
                except Exception:
                    pass
            rs.bind(("", LAN_DISCOVERY_PORT))
            rs.settimeout(0.8)
            self._recv_sock = rs
            self._thread = threading.Thread(target=self._listen_loop, name="LanPresence", daemon=True)
            self._thread.start()
        except Exception:
            self._recv_sock = None

        self._send_packet("hello")
        self._timer.start()

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        self._timer.stop()
        self._send_packet("bye")
        for s in (self._recv_sock, self._send_sock):
            if s is not None:
                try:
                    s.close()
                except Exception:
                    pass
        self._recv_sock = None
        self._send_sock = None

    def get_online_peers(self) -> List[Dict[str, Any]]:
        now = time.monotonic()
        with self._lock:
            alive = [
                dict(info)
                for info in self._peers.values()
                if (now - float(info.get("last_seen", 0.0))) <= PEER_TIMEOUT_SEC
            ]
        alive.sort(key=lambda x: (str(x.get("name") or "").lower(), str(x.get("uid") or "")))
        return alive

    def _broadcast_targets(self) -> List[str]:
        targets = {"255.255.255.255"}
        try:
            local_ip = self._detect_local_ip()
            if local_ip and "." in local_ip:
                parts = local_ip.split(".")
                if len(parts) == 4:
                    targets.add(f"{parts[0]}.{parts[1]}.{parts[2]}.255")
        except Exception:
            pass
        return list(targets)

    @staticmethod
    def _detect_local_ip() -> str:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            return str(s.getsockname()[0])
        except Exception:
            return ""
        finally:
            try:
                s.close()
            except Exception:
                pass

    def _send_packet(self, kind: str) -> None:
        if self._send_sock is None:
            return
        payload = json.dumps(
            {
                "app": "xservice",
                "type": kind,
                "uid": self._uid,
                "name": self._name,
                "avatar": self._avatar,
                "ver": self._version,
                "chat_port": self._chat_port,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        for ip in self._broadcast_targets():
            try:
                self._send_sock.sendto(payload, (ip, LAN_DISCOVERY_PORT))
            except Exception:
                pass

    def _listen_loop(self) -> None:
        while self._running and self._recv_sock is not None:
            try:
                raw, addr = self._recv_sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            except Exception:
                continue

            try:
                data = json.loads(raw.decode("utf-8", errors="ignore"))
            except Exception:
                continue

            if not isinstance(data, dict) or data.get("app") != "xservice":
                continue
            uid = str(data.get("uid") or "").strip()
            if not uid or uid == self._uid:
                continue

            msg_type = str(data.get("type") or "")
            with self._lock:
                if msg_type == "bye":
                    self._peers.pop(uid, None)
                elif msg_type == "hello":
                    peer_ip = str(addr[0]) if addr else ""
                    peer_port = int(data.get("chat_port") or 0)
                    # Remove stale duplicate entry if the same workstation/IP switched profile UID
                    if peer_ip:
                        dup_uids = [
                            ou for ou, oinfo in self._peers.items()
                            if ou != uid
                            and str(oinfo.get("ip") or "") == peer_ip
                            and (peer_port <= 0 or int(oinfo.get("chat_port") or 0) == peer_port)
                        ]
                        for du in dup_uids:
                            self._peers.pop(du, None)
                    self._peers[uid] = {
                        "uid": uid,
                        "name": str(data.get("name") or "Сотрудник")[:40],
                        "avatar": str(data.get("avatar") or "cap_master")[:40],
                        "ver": str(data.get("ver") or "")[:20],
                        "chat_port": peer_port,
                        "ip": peer_ip,
                        "last_seen": time.monotonic(),
                    }

    def _on_tick(self) -> None:
        if not self._running:
            return
        self._send_packet("hello")
        now = time.monotonic()
        with self._lock:
            stale = [u for u, info in self._peers.items() if (now - float(info.get("last_seen", 0.0))) > PEER_TIMEOUT_SEC]
            for u in stale:
                self._peers.pop(u, None)
            peers = sorted(
                (dict(v) for v in self._peers.values()),
                key=lambda x: (str(x.get("name") or "").lower(), str(x.get("uid") or "")),
            )

        sig = json.dumps([(p["uid"], p["name"], p["avatar"], p["ip"], p.get("chat_port", 0)) for p in peers], ensure_ascii=False)
        if sig != self._last_emitted_sig:
            self._last_emitted_sig = sig
            self.peers_changed.emit(peers)
