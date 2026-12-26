"""const.py 里纯函数的单元测试（不依赖 homeassistant，可在 CI 里直接跑）。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "chuanglvjia"))

from const import (  # noqa: E402
    BABY_WORK_MODE,
    CLIMATE_MODE_MAP,
    CLIMATE_PRESET_BABY,
    ENV_SENSOR_SPECS,
    FAN_PRESETS,
    HVAC_TO_WORK_MODE,
    MODE_SEND_PAYLOADS,
    OFFLINE_POLL_EVERY,
    POWER_OFF_PAYLOAD,
    PRESET_BABY,
    PRESET_SLEEP,
    PRESET_SMART,
    PRESET_STRONG,
    PRESET_TO_WORK_MODE,
    STRONG_GEAR_MINUTES,
    STRONG_WORK_MODE,
    WORK_MODES,
    as_bool,
    as_float,
    as_int,
    device_capabilities,
    fallback_device_view,
    gear_from_fan_mode,
    gear_from_percentage,
    has_env_value,
    keep_env_when_offline,
    percentage_from_gear,
    preset_from_state,
    should_query_offline_device,
    minutes_to_gear,
    parse_device_time,
    parse_places,
    parse_push_payload,
    strong_payload,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        ("", 0),
        ("0", 0),
        (0, 0),
        ("0030", 30),  # HH:MM 四位字符串
        ("0130", 90),
        ("1200", 720),
        (30, 30),
        ("30", 30),
        ("1.5", 1),
        ("abc", None),
    ],
)
def test_parse_device_time(raw, expected):
    assert parse_device_time(raw) == expected


@pytest.mark.parametrize(
    ("minutes", "gear"),
    [(15, 1), (30, 2), (60, 3), (120, 4), (0, None), (7, None), (None, None), ("30", None)],
)
def test_minutes_to_gear(minutes, gear):
    # 字符串分钟数不认：上游 time 字段应先经 parse_device_time 转 int
    assert minutes_to_gear(minutes) == gear


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1, 1),
        ("1", 1),
        ("0030", 30),
        (1.9, 1),
        ("1.9", 1),
        (True, 1),
        (False, 0),
        (None, None),
        ("", None),
        ("abc", None),
    ],
)
def test_as_int(value, expected):
    assert as_int(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1, True),
        (0, False),
        (2, True),
        ("1", True),
        ("0", False),
        ("true", True),
        ("false", False),
        ("ON", True),
        ("off", False),
        ("online", True),
        ("offline", False),
        (True, True),
        (False, False),
        ("", False),  # 云端空串按关处理，不该落到 unknown
        (None, None),
        ("maybe", None),
    ],
)
def test_as_bool(value, expected):
    assert as_bool(value) is expected


def test_strong_payload():
    assert strong_payload(30) == {"workMode": STRONG_WORK_MODE, "time": 30, "workModeStatus": 3}


def test_strong_payload_returns_fresh_dict():
    """调用方会往里塞 openStatus，不能污染常量。"""
    first = strong_payload(15)
    first["openStatus"] = 1
    assert "openStatus" not in strong_payload(15)


def test_every_mode_has_payload():
    """非强效模式必须备好固定报文，否则切换时会 KeyError。"""
    for mode in WORK_MODES:
        if mode == STRONG_WORK_MODE:
            continue
        assert MODE_SEND_PAYLOADS[mode]["workMode"] == mode


def test_power_off_resets_state():
    assert POWER_OFF_PAYLOAD["openStatus"] == 0
    assert POWER_OFF_PAYLOAD["workModeStatus"] == 0


def test_gear_minutes_cover_all_gears():
    assert sorted(STRONG_GEAR_MINUTES) == [1, 2, 3, 4]
    assert all(m > 0 for m in STRONG_GEAR_MINUTES.values())


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (35, 35.0),
        (35.5, 35.5),
        ("35", 35.0),
        ("35.5", 35.5),
        (None, None),
        ("", None),
        ("abc", None),
        (True, None),
        (False, None),
    ],
)
def test_as_float(value, expected):
    assert as_float(value) == expected


@pytest.mark.parametrize(
    ("key", "raw", "expected"),
    [
        ("pm25", 35, True),
        ("pm25", "35", True),
        ("pm25", 0, False),  # 0 = 未检测，不该建实体
        ("pm25", None, False),
        ("pm25", 5000, False),  # 超出合理区间
        ("tvoc", 0.32, True),  # 小数（mg/m³ 口径）也接受
        ("tvoc", 0.0, False),
        ("tvoc", "abc", False),
        ("co2", 650, True),
        ("co2", 0, False),
        ("co2", 100, False),  # 低于户外本底，视作无效
    ],
)
def test_has_env_value(key, raw, expected):
    assert has_env_value(ENV_SENSOR_SPECS[key], raw) is expected


def test_env_specs_are_consistent():
    assert set(ENV_SENSOR_SPECS) == {"pm25", "tvoc", "co2"}
    for spec in ENV_SENSOR_SPECS.values():
        low, high = spec["range"]
        assert 0 < low < high
        assert spec["unit"] in {None, "ugm3", "ppm"}
        if spec["unit"] is None:
            assert spec["device_class"] is None  # 没单位就不该声明 device_class


@pytest.mark.parametrize("key", ["pm25", "tvoc", "co2"])
def test_has_env_value_inclusive_boundaries(key):
    """区间端点是闭区间：贴边读数要认，不能写成开区间把边界值丢掉。"""
    spec = ENV_SENSOR_SPECS[key]
    low, high = spec["range"]
    assert has_env_value(spec, low) is True
    assert has_env_value(spec, high) is True


def test_parse_places_drops_incomplete_rows():
    """缺 id / 缺名称的条目要丢掉，否则下拉里会出现空字符串选项。"""
    raw = [
        {"id": 1, "name": "客厅"},
        {"id": 2, "name": None},
        {"id": None, "name": "卧室"},
        {"id": 3},
        "garbage",
        {"id": 4, "name": "书房"},
    ]
    assert parse_places(raw) == {"1": "客厅", "4": "书房"}


def test_parse_places_handles_empty():
    assert parse_places(None) == {}
    assert parse_places([]) == {}


def test_parse_places_stringifies_ids():
    """云端 id 有时是数字有时是字符串，统一成 str 才能和 placeId 对上。"""
    assert parse_places([{"id": 12, "name": "阳台"}]) == {"12": "阳台"}
    assert parse_places([{"id": "12", "name": "阳台"}]) == {"12": "阳台"}


def test_parse_places_drops_falsy_entries():
    """id 为 0、名称为空串或 None 的条目都不能进下拉，避免空选项错位。"""
    raw = [
        {"id": 0, "name": "零号"},
        {"id": 1, "name": ""},
        {"id": 2, "name": None},
        {"id": 3, "name": "书房"},
    ]
    assert parse_places(raw) == {"3": "书房"}


def test_climate_mode_map_covers_every_mode():
    """每个工作模式都要能在 climate 实体上显示出来，不能有落单的。"""
    assert set(CLIMATE_MODE_MAP) == set(WORK_MODES)


def test_baby_mode_is_auto_plus_preset_not_dry():
    """母婴不是除湿：设备没有这个功能，硬映射成 dry 会让界面多出个假模式。"""
    assert CLIMATE_MODE_MAP[BABY_WORK_MODE] == "auto"
    assert "dry" not in CLIMATE_MODE_MAP.values()
    assert CLIMATE_PRESET_BABY not in HVAC_TO_WORK_MODE


def test_hvac_to_work_mode_never_points_at_baby():
    """点「自动」必须进智能，不能因为反查顺序误进母婴。"""
    assert HVAC_TO_WORK_MODE["auto"] == 0
    assert HVAC_TO_WORK_MODE["fan_only"] == STRONG_WORK_MODE
    assert BABY_WORK_MODE not in HVAC_TO_WORK_MODE.values()


def test_climate_mode_map_uses_valid_hvac_modes():
    """只用 HA 内置且米家能识别的模式名，不自定义字符串。"""
    assert set(CLIMATE_MODE_MAP.values()) <= {"auto", "cool", "heat", "dry", "fan_only"}


def test_climate_hvac_mapping_is_closed_loop():
    """climate 正向映射与反向映射要闭环：每个 HVAC 模式都能反查到工作模式，
    反查到的工作模式也必须是 WORK_MODES 里的合法模式。"""
    assert set(CLIMATE_MODE_MAP.values()) <= set(HVAC_TO_WORK_MODE)
    assert set(HVAC_TO_WORK_MODE.values()) <= set(WORK_MODES)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1档", 1),
        ("2档", 2),
        ("4档", 4),
        ("2", 2),
        ("风速3档", 3),
        ("5档", 4),  # 小爱风速 1–5，设备只有 4 档：夹到最高档，不能静默丢弃
        ("5", 4),
        ("9档", 4),
        ("0档", None),  # 0 = 自动，不是档位
        (0, None),
        ("", None),
        ("档位", None),
        ("abc", None),
        (None, None),
    ],
)
def test_gear_from_fan_mode(raw, expected):
    assert gear_from_fan_mode(raw) == expected


def test_gear_from_fan_mode_never_exceeds_real_gears():
    """回归：任何输入都不能解析出设备没有的档位。"""
    for raw in range(-5, 20):
        gear = gear_from_fan_mode(raw)
        assert gear is None or gear in STRONG_GEAR_MINUTES


# ---- 轮询降级路径（原先埋在 coordinator 的 async 方法里，测不到）----


def test_fallback_device_view_keeps_previous_env():
    """详情接口失败时，甲醛不能掉回 unknown，要沿用上一轮的环境数据。"""
    dev = {"code": "CJ1", "id": 7, "status": True}
    previous = {"envView": {"hcho": 0.05}}
    view = fallback_device_view(dev, previous)
    assert view["envView"] == {"hcho": 0.05}
    assert view["code"] == "CJ1"


def test_fallback_device_view_does_not_mutate_cached_device():
    """设备列表缓存 15 分钟，写回 envView 会污染缓存，必须返回副本。"""
    dev = {"code": "CJ1"}
    view = fallback_device_view(dev, {"envView": {"hcho": 1}})
    view["status"] = "改过"
    assert "envView" not in dev
    assert "status" not in dev


def test_fallback_device_view_handles_empty_previous():
    assert fallback_device_view({"code": "CJ1"}, {})["envView"] is None


def test_keep_env_when_offline_prefers_cloud_value():
    """离线时若有新值（例如刚下发过）用新的，没有则沿用旧的。"""
    view = {"envView": {"hcho": 0.02}}
    assert keep_env_when_offline(view, {"envView": {"hcho": 0.09}})["envView"] == {
        "hcho": 0.02
    }
    empty = {"envView": None}
    assert keep_env_when_offline(empty, {"envView": {"hcho": 0.09}})["envView"] == {
        "hcho": 0.09
    }


def test_keep_env_when_offline_both_empty():
    """两侧都没有环境值时返回 None，不抛 KeyError。"""
    assert keep_env_when_offline({}, {})["envView"] is None


def test_should_query_offline_device_first_round():
    """第一轮必须真查：要确认状态，也要拿到设备的基础字段。"""
    assert should_query_offline_device(1) is True


def test_should_query_offline_device_cadence():
    """之后每 OFFLINE_POLL_EVERY 轮查一次，中间跳过。"""
    queried = [n for n in range(1, 21) if should_query_offline_device(n)]
    assert queried == [1, 6, 11, 16]
    gaps = {b - a for a, b in zip(queried, queried[1:])}
    assert gaps == {OFFLINE_POLL_EVERY}


# ── WebSocket 推送帧解析（协议见 README「实时推送」）──


def test_parse_push_payload_real_frame():
    """实测帧：{"id":设备码,"object":{"hcho":25,"newData":false},"subType":2,"type":1}。"""
    text = '{"id":"B0000E07C007B1E","object":{"hcho":25,"newData":false},"subType":2,"type":1}'
    parsed = parse_push_payload(text)
    assert parsed is not None
    code, data = parsed
    assert code == "B0000E07C007B1E"
    assert data["hcho"] == 25


def test_parse_push_payload_accepts_numeric_id():
    """服务端若把设备码当数字下发，也要能转成字符串（快照的 key 是 str）。"""
    parsed = parse_push_payload('{"id":123456,"object":{"hcho":31},"subType":2}')
    assert parsed == ("123456", {"hcho": 31})


def test_parse_push_payload_accepts_empty_object():
    """object 是空字典仍是合法数据帧，只是这一帧没带环境值。"""
    assert parse_push_payload('{"id":"CJ1","object":{},"subType":2}') == ("CJ1", {})


@pytest.mark.parametrize(
    "text",
    [
        '{"id":"CJ1","object":{"lampEffect":1},"subType":1}',  # 模式/灯效变更，不是环境数据
        '{"id":"CJ1","object":{},"subType":3}',  # 离线通知
        '{"id":"CJ1","object":{"hcho":1},"subType":"x"}',  # subType 不是数字
        '{"id":"","object":{"hcho":1},"subType":2}',  # 缺设备码
        '{"object":{"hcho":1},"subType":2}',  # 没有 id
        '{"id":"CJ1","object":"x","subType":2}',  # object 不是对象
        '{"id":"CJ1","object":{"hcho":1},"subType":2',  # 截断的 JSON
        '{"id":"CJ1","object":{"hcho":1}}',  # 缺 subType 字段
        "[1,2,3]",
        "",
        None,
        1,
        b"bytes",
    ],
)
def test_parse_push_payload_rejects_bad_frames(text):
    assert parse_push_payload(text) is None


# ── 0.13.0：fan 预设 / 档位换算 / 能力判定（纯函数，不依赖 HA）──


@pytest.mark.parametrize(
    ("work_mode", "sleep", "open_status", "expected"),
    [
        # 关机时 workMode 被固定写成 4、sleepMode 也不清零，必须返回 None
        (BABY_WORK_MODE, 1, 0, None),
        (BABY_WORK_MODE, 0, False, None),
        (0, 0, 1, PRESET_SMART),
        (STRONG_WORK_MODE, 0, 1, PRESET_STRONG),
        (BABY_WORK_MODE, 0, 1, PRESET_BABY),
        # 睡眠优先于模式位：设备可同时上报 workMode 与 sleepMode
        (0, 1, 1, PRESET_SLEEP),
        (BABY_WORK_MODE, 1, 1, PRESET_SLEEP),
        # 未知模式（固件多出来的档）不硬猜
        (7, 0, 1, None),
        (None, 0, 1, None),
        # 云端把布尔写成字符串也要认
        (0, "0", "1", PRESET_SMART),
        # 模式位也可能被写成字符串，按数字解析后再判
        ("2", 0, 1, PRESET_STRONG),
    ],
)
def test_preset_from_state(work_mode, sleep, open_status, expected):
    assert preset_from_state(work_mode, sleep, open_status) == expected


def test_fan_presets_cover_device_modes():
    assert len(FAN_PRESETS) == len(set(FAN_PRESETS)) == 4
    assert set(FAN_PRESETS) == {PRESET_SMART, PRESET_BABY, PRESET_SLEEP, PRESET_STRONG}


def test_preset_to_work_mode_never_points_at_sleep():
    # 睡眠写的是 sleepMode 字段，不该出现在 workMode 映射里
    assert PRESET_SLEEP not in PRESET_TO_WORK_MODE
    assert PRESET_TO_WORK_MODE[PRESET_SMART] == 0
    assert PRESET_TO_WORK_MODE[PRESET_STRONG] == STRONG_WORK_MODE
    assert PRESET_TO_WORK_MODE[PRESET_BABY] == BABY_WORK_MODE


@pytest.mark.parametrize(
    ("percentage", "gear"),
    [
        (None, None),
        (0, None),
        (-10, None),
        (1, 1),
        (12, 1),
        (25, 1),
        (26, 1),
        (38, 2),
        (50, 2),
        (63, 3),
        (75, 3),
        (88, 4),
        (100, 4),
        (200, 4),
        ("75", 3),
        ("abc", None),
    ],
)
def test_gear_from_percentage(percentage, gear):
    assert gear_from_percentage(percentage) == gear


@pytest.mark.parametrize(
    ("gear", "percentage"),
    [(1, 25), (2, 50), (3, 75), (4, 100), (0, None), (5, None), (None, None), ("abc", None)],
)
def test_percentage_from_gear(gear, percentage):
    assert percentage_from_gear(gear) == percentage


def test_gear_percentage_round_trip():
    for gear in STRONG_GEAR_MINUTES:
        assert gear_from_percentage(percentage_from_gear(gear)) == gear


def test_device_capabilities_full_device():
    device = {
        "placeId": 3,
        "exceed": 0,
        "sleepMode": 0,
        "deviceStatus": {"openStatus": 1, "childrenLockStatus": 0},
        "deviceConfig": {"workMode": 0, "time": "0030"},
    }
    assert device_capabilities(device) == {
        "work_mode",
        "strong",
        "sleep",
        "child_lock",
        "place",
        "exceed",
    }


def test_device_capabilities_empty_snapshot():
    # 首轮详情没拉到、只有设备列表兜底时，不能凭空声明能力
    assert device_capabilities({}) == frozenset()


def test_device_capabilities_partial_device():
    device = {
        "deviceStatus": {"openStatus": 1},
        "deviceConfig": {"workMode": 0},
    }
    caps = device_capabilities(device)
    assert "work_mode" in caps
    assert "strong" not in caps
    assert "sleep" not in caps
    assert "child_lock" not in caps