"""常量定义。"""
from __future__ import annotations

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

# 家庭 / 设备列表缓存时长（秒）。设备增减是低频事件，没必要每轮轮询都重拉，
# 既省请求，也能降低触发厂商风控的概率。
DEVICE_LIST_TTL = 900

# 巴法云兼容：把甲醛传感器 device_class 伪装为 pm25（巴法云仅识别
# temperature/humidity/illuminance/pm25/co2 五类）。关闭则不声明 device_class，
# 因为 "hcho" 并非合法的 SensorDeviceClass，声明了 HA 会记 unknown device class 告警。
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
