"""常量定义。"""
from __future__ import annotations

import json
from typing import Any

DOMAIN = "chuanglvjia"

API_BASE = "https://air.chuanglvjia.cn"

DOCUMENTATION_URL = "https://github.com/shinnaluo/ha-chuanglvjia"

CONF_OPEN_ID = "open_id"
CONF_PHONE = "phone"
CONF_BIND_NAME = "bind_name"
CONF_TOKEN = "token"

OPT_SCAN_INTERVAL = "scan_interval"

DEFAULT_BIND_NAME = "微信用户"
DEFAULT_SCAN_INTERVAL = 60
MIN_SCAN_INTERVAL = 15

# 下发指令后，等待设备把新状态写回云端的时间（秒）。
COMMAND_SETTLE_DELAY = 1.5

# 一轮轮询里最多同时发几个请求。并发能明显缩短多设备场景的整轮耗时
# （原来一台设备两次请求串行，三台就要六次），但也别一次全打出去——
# 厂商接口对突发请求敏感，这个数值是「够快」和「别惹风控」之间的折中。
MAX_CONCURRENT_REQUESTS = 4

# 离线设备每 N 轮才真查一次详情。设备离线是低频状态，每轮都拉等于白烧请求；
# 代价是设备上线最多延迟这么久才被发现（第 1 轮仍然必查）。
OFFLINE_POLL_EVERY = 5

# 家庭 / 设备列表缓存时长（秒）。设备增减是低频事件，没必要每轮轮询都重拉，
# 既省请求，也能降低触发厂商风控的概率。
DEVICE_LIST_TTL = 900

# 设备连续几轮「刷新过的设备列表」里都不在，才认为它已从账号移除。
# 云端偶尔会返回空列表 / 少一台（Hubitat 那边有整批设备被误删的先例），
# 宁可晚几轮提示，也不要因为一次抖动给用户弹一条「设备没了」。
STALE_DEVICE_ROUNDS = 3

# 位置列表（id → 名称）缓存时长。位置是账号级字典，几乎不变；
# 拉取失败时保留旧缓存并在下一轮重试，不再像以前那样"启动时拉一次，失败就一直空"。
PLACES_TTL = 3600

# ── 云端 WebSocket 推送（协议逆向自官方小程序，见 README「实时推送」）──
# 小程序用 wss://air.chuanglvjia.cn/ae_ins/hchoWebSocket 订阅甲醛数据：
# 连上后发 {"keys": ["设备码", ...]}，之后每 120 秒发一个字面量 "1" 当应用层心跳，
# 服务端按 {"id": 设备码, "object": {...}, "subType": 2, "type": 1} 下行，约 3 秒一帧。
# 注意：这是小程序自己的长连接，不是公开文档接口，厂商随时可能改，所以要留轮询兜底。
PUSH_URL = "wss://air.chuanglvjia.cn/ae_ins/hchoWebSocket"
PUSH_HEARTBEAT_INTERVAL = 120
PUSH_SUBTYPE_DATA = 2
# 断线重连：2 秒起、翻倍退避到 60 秒，连上即归零
PUSH_RECONNECT_MIN = 2
PUSH_RECONNECT_MAX = 60
OPT_PUSH_ENABLED = "push_enabled"
DEFAULT_PUSH_ENABLED = True

# 巴法云兼容：巴法云只识别 temperature/humidity/illuminance/pm25/co2 五类，
# 甲醛不在其中。以前是把甲醛实体本身的 device_class 改成 pm25 —— 语义是假的，
# 长时统计、语音查询、能量面板全按 PM2.5 解释它。现在改成**另建一个**兼容实体
# （device_class=pm25，名字写明「兼容」），原始甲醛实体只报真实值、不声明类别。
OPT_BEMFA_COMPAT = "bemfa_compat"
DEFAULT_BEMFA_COMPAT = True

# 工作模式（2026-10-17 定向抓包实测）：
#   智能 = workMode 0 + workModeStatus 0
#   强效 = workMode 2 + time(档位编码) + workModeStatus 3
#   母婴 = workMode 4 + workModeStatus 1
# 强效档位编码在 time 字段（协议值，非界面剩余时长；界面恒显示30分钟）：
#   1档=15 / 2档=30 / 4档=120 实测；3档=60 为推测。
STRONG_WORK_MODE = 2

