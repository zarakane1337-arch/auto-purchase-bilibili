"""抢票引擎：定时开抢 / 立刻开抢 / 蹲票。

核心是三件事：
1. 用服务器时间校准本机时间，把误差压到毫秒级；
2. 开抢前把 TLS 连接、实名信息、项目与票档全部预热好；
3. 到点后多线程并发下单，直到拿到订单号。

会员购协议（字段拼装、时间偏移、风控字段、错误码语义）全部住在
core.bili；引擎只消费 OrderSuccess / OrderFailure，并据此决定
「继续抢还是立刻停」。
"""

from __future__ import annotations

import random
import threading
import time
import uuid

from .bili import (
    BiliError,
    OrderFailure,
    OrderSuccess,
    is_backoff,
    is_fatal,
    normalize_task_buyers,
    resolve_contact,
)
from .httpc import SYNC_FRESH_S
from .util import fmt_time, human_delta, mask_phone, now_ms

MODES = ("timed", "now", "monitor")

# 等待期间每隔这么久补一次 3 轮对时；offset 变了要立刻重算开抢 deadline。
RESYNC_INTERVAL_S = 45.0
SHUTDOWN_TIMEOUT_S = 30.0

# 重试 / 轮询间隔的默认随机抖动比例（±30%）：避免「恒定间隔」这类机器特征。
# 可在任务配置里用 jitter 覆盖（0 表示关闭抖动）。风控指数退避不参与抖动。
DEFAULT_JITTER = 0.3
DEFAULT_RETRY_MS = 250
MIN_RETRY_MS = 50
MIN_RETRY_S = MIN_RETRY_MS / 1000.0
# 开抢瞬间只做极小抖动：最大偏移 = 本预算 × jitter（上限 0.9），确保仍小于
# 预热提前停止的 100ms，不破坏 ±100ms 的开抢精度契约。
FIRE_JITTER_MAX_S = 0.05

STATUS_TEXT = {
    "pending": "排队中",
    "preparing": "准备中",
    "waiting": "等待开抢",
    "firing": "正在抢票",
    "monitoring": "蹲票中",
    "success": "抢票成功",
    "failed": "失败",
    "stopped": "已停止",
}


class SystemClock:
    """生产时钟：直接转发到 time 模块，行为与注入改造前逐秒等价。"""

    __slots__ = ()

    def now(self) -> float:
        return time.time()

    def now_ms(self) -> int:
        return now_ms()

    def sleep(self, sec: float, stop_event=None) -> None:
        # 有停止标志时用 Event.wait 代替 time.sleep：停止能立刻打断粗睡/退避。
        if stop_event is None:
            time.sleep(sec)
        else:
            stop_event.wait(sec)

    def monotonic(self) -> float:
        return time.monotonic()


def new_task_id() -> str:
    """生产任务 ID：uuid4 的前 12 位十六进制。"""
    return uuid.uuid4().hex[:12]


DEFAULT_CLOCK = SystemClock()


class Task:
    def __init__(self, cfg: dict, clock=None, id_factory=None):
        clk = clock or DEFAULT_CLOCK
        self.id = (id_factory or new_task_id)()
        self.cfg = cfg
        self.status = "pending"
        self.detail = ""
        self.created_at = clk.now_ms()
        # timed 模式的 fire_at 一律是服务器 epoch；now/monitor 保持原来的本机时刻语义。
        self.fire_at = int(cfg.get("target_server_ms") or cfg.get("target_ms") or 0)
        self.attempts = 0
        self.last_error = ""
        self.order_id = None
        self.pay_url = ""
        self.finished_at = 0
        self.stop_flag = threading.Event()
        self.thread: threading.Thread | None = None
        # 任务拥有的后台资源。收尾时只等待/诊断本任务创建的线程，避免
        # daemon 预热线程跨任务累积而无法解释。
        self.worker_threads: list[threading.Thread] = []
        self.stop_requested_at = 0
        self.shutdown_deadline = 0.0
        self.residual_resources: list[str] = []
        self.cleanup_done = False

    def public(self) -> dict:
        return {
            "id": self.id,
            "mode": self.cfg.get("mode"),
            "status": self.status,
            "status_text": STATUS_TEXT.get(self.status, self.status),
            "detail": self.detail,
            "attempts": self.attempts,
            "last_error": self.last_error,
            "order_id": self.order_id,
            "pay_url": self.pay_url,
            "fire_at": self.fire_at,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "stop_requested_at": self.stop_requested_at,
            "shutdown_deadline": self.shutdown_deadline,
            "cleanup_done": self.cleanup_done,
            "residual_resources": list(self.residual_resources),
            "project_id": self.cfg.get("project_id"),
            "screen_id": self.cfg.get("screen_id"),
            "sku_id": self.cfg.get("sku_id"),
            "count": self.cfg.get("count"),
            "buyer_names": [b.get("name") or "" for b in (self.cfg.get("buyers") or [])],
            "buyer_name": ((self.cfg.get("buyers") or [{}])[0].get("name") or ""),
        }


