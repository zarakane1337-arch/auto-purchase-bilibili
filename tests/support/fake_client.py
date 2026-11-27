"""Engine 的假客户端：实现与 core.bili.BiliClient 相同的调用面。

只在测试里用。行为可编程（按调用序号返回成功 / 错误码 / 无订单号），
并记录每次调用的参数与时刻，供引擎用例断言「发了什么、发了几次、隔多久」。

不联网、不读写 data/、不引入第三方依赖（ADR 0003）。
"""

from __future__ import annotations

import copy
import threading
import time


class Call:
    """一次客户端调用：名字、参数、发生时刻（epoch 秒）。"""

    __slots__ = ("name", "args", "kwargs", "at")

    def __init__(self, name: str, args: tuple, kwargs: dict, at: float):
        self.name = name
        self.args = args
        self.kwargs = kwargs
        self.at = at

    def __repr__(self) -> str:
        return "Call(%r, at=%.3f)" % (self.name, self.at)


class RecordingBus:
    """收集 bus.publish 的 dict，供事件断言使用。"""

    def __init__(self) -> None:
        self.events: list = []
        self._lock = threading.Lock()

    def publish(self, event: dict) -> None:
        with self._lock:
            self.events.append(dict(event))

    def of_type(self, kind: str) -> list:
        with self._lock:
            return [e for e in self.events if e.get("type") == kind]

    def statuses(self, task_id: str | None = None) -> list:
        out = []
        for e in self.of_type("task"):
            if task_id is not None and e.get("task") != task_id:
                continue
            out.append(e.get("status"))
        return out

    def messages(self) -> list:
        with self._lock:
            return [e.get("msg") for e in self.events if e.get("type") == "log"]


class FakeTimeSync:
    """假对时：offset / rtt 直接给定，不做任何网络与秒边界探测。"""

    def __init__(self, offset: float = 0.0, rtt: float = 0.012) -> None:
        self.offset = float(offset)
        self.rtt = float(rtt)
        self.sync_calls = 0

    def sync(self, rounds: int = 6) -> float:
        self.sync_calls += 1
        return self.offset

    def to_local(self, server_epoch: float) -> float:
        return server_epoch - self.offset

    def to_server(self, local_epoch: float) -> float:
        return local_epoch + self.offset

    def server_now(self) -> float:
        return time.time() + self.offset


class FakeShow:
    """show 站点的假 HostClient：只实现引擎会用到的 prewarm。"""

    def __init__(self, owner: "FakeClient") -> None:
        self._owner = owner

    def prewarm(self, count: int = 4, path: str = "/") -> int:
        self._owner._record("show.prewarm", (count,), {"path": path})
        return max(1, int(count))


class FakeClient:
    """可编程的假 BiliClient。

    脚本参数都是一个 list，按调用序号取；取完了继续用最后一项（这样
    「连续 -412」这类用例不用写死次数）。列表项可以是：
      - dict / tuple / 任意返回值；
      - Exception 实例（调用时抛出，用于模拟 BiliError）；
      - callable(client)（调用时求值，用于依赖内部状态的响应）。
    """

    def __init__(
        self,
        *,
        logged_in: bool = True,
        project: dict | None = None,
        sku: dict | None = None,
        buyers: list | None = None,
        prepare_script: list | None = None,
        order_script: list | None = None,
        pay_script: list | None = None,
        stock_script: list | None = None,
        offset: float = 0.0,
        rtt: float = 0.012,
        order_gate: threading.Event | None = None,
    ) -> None:
        self.logged_in = logged_in
        self.project = project if project is not None else {"name": "假项目", "skus": []}
        self.sku = sku if sku is not None else {
            "id": 3003, "screen_id": 2002, "desc": "看台 A", "price": 48000, "stock": 10,
        }
        self.buyers = buyers if buyers is not None else [{
            "id": 11, "name": "张三", "tel": "13800138000",
            "personal_id": "110101199003071234", "id_type": 0,
        }]
        self.prepare_script = list(prepare_script or [{"token": "TOKEN-1"}])
        self.order_script = list(order_script or [{"errno": 0, "data": {"order_id": "ORDER-1"}}])
        self.pay_script = list(pay_script or [{"errno": 0, "data": {}}])
        self.stock_script = list(stock_script or [(10, self.sku)])
        self.order_gate = order_gate
        self.ts = FakeTimeSync(offset=offset, rtt=rtt)
        self.show = FakeShow(self)

        self.calls: list = []
        self._cursor: dict = {}
        self._lock = threading.Lock()

    # ---------- 记录 ----------
    def _record(self, name: str, args: tuple, kwargs: dict) -> None:
        with self._lock:
            self.calls.append(Call(name, args, kwargs, time.time()))

    def calls_to(self, name: str) -> list:
        with self._lock:
            return [c for c in self.calls if c.name == name]

    def count(self, name: str) -> int:
        return len(self.calls_to(name))

    def _take(self, name: str, script: list):
        with self._lock:
            idx = self._cursor.get(name, 0)
            self._cursor[name] = idx + 1
        item = script[min(idx, len(script) - 1)]
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            return item(self)
        return copy.copy(item) if isinstance(item, dict) else item

    # ---------- 与 BiliClient 相同的调用面 ----------
    def is_logged_in(self) -> bool:
        self._record("is_logged_in", (), {})
        return self.logged_in

    def project_normalized(self, project_id) -> dict:
        self._record("project_normalized", (project_id,), {})
        out = copy.deepcopy(self.project)
        out.setdefault("project_id", project_id)
        if not out.get("skus"):
            out["skus"] = [copy.deepcopy(self.sku)]
        return out

    def find_sku(self, project: dict, sku_id) -> dict | None:
        self._record("find_sku", (project, sku_id), {})
        for sku in project.get("skus") or []:
            if str(sku.get("id")) == str(sku_id):
                return sku
        return None

    def resolve_buyers(self, project_id, buyers) -> list:
        self._record("resolve_buyers", (project_id, buyers), {})
        out = []
        for b in buyers or []:
            info = dict(b)
            info.setdefault("id", 11)
            info.setdefault("tel", "13800138000")
            info.setdefault("personal_id", "110101199003071234")
            out.append(info)
        return out

    def prepare(self, project_id, screen_id, sku_id, count: int = 1, *,
                order_type: int = 1, extra: dict | None = None) -> dict:
        self._record("prepare", (project_id, screen_id, sku_id, count),
                     {"order_type": order_type, "extra": extra})
        return self._take("prepare", self.prepare_script)

    def create_order(self, project_id, screen_id, sku_id, count, price,
                     buyer_info, deliver_info, token, *, order_type: int = 1,
                     again: int = 1, extra: dict | None = None) -> dict:
        self._record("create_order", (project_id, screen_id, sku_id, count, price,
                                      buyer_info, deliver_info, token),
                     {"order_type": order_type, "again": again, "extra": extra})
        if self.order_gate is not None:
            # 让一次下单「卡在途中」，用例才有机会观察取消与并发行为。
            self.order_gate.wait(5.0)
        return self._take("create_order", self.order_script)

    def pay(self, project_id, order_id, pay_money: int, order_type: int = 1) -> dict:
        self._record("pay", (project_id, order_id, pay_money), {"order_type": order_type})
        return self._take("pay", self.pay_script)

    def stock_of(self, project_id, sku_id) -> tuple:
        self._record("stock_of", (project_id, sku_id), {})
        return self._take("stock_of", self.stock_script)