"""bilibili 会员购（show.bilibili.com）接口封装。

覆盖链路：
    链接 → project_id → 项目详情（场次 / 票档 / 库存 / 开售时间）
         → 实名观演人 → prepare（拿 token）→ createV2（下单）→ pay（取支付参数）

接口字段以线上为准，解析层对字段做了容错（多种别名都能吃），
所以 B 站小改字段时通常不用改代码。
"""

from __future__ import annotations

import json
import os
import random
import re
from urllib.parse import quote, urlparse

from .httpc import DEFAULT_UA, HostClient, TimeSync, TRANSIENT_HTTP_STATUS, classify_transport_error
from .util import mask_phone, now_ms, to_ms

SHOW_HOST = "show.bilibili.com"
PASSPORT_HOST = "passport.bilibili.com"
API_HOST = "api.bilibili.com"

REFERER_HOME = "https://show.bilibili.com/"
REFERER_DETAIL = "https://show.bilibili.com/platform/detail.html?id=%s"

# 下单体 clickPosition 的坐标范围：模拟常见桌面分辨率下的点按位置，随机取值，
# 避免固定 (1325, 885) 成为长期不变的静态指纹。（x 右半屏、y 中下部）
CLICK_X_MIN, CLICK_X_MAX = 640, 1920
CLICK_Y_MIN, CLICK_Y_MAX = 360, 1080

# 下单接口的请求体编码。浏览器走 form-urlencoded；但本机 HTTP 客户端发 form
# 可能被网关判成非浏览器请求（-412），默认用 JSON 提交。
#   json / jsonobj：application/json，buyer_info / deliver_info 为嵌套对象；
#   form          ：application/x-www-form-urlencoded，这两字段为 JSON 字符串（浏览器原生）。
DEFAULT_ENCODE = "json"


def default_encode() -> str:
    """默认编码：环境变量 BILI_ENCODE > json。

    构造期解析，不在 import 期固化：同一进程里换环境变量、或同一进程里跑两种
    编码的客户端都能各自生效，测试也不必再改写模块全局。
    """
    return str(os.environ.get("BILI_ENCODE") or DEFAULT_ENCODE).strip().lower() or DEFAULT_ENCODE


class BiliError(Exception):
    def __init__(self, code, msg, raw=None, category=None):
        super().__init__(msg)
        self.code = code
        self.msg = msg
        self.raw = raw
        # 失败类别在抛出点就算好：调用方（引擎）据此决定退避还是终止，
        # 不必再认识 errno 与风控文案。
        self.category = category or classify_error(code, msg)


# --------------------------------------------------------------------------
# 链接 / 数据解析
# --------------------------------------------------------------------------

def extract_project_id(text: str) -> int:
    """从会员购链接或纯数字里提取 project_id。"""
    s = str(text or "").strip()
    if not s:
        raise ValueError("请输入会员购商品链接或项目 ID")
    if s.isdigit():
        return int(s)

    patterns = (
        r"[?&](?:id|project_id|projectId|projectid)=(\d+)",
        r"/detail/(\d+)",
        r"/item/(\d+)",
        r"/platform/detail\.html\?id=(\d+)",
        r"/mall/(\d+)",
    )
    for pat in patterns:
        m = re.search(pat, s)
        if m:
            return int(m.group(1))
    m = re.search(r"(\d{5,})", s)
    if m:
        return int(m.group(1))
    raise ValueError("未能从链接中识别项目 ID，请检查链接是否完整")


def _first(d: dict, *keys, default=None):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return default