WORK_MODES: dict[int, str] = {
    0: "智能",
    2: "强效",
    4: "母婴",
}

STRONG_GEAR_MINUTES: dict[int, int] = {
    1: 15,
    2: 30,
    3: 60,  # 推测，未实测
    4: 120,
}

# 切换非强效模式时的完整报文（与小程序一致）
MODE_SEND_PAYLOADS: dict[int, dict[str, int]] = {
    0: {"workMode": 0, "workModeStatus": 0},
    4: {"workMode": 4, "workModeStatus": 1},
}

# 关机复位报文（与小程序一致，workMode:4 为小程序固定附带值）
POWER_OFF_PAYLOAD: dict[str, int] = {
    "openStatus": 0,
    "workModeStatus": 0,
    "workMode": 4,
    "childrenLockStatus": 0,
    "time": 0,
}

# climate 实体（给巴法云 / 米家 / 小爱用）的模式映射：workMode → HA HVACMode。
#
# HA 的 hvac_mode 只能取 HVACMode 枚举里的值，前端显示的是官方翻译（自动 / 仅送风…），
# 自定义中文名会在 state 转换时被直接拒掉。所以这里只认两个语义对得上的：
#   智能 → auto（自动）、强效 → fan_only（仅送风）
# 设备没有「除湿」这项功能，以前把母婴硬塞成 dry，界面上会多出个不存在的除湿模式。
# 母婴(4) 和睡眠一起放进 climate 的 preset —— preset 接受任意字符串，能显示中文。
CLIMATE_MODE_MAP: dict[int, str] = {
    0: "auto",
    2: "fan_only",
    4: "auto",  # 母婴：模式位跟着智能走，具体由预设区分
}

# hvac_mode → workMode 的反向映射。母婴(4) 故意不在表里：它只能从预设切进去。
HVAC_TO_WORK_MODE: dict[str, int] = {
    "auto": 0,
    "fan_only": STRONG_WORK_MODE,
}

BABY_WORK_MODE = 4
# 预设名：sleep 用 HA 内置常量，前端翻成「睡眠」；母婴用中文原样显示。
CLIMATE_PRESET_BABY = "母婴"

# ── 预设（fan 的主表达）──
# HA 官方口径：空气净化器就该是 fan 实体，具名模式放 preset，
# 手动调档放 percentage。设备四种模式正好一一对应：
#   智能 = workMode 0 / 母婴 = workMode 4 / 强效 = workMode 2（带 1–4 档）/ 睡眠 = sleepMode 1
PRESET_SMART = "智能"
PRESET_STRONG = "强效"
PRESET_BABY = "母婴"
PRESET_SLEEP = "睡眠"

# 顺序即前端下拉顺序：智能（默认）→ 母婴 → 睡眠 → 强效
FAN_PRESETS: list[str] = [PRESET_SMART, PRESET_BABY, PRESET_SLEEP, PRESET_STRONG]

# 预设 → workMode。睡眠不在表里：它写的是设备顶层 sleepMode 字段。
PRESET_TO_WORK_MODE: dict[str, int] = {
    PRESET_SMART: 0,
    PRESET_BABY: BABY_WORK_MODE,
    PRESET_STRONG: STRONG_WORK_MODE,
}


def preset_from_state(work_mode, sleep_mode, open_status) -> str | None:
    """上报状态 → 预设名；关机返回 None。

    关机报文会把 workMode 固定写成 4、sleepMode 也不清零，
    只看模式位会把「已关机」读成「母婴」或「睡眠」，状态自相矛盾。
    """
    if as_bool(open_status) is not True:
        return None
    if as_bool(sleep_mode):
        return PRESET_SLEEP
    return {
        0: PRESET_SMART,
        STRONG_WORK_MODE: PRESET_STRONG,
        BABY_WORK_MODE: PRESET_BABY,
    }.get(as_int(work_mode))


def parse_device_time(raw) -> int | None:
    """云端 deviceConfig.time 为 HH:MM 四位字符串（"0030"→30）或分钟数。"""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text == "0":
        return 0
    if text.isdigit() and len(text) == 4:
        return int(text[:2]) * 60 + int(text[2:])
    try:
        return int(float(text))
    except ValueError:
        return None