class Engine:
    def __init__(self, client, bus, clock=None, id_factory=None, order_lock_factory=None, rng=None):
        self.client = client
        self.bus = bus
        # 时钟与任务 ID 是引擎唯一的「现在」与「身份」来源：生产默认是系统时钟
        # 与 uuid4，测试注入假实现后等待不真实阻塞、ID 可重复。
        self.clock = clock or DEFAULT_CLOCK
        self.id_factory = id_factory or new_task_id
        # 下单锁只用于测试里确认「worker 真的卡在锁上」；生产仍用普通 Lock。
        self.order_lock_factory = order_lock_factory or threading.Lock
        # 抖动随机源：测试注入固定种子后，重试/轮询间隔可重现。
        self._rng = rng or random.Random()
        self._tasks: dict[str, Task] = {}
        self._lock = threading.Lock()

    # ---------- 事件 ----------
    def _emit(self, task: Task, msg: str, level: str = "info") -> None:
        self.bus.publish({
            "type": "log",
            "task": task.id,
            "level": level,
            "msg": msg,
        })

    def _set_status(self, task: Task, status: str, detail: str = "") -> None:
        task.status = status
        if detail:
            task.detail = detail
        self.bus.publish({
            "type": "task",
            "task": task.id,
            "status": status,
            "status_text": STATUS_TEXT.get(status, status),
            "detail": task.detail,
            "attempts": task.attempts,
            "order_id": task.order_id,
            "pay_url": task.pay_url,
        })

    def _server_now_ms(self) -> int:
        """本机时钟 + 当前对时偏移，得到服务器 epoch 毫秒。

        不调用 TimeSync.server_now()：它直接读 time.time()，在假时钟用例里会
        绕开注入的时钟接缝。这里用 Engine 自己的 clock，测试与生产语义一致。
        """
        ts = getattr(self.client, "ts", None)
        offset = float(getattr(ts, "offset", 0.0) or 0.0)
        return int(self.clock.now_ms() + round(offset * 1000))

    # ---------- 生命周期 ----------
    def start(self, cfg: dict) -> Task:
        cfg = dict(cfg or {})
        mode = str(cfg.get("mode") or "timed")
        if mode not in MODES:
            raise ValueError("未知模式：%s" % mode)
        cfg["mode"] = mode
        if not cfg.get("project_id"):
            raise ValueError("缺少 project_id，请先解析链接")
        if not cfg.get("screen_id"):
            raise ValueError("请选择场次")
        if not cfg.get("sku_id"):
            raise ValueError("请选择票档")
        sku_screen_id = cfg.get("sku_screen_id")
        if sku_screen_id not in (None, "", 0):
            try:
                sku_screen_id = int(sku_screen_id)
            except (TypeError, ValueError):
                raise ValueError("场次与票档不匹配，请重新选择") from None
            if sku_screen_id and int(cfg["screen_id"]) != sku_screen_id:
                raise ValueError("场次与票档不匹配，请重新选择")
        if str(cfg.get("deliver") or "electronic").strip().lower() == "express":
            raise ValueError("邮寄模式暂未开放，请选择电子票")
        # 观演人归一化只有一处实现（dict 包 list / 剔非 dict / 回落老字段 /
        # 去重保序 / 上限校验），引擎只负责把结果写回任务配置。
        buyers = normalize_task_buyers(cfg.get("buyers"), cfg.get("buyer"))
        cfg["buyers"] = buyers
        # 每人 1 张，总数 = 选中人数；不再单独接受 count。
        cfg["count"] = len(buyers)
        cfg.setdefault("concurrency", 2)
        cfg["concurrency"] = max(1, min(5, int(cfg["concurrency"])))
        cfg.setdefault("lead_ms", 1500)
        cfg.setdefault("monitor_ms", 800)
        cfg.setdefault("max_seconds", 1800)
        cfg.setdefault("fire_seconds", {"timed": 300, "now": 120, "monitor": 60}[mode])
        cfg.setdefault("single_order", True)

        warnings = []
        raw_retry = int(cfg.get("retry_ms", DEFAULT_RETRY_MS))
        if raw_retry < MIN_RETRY_MS:
            warnings.append("retry_ms=%d 低于下限 %dms，已按 %dms 执行"
                            % (raw_retry, MIN_RETRY_MS, MIN_RETRY_MS))
            raw_retry = MIN_RETRY_MS
        cfg["retry_ms"] = raw_retry

        # 抖动比例：默认 ±30%，clamp 到 [0, 0.9]；0 表示关闭抖动。
        try:
            jitter = float(cfg.get("jitter", DEFAULT_JITTER))
        except (TypeError, ValueError):
            jitter = DEFAULT_JITTER
        cfg["jitter"] = max(0.0, min(0.9, jitter))

        raw_fire = int(cfg.get("fire_seconds", 60))
        if raw_fire < 1:
            warnings.append("fire_seconds=%d 低于下限 1s，已按 1s 执行" % raw_fire)
            raw_fire = 1
        cfg["fire_seconds"] = raw_fire

        if mode == "monitor":
            raw_max = int(cfg.get("max_seconds", 1800))
            if raw_max < 10:
                warnings.append("max_seconds=%d 低于下限 10s，已按 10s 执行" % raw_max)
                raw_max = 10
            cfg["max_seconds"] = raw_max

        if mode == "timed":
            # 新字段优先；旧 target_ms 继续按服务器 epoch 解释，两个字段同时存在时
            # 以 target_server_ms 为准。归一化后下游只读 target_server_ms。
            target = cfg.get("target_server_ms")
            if target is None or target == "":
                target = cfg.get("target_ms")
            if target is None or target == "":
                raise ValueError("定时开抢必须选择开抢时间")
            try:
                target = int(target)
            except (TypeError, ValueError):
                raise ValueError("开抢时间格式不正确") from None
            if target <= 0:
                raise ValueError("开抢时间格式不正确")
            cfg["target_server_ms"] = target
            cfg["target_ms"] = target
            # 校验用服务器时间；60s 内的过去时间仍允许立即开抢。
            if target < self._server_now_ms() - 60_000:
                raise ValueError("开抢时间已经过去了")
        else:
            # now/monitor 的 fire_at 仍是「本机时刻」，别让调用方顺手带的
            # target_server_ms 污染 Task.fire_at。
            cfg.pop("target_server_ms", None)
            cfg["target_ms"] = self.clock.now_ms()

        with self._lock:
            for t in self._tasks.values():
                if t.status in ("pending", "preparing", "waiting", "firing", "monitoring"):
                    raise RuntimeError("已有任务在运行中，请先停止")
            task = Task(cfg, self.clock, self.id_factory)
            self._tasks[task.id] = task

        for msg in warnings:
            self._emit(task, msg, "warn")

        task.thread = threading.Thread(target=self._run, args=(task,), daemon=True, name="grab-%s" % task.id)
        task.thread.start()
        return task

    def has_active_task(self) -> bool:
        """账号变更前检查任务是否仍处于执行过程（含线程收尾）。"""
        with self._lock:
            return any(t.status in ("pending", "preparing", "waiting", "firing", "monitoring")
                       or (t.thread is not None and t.thread.is_alive())
                       for t in self._tasks.values())

    def stop(self, tid: str) -> bool:
        with self._lock:
            task = self._tasks.get(tid)
        if not task:
            return False
        if task.status in ("success", "failed", "stopped") and not (task.thread and task.thread.is_alive()):
            return True
        task.stop_requested_at = self.clock.now_ms()
        task.shutdown_deadline = time.monotonic() + SHUTDOWN_TIMEOUT_S
        task.stop_flag.set()
        # 关闭本次任务使用的池化连接，令在途网络请求尽快返回；不存在该
        # 能力的测试桩/旧客户端保持兼容。关闭失败只记录诊断，不阻止收尾。
        self._interrupt_client(task)
        thread = task.thread
        if thread and thread is not threading.current_thread():
            thread.join(max(0.0, task.shutdown_deadline - time.monotonic()))
        if thread and thread.is_alive():
            task.residual_resources.append("task-thread:%s" % thread.name)
        return True

    @staticmethod
    def _interrupt_client(task: Task) -> None:
        cli = getattr(task, "client", None)
        if cli is None:
            return
        cancel = getattr(cli, "cancel", None)
        if callable(cancel):
            try:
                cancel()
            except Exception:
                pass
        close_all = getattr(cli, "close_all", None)
        if callable(close_all):
            try:
                close_all()
            except Exception:
                pass

    def get(self, tid: str):
        with self._lock:
            return self._tasks.get(tid)

    def snapshot(self) -> list:
        with self._lock:
            tasks = list(self._tasks.values())
        tasks.sort(key=lambda t: t.created_at, reverse=True)
        return [t.public() for t in tasks[:30]]

    def cleanup(self, keep: int = 20) -> None:
        with self._lock:
            done = [t for t in self._tasks.values()
                    if t.status in ("success", "failed", "stopped")]
            done.sort(key=lambda t: t.created_at, reverse=True)
            for t in done[keep:]:
                self._tasks.pop(t.id, None)

    # ---------- 主流程 ----------
    @staticmethod
    def _startup_sync_rounds(ts) -> int:
        """offset 新鲜时复用现有结果，只做 1 轮轻校准。

        FakeTimeSync 没有 age()，按「不新鲜」处理，保持启动 6 轮的既有行为。
        """
        age = getattr(ts, "age", None)
        if not callable(age):
            return 6
        try:
            return 1 if age() <= SYNC_FRESH_S else 6
        except Exception:
            return 6

    def _run(self, task: Task) -> None:
        cfg = task.cfg
        cli = self.client
        log = lambda m, lv="info": self._emit(task, m, lv)

        task.client = cli
        try:
            self._set_status(task, "preparing", "校准时间与账号状态")
            if not cli.is_logged_in():
                raise RuntimeError("未登录：请先粘贴 Cookie 并验证账号")

            rounds = self._startup_sync_rounds(cli.ts)
            if rounds < 6:
                log("复用 %ds 内的对时结果，只做 %d 轮校准" % (int(cli.ts.age()), rounds))
            else:
                log("正在与 bilibili 服务器对时…")
            off = cli.ts.sync(rounds=rounds)
            log("对时完成：本机快慢 %+.0f ms，RTT %.0f ms" % (off * 1000, cli.ts.rtt * 1000))

            log("拉取项目信息…")
            norm = cli.project_normalized(cfg["project_id"])
            sku = cli.find_sku(norm, cfg["sku_id"])
            if sku is None:
                raise RuntimeError("目标票档不存在，请重新解析链接后选择")
            sku_screen = int(sku.get("screen_id") or 0)
            if sku_screen and int(cfg.get("screen_id") or 0) != sku_screen:
                raise RuntimeError("场次与票档不匹配，请重新选择")
            price = int(sku.get("price") or 0)
            cfg["price"] = price
            log("目标：%s｜场次 %s｜票档 %s｜单价 %.2f 元｜库存 %s" % (
                norm.get("name") or cfg["project_id"],
                cfg.get("screen_id"),
                sku.get("desc") or cfg.get("sku_id"),
                price / 100.0,
                "-" if sku.get("stock") is None else sku.get("stock"),
            ))

            buyers = cli.resolve_buyers(cfg["project_id"], cfg.get("buyers") or [])
            cfg["buyers"] = buyers
            limit = int(sku.get("limit") or 0)
            if limit and len(buyers) > limit:
                log("警告：观演人数 %d 超过票档限购 %d，下单可能被拒绝（以服务端判定为准）"
                    % (len(buyers), limit), "warn")
            no_id = [str(i) for i, b in enumerate(buyers, 1) if not b.get("id")]
            if no_id:
                log("警告：第 %s 位观演人不在账号观演人列表中，下单可能被拒绝" % "、".join(no_id), "warn")
            log("观演人（%d 位，每人 1 张）：%s" % (
                len(buyers),
                "；".join("%s %s" % (b.get("name") or "-", (b.get("personal_id") or "")[-4:]) for b in buyers),
            ))

            ctx = {"buyers": buyers, "price": price}

            # 联系人回落与校验只有 bili.resolve_contact 一处实现；这里只把
            # ValueError 翻成任务级失败信息，文案与收敛前逐字一致。
            try:
                contact = resolve_contact(cfg, buyers)
            except ValueError as exc:
                raise RuntimeError(str(exc)) from None
            log("联系人：%s %s（请求编码 %s）" % (
                contact["name"], mask_phone(contact["tel"]),
                cli.encode,
            ))

            mode = cfg["mode"]
            if mode == "timed":
                self._run_timed(task, ctx, log)
            elif mode == "now":
                self._run_now(task, ctx, log)
            else:
                self._run_monitor(task, ctx, log)

        except BiliError as exc:
            self._finish(task, "failed", "接口错误：%s" % exc.msg, log)
        except RuntimeError as exc:
            self._finish(task, "failed", str(exc), log)
        except Exception as exc:  # noqa: BLE001
            self._finish(task, "failed", "异常：%s: %s" % (type(exc).__name__, exc), log)
        finally:
            self._cleanup_task(task)

    def _finish(self, task: Task, status: str, detail: str, log) -> None:
        if status == "failed" and task.stop_flag.is_set():
            status = "stopped"
        task.finished_at = self.clock.now_ms()
        self._set_status(task, status, detail)
        log(detail, "error" if status == "failed" else "info")

    def _cleanup_task(self, task: Task) -> None:
        """统一收尾：等待任务拥有的后台线程，并暴露无法收回的资源。"""
        deadline = task.shutdown_deadline or (time.monotonic() + SHUTDOWN_TIMEOUT_S)
        for thread in list(task.worker_threads):
            if thread is threading.current_thread():
                continue
            remain = max(0.0, deadline - time.monotonic())
            if remain:
                thread.join(remain)
            if thread.is_alive():
                task.residual_resources.append("worker-thread:%s" % thread.name)
        task.cleanup_done = not task.residual_resources
        if task.residual_resources:
            self._emit(task, "收尾超时，残留资源：%s" % ", ".join(task.residual_resources), "warn")

    def _sleep(self, task: Task, seconds: float) -> bool:
        """可被停止打断的等待；返回 False 表示已经收到停止指令。

        生产时钟把 stop_event 交给 Event.wait，假时钟记录等待并推进虚拟时间。
        这样粗睡、退避、蹲票轮询都不会让停止按钮等满整个 sleep。
        """
        if task.stop_flag.is_set():
            return False
        if seconds > 0:
            self.clock.sleep(seconds, task.stop_flag)
        return not task.stop_flag.is_set()

    @staticmethod
    def _prewarm(show, count, *, path, deadline, max_parallel, cancel_event):
        """调用可取消预热；兼容旧 HostClient/测试桩签名。"""
        try:
            return show.prewarm(count, path=path, deadline=deadline,
                                max_parallel=max_parallel,
                                cancel_event=cancel_event)
        except TypeError as exc:
            if "cancel_event" not in str(exc):
                raise
            return show.prewarm(count, path=path, deadline=deadline,
                                max_parallel=max_parallel)

    def _jitter(self, seconds: float, ratio: float) -> float:
        """给固定间隔加 ±ratio 的随机抖动；ratio<=0 时原样返回，便于测试关闭抖动。"""
        if seconds <= 0 or ratio <= 0:
            return seconds
        return seconds * (1.0 + self._rng.uniform(-ratio, ratio))

    def _fire_jitter(self, ratio: float) -> float:
        """开抢时刻相对目标的极小偏移；幅度随 jitter 缩放，0 表示精确打点。"""
        if ratio <= 0:
            return 0.0
        bound = FIRE_JITTER_MAX_S * ratio
        return self._rng.uniform(-bound, bound)

    # ---------- 三种模式 ----------
    def _run_timed(self, task: Task, ctx: dict, log) -> None:
        cfg = task.cfg
        # 内部唯一时间基准是服务器 epoch；等待前才换算成本机 deadline。
        target_server_ms = int(cfg["target_server_ms"])
        target_server = target_server_ms / 1000.0
        ratio = float(cfg.get("jitter", DEFAULT_JITTER))
        fire_server = target_server + self._fire_jitter(ratio)
        lead = max(0, int(cfg.get("lead_ms", 1500))) / 1000.0
        fire_local = self.client.ts.to_local(fire_server)
        remain = fire_local - self.clock.now()

        log("开抢时间 %s（服务器时间），距今 %s" % (fmt_time(target_server_ms), human_delta(remain)))
        self._set_status(task, "waiting", "等待 %s 开抢" % fmt_time(target_server_ms))

        # 提前预热：到点才启动，最多并行 concurrency*3 条，开抢前 100ms 截止。
        if lead <= 0:
            log("预热跳过：lead_ms=0")
        else:
            # _sleep_until 接受服务器 epoch；补对时改了 offset 会按新 deadline 重算。
            prewarm_lead = self._jitter(lead, ratio)
            prewarm_server = target_server - prewarm_lead
            if self.clock.now() < self.client.ts.to_local(prewarm_server):
                if not self._sleep_until(task, prewarm_server, log):
                    return self._finish(task, "stopped", "已手动停止", log)
            target_local = self.client.ts.to_local(target_server)
            remain = target_local - self.clock.now()
            if remain < 0.2:
                log("预热跳过：距开抢不足 200ms", "warn")
            else:
                count = int(cfg["concurrency"]) * 3
                log("预热连接（%d 条，开抢前 100ms 截止）…" % count)
                try:
                    done = self._prewarm(self.client.show, count,
                                         path="/", deadline=target_local - 0.1,
                                         max_parallel=count,
                                         cancel_event=task.stop_flag)
                    if done >= count:
                        log("预热完成 %d/%d" % (done, count))
                    else:
                        log("预热完成 %d/%d（截止前未完成或失败）" % (done, count), "warn")
                except Exception as exc:
                    log("预热失败，继续（不影响开抢）：%s" % exc, "warn")

        if not self._sleep_until(task, fire_server, log):
            return self._finish(task, "stopped", "已手动停止", log)

        self._set_status(task, "firing", "开抢")
        log("时间到，开始下单")
        self._fire(task, ctx, log)

    def _run_now(self, task: Task, ctx: dict, log) -> None:
        cfg = task.cfg
        log("立刻开抢模式：先下单，预热在后台进行")
        count = int(cfg["concurrency"]) * 3

        def background_prewarm() -> None:
            try:
                done = self._prewarm(self.client.show, count,
                                     path="/", deadline=self.clock.now() + 2.0,
                                     max_parallel=count,
                                     cancel_event=task.stop_flag)
                if done >= count:
                    log("后台预热完成 %d/%d" % (done, count))
                else:
                    log("后台预热完成 %d/%d（未完成或失败）" % (done, count), "warn")
            except Exception as exc:
                log("后台预热失败（不影响下单）：%s" % exc, "warn")

        # 守护线程：即使预热卡住，也不会拖住首单或阻止任务收尾。
        prewarm_thread = threading.Thread(
            target=background_prewarm,
            daemon=True,
            name="prewarm-%s" % task.id,
        )
        task.worker_threads.append(prewarm_thread)
        prewarm_thread.start()
        self._set_status(task, "firing", "立刻开抢")
        self._fire(task, ctx, log)

    def _run_monitor(self, task: Task, ctx: dict, log) -> None:
        cfg = task.cfg
        cli = self.client
        pid = cfg["project_id"]
        sku_id = cfg["sku_id"]
        interval = max(200, int(cfg.get("monitor_ms", 800))) / 1000.0
        ratio = float(cfg.get("jitter", DEFAULT_JITTER))
        deadline = self.clock.now() + int(cfg.get("max_seconds", 1800))
        self._set_status(task, "monitoring", "蹲票中，检测库存…")
        log("蹲票模式启动，轮询间隔 %.1fs（±%d%% 抖动）" % (interval, round(ratio * 100)))

        while not task.stop_flag.is_set() and self.clock.now() < deadline:
            try:
                stock, sku = cli.stock_of(pid, sku_id)
            except Exception as exc:
                log("查询库存失败：%s" % exc, "warn")
                self._sleep(task, self._jitter(interval, ratio))
                continue

            if sku is None:
                log("票档已不存在，结束蹲票", "error")
                return self._finish(task, "failed", "票档不存在", log)

            if stock is not None and stock <= 0:
                task.detail = "库存 0，等待回流"
                self._sleep(task, self._jitter(interval, ratio))
                continue

            log("检测到可购（库存 %s），开始下单" % ("未知" if stock is None else stock))
            self._set_status(task, "firing", "蹲到票，下单中")
            if self._fire(task, ctx, log, finish_on_fail=False):
                return
            if task.stop_flag.is_set() or task.status in ("failed", "stopped", "success"):
                # _fire 已经收尾（致命错误 / 被停止），不要把它改回运行态。
                return
            log("本轮未成功，回到蹲票", "warn")
            self._set_status(task, "monitoring", "继续蹲票")
            self._sleep(task, self._jitter(interval, ratio))

        if task.stop_flag.is_set():
            return self._finish(task, "stopped", "已手动停止", log)
        return self._finish(task, "failed", "蹲票超时，未抢到", log)

    # ---------- 时间等待 ----------
    def _sleep_until(self, task: Task, target_server: float, log) -> bool:
        """精确睡到服务器 epoch 目标，返回 False 表示被停止。

        每一轮都用当前 offset 把目标换算成本机时刻：等待中途补对时改变
        offset 时，deadline 会跟着重算，而不是沿用启动时的旧值。
        """
        cli = self.client
        clock = self.clock
        last_sync = clock.now()
        while not task.stop_flag.is_set():
            now = clock.now()
            target_local = cli.ts.to_local(target_server)
            if now >= target_local:
                return True
            # 补对时检查点之前不要一觉睡过头：offset 变了要立刻按新 deadline 走。
            resync_at = last_sync + RESYNC_INTERVAL_S
            if now >= resync_at:
                try:
                    cli.ts.sync(rounds=3)
                except Exception:
                    pass
                last_sync = clock.now()
                continue
            wake_local = min(target_local, resync_at)
            remain = wake_local - now
            if remain > 20:
                if not self._sleep(task, min(remain - 5, 8)):
                    return False
            elif remain > 1.0:
                if not self._sleep(task, remain - 0.6):
                    return False
            elif remain > 0.12:
                if not self._sleep(task, 0.01):
                    return False
            else:
                # 最后一程自旋；只旋到最近一个检查点，别跳过补对时。
                while not task.stop_flag.is_set() and clock.now() < wake_local:
                    pass
                if task.stop_flag.is_set():
                    return False
        return False

    # ---------- 下单 ----------
    def _fire(self, task: Task, ctx: dict, log, finish_on_fail: bool = True) -> bool:
        cfg = task.cfg
        cli = self.client
        pid = cfg["project_id"]
        sid = cfg["screen_id"]
        sku_id = cfg["sku_id"]
        buyers = ctx["buyers"]
        count = len(buyers)  # 每人 1 张；整单原子
        price = ctx["price"]
        extra = cfg.get("extra_fields") or {}
        retry_s = max(MIN_RETRY_MS, int(cfg.get("retry_ms", DEFAULT_RETRY_MS))) / 1000.0
        jitter_ratio = float(cfg.get("jitter", DEFAULT_JITTER))
        # 单轮开抢的窗口，与整场任务的 max_seconds 分开：
        # 蹲票模式一轮抢不到要能回到轮询，不能被单轮吃满整个蹲票窗口。
        fire_seconds = max(1, int(cfg.get("fire_seconds", 60)))
        deadline = self.clock.now() + fire_seconds
        concurrency = int(cfg.get("concurrency", 2))
        single = bool(cfg.get("single_order", True))
        winner = threading.Event()
        fatal = threading.Event()
        counters = {"fail": 0}

        # 观演人/联系人在同一轮重试中不变。真实客户端提供内部快路径，
        # 将归一化和格式校验移出 worker 热点；测试桩/旧兼容客户端继续走
        # 原 submit_order 调用面，不改变用户可见 API。
        prepared = None
        prepare_submission = getattr(cli, "prepare_submission", None)
        if callable(prepare_submission):
            try:
                prepared = prepare_submission(buyers, cfg)
            except ValueError as exc:
                return self._finish(task, "failed", str(exc), log)

        def backoff(category: str) -> float:
            """风控类别按指数退避（1s→2s→4s→8s→10s 封顶），其余按 retry_s。

            该不该退避由 bili.is_backoff 判定：引擎不认识失败码，也不列举类别名。
            """
            if not is_backoff(category):
                return retry_s
            counters["backoff"] = counters.get("backoff", 0) + 1
            return min(10.0, 1.0 * (2 ** min(counters["backoff"] - 1, 4)))
        lock = threading.Lock()
        order_lock = self.order_lock_factory()

        # 开抢前把实际会提交的人数与观演人打出来，接口再报「缺联系人」就能直接对照。
        log("下单参数：count=%d 观演人=%s" % (
            count,
            "；".join("%s(id=%s)" % (b.get("name"), b.get("id")) for b in buyers),
        ), "info")

        def worker_body(idx: int) -> None:
            while not task.stop_flag.is_set() and not winner.is_set() and not fatal.is_set():
                if self.clock.now() > deadline:
                    return
                # 下单是唯一会真的产生订单的一步。并发请求里只要有一单成功，
                # 其余在途请求必须立刻放弃，否则限购>1 时会下出两张票、扣两次款。
                if single:
                    order_lock.acquire()
                try:
                    # 拿到锁后必须复查：等锁期间可能已经停止，或本轮 deadline 已过。
                    # 只检查 winner/fatal 会让排队 worker 在 stop 之后再发一单。
                    blocked = (
                        winner.is_set()
                        or fatal.is_set()
                        or task.stop_flag.is_set()
                        or self.clock.now() > deadline
                    )
                    res = None
                    if not blocked:
                        try:
                            submit_kwargs = {"extra": extra}
                            if prepared is not None:
                                submit_kwargs["_prepared"] = prepared
                            res = cli.submit_order(
                                pid, sid, sku_id, count, price, buyers, cfg,
                                **submit_kwargs,
                            )
                        except BiliError as exc:
                            # 正常路径下 submit_order 只回类型化结果，这里只是兜底。
                            res = OrderFailure(exc.category, exc.code, exc.msg)
                    # 成单判定与 winner 置位必须留在锁内：release 之后、winner.set 之前
                    # 存在一个窗口，第二个 worker 会看到 winner 未置位而再下一单，
                    # 限购>1 时就会下出两张票、扣两次款。
                    if isinstance(res, OrderSuccess) and res.order_id:
                        task.order_id = res.order_id
                        task.pay_url = res.pay_url
                        winner.set()
                finally:
                    if single:
                        order_lock.release()

                if blocked:
                    return
                with lock:
                    task.attempts += 1
                    n = task.attempts

                if isinstance(res, OrderSuccess):
                    if res.order_id:
                        log("下单成功！订单号 %s（第 %d 次尝试）" % (task.order_id, n), "success")
                        return
                    res = OrderFailure.risk()

                task.last_error = res.msg or ("失败类别 %s" % res.category)
                if is_fatal(res.category):
                    log("下单终止：%s（%s）" % (task.last_error, res.category), "error")
                    fatal.set()
                    return
                with lock:
                    counters["fail"] += 1
                    nf = counters["fail"]
                if nf <= 3 or nf % 20 == 0:
                    log("第 %d 次未成功：%s（%s）" % (nf, task.last_error, res.category), "warn")
                if self.clock.now() > deadline:
                    return
                delay = backoff(res.category)
                # 风控退避保持确定性；普通重试加抖动，避免恒定间隔。
                if not is_backoff(res.category):
                    delay = max(MIN_RETRY_S, self._jitter(delay, jitter_ratio))
                if not self._sleep(task, delay):
                    return

        def worker(idx: int) -> None:
            # worker 里任何未捕获异常都会让线程悄悄死掉、任务像卡住一样空转到超时，
            # 所以兜底记一条并终止整轮。
            try:
                worker_body(idx)
            except Exception as exc:  # noqa: BLE001
                with lock:
                    task.last_error = "worker 异常：%s: %s" % (type(exc).__name__, exc)
                log("worker 异常：%s: %s" % (type(exc).__name__, exc), "error")
                fatal.set()

        threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(concurrency)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        if winner.is_set():
            self._finish(task, "success", "已生成订单，请尽快支付", log)
            return True
        if task.stop_flag.is_set():
            self._finish(task, "stopped", "已手动停止", log)
            return False
        if fatal.is_set():
            self._finish(task, "failed", task.last_error or "下单被拒绝", log)
            return False
        if not finish_on_fail:
            # 蹲票模式下这一轮没抢到不算任务结束，交给调用方决定继续轮询还是收尾。
            return False
        self._finish(task, "failed", "超时未抢到：%s" % (task.last_error or "无库存/接口繁忙"), log)
        return False
