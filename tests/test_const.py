"""const.py 里纯函数的单元测试（不依赖 homeassistant，可在 CI 里直接跑）。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "chuanglvjia"))

from const import (  # noqa: E402
    MODE_SEND_PAYLOADS,
    POWER_OFF_PAYLOAD,
    STRONG_GEAR_MINUTES,
    STRONG_WORK_MODE,
    WORK_MODES,
    as_bool,
    as_int,
    minutes_to_gear,
    parse_device_time,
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
    [(15, 1), (30, 2), (60, 3), (120, 4), (0, None), (7, None), (None, None)],
)
def test_minutes_to_gear(minutes, gear):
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