def minutes_to_gear(minutes: int | None) -> int | None:
    if minutes is None:
        return None
    for gear, mins in STRONG_GEAR_MINUTES.items():
        if mins == minutes:
            return gear
    return None


# 设备只有 1–4 档，但小爱空调协议的风速是 1–5（0 表示自动）。
# 超出上限的档位向上夹到最高档，而不是直接丢掉：用户说「风速五档」时
# 宁可跑在 4 档，也不要出现「小爱应了、设备没动」这种最难查的状态。
MAX_STRONG_GEAR = max(STRONG_GEAR_MINUTES)


def gear_from_fan_mode(value) -> int | None:
    """把「2档」/ "2" / "风速5档" 解析成档位；认不出来返回 None。

    放在 const 里是为了能单测：climate.py 会 import homeassistant，
    整个模块在纯 pytest 环境里导不进来；真正需要覆盖的边界却正好是
    这个字符串解析，所以它是纯函数、独立于实体模块存在。
    """
    if value is None:
        return None
    digits = "".join(ch for ch in str(value) if ch.isdigit())
    if not digits:
        return None
    gear = int(digits)
    if gear <= 0:
        return None
    return min(gear, MAX_STRONG_GEAR)


def gear_from_percentage(percentage) -> int | None:
    """风扇 0–100 百分比 → 1–4 档；0/None 表示关，返回 None。

    HA 只认百分比，设备只认 1–4 档，换算必须是一处实现、可单测，
    否则 fan / climate / number 三个入口迟早各写一套、各差一档。
    """
    number = as_int(percentage)
    if number is None or number <= 0:
        return None
    return max(1, min(MAX_STRONG_GEAR, int(round(number / 25))))


def percentage_from_gear(gear) -> int | None:
    """1–4 档 → 25/50/75/100%；档位未知返回 None（风扇显示「不适用」）。"""
    value = as_int(gear)
    if value not in STRONG_GEAR_MINUTES:
        return None
    return value * 25


def device_capabilities(device: dict[str, Any]) -> frozenset[str]:
    """从一次设备快照里看出这台机型支持哪些**可选**能力。

    只用来决定可选实体（甲醛超标、设备位置、多参数传感器）建不建；
    电源 / 风扇 / 温控器这类核心实体永远建——拿不准就不建，会让老用户
    的实体凭空消失，比多一个 unknown 实体糟糕得多。
    """
    status = device.get("deviceStatus") or {}
    config = device.get("deviceConfig") or {}
    caps: set[str] = set()
    if "workMode" in config:
        caps.add("work_mode")
    if "time" in config:
        caps.add("strong")
    if "sleepMode" in device:
        caps.add("sleep")
    if "childrenLockStatus" in status:
        caps.add("child_lock")
    if "placeId" in device:
        caps.add("place")
    if "exceed" in device:
        caps.add("exceed")
    return frozenset(caps)


ATTR_FAN_STATUS = "fan_status"
ATTR_WORK_STATUS = "work_status"
ATTR_WORK_MODE_STATUS = "work_mode_status"
ATTR_FIRMWARE = "firmware_version"
ATTR_HARDWARE = "hardware_version"
ATTR_WORK_DURATION = "work_duration_min"
ATTR_UPDATE_TIME = "cloud_update_time"
ATTR_WIFI_NAME = "wifi_name"
ATTR_PLACE = "place"


