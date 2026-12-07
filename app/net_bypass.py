"""
Built-in local HTTPS CONNECT micro-proxy for Google Sheets API (Python 3.8+ / Win7-Win11).

Solves two real-world office ISP/DPI issues without external Zapret or VPN:
1. Splits the initial TLS ClientHello into small TCP segments (TCP_NODELAY) to bypass
   single-packet SNI DPI drops/resets on sheets.googleapis.com:443.
2. Forces IPv4 and automatically fails over from blackholed Google IPv4 ranges (e.g. 172.217.x.x)
   to healthy Google GFE IPv4 addresses (resolved from oauth2.googleapis.com / www.googleapis.com /
   googleapis.com) that serve the exact same *.googleapis.com TLS certificate, caching the fastest
   working IPv4 so subsequent requests take ~200 ms.
"""

from collections import deque
from datetime import datetime
import select
import socket
import threading
import time
from typing import Any, Deque, Dict, List, Optional, Tuple

try:
    from app.logger import get_logger

    _LOG = get_logger("net_bypass")
except Exception:
    _LOG = None


GOOGLE_GFE_FALLBACK_HOSTS: Tuple[str, ...] = (
    "oauth2.googleapis.com",
    "www.googleapis.com",
    "apis.google.com",
    "googleapis.com",
)

# Hosts eligible for GFE IPv4 failover (all covered by Google's unified *.googleapis.com frontend fleet)
_GFE_SUFFIXES: Tuple[str, ...] = (".googleapis.com", "googleapis.com")


def _log_info(msg: str, *args: Any) -> None:
    if _LOG is not None:
        try:
            _LOG.info(msg, *args)
        except Exception:
            pass


def _log_warn(msg: str, *args: Any) -> None:
    if _LOG is not None:
        try:
            _LOG.warning(msg, *args)
        except Exception:
            pass


def _is_google_api_host(host: str) -> bool:
    h = (host or "").strip().lower().rstrip(".")
    return h == "googleapis.com" or h.endswith(".googleapis.com")


def _resolve_ipv4_list(hostname: str) -> List[str]:
    out: List[str] = []
    try:
        infos = socket.getaddrinfo(hostname, 443, socket.AF_INET, socket.SOCK_STREAM)
        for info in infos:
            ip = str(info[4][0])
            if ip and ip not in out:
                out.append(ip)
    except Exception:
        pass
    return out


