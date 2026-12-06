"""Engine 的假客户端：实现引擎实际用到的那部分 core.bili.BiliClient 调用面。

只在测试里用。下单入口是 submit_order（真实客户端在这里吞掉 prepare →
createV2 → pay 的全部协议细节），脚本按调用序号返回 OrderSuccess /
OrderFailure / BiliError，并记录每次调用的参数与时刻，供引擎用例断言
「发了什么、发了几次、隔多久」。

线格式（字段形状、字符串化、时间偏移、错误码分类）由协议用例对真实
客户端断言，假客户端不复制协议——只复制引擎会观察到的那几条决策，例如
「prepare 没给 token 就不该下单」。

不联网、不读写 data/、不引入第三方依赖（ADR 0003）。
"""

from __future__ import annotations

import copy
import threading
import time

from core.bili import OrderSuccess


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
        # 条件变量而非 sleep 轮询：终态(task 事件 status in TERMINAL)一发就唤醒等待者
        self.condition = threading.Condition()
        self._lock = self.condition
        self.terminal = threading.Event()
        self.terminal_status: dict = {}  # task_id -> 终态状态（事件里的，不是 task 对象上的）

    def publish(self, event: dict) -> None:
        ev = dict(event)
        with self.condition:
            self.events.append(ev)
            if ev.get("type") == "task" and ev.get("status") in ("success", "failed", "stopped"):
                self.terminal_status[ev.get("task")] = ev.get("status")
                self.terminal.set()
                self.condition.notify_all()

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
    """show 站点的假 HostClient：只实现引擎会用到的 prewarm。

    测试可以通过 `prewarm_hook` 模拟慢预热，或用 `prewarm_gate` 把预热卡住，
    再用 `prewarm_started` 做事件握手，断言首单没有等待预热。
    """

    def __init__(self, owner: "FakeClient") -> None:
        self._owner = owner
        self.prewarm_started = threading.Event()
        self.prewarm_gate: threading.Event | None = None
        self.prewarm_hook = None

    def prewarm(self, count: int = 4, path: str = "/", deadline=None,
                max_parallel=None) -> int:
        self._owner._record("show.prewarm", (count,), {
            "path": path,
            "deadline": deadline,
            "max_parallel": max_parallel,
        })
        self.prewarm_started.set()
        if self.prewarm_hook is not None:
            return self.prewarm_hook(count, path, deadline, max_parallel)
        if self.prewarm_gate is not None:
            self.prewarm_gate.wait(5.0)
        return max(1, int(count))


class FakeClient:
    """可编程的假 BiliClient。

    脚本参数都是一个 list，按调用序号取；取完了继续用最后一项（这样
    「连续风控」这类用例不用写死次数）。列表项可以是：
      - OrderSuccess / OrderFailure（submit_order 的返回值）；
      - Exception 实例（调用时抛出，用于模拟 BiliError 之类的兜底路径）；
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
        submit_script: list | None = None,
        pay_script: list | None = None,
        stock_script: list | None = None,
        offset: float = 0.0,
        rtt: float = 0.012,
        order_gate: threading.Event | None = None,
        clock=None,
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
        self.encode = "json"  # 引擎只把它写进日志；真实客户端由构造期解析
        self.prepare_script = list(prepare_script or [{"token": "TOKEN-1"}])
        self.submit_script = list(submit_script or [OrderSuccess(
            "ORDER-1",
            "https://show.bilibili.com/platform/orderDetail.html?orderId=ORDER-1",
            48000,
        )])
        self.pay_script = list(pay_script or [{"errno": 0, "data": {}}])
        self.stock_script = list(stock_script or [(10, self.sku)])
        self.order_gate = order_gate
        # 传 FakeClock 时 Call.at 记录虚拟时刻；不传仍用真实 epoch 秒。
        self.clock = clock
        self.ts = FakeTimeSync(offset=offset, rtt=rtt)
        self.show = FakeShow(self)

        self.calls: list = []
        self._cursor: dict = {}
        self._lock = threading.Lock()

    # ---------- 记录 ----------
    def _record(self, name: str, args: tuple, kwargs: dict) -> None:
        at = self.clock.now() if self.clock is not None else time.time()
        with self._lock:
            self.calls.append(Call(name, args, kwargs, at))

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

    def submit_order(self, project_id, screen_id, sku_id, count, price, buyers,
                     deliver_cfg, token=None, *, extra: dict | None = None):
        self._record("submit_order", (project_id, screen_id, sku_id, count, price,
                                      buyers, deliver_cfg, token), {"extra": extra})
        if self.order_gate is not None:
            # 让一次下单「卡在途中」，用例才有机会观察取消与并发行为。
            self.order_gate.wait(5.0)
        if not token:
            self.prepare(project_id, screen_id, sku_id, count, extra=extra)
        item = self._take("submit_order", self.submit_script)
        if isinstance(item, OrderSuccess):
            # 真实客户端在 submit_order 内部取支付参数；假客户端同样记一次 pay。
            self.pay(project_id, item.order_id, item.pay_money)
        return item

    def pay(self, project_id, order_id, pay_money: int, order_type: int = 1) -> dict:
        self._record("pay", (project_id, order_id, pay_money), {"order_type": order_type})
        return self._take("pay", self.pay_script)

    def stock_of(self, project_id, sku_id) -> tuple:
        self._record("stock_of", (project_id, sku_id), {})
        return self._take("stock_of", self.stock_script)
