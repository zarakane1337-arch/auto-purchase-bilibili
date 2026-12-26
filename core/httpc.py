"""极简 HTTPS 客户端：连接复用、连接预热、服务器时间校准。

抢票场景下请求延迟就是命门，所以这里不用 requests 的默认行为，而是自己
维护 keep-alive 连接池，并在开抢前把 TLS 握手、DNS 解析全部提前做掉。
"""

from __future__ import annotations

import email.utils
import gzip
import http.client
import json
import socket
import ssl
import statistics
import threading
import time
import zlib
from urllib.parse import urlencode

# Chrome 版本是单一来源：UA、sec-ch-ua 都从它派生，避免自相矛盾。
CHROME_VERSION = "131.0.0.0"
CHROME_MAJOR = CHROME_VERSION.split(".")[0]

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/%s Safari/537.36" % CHROME_VERSION
)

# sec-ch-ua 的品牌串（近似 Chrome 131 的 Client Hints 形状）。
SEC_CH_UA = '"Chromium";v="%s", "Not_A Brand";v="24", "Google Chrome";v="%s"' % (
    CHROME_MAJOR, CHROME_MAJOR
)

# 浏览器常见请求头（标准库能发的子集）。Accept-Encoding 只声明 gzip/deflate，
# 因为标准库解不了 br/zstd。
DEFAULT_BROWSER_HEADERS = {
    "User-Agent": DEFAULT_UA,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "sec-ch-ua": SEC_CH_UA,
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-site": "same-site",
    "sec-fetch-mode": "cors",
    "sec-fetch-dest": "empty",
}


def _default_browser_headers() -> dict:
    """每次请求一份可独立覆盖的默认浏览器头。"""
    hdrs = dict(DEFAULT_BROWSER_HEADERS)
    hdrs["Connection"] = "keep-alive"
    return hdrs


SSL_CTX = ssl.create_default_context()


def _decode_body(data: bytes, encoding: str) -> bytes:
    """按 Content-Encoding 解压响应体；无法识别、截断或解压失败时返回原始字节。"""
    if not data or not encoding:
        return data
    enc = encoding.strip().lower()
    if enc == "gzip":
        try:
            return gzip.decompress(data)
        except (OSError, EOFError, zlib.error):
            return data
    if enc == "deflate":
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            decoder = zlib.decompressobj(wbits)
            try:
                out = decoder.decompress(data) + decoder.flush()
            except zlib.error:
                continue
            if decoder.eof:
                return out
        return data
    return data


class Resp:
    __slots__ = ("status", "headers", "raw_headers", "body", "elapsed")

    def __init__(self, status, headers, raw_headers, body, elapsed):
        self.status = status
        self.headers = headers
        self.raw_headers = raw_headers
        self.body = body
        self.elapsed = elapsed

    def json(self):
        try:
            return json.loads(self.body.decode("utf-8", "replace"))
        except ValueError:
            return None

    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def cookies(self) -> dict:
        out = {}
        for k, v in self.raw_headers:
            if k.lower() != "set-cookie":
                continue
            first = v.split(";", 1)[0]
            if "=" in first:
                name, val = first.split("=", 1)
                out[name.strip()] = val.strip()
        return out


DEFAULT_PORTS = {"https": 443, "http": 80}

# 对时总预算与 offset 新鲜阈值。8s 是任务启动可接受的最长阻塞；
# 60s 内的 offset 视为可复用，不必每次启动都跑满 6 轮。
SYNC_BUDGET_S = 8.0
SYNC_FRESH_S = 60.0

# 连接级异常才允许在传输层重试（且只限幂等的 GET）。
# RemoteDisconnected 表示服务端已关闭连接；BrokenPipe/Reset 是同一个问题的不同表现。
_CONNECTION_ERRORS = (
    http.client.RemoteDisconnected,
    BrokenPipeError,
    ConnectionResetError,
    # Windows 上被服务端关闭的连接通常表现为 WinError 10053。
    ConnectionAbortedError,
)

# 传输层的安全预算：只对幂等 GET 使用。POST/下单请求永不在此层重放。
MAX_SAFE_RETRIES = 5
TRANSIENT_HTTP_STATUS = frozenset({429, 500, 502, 503, 504})


class TransportFault(OSError):
    """带稳定分类的传输故障，供协议层记录而不是解析异常文案。"""

    def __init__(self, category: str, message: str, cause: Exception | None = None):
        super().__init__(message)
        self.category = category
        self.cause = cause