def as_int(value) -> int | None:
    """云端同一字段有时是数字、有时是字符串，统一转 int；转不了返回 None。

    之前每个实体都写一段 try/except int()，散在 6 个文件里，
    且 `== 1` 这种硬比较在云端改返回字符串时会静默失配（开关恒显示关）。
    """
    if isinstance(value, bool):
        return int(value)
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def as_bool(value) -> bool | None:
    """0/1、true/false、on/off 都认；无法判定时返回 None（实体显示 unknown）。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    number = as_int(value)
    if number is not None:
        return number != 0
    text = str(value).strip().lower()
    if text in {"true", "on", "yes", "online"}:
        return True
    if text in {"false", "off", "no", "offline", ""}:
        return False
    return None


def strong_payload(minutes: int) -> dict[str, int]:
    """强效模式报文：workMode 2 + 档位编码 + workModeStatus 3。"""
    return {"workMode": STRONG_WORK_MODE, "time": minutes, "workModeStatus": 3}


# 环境数据（environmentalData/view）里除甲醛之外的字段。
#
# 同一套云端接口服务多种机型，只有多参数机型才会返回这些键，单参数除醛仪
# 往往整段缺失或恒为 0。所以实体不预先声明，而是「云端真的给了值才建」：
# 单参数设备上不会多出空实体，多参数机型装同一个集成就能自动多出传感器。
#
# range 是合理区间，兼两个作用：0（= 未检测）不建实体；量纲明显不对
# （例如温度被写成 250）也不建，宁可不显示也不要展示一个错数量级。
ENV_SENSOR_SPECS: dict[str, dict[str, Any]] = {
    "pm25": {
        "name": "PM2.5",
        # 单位这里只存 token，由 sensor.py 映射成 homeassistant.const 里的常量，
        # 避免手写 "µg/m³" 时用错 micro sign / 希腊字母 μ 导致单位校验不认。
        "unit": "ugm3",
        "device_class": "pm25",
        "range": (1, 2000),
    },
    "tvoc": {
        "name": "TVOC",
        # 云端没标注 TVOC 的量纲（µg/m³ 与 mg/m³ 在同类设备上都常见），
        # 声明错的单位比不声明更糟，这里只显示原始数值。
        # 下限取 0.001：既排除 0（未检测），也容纳 mg/m³ 口径的 0.0x 读数。
        "unit": None,
        "device_class": None,
        "range": (0.001, 50000),
    },
    "co2": {
        "name": "二氧化碳",
        "unit": "ppm",
        "device_class": "carbon_dioxide",
        "range": (300, 20000),
    },
}


def as_float(value) -> float | None:
    """转 float；转不了返回 None（布尔值按无效处理，避免 True 变成 1.0）。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def has_env_value(spec: dict[str, Any], raw) -> bool:
    """云端该字段存在、能转成数字、且落在合理区间内。"""
    number = as_float(raw)
    if number is None:
        return False
    low, high = spec["range"]
    return low <= number <= high


def parse_places(places) -> dict[str, str]:
    """云端位置列表 → {id: 名称}。缺 id 或名称的条目直接丢弃，
    否则选择器的选项里会出现空字符串 / None，前端下拉会错位。"""
    return {
        str(item.get("id")): str(item.get("name"))
        for item in places or []
        if isinstance(item, dict) and item.get("id") and item.get("name")
    }


def fallback_device_view(dev: dict[str, Any], previous: dict[str, Any]) -> dict[str, Any]:
    """详情接口失败时，用设备列表里已有的字段顶上。

    环境数据不在 device/list 里，只能沿用上一轮的，否则甲醛会掉回 unknown。
    必须返回副本：device/list 的结果缓存 15 分钟，原地写会污染缓存。
    """
    view = dict(dev)
    view["envView"] = previous.get("envView")
    return view


def keep_env_when_offline(
    view: dict[str, Any], previous: dict[str, Any]
) -> dict[str, Any]:
    """设备离线时云端返回的必然是旧值，这次环境请求就是白跑的，直接沿用上次。"""
    view["envView"] = view.get("envView") or previous.get("envView")
    return view


def should_query_offline_device(round_no: int) -> bool:
    """离线设备这一轮是否需要真去查。

    第 1 轮必查（要确认状态、也要拿到设备基本字段），之后每
    OFFLINE_POLL_EVERY 轮查一次，中间直接沿用上一轮快照。
    """
    return round_no % OFFLINE_POLL_EVERY == 1


def parse_push_payload(text: Any) -> tuple[str, dict[str, Any]] | None:
    """解析一帧下行推送，返回 (设备码, 数据)；不是数据帧或解析失败返回 None。

    小程序侧只有 subType==2 是数据帧（1 是模式/灯效变更，3 是离线），
    其余帧一律忽略，免得把控制字段当环境数据写进实体。
    """
    if not isinstance(text, str) or not text:
        return None
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if as_int(payload.get("subType")) != PUSH_SUBTYPE_DATA:
        return None
    code = payload.get("id")
    data = payload.get("object")
    if not code or not isinstance(data, dict):
        return None
    return str(code), data