def _compute_tls_split_offsets(data: bytes, host: str) -> List[int]:
    """
    Computes TCP send split boundaries for a TLS ClientHello packet so the TLS record
    header and SNI hostname are split across separate TCP segments (standard TCP byte stream).
    """
    n = len(data)
    if n < 12 or data[0] != 0x16:
        return []
    cuts: List[int] = [2]
    host_b = (host or "").strip().lower().encode("ascii", errors="ignore")
    if host_b:
        idx = data.lower().find(host_b)
        if idx > 2:
            mid = idx + max(1, len(host_b) // 2)
            if 2 < mid < n:
                cuts.append(mid)
    if len(cuts) == 1 and n > 24:
        cuts.append(min(24, n // 2))
    # Ensure strictly increasing valid offsets
    clean: List[int] = []
    for c in sorted(set(cuts)):
        if 0 < c < n:
            clean.append(c)
    return clean


def _send_fragmented_client_hello(sock: socket.socket, data: bytes, host: str) -> None:
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except Exception:
        pass
    cuts = _compute_tls_split_offsets(data, host)
    if not cuts:
        sock.sendall(data)
        return
    pos = 0
    for cut in cuts:
        sock.sendall(data[pos:cut])
        pos = cut
        time.sleep(0.012)
    if pos < len(data):
        sock.sendall(data[pos:])


def _read_http_connect_request(conn: socket.socket, timeout: float = 5.0) -> Tuple[str, int, bytes]:
    """Reads an HTTP CONNECT header from local client and returns (host, port, leftover_bytes)."""
    conn.settimeout(timeout)
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = conn.recv(4096)
        if not chunk:
            break
        buf += chunk
        if len(buf) > 16384:
            break
    sep = buf.find(b"\r\n\r\n")
    if sep < 0:
        return "", 0, b""
    hdr_block = buf[:sep].decode("latin-1", errors="replace")
    leftover = buf[sep + 4 :]
    first_line = hdr_block.split("\r\n", 1)[0].strip()
    parts = first_line.split()
    if len(parts) < 2 or parts[0].upper() != "CONNECT":
        return "", 0, b""
    target = parts[1].strip()
    host = target
    port = 443
    if target.startswith("["):
        end_b = target.find("]")
        if end_b > 0:
            host = target[1:end_b]
            rest = target[end_b + 1 :]
            if rest.startswith(":"):
                try:
                    port = int(rest[1:])
                except Exception:
                    port = 443
    elif ":" in target:
        h_part, p_part = target.rsplit(":", 1)
        host = h_part
        try:
            port = int(p_part)
        except Exception:
            port = 443
    return host.strip(), port, leftover


def _relay_bidirectional(client_sock: socket.socket, upstream_sock: socket.socket, idle_timeout: float = 120.0) -> None:
    """Relays raw bytes between client_sock and upstream_sock until either side closes."""
    try:
        client_sock.setblocking(False)
        upstream_sock.setblocking(False)
    except Exception:
        pass
    sockets = [client_sock, upstream_sock]
    last_active = time.monotonic()
    while True:
        try:
            rlist, _, xlist = select.select(sockets, [], sockets, 1.0)
        except Exception:
            break
        if xlist:
            break
        if not rlist:
            if (time.monotonic() - last_active) >= idle_timeout:
                break
            continue
        last_active = time.monotonic()
        for src in rlist:
            dst = upstream_sock if src is client_sock else client_sock
            try:
                data = src.recv(32768)
            except BlockingIOError:
                continue
            except Exception:
                return
            if not data:
                return
            try:
                dst.setblocking(True)
                dst.settimeout(30.0)
                dst.sendall(data)
                dst.setblocking(False)
            except Exception:
                return


class GoogleBypassProxy:
    """
    Lightweight loopback HTTPS CONNECT proxy with TLS ClientHello fragmentation
    and automatic IPv4 failover across Google GFE frontends.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._server_sock: Optional[socket.socket] = None
        self._accept_thread: Optional[threading.Thread] = None
        self._running: bool = False
        self._port: int = 0
        # host -> (ip, ts)
        self._good_ip_cache: Dict[str, Tuple[str, float]] = {}
        # ip -> fail_ts (10-minute penalty for ISP-blocked IPs like 172.217.x.x)
        self._bad_ip_cache: Dict[str, float] = {}
        # host -> (ips, ts)
        self._dns_cache: Dict[str, Tuple[List[str], float]] = {}
        self._events: Deque[Dict[str, Any]] = deque(maxlen=40)
        self._connect_timeout: float = 2.0
        self._tls_hello_timeout: float = 2.2
        # Hookable resolver for unit testing
        self._resolver_fn = _resolve_ipv4_list

    @property
    def is_running(self) -> bool:
        with self._lock:
            return bool(self._running and self._port > 0)

    @property
    def proxy_url(self) -> str:
        with self._lock:
            if self._running and self._port > 0:
                return f"http://127.0.0.1:{self._port}"
            return ""

    def start(self) -> str:
        with self._lock:
            if self._running and self._port > 0:
                return f"http://127.0.0.1:{self._port}"
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", 0))
            srv.listen(64)
            srv.settimeout(0.8)
            self._server_sock = srv
            self._port = int(srv.getsockname()[1])
            self._running = True
            self._accept_thread = threading.Thread(
                target=self._accept_loop,
                name="GoogleBypassProxy",
                daemon=True,
            )
            self._accept_thread.start()
            _log_info("Локальный TLS/DPI-шлюз запущен на 127.0.0.1:%d", self._port)
            return f"http://127.0.0.1:{self._port}"

    def stop(self) -> None:
        with self._lock:
            self._running = False
            srv = self._server_sock
            self._server_sock = None
            self._port = 0
        if srv is not None:
            try:
                srv.close()
            except Exception:
                pass
        _log_info("Локальный TLS/DPI-шлюз остановлен.")

    def clear_route_cache(self) -> None:
        with self._lock:
            self._good_ip_cache.clear()
            self._bad_ip_cache.clear()
            self._dns_cache.clear()

    def _record_event(self, host: str, ip: str, ok: bool, ms: int, mode: str, detail: str = "") -> None:
        ev = {
            "ts": datetime.now().strftime("%H:%M:%S"),
            "host": host,
            "ip": ip,
            "ok": bool(ok),
            "ms": int(ms),
            "mode": mode,
            "detail": str(detail or "")[:180],
        }
        with self._lock:
            self._events.append(ev)

    def get_diagnostics(self) -> Dict[str, Any]:
        with self._lock:
            routes = {h: ip for h, (ip, _ts) in self._good_ip_cache.items()}
            events = list(self._events)
            return {
                "running": self._running,
                "proxy_url": f"http://127.0.0.1:{self._port}" if (self._running and self._port > 0) else "",
                "cached_routes": routes,
                "recent_events": events,
            }

    def _get_cached_dns(self, hostname: str) -> List[str]:
        now = time.monotonic()
        with self._lock:
            entry = self._dns_cache.get(hostname)
            if entry is not None and (now - entry[1]) < 300.0:
                return list(entry[0])
        ips = self._resolver_fn(hostname)
        if ips:
            with self._lock:
                self._dns_cache[hostname] = (list(ips), now)
        return ips

    def _get_candidate_ips(self, host: str) -> List[Tuple[str, str]]:
        """
        Returns prioritized list of (ip, source_label) for connecting to `host` over IPv4.
        If `host` is a *.googleapis.com host, includes Google GFE fallback IPv4s so a
        blocked 172.217.x.x IP seamlessly fails over to a healthy 74.125.x.x GFE IP.
        """
        out: List[Tuple[str, str]] = []
        seen = set()

        def _add(ip: str, label: str) -> None:
            if ip and ip not in seen:
                seen.add(ip)
                out.append((ip, label))

        now = time.monotonic()
        with self._lock:
            cached = self._good_ip_cache.get(host.lower())
            if cached is not None and (now - cached[1]) < 1200.0:
                _add(cached[0], "cached")
            # For *.googleapis.com, immediately reuse any already-proven healthy GFE IPv4
            # (e.g. oauth2.googleapis.com -> 64.233.165.95) BEFORE trying ISP-blocked direct IPs!
            if _is_google_api_host(host):
                for other_h, (other_ip, other_ts) in self._good_ip_cache.items():
                    if _is_google_api_host(other_h) and (now - other_ts) < 1200.0:
                        _add(other_ip, f"gfe:{other_h}")
            bad_ips = {ip for ip, ts in self._bad_ip_cache.items() if (now - ts) < 600.0}

        # Direct IPv4 addresses of the host itself
        for ip in self._get_cached_dns(host)[:3]:
            _add(ip, "direct")

        # Google GFE fallback IPv4s from healthy sibling hosts
        if _is_google_api_host(host):
            for fb_host in GOOGLE_GFE_FALLBACK_HOSTS:
                if fb_host.lower() == host.lower():
                    continue
                for ip in self._get_cached_dns(fb_host)[:2]:
                    _add(ip, f"gfe:{fb_host}")

        # Move recently-failed IPs (e.g. blackholed 172.217.x.x) to the end of the candidate list
        healthy = [pair for pair in out if pair[0] not in bad_ips]
        penalized = [pair for pair in out if pair[0] in bad_ips]
        return (healthy + penalized)[:8]

    def _accept_loop(self) -> None:
        while True:
            with self._lock:
                if not self._running or self._server_sock is None:
                    break
                srv = self._server_sock
            try:
                client_sock, _addr = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            except Exception:
                continue
            t = threading.Thread(
                target=self._handle_client,
                args=(client_sock,),
                name="GoogleBypassConn",
                daemon=True,
            )
            t.start()

    def _try_connect_and_handshake(
        self,
        host: str,
        port: int,
        ip: str,
        src_label: str,
        first_chunk: bytes,
        is_tls: bool,
    ) -> Tuple[Optional[socket.socket], bytes, str]:
        """
        Attempts TCP connect to (ip, port), sends `first_chunk` (fragmented if TLS ClientHello),
        and waits for the initial ServerHello response bytes.
        Returns (upstream_sock, initial_reply_bytes, error_msg).
        """
        t0 = time.monotonic()
        up: Optional[socket.socket] = None
        try:
            up = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            up.settimeout(self._connect_timeout)
            up.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            up.connect((ip, port))

            if first_chunk:
                if is_tls:
                    _send_fragmented_client_hello(up, first_chunk, host)
                    up.settimeout(self._tls_hello_timeout)
                    reply = up.recv(16384)
                    if not reply:
                        raise ConnectionResetError("Upstream closed during TLS handshake")
                    ms = int((time.monotonic() - t0) * 1000)
                    self._record_event(host, ip, True, ms, f"tls-frag/{src_label}")
                    _log_info("TLS OK %s -> %s (%s, %d мс)", host, ip, src_label, ms)
                    return up, reply, ""
                else:
                    up.sendall(first_chunk)
            ms = int((time.monotonic() - t0) * 1000)
            self._record_event(host, ip, True, ms, f"raw/{src_label}")
            return up, b"", ""
        except Exception as exc:
            ms = int((time.monotonic() - t0) * 1000)
            err = f"{type(exc).__name__}: {exc}"
            with self._lock:
                self._bad_ip_cache[ip] = time.monotonic()
            self._record_event(host, ip, False, ms, f"tls-frag/{src_label}", err)
            _log_warn("TLS FAIL %s -> %s (%s, %d мс): %s", host, ip, src_label, ms, err)
            if up is not None:
                try:
                    up.close()
                except Exception:
                    pass
            return None, b"", err

    def _handle_client(self, client_sock: socket.socket) -> None:
        upstream_sock: Optional[socket.socket] = None
        try:
            host, port, leftover = _read_http_connect_request(client_sock, timeout=5.0)
            if not host or port <= 0:
                try:
                    client_sock.sendall(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n")
                except Exception:
                    pass
                return

            # Acknowledge CONNECT tunnel so local client sends its TLS ClientHello
            client_sock.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")

            first_chunk = leftover
            if not first_chunk:
                client_sock.settimeout(8.0)
                try:
                    first_chunk = client_sock.recv(16384)
                except Exception:
                    return
            if not first_chunk:
                return

            is_tls = len(first_chunk) >= 5 and first_chunk[0] == 0x16 and first_chunk[1] == 0x03
            candidates = self._get_candidate_ips(host)
            if not candidates:
                _log_warn("DNS не вернул IPv4 для %s", host)
                self._record_event(host, "", False, 0, "dns", "No IPv4 addresses")
                return

            initial_reply = b""
            chosen_ip = ""
            for ip, src_label in candidates:
                up, rep, _err = self._try_connect_and_handshake(
                    host=host,
                    port=port,
                    ip=ip,
                    src_label=src_label,
                    first_chunk=first_chunk,
                    is_tls=is_tls,
                )
                if up is not None:
                    upstream_sock = up
                    initial_reply = rep
                    chosen_ip = ip
                    break

            if upstream_sock is None:
                # Invalidate cached route if it failed
                with self._lock:
                    self._good_ip_cache.pop(host.lower(), None)
                return

            with self._lock:
                self._good_ip_cache[host.lower()] = (chosen_ip, time.monotonic())
                self._bad_ip_cache.pop(chosen_ip, None)

            if initial_reply:
                client_sock.settimeout(20.0)
                client_sock.sendall(initial_reply)

            _relay_bidirectional(client_sock, upstream_sock, idle_timeout=120.0)
        except Exception as exc:
            _log_warn("Ошибка в шлюзе net_bypass: %s", exc)
        finally:
            if upstream_sock is not None:
                try:
                    upstream_sock.close()
                except Exception:
                    pass
            try:
                client_sock.close()
            except Exception:
                pass


_GLOBAL_PROXY: Optional[GoogleBypassProxy] = None
_GLOBAL_LOCK = threading.Lock()


def ensure_local_bypass_proxy() -> str:
    """Starts (or reuses) the singleton local TLS/DPI bypass proxy and returns its http://127.0.0.1:PORT URL."""
    global _GLOBAL_PROXY
    with _GLOBAL_LOCK:
        if _GLOBAL_PROXY is None:
            _GLOBAL_PROXY = GoogleBypassProxy()
        return _GLOBAL_PROXY.start()


def stop_local_bypass_proxy() -> None:
    global _GLOBAL_PROXY
    with _GLOBAL_LOCK:
        px = _GLOBAL_PROXY
        _GLOBAL_PROXY = None
    if px is not None:
        px.stop()


def clear_bypass_route_cache() -> None:
    with _GLOBAL_LOCK:
        px = _GLOBAL_PROXY
    if px is not None:
        px.clear_route_cache()


def get_bypass_diagnostics() -> Dict[str, Any]:
    with _GLOBAL_LOCK:
        px = _GLOBAL_PROXY
    if px is None:
        return {"running": False, "proxy_url": "", "cached_routes": {}, "recent_events": []}
    return px.get_diagnostics()