def classify_transport_error(exc: BaseException) -> str:
    """将连接故障归为 timeout/network，避免调用方依赖平台异常文本。"""
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "timeout"
    return "network"


class HostClient:
    """单个 host 的 keep-alive 连接池 + 简洁的 get/post 门面。

    scheme / host / port 可注入，默认值与线上完全一致（https + 真实域名 + 443）；
    测试时指向本地桩：HostClient("127.0.0.1", port=12345, scheme="http")。

    scheme 决定是否走 TLS, port 只决定连到哪个端口（不带默认值推导）：
    同一 host 上 443=TLS、8443=明文这种组合是允许的。
    """

    def __init__(
        self,
        host: str,
        port: int | None = None,
        pool_size: int = 16,
        timeout: float = 12.0,
        scheme: str = "https",
    ):
        self.host = host
        self.scheme = str(scheme or "https").strip().lower()
        self.port = int(port) if port is not None else DEFAULT_PORTS.get(self.scheme, 443)
        self.pool_size = pool_size
        self.timeout = timeout
        self._pool: list = []
        self._active: set = set()
        self._lock = threading.Lock()

    # ---------- 连接管理 ----------
    def _connect(self):
        if self.scheme == "https":
            return http.client.HTTPSConnection(
                self.host, self.port, timeout=self.timeout, context=SSL_CTX
            )
        return http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)

    def _acquire(self):
        with self._lock:
            if self._pool:
                return self._pool.pop()
        return self._connect()

    def _release(self, conn) -> None:
        with self._lock:
            if len(self._pool) < self.pool_size:
                self._pool.append(conn)
                return
        try:
            conn.close()
        except Exception:
            pass

    @staticmethod
    def _discard(conn) -> None:
        try:
            conn.close()
        except Exception:
            pass

    def _apply_timeout(self, conn, timeout) -> None:
        """把 per-request timeout 真正下传到已建立的 socket。

        `conn.timeout` 只影响下一次建连；池化连接必须改 `conn.sock` 才生效。
        """
        if not timeout:
            return
        try:
            if conn.sock is not None:
                conn.sock.settimeout(timeout)
        except Exception:
            pass
        try:
            conn.timeout = timeout
        except Exception:
            pass

    def _restore_timeout(self, conn) -> None:
        """归还连接前恢复默认超时，避免把短超时泄漏给下一个请求。"""
        try:
            if conn.sock is not None:
                conn.sock.settimeout(self.timeout)
        except Exception:
            pass
        try:
            conn.timeout = self.timeout
        except Exception:
            pass

    def close_all(self) -> None:
        with self._lock:
            pool, self._pool = self._pool, []
            active = list(self._active)
        for c in pool:
            self._discard(c)
        for c in active:
            self._discard(c)

    # ---------- 请求 ----------
    def request(
        self,
        method: str,
        path: str,
        params: dict | None = None,
        body=None,
        headers: dict | None = None,
        timeout: float | None = None,
    ) -> Resp:
        if params:
            sep = "&" if "?" in path else "?"
            path = path + sep + urlencode(params)
        hdrs = _default_browser_headers()
        if headers:
            hdrs.update(headers)
        if body is not None:
            if isinstance(body, str):
                body = body.encode("utf-8")  # http.client 默认按 latin-1 编码 str，中文会直接报错
            if "Content-Type" not in hdrs:
                hdrs["Content-Type"] = "application/json; charset=utf-8"

        method = method.upper()
        # GET 是幂等的：池中空闲连接被服务端关掉时，重连重试一次是安全的。
        # POST 会产生订单，传输层绝不自动重试。
        attempts = MAX_SAFE_RETRIES + 1 if method == "GET" else 1
        for attempt in range(attempts):
            conn = self._acquire()
            with self._lock:
                self._active.add(conn)
            self._apply_timeout(conn, timeout)
            got_response = False
            t0 = time.time()
            try:
                conn.request(method, path, body=body, headers=hdrs)
                raw = conn.getresponse()
                got_response = True
                data = raw.read()
                enc = (raw.getheader("Content-Encoding") or "").strip().lower()
                if enc:
                    data = _decode_body(data, enc)
                elapsed = time.time() - t0
                h = {}
                rawh = []
                for k, v in raw.getheaders():
                    rawh.append((k, v))
                    h[k.lower()] = v
                if raw.will_close:
                    self._discard(conn)
                else:
                    self._restore_timeout(conn)
                    self._release(conn)
                with self._lock:
                    self._active.discard(conn)
                response = Resp(raw.status, h, rawh, data, elapsed)
                # 429/5xx 是可恢复的读取故障；只重放 GET，且最多五次。
                # POST 的响应直接交给上层安全失败，绝不猜测服务端是否已处理。
                if (method == "GET" and raw.status in TRANSIENT_HTTP_STATUS
                        and attempt + 1 < attempts):
                    retry_after = 0.0
                    try:
                        retry_after = min(2.0, max(0.0, float(h.get("retry-after", 0))))
                    except (TypeError, ValueError):
                        pass
                    time.sleep(retry_after if retry_after else min(0.25, 0.05 * (2 ** attempt)))
                    continue
                return response
            except Exception as exc:
                self._discard(conn)
                with self._lock:
                    self._active.discard(conn)
                retryable = (
                    attempt + 1 < attempts
                    and not got_response
                    and isinstance(exc, _CONNECTION_ERRORS)
                )
                if not retryable:
                    if isinstance(exc, (TimeoutError, socket.timeout)):
                        raise TransportFault("timeout", "请求超时", exc) from exc
                    if isinstance(exc, _CONNECTION_ERRORS):
                        raise TransportFault("network", "连接中断", exc) from exc
                    raise
        raise RuntimeError("unreachable")  # pragma: no cover

    def get(self, path, params=None, headers=None, timeout=None) -> Resp:
        return self.request("GET", path, params=params, headers=headers, timeout=timeout)

    def post(self, path, body=None, params=None, headers=None, timeout=None, form=False) -> Resp:
        """form=True 时按 application/x-www-form-urlencoded 提交。

        show.bilibili.com 的订单接口只认表单编码（浏览器端就是这么发的），
        发 JSON 时服务端拿不到 deliver_info / buyer_info，会报「需要联系人信息」。
        """
        payload = None
        hdrs = dict(headers or {})
        if body is not None:
            if isinstance(body, (str, bytes)):
                payload = body
            elif form:
                payload = urlencode(body, doseq=True)
                hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
            else:
                payload = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        return self.request("POST", path, params=params, body=payload, headers=hdrs or None, timeout=timeout)

    def prewarm(
        self,
        count: int = 4,
        path: str = "/",
        deadline: float | None = None,
        max_parallel: int | None = None,
        cancel_event=None,
    ) -> int:
        """并行建立 TLS 连接，减少开抢首包耗时。返回截止前成功预热条数。

        - `HEAD` 只拿响应头，不拉整页 HTML；
        - `deadline` 是本机 epoch，到点后不再等待未完成连接，直接关闭；
        - `max_parallel` 限制同时在跑的连接数，默认等于 `count`。
        """
        total = max(0, int(count))
        if total <= 0:
            return 0
        if cancel_event is not None and cancel_event.is_set():
            return 0
        if deadline is not None and time.time() >= deadline:
            return 0

        parallel = max(1, int(max_parallel or total))
        workers = min(total, parallel)
        state = {"next": 0, "ok": 0}
        state_lock = threading.Lock()
        cancel = threading.Event()
        active = set()
        active_lock = threading.Lock()

        def worker() -> None:
            while not cancel.is_set() and not (cancel_event and cancel_event.is_set()):
                if deadline is not None and time.time() >= deadline:
                    return
                with state_lock:
                    idx = state["next"]
                    if idx >= total:
                        return
                    state["next"] = idx + 1

                try:
                    conn = self._connect()
                except Exception:
                    continue
                with active_lock:
                    active.add(conn)
                keep = False
                try:
                    if cancel.is_set() or (cancel_event and cancel_event.is_set()):
                        return
                    head_headers = _default_browser_headers()
                    conn.request("HEAD", path, headers=head_headers)
                    raw = conn.getresponse()
                    raw.read()  # HEAD 没有响应体；读一次兼容错误页
                    expired = (
                        cancel.is_set() or (cancel_event and cancel_event.is_set())
                        or (deadline is not None and time.time() >= deadline)
                    )
                    if not raw.will_close and not expired:
                        self._release(conn)
                        keep = True
                        with state_lock:
                            state["ok"] += 1
                except Exception:
                    # 预热失败只影响成功计数，不向上抛：开抢路径不能因此中断。
                    pass
                finally:
                    with active_lock:
                        active.discard(conn)
                    if not keep:
                        self._discard(conn)

        threads = [
            threading.Thread(target=worker, daemon=True, name="prewarm-%d" % i)
            for i in range(workers)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            if deadline is None:
                thread.join()
                continue
            remain = deadline - time.time()
            if remain <= 0:
                break
            thread.join(remain)

        if any(thread.is_alive() for thread in threads):
            # 到点放弃未完成连接：先让 worker 停止排队，再关闭它们正在用的 socket。
            cancel.set()
            with active_lock:
                in_flight = list(active)
            for conn in in_flight:
                self._discard(conn)

        with state_lock:
            return state["ok"]


class TimeSync:
    """基于 HTTP Date 头校准本机与服务器的时间差。

    Date 头只有秒级精度，所以额外做"秒边界探测"：连续采样时记录 Date 值
    跳变那一刻的本机时间，跳变点即服务器整秒边界，精度可以压到 RTT/2。
    """

    def __init__(self, client: HostClient, probe_path: str = "/api/ticket/project/getV2?version=134&id=1&project_id=1"):
        self.client = client
        self.probe_path = probe_path
        self.offset = 0.0          # server_epoch - local_epoch
        self.rtt = 0.0
        self.synced_at = 0.0
        self.rounds = 0
        self.last_fault = None
        self._lock = threading.Lock()

    # ---------- 换算 ----------
    def server_now(self) -> float:
        return time.time() + self.offset

    def to_local(self, server_epoch: float) -> float:
        return server_epoch - self.offset

    def to_server(self, local_epoch: float) -> float:
        return local_epoch + self.offset

    def age(self) -> float:
        return time.time() - self.synced_at if self.synced_at else 1e9

    def is_fresh(self, max_age: float = SYNC_FRESH_S) -> bool:
        return self.age() <= max_age

    # ---------- 校准 ----------
    def sync(self, rounds: int = 6, budget: float | None = None) -> float:
        samples = []
        self.last_fault = None
        prev = None
        boundaries = []
        # 总预算用单调时钟：即使某次探测被网络层卡住，也不会把任务启动拖过 8s。
        total = SYNC_BUDGET_S if budget is None else max(0.0, float(budget))
        deadline = time.monotonic() + total
        for _ in range(max(2, rounds)):
            remain = deadline - time.monotonic()
            if remain <= 0:
                break
            t0 = time.time()
            try:
                resp = self.client.get(self.probe_path, timeout=min(5.0, remain))
            except Exception as exc:
                self.last_fault = classify_transport_error(exc)
                continue
            t1 = time.time()
            date_hdr = resp.headers.get("date")
            if not date_hdr:
                self.last_fault = "sync"
                continue
            try:
                srv = email.utils.parsedate_to_datetime(date_hdr).timestamp()
            except Exception:
                self.last_fault = "sync"
                continue
            mid = (t0 + t1) / 2.0
            rtt = t1 - t0
            samples.append((srv, mid, rtt))
            if prev is not None:
                p_srv, p_mid, p_rtt = prev
                if srv - p_srv == 1 and (mid - p_mid) < 0.95 and max(rtt, p_rtt) < 1.2:
                    # 服务器整秒边界落在两次采样之间
                    boundaries.append(srv - (p_mid + mid) / 2.0)
            prev = (srv, mid, rtt)

        if not samples:
            if self.last_fault is None:
                self.last_fault = "sync"
            return self.offset

        offsets = [s - m for s, m, _ in samples]
        rtts = [r for _, _, r in samples]
        if boundaries:
            offset = statistics.median(boundaries)
        else:
            offset = statistics.median(offsets)

        with self._lock:
            self.offset = float(offset)
            self.rtt = float(statistics.median(rtts))
            self.synced_at = time.time()
            self.rounds = len(samples)
        return self.offset

    def snapshot(self) -> dict:
        return {
            "offset_ms": round(self.offset * 1000, 1),
            "rtt_ms": round(self.rtt * 1000, 1),
            "samples": self.rounds,
            "age_s": round(self.age(), 1) if self.synced_at else None,
            "server_time": int(self.server_now() * 1000),
            "last_fault": self.last_fault,
        }