def _int(v, default=0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _id_match(plain: str, masked: str) -> bool:
    """接口返回的身份证是打码的（441************010）。

    手填明文只能和打码值按位对齐：长度必须一致，打码位（*）放行，其余位必须相同。
    这样既不会把明文身份证误判给别的观演人，也能在同一个人的前提下命中。
    """
    plain = (plain or "").strip().upper()
    masked = (masked or "").strip().upper()
    if not plain or not masked:
        return False
    if plain == masked:
        return True
    if len(plain) != len(masked):
        return False
    return all(m == "*" or m == p for p, m in zip(plain, masked))


def money(cents) -> str:
    """分 → ¥30.00。"""
    c = _int(cents)
    return "¥%d.%02d" % (c // 100, c % 100)


def normalize_sku(raw: dict, screen_id=None, screen_name: str = "") -> dict:
    """票档。线上字段：id / price(分) / desc / num(余票) / saleStart(秒) / static_limit.num(限购)。"""
    sl = raw.get("static_limit")
    limit = _int(_first(sl, "num", "limit_option", default=0)) if isinstance(sl, dict) else 0
    stock_raw = _first(raw, "num", "stock", "inventory", "remain", "sale_num", "left", default=None)
    price = _int(_first(raw, "price", "sale_price", "origin_price", default=0))
    flag = raw.get("sale_flag")
    flag_text = str(_first(flag, "display_name", default="")) if isinstance(flag, dict) else ""
    return {
        "id": _int(_first(raw, "id", "sku_id", "skuId")),
        "screen_id": _int(_first(raw, "screen_id", "screenId", default=screen_id)),
        "screen_name": str(_first(raw, "screen_name", default=screen_name)),
        "desc": str(_first(raw, "desc", "sku_desc", "name", "sku_name", default="")),
        "price": price,
        "price_text": money(price),
        "market_price": _int(_first(raw, "market_price", default=0)),
        "stock": None if stock_raw in (None, "") else _int(stock_raw),
        "sale_start": to_ms(_first(raw, "saleStart", "sale_start", "sale_begin", "start_time", default=0)),
        "sale_end": to_ms(_first(raw, "saleEnd", "sale_end", "sale_end_time", default=0)),
        "limit": limit,
        "is_sale": _int(_first(raw, "is_sale", default=0)),
        "clickable": bool(raw.get("clickable", True)),
        "sale_flag": flag_text,
        "raw": raw,
    }


def normalize_project(data: dict) -> dict:
    """把 getV2 的返回整理成前端友好的结构。

    真实结构：data.screen_list[].ticket_list[] —— 票档嵌在场次里，没有顶层 sku_list。
    """
    if not isinstance(data, dict):
        data = {}
    project = data.get("project") if isinstance(data.get("project"), dict) else data

    screens_raw = _first(project, "screen_list", "screens", default=None)
    if screens_raw is None:
        screens_raw = _first(data, "screen_list", "screens", default=None)
    screens_raw = screens_raw if isinstance(screens_raw, list) else []

    screens = []
    skus = []
    seen = set()

    for s in screens_raw:
        if not isinstance(s, dict):
            continue
        sid = _int(_first(s, "id", "screen_id", "screenId"))
        sname = str(_first(s, "name", "screen_name", "title", default=""))
        tickets_raw = _first(s, "ticket_list", "sku_list", "skus", "tickets", default=None)
        tickets = []
        for t in (tickets_raw if isinstance(tickets_raw, list) else []):
            if not isinstance(t, dict):
                continue
            sku = normalize_sku(t, screen_id=sid, screen_name=sname)
            if not sku["id"]:
                continue
            if sku["id"] in seen:
                continue
            seen.add(sku["id"])
            tickets.append(sku)
            skus.append(sku)
        flag = s.get("saleFlag") or s.get("sale_flag")
        screens.append({
            "id": sid,
            "name": sname,
            "date": str(_first(s, "start_time_str", "show_date", default="")),
            "start_time": to_ms(_first(s, "start_time", "startTime", default=0)),
            "end_time": to_ms(_first(s, "end_time", "endTime", default=0)),
            "sale_start": to_ms(_first(s, "sale_start", "sale_begin", default=0)),
            "sale_end": to_ms(_first(s, "sale_end", default=0)),
            "sale_flag": str(_first(flag, "display_name", default="")) if isinstance(flag, dict) else "",
            "clickable": bool(s.get("clickable", True)),
            "tickets": tickets,
            "raw": s,
        })

    # 兼容：万一某天又回到顶层 sku_list
    for k in (_first(project, "sku_list", default=None) or []):
        if not isinstance(k, dict):
            continue
        sku = normalize_sku(k)
        if not sku["id"] or sku["id"] in seen:
            continue
        seen.add(sku["id"])
        skus.append(sku)

    venue = project.get("venue_info") if isinstance(project.get("venue_info"), dict) else {}
    place = project.get("place_info") if isinstance(project.get("place_info"), dict) else {}
    dates = []
    for d in (_first(project, "sales_dates", default=None) or []):
        if isinstance(d, dict) and d.get("date"):
            dates.append(str(d["date"]))

    return {
        "project_id": _int(_first(project, "id", "project_id", default=0)),
        "name": str(_first(project, "name", "project_name", "title", default="")),
        "cover": str(_first(project, "cover", "banner", "image", default="")),
        "sale_start": to_ms(_first(project, "sale_start", "sale_begin", default=0)),
        "sale_end": to_ms(_first(project, "sale_end", default=0)),
        "start_time": to_ms(_first(project, "start_time", default=0)),
        "end_time": to_ms(_first(project, "end_time", default=0)),
        "city": str(_first(venue, "city_name", default="") or _first(project, "city", "city_name", default="")),
        "venue": str(_first(venue, "name", default="") or _first(project, "venue", "venue_name", default="")),
        "address": str(_first(venue, "address_detail", default="")),
        "place": str(_first(place, "name", default="")),
        "sales_dates": dates,
        "need_contact": bool(project.get("need_contact", False)),
        "prefill": bool(project.get("preFillSupport", False)),
        "pick_seat": _int(project.get("pick_seat", 0)) == 1,
        "screens": screens,
        "skus": skus,
    }


# --------------------------------------------------------------------------
# 错误分类
# --------------------------------------------------------------------------

_FATAL_AUTH = ("未登录", "登录失效", "请先登录", "token", "csrf")
_FATAL_BUYER = ("实名", "观演人", "证件")
_FATAL_LIMIT = ("限购", "已达上限", "超过购买")
_FATAL_CLOSED = ("已结束", "不存在", "已下架", "已取消", "无法购买")
# 站点侧限流/风控：沿用 code+msg 的字面量特征（-412、900001 拥堵、
# 80110374 service error 等）。撞这些码时只能退避，按普通重试去连撞
# 只会把冷却时间越撞越长。
_RISK_TOKENS = (
    "412", "拥堵", "接口繁忙", "超限", "900001", "352", "80110374", "service error",
)
_SOLDOUT_KW = ("售罄", "已售完", "无票", "库存不足", "sold out")
_NEED_MANUAL_KW = ("需要人工", "需人工", "人工处理", "风控验证", "滑块", "验证码")

# 失败类别全集：引擎只认这些字符串，不再认识 errno 与中文文案。
CATEGORIES = ("risk", "soldout", "need_manual", "auth", "buyer", "limit", "closed", "retry")

# 「立刻停」的类别：账号失效 / 实名不通过 / 超限购 / 项目已结束，重试没有意义。
FATAL_CATEGORIES = ("auth", "buyer", "limit", "closed", "unsafe")

# 只有风控类别走指数退避：撞冷却时按普通间隔连撞只会把冷却越撞越长。
BACKOFF_CATEGORIES = ("risk",)


def is_fatal(category) -> bool:
    """该类别是否应当立刻终止任务（引擎只问这一句，不再自己列举类别名）。"""
    return category in FATAL_CATEGORIES


def is_backoff(category) -> bool:
    """该类别是否按指数退避（其余类别按任务的固定重试间隔）。"""
    return category in BACKOFF_CATEGORIES


def classify_error(code, msg: str) -> str:
    """把下单失败归到 CATEGORIES 之一（全仓库唯一的分类实现）。

    判定顺序即优先级：立刻能停的致命类别 → 风控 → 售罄 / 需人工 → 其余可重试。
    """
    m = str(msg or "")
    if code in (-101, -400, 100001, 2):
        return "auth"
    for kw in _FATAL_AUTH:
        if kw in m:
            return "auth"
    for kw in _FATAL_BUYER:
        if kw in m:
            return "buyer"
    for kw in _FATAL_LIMIT:
        if kw in m:
            return "limit"
    for kw in _FATAL_CLOSED:
        if kw in m:
            return "closed"
    s = (str(code) + " " + m).lower()
    for tok in _RISK_TOKENS:
        if tok in s:
            return "risk"
    for kw in _SOLDOUT_KW:
        if kw in m:
            return "soldout"
    for kw in _NEED_MANUAL_KW:
        if kw in m:
            return "need_manual"
    return "retry"


def classify_response(status: int, payload=None, *, dangerous: bool = False) -> str | None:
    """分类 HTTP/格式故障。

    dangerous=True 用于 createV2/pay：响应异常时无法证明服务端未成单，
    必须安全失败而不是重放危险提交。
    """
    if int(status or 0) in TRANSIENT_HTTP_STATUS:
        return "unsafe" if dangerous else "retry"
    if not isinstance(payload, dict):
        return "unsafe" if dangerous else "retry"
    return None


# --------------------------------------------------------------------------
# 类型化下单结果
# --------------------------------------------------------------------------

class OrderSuccess:
    """一次成功下单：订单标识 + 支付入口 + 应付金额（分）。

    引擎只读这三个字段，不再关心 createV2 / pay 的返回体长什么样。
    """

    def __init__(self, order_id, pay_url: str = "", pay_money: int = 0):
        self.order_id = order_id
        self.pay_url = pay_url
        self.pay_money = pay_money

    def __eq__(self, other):
        if not isinstance(other, OrderSuccess):
            return NotImplemented
        return (self.order_id, self.pay_url, self.pay_money) == (
            other.order_id, other.pay_url, other.pay_money)

    def __repr__(self) -> str:
        return "OrderSuccess(order_id=%r, pay_url=%r, pay_money=%r)" % (
            self.order_id, self.pay_url, self.pay_money)


class OrderFailure:
    """一次失败下单：类别（见 CATEGORIES）+ 原始错误码与文案（排障用）。

    引擎只按 category 决定「继续抢还是立刻停」，code / msg 仅用于日志。
    """

    def __init__(self, category: str, code=None, msg: str = ""):
        if category not in CATEGORIES and category != "unsafe":
            # 类别拼错会让引擎把它当成可重试类一路重试到超时, 这里当场炸掉。
            raise ValueError("未知失败类别：%r（可用：%s）" % (category, ", ".join(CATEGORIES)))
        self.category = category
        self.code = code
        self.msg = str(msg or "")

    @classmethod
    def risk(cls, msg: str = "返回成功但无订单号（疑似风控拦截）", code=0) -> "OrderFailure":
        """风控类失败：errno=0 但拿不到订单号时由调用方构造。

        类别字面量只住在这一层，引擎不必再写 "risk"。
        """
        return cls("risk", code, msg)

    def __eq__(self, other):
        if not isinstance(other, OrderFailure):
            return NotImplemented
        return (self.category, self.code, self.msg) == (
            other.category, other.code, other.msg)

    def __repr__(self) -> str:
        return "OrderFailure(category=%r, code=%r, msg=%r)" % (
            self.category, self.code, self.msg)


# --------------------------------------------------------------------------
# 客户端
# --------------------------------------------------------------------------

class BiliClient:
    def __init__(
        self,
        store,
        *,
        scheme: str = "https",
        show_host: str = SHOW_HOST,
        show_port: int | None = None,
        encode: str | None = None,
        rng=None,
    ):
        """scheme / show_host / show_port 只用于把请求指向本地桩，默认值与线上一致。

        encode 是下单请求体的编码，构造期解析：显式参数 > BILI_ENCODE > 默认 json。
        rng 是 clickPosition 的随机源；测试可注入固定种子的 Random。
        """
        self.store = store
        if encode is not None and str(encode).strip():
            self.encode = str(encode).strip().lower()
        else:
            self.encode = default_encode()
        self.show = HostClient(show_host, port=show_port, pool_size=24, scheme=scheme)
        self.passport = HostClient(PASSPORT_HOST, pool_size=4)
        self.api = HostClient(API_HOST, pool_size=4)
        self.ts = TimeSync(self.show)
        self._rng = rng if rng is not None else random.Random()

    def close_all(self) -> None:
        """中断任务收尾时关闭所有空闲/在途 HTTP 连接。"""
        for host in (self.show, self.passport, self.api):
            close = getattr(host, "close_all", None)
            if callable(close):
                close()

    # ---------- 登录态 ----------
    def cookies(self) -> dict:
        return self.store.get("cookies", {}) or {}

    def cookie_header(self) -> str:
        ck = self.cookies()
        return "; ".join("%s=%s" % (k, v) for k, v in ck.items())

    def csrf(self) -> str:
        return self.cookies().get("bili_jct", "")

    def is_logged_in(self) -> bool:
        ck = self.cookies()
        return bool(ck.get("SESSDATA") and ck.get("bili_jct"))

    @staticmethod
    def parse_cookie_string(raw: str) -> dict:
        """解析候选 Cookie，不改变当前登录态。"""
        cookies = {}
        for part in str(raw or "").replace("\n", ";").split(";"):
            part = part.strip()
            if not part or "=" not in part:
                continue
            k, v = part.split("=", 1)
            k, v = k.strip(), v.strip().strip('"')
            if k:
                cookies[k] = v
        if not cookies:
            raise ValueError("没有解析到任何 Cookie，请重新复制")
        return cookies

    def set_cookie_string(self, raw: str) -> dict:
        cookies = self.parse_cookie_string(raw)
        self.store.set("cookies", cookies)
        return cookies

    def commit_login(self, cookies: dict, user: dict) -> None:
        # 凭证与账号信息必须作为一个事务写入。
        self.store.update({"cookies": cookies, "user": user})

    def logout(self) -> None:
        self.store.drop("cookies", "user")

    def session_snapshot(self) -> dict:
        state = self.store.get_many("cookies", "user")
        ck = state.get("cookies") or {}
        return {"logged_in": bool(ck.get("SESSDATA") and ck.get("bili_jct")),
                "user": state.get("user") or {}, "cookie_keys": sorted(ck)}

    def _headers(self, referer: str | None = None, extra: dict | None = None,
                 *, cookies: dict | None = None) -> dict:
        h = {
            "User-Agent": DEFAULT_UA,
            "Referer": referer or REFERER_HOME,
            "Origin": "https://show.bilibili.com",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        ck = self.cookie_header() if cookies is None else "; ".join(
            "%s=%s" % (k, v) for k, v in cookies.items())
        if ck:
            h["Cookie"] = ck
        if extra:
            h.update(extra)
        return h

    # ---------- 账号信息 ----------
    def validate_login(self, cookies: dict) -> dict:
        """仅验证候选登录态；调用成功也不保存，不影响原账号。"""
        if not cookies.get("SESSDATA") or not cookies.get("bili_jct"):
            raise BiliError(-101, "Cookie 缺少必要登录字段，请重新登录")
        try:
            resp = self.api.get("/x/web-interface/nav", headers=self._headers(
                REFERER_HOME, cookies=cookies))
            data = resp.json() or {}
        except Exception as exc:
            raise BiliError(-1, "网络异常：%s" % exc) from exc
        d = data.get("data") or {}
        if not d.get("isLogin"):
            raise BiliError(data.get("code", -101), "Cookie 无效或已过期，请重新登录")
        user = {
            "mid": d.get("mid"),
            "uname": d.get("uname"),
            "face": d.get("face"),
            "vip": (d.get("vipStatus") == 1),
            "level": (d.get("level_info") or {}).get("current_level"),
        }
        return user

    def nav(self) -> dict:
        user = self.validate_login(self.cookies())
        self.store.set("user", user)
        return user

    # ---------- 项目 / 票档 ----------
    def project_detail(self, project_id: int) -> dict:
        path = "/api/ticket/project/getV2"
        params = {"version": "134", "id": project_id, "project_id": project_id}
        try:
            resp = self.show.get(path, params=params, headers=self._headers(REFERER_DETAIL % project_id))
        except Exception as exc:
            fault = getattr(exc, "category", classify_transport_error(exc))
            raise BiliError(-1, "获取项目信息失败（%s）" % fault, category="retry") from exc
        if resp.status in TRANSIENT_HTTP_STATUS:
            raise BiliError(resp.status, "获取项目信息失败（HTTP %s）" % resp.status,
                            category="retry")
        data = resp.json()
        if not isinstance(data, dict):
            raise BiliError(-1, "获取项目信息失败（格式异常，HTTP %s）" % resp.status,
                            category="retry")
        code = data.get("errno", data.get("code", 0))
        if code not in (0, "0"):
            raise BiliError(code, str(data.get("msg") or data.get("message") or "接口返回异常"), data)
        return data.get("data") or {}

    def project_normalized(self, project_id: int) -> dict:
        norm = normalize_project(self.project_detail(project_id))
        norm["project_id"] = norm.get("project_id") or project_id
        return norm

    def find_sku(self, project: dict, sku_id) -> dict | None:
        for sku in project.get("skus", []):
            if str(sku.get("id")) == str(sku_id):
                return sku
        return None

    def stock_of(self, project_id: int, sku_id) -> tuple:
        """返回 (库存, 原始 sku)。库存拿不到时返回 None。"""
        norm = self.project_normalized(project_id)
        sku = self.find_sku(norm, sku_id)
        if sku is None:
            return None, None
        return sku.get("stock"), sku

    # ---------- 实名观演人 ----------
    def buyer_list(self, project_id: int) -> list:
        path = "/api/ticket/buyer/list"
        try:
            resp = self.show.get(
                path,
                # channel=3 + nomask=1：拿完整身份证号和手机号。
                # 不带这两个参数时接口只回打码值（4401**********1234），
                # 打码值既不能下单，也填不进联系人。
                params={"project_id": project_id, "channel": 3, "nomask": 1},
                headers=self._headers(REFERER_DETAIL % project_id),
            )
        except Exception as exc:
            fault = getattr(exc, "category", classify_transport_error(exc))
            raise BiliError(-1, "获取实名信息失败（%s）" % fault, category="retry") from exc
        if resp.status in TRANSIENT_HTTP_STATUS:
            raise BiliError(resp.status, "获取实名信息失败（HTTP %s）" % resp.status,
                            category="retry")
        data = resp.json() or {}
        if not isinstance(data, dict):
            raise BiliError(-1, "获取实名信息失败（格式异常，HTTP %s）" % resp.status,
                            category="retry")
        code = data.get("errno", data.get("code", 0))
        if code not in (0, "0"):
            raise BiliError(code, str(data.get("msg") or "获取实名信息失败"), data)
        d = data.get("data") or {}
        lst = d.get("list") or d.get("buyer_list") or []
        out = []
        for b in lst if isinstance(lst, list) else []:
            if not isinstance(b, dict):
                continue
            out.append({
                "id": b.get("id") or b.get("buyer_id"),
                "name": b.get("name") or b.get("buyer_name") or "",
                "tel": b.get("tel") or b.get("phone") or "",
                "personal_id": b.get("personal_id") or b.get("id_card") or "",
                "id_type": b.get("id_type", 0),
                "raw": b,
            })
        return out

    def resolve_buyer(self, project_id: int, buyer: dict, buyer_list=None) -> dict:
        """把用户填的实名信息匹配成下单用的 buyer_info。

        `buyer_list` 可由调用方传入，批量解析时只查一次观演人接口；不传则
        保持旧调用兼容，由本函数自己查。查询失败（如 -101 登录失效）不再
        吞成空列表，交给上层按接口错误处理。
        """
        name = str(buyer.get("name") or "").strip()
        tel = str(buyer.get("tel") or "").strip()
        pid = str(buyer.get("personal_id") or "").strip().upper()
        id_type = _int(buyer.get("id_type", 0))
        info = {"name": name, "tel": tel, "personal_id": pid, "id_type": id_type, "id": 0}

        lst = self.buyer_list(project_id) if buyer_list is None else buyer_list

        # 只给了观演人 id（roster 里存的就是 id）：从 nomask 列表补全姓名/手机号/证件号
        if buyer.get("id"):
            info["id"] = _int(buyer["id"])
            for b in lst:
                if _int(b.get("id")) == info["id"]:
                    info["name"] = name or b.get("name", "")
                    info["tel"] = tel or b.get("tel", "")
                    info["personal_id"] = pid or str(b.get("personal_id") or "")
                    return info
            return info

        for b in lst:
            if pid and _id_match(pid, str(b.get("personal_id") or "")):
                info["id"] = _int(b.get("id"))
                info["name"] = name or b.get("name", "")
                info["tel"] = tel or b.get("tel", "")
                info["personal_id"] = str(b.get("personal_id") or pid)
                return info
        for b in lst:
            if name and b.get("name") == name:
                info["id"] = _int(b.get("id"))
                info["tel"] = tel or b.get("tel", "")
                info["personal_id"] = str(b.get("personal_id") or pid)
                return info
        return info

    def resolve_buyers(self, project_id: int, buyers: list) -> list:
        """逐个匹配任务观演人；列表只查一次，缺 id/证件才报错。"""
        items = list(buyers or [])
        if not items:
            return []
        lst = self.buyer_list(project_id)
        out = []
        for i, b in enumerate(items, 1):
            info = self.resolve_buyer(project_id, b or {}, lst)
            if not info.get("personal_id") and not info.get("id"):
                raise BiliError(-1, "第 %d 位观演人实名信息不完整：需要身份证号（或从账号同步观演人）" % i)
            out.append(info)
        return out

    # ---------- 下单 ----------
    def _order_post(self, path: str, body: dict, project_id, extra_params: dict | None = None):
        """按实例的请求编码选择 form/JSON 提交；form 模式下补 csrf。"""
        params = {"project_id": project_id}
        if extra_params:
            params.update(extra_params)
        if self.encode in ("json", "jsonobj"):
            return self.show.post(path, params=params, body=body,
                                  headers=self._headers(REFERER_DETAIL % project_id))
        payload = dict(body)
        ck = self.csrf()
        if ck:
            payload["csrf"] = ck
        return self.show.post(path, params=params, body=payload,
                              headers=self._headers(REFERER_DETAIL % project_id),
                              form=True)

    def _ts_ms(self) -> int:
        """时间戳用校准后的服务器时间，避免本机钟差把请求打早/打晚。"""
        try:
            return int(self.ts.server_now() * 1000)
        except Exception:
            return now_ms()

    def _click_position(self, now_ms_value: int) -> dict:
        """模拟浏览器里的「点按」事件：坐标在合理屏幕范围内随机，避免写死。"""
        origin = now_ms_value - 8000
        x = self._rng.randint(CLICK_X_MIN, CLICK_X_MAX)
        y = self._rng.randint(CLICK_Y_MIN, CLICK_Y_MAX)
        return {"x": x, "y": y, "origin": origin, "now": now_ms_value}

    def prepare(self, project_id: int, screen_id: int, sku_id: int, count: int = 1,
                order_type: int = 1, extra: dict | None = None) -> dict:
        body = {
            "project_id": _int(project_id),
            "screen_id": _int(screen_id),
            "sku_id": _int(sku_id),
            "count": _int(count, 1),
            "order_type": _int(order_type, 1),
            "timestamp": self._ts_ms(),
        }
        if extra:
            body.update(extra)
        try:
            resp = self._order_post("/api/ticket/order/prepare", body, project_id)
        except Exception as exc:
            raise BiliError(-1, "prepare 网络异常：%s" % exc) from exc
        if resp.status in TRANSIENT_HTTP_STATUS:
            raise BiliError(resp.status, "prepare HTTP %s" % resp.status, category="retry")
        data = resp.json()
        if not isinstance(data, dict):
            raise BiliError(-1, "prepare 返回非 JSON（HTTP %s）：%s" % (resp.status, resp.text()[:120]))
        code = data.get("errno", data.get("code", 0))
        if code not in (0, "0"):
            raise BiliError(code, str(data.get("msg") or "prepare 失败"), data)
        return data.get("data") or {}

    def create_order(self, project_id: int, screen_id: int, sku_id: int, count: int,
                     price: int, buyer_info: list, deliver_info: dict, token: str,
                     order_type: int = 1, again: int = 1, extra: dict | None = None) -> dict:
        first = (buyer_info or [{}])[0] if isinstance(buyer_info, list) else {}
        now = self._ts_ms()
        body = {
            "project_id": _int(project_id),
            "screen_id": _int(screen_id),
            "sku_id": _int(sku_id),
            "count": _int(count, 1),
            "pay_money": _int(price) * _int(count, 1),
            "order_type": _int(order_type, 1),
            "again": _int(again, 1),
            "token": token,
            # 服务端要求提交时间略晚于 now（浏览器点按时刻），提前会被风控盯上。
            "timestamp": now + 5000,
            # 新下单链路的风控字段：缺 newRisk / requestSource / clickPosition
            # 时会直接回 209001「本项目需要联系人信息」，与联系人本身无关。
            "deviceId": "",
            "newRisk": "true",
            "requestSource": "neul-next",
            "clickPosition": self._click_position(now),
            # 联系人（姓名/手机号）同时放在顶层 buyer / tel，
            # 电子票也走这两个字段校验；顶层 tel 必须优先用联系人手机号，
            # 否则第一位观演人没手机号时会被拒「本项目需要联系人信息」。
            "buyer": str(first.get("id") or ""),
            "tel": str(deliver_info.get("tel") or first.get("tel") or ""),
        }
        if extra:
            body.update(extra)
        # buyer_info / deliver_info 在 JSON 体里也必须序列化成字符串：
        # 传对象会被网关判成绑定错误（80110374 service error）。
        body["buyer_info"] = json.dumps(buyer_info, ensure_ascii=False, separators=(",", ":"))
        body["deliver_info"] = json.dumps(deliver_info, ensure_ascii=False, separators=(",", ":"))
        if self.encode == "jsonobj":
            # 仅用于排查：老 jsonobj 模式把这两个字段还原成对象。
            body["buyer_info"] = buyer_info
            body["deliver_info"] = deliver_info
        try:
            resp = self._order_post(
                "/api/ticket/order/createV2", body, project_id,
                {"screen_id": screen_id, "sku_id": sku_id},
            )
        except Exception as exc:
            fault = getattr(exc, "category", classify_transport_error(exc))
            # createV2 是危险提交：连接在途时无法知道服务端是否已创建订单。
            raise BiliError(-1, "createV2 %s，已安全停止（不得重试）" % fault,
                            category="unsafe") from exc
        data = resp.json()
        if not isinstance(data, dict):
            raise BiliError(-1, "createV2 返回格式异常（HTTP %s），已安全停止" % resp.status,
                            category="unsafe")
        if resp.status in TRANSIENT_HTTP_STATUS:
            raise BiliError(resp.status, "createV2 HTTP %s，已安全停止（不得重试）" % resp.status,
                            category="unsafe")
        return data

    def pay(self, project_id: int, order_id, pay_money: int, order_type: int = 1) -> dict:
        body = {
            "orderId": order_id,
            "project_id": _int(project_id),
            "pay_money": _int(pay_money),
            "order_type": _int(order_type, 1),
            "timestamp": self._ts_ms(),
        }
        ck = self.csrf()
        if ck:
            body["csrf"] = ck
        try:
            resp = self._order_post("/api/ticket/order/pay", body, project_id)
        except Exception as exc:
            raise BiliError(-1, "支付参数获取失败：%s" % exc) from exc
        return resp.json() or {}

    # ---------- 面向引擎的下单入口 ----------
    def prepare_submission(self, buyers, deliver_cfg: dict | None) -> tuple[list, dict]:
        """预计算一次重试轮次内不变的下单字段。

        ``prepare`` token 仍按原语义每次请求获取；这里只缓存观演人和联系人
        的归一化结果，避免每次重试重复构造/校验同一份数据。返回值只包含
        下单协议内部使用的对象，不改变公开配置或请求字段。
        """
        buyer_info = build_buyer_info(buyers)
        deliver_info = build_deliver_info(
            deliver_cfg or {}, buyer_info[0] if buyer_info else {})
        return buyer_info, deliver_info

    def submit_order(self, project_id: int, screen_id: int, sku_id: int, count: int,
                     price: int, buyers, deliver_cfg: dict | None, token: str | None = None,
                     extra: dict | None = None, *, _prepared=None):
        """组合 prepare → createV2 → pay，把协议细节全部留在这一层。

        buyers 是任务观演人（resolve_buyers 的结果），deliver_cfg 是任务的
        收货/联系人配置；token 为空时内部先 prepare 取 token。
        返回 OrderSuccess / OrderFailure，不向调用方抛协议异常。
        """
        count = _int(count, 1)
        try:
            if _prepared is None:
                buyer_info, deliver_info = self.prepare_submission(buyers, deliver_cfg)
            else:
                # 仅供引擎的内部快路径；不接受外部配置覆盖，保持协议字段来源一致。
                buyer_info, deliver_info = _prepared
            if not token:
                prep = self.prepare(project_id, screen_id, sku_id, count, extra=extra)
                token = str(prep.get("token") or prep.get("prepare_token") or "").strip()
                if not token:
                    # prepare 成功但没 token：继续 createV2 只会撞风控/缺参，
                    # 按可重试失败返回，绝不多发一次下单请求。
                    return OrderFailure("retry", -1, "prepare 未返回 token")
            res = self.create_order(
                project_id, screen_id, sku_id, count, price,
                buyer_info, deliver_info, token, extra=extra,
            )
        except BiliError as exc:
            return OrderFailure(exc.category, exc.code, exc.msg)
        except ValueError as exc:
            # 联系人缺失 / 打码 / 不是 11 位手机号：属于观演人与联系人配置问题，
            # 换多少次重试都过不了，按 buyer 类别让引擎立刻停。
            return OrderFailure("buyer", -1, str(exc))
        except Exception as exc:  # noqa: BLE001 - 网络层任何异常都只是「这次没成」
            return OrderFailure("retry", -1, "下单请求异常：%s" % exc)

        if not isinstance(res, dict):
            return OrderFailure("retry", -1, "下单返回非 JSON")
        code = res.get("errno", res.get("code"))
        msg = str(res.get("msg") or res.get("message") or "")
        if code not in (0, "0"):
            return OrderFailure(classify_error(code, msg), code, msg)

        data = res.get("data") if isinstance(res.get("data"), dict) else {}
        order_id = (data.get("order_id") or data.get("orderId")
                    or data.get("order_no") or data.get("orderid"))
        if not order_id:
            # errno=0 但拿不到订单号：多半是风控静默拦截，不能当成功。
            return OrderFailure.risk(code=code)

        pay_money = _int(data.get("pay_money") or _int(price) * count)
        pay_url = order_pay_url(order_id)
        try:
            pd = (self.pay(project_id, order_id, pay_money) or {}).get("data") or {}
            if isinstance(pd, dict):
                url = pd.get("pay_url") or pd.get("code_url") or pd.get("url")
                if url:
                    pay_url = url
        except Exception:
            # 支付参数拿不到不影响「已经成单」这个事实，退回订单详情页链接。
            pass
        return OrderSuccess(order_id, safe_pay_url(order_id, pay_url), pay_money)


def resolve_contact(deliver_cfg: dict | None, buyers) -> dict:
    """联系人回落与校验的唯一实现。

    收货人（addr_name / addr_tel）优先，空则回落第一位观演人；打码手机号与
    非 11 位手机号在这里统一抛 ValueError。联系人属于协议约束（deliver_info 的
    name / tel 必填，顶层 buyer / tel 也用它），所以判定只能有一处；调用方
    （引擎 / submit_order）只负责决定怎么把这个错报出去。
    """
    cfg = deliver_cfg or {}
    first = {}
    for b in buyers or []:
        if isinstance(b, dict):
            first = b
            break
    name = str(cfg.get("addr_name") or "").strip() or str(first.get("name") or "").strip()
    tel = str(cfg.get("addr_tel") or "").strip() or str(first.get("tel") or "").strip()
    tel = tel.replace("-", "").replace(" ", "")
    if not name:
        raise ValueError("下单需要联系人信息：请填写联系人姓名（电子票也要）")
    if "*" in tel:
        raise ValueError("联系人手机号是打码的（%s），请在「联系人手机号」填真实号码" % tel)
    if not re.fullmatch(r"1\d{10}", tel):
        raise ValueError("联系人手机号格式不对：%s（需要 11 位手机号）" % (mask_phone(tel) or "空"))
    return {"name": name, "tel": tel}


def build_deliver_info(cfg: dict, buyer: dict) -> dict:
    """createV2 的 deliver_info：联系人取自 resolve_contact，地址只在邮寄时带上。"""
    cfg = cfg or {}
    contact = resolve_contact(cfg, [buyer or {}])
    mode = str(cfg.get("deliver") or "electronic")
    if mode == "express":
        return {
            "name": contact["name"],
            "tel": contact["tel"],
            "addr_id": _int(cfg.get("addr_id", 0)),
            "addr": cfg.get("addr", ""),
            "addr_detail": cfg.get("addr_detail", ""),
        }
    # 电子票也要联系人：B 站按项目要求 deliver_info.name / tel 必填，
    # 空串会被拒（"本项目需要联系人信息，请填写姓名及手机号"）。
    return {"name": contact["name"], "tel": contact["tel"],
            "addr_id": 0, "addr": "", "addr_detail": ""}


MAX_BUYERS = 6


def build_buyer_info(buyers) -> list:
    """任务观演人 → createV2 的 buyer_info 数组（每人 1 张，整单原子）。

    兼容单个 dict：只有一位观演人时直接传 dict 也可以。
    """
    if isinstance(buyers, dict):
        buyers = [buyers]
    return [{
        "id": _int(b.get("id", 0)),
        "name": b.get("name", ""),
        "tel": b.get("tel", ""),
        "personal_id": b.get("personal_id", ""),
        "id_type": _int(b.get("id_type", 0)),
    } for b in buyers if isinstance(b, dict)]


def normalize_task_buyers(buyers, legacy_buyer=None, max_n: int = MAX_BUYERS) -> list:
    """任务观演人归一化（全仓库唯一实现）。

    规则：单个 dict 包成 list；剔除非 dict 与空 dict；一个都没有时回落老字段
    legacy_buyer；按 id 去重，再按 personal_id 去重（同一人不同 id 也只留一次）；
    保持用户勾选顺序；每人 1 张，所以人数上限 max_n 在去重后判定。

    id 为 0 / "" / None 视为「没有 id」（resolve_buyers 给未匹配上的观演人就是
    id=0），不能拿它去重，否则多个未匹配的观演人会被折叠成一个。

    返回值里的元素就是入参里的那些 dict 本身（不拷贝）：调用方拿到的是一份新的
    list，元素仍是原对象，改元素也就是改配置里的那一份。
    """
    if isinstance(buyers, dict):
        buyers = [buyers]
    items = ([b for b in buyers if isinstance(b, dict) and b]
             if isinstance(buyers, (list, tuple)) else [])
    if not items and isinstance(legacy_buyer, dict) and legacy_buyer:
        items = [legacy_buyer]

    out = []
    seen_ids = set()
    seen_pids = set()
    for b in items:
        bid = b.get("id")
        key = str(bid).strip() if bid not in (None, "", 0, "0") else ""
        pid = str(b.get("personal_id") or "").strip().upper()
        if (key and key in seen_ids) or (pid and pid in seen_pids):
            continue
        if key:
            seen_ids.add(key)
        if pid:
            seen_pids.add(pid)
        out.append(b)

    if not out:
        raise ValueError("请至少选择一位观演人（从账号同步实名后勾选）")
    if len(out) > max_n:
        raise ValueError("单订单最多 %d 位观演人" % max_n)
    return out


def order_pay_url(order_id) -> str:
    return "https://show.bilibili.com/platform/orderDetail.html?orderId=%s" % quote(str(order_id))


def safe_pay_url(order_id, candidate) -> str:
    """只接受 https + bilibili.com 子域的支付链接；其余回落到订单详情页。

    支付参数接口返回的 URL 会被放进前端 href。HTML 转义挡不住
    `javascript:`/`data:` 这类 scheme，所以必须在进入 OrderSuccess 前
    按 host 白名单收口；回落订单页不影响用户继续支付。
    """
    fallback = order_pay_url(order_id)
    try:
        parsed = urlparse(str(candidate or "").strip())
        if parsed.scheme != "https":
            return fallback
        host = (parsed.hostname or "").lower()
    except (TypeError, ValueError):
        return fallback
    if host == "bilibili.com" or host.endswith(".bilibili.com"):
        return str(candidate)
    return fallback
