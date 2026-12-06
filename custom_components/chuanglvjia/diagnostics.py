"""诊断信息导出（设置 → 设备与服务 → 集成 → 下载诊断文件）。

只导出排错需要的字段，手机号 / openId 做掩码，token 直接抹掉。
"""
from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from . import ChuanglvjiaConfigEntry
from .const import CONF_OPEN_ID, CONF_PHONE, CONF_TOKEN


def _mask(value: Any, keep: int = 4) -> str | None:
    """保留首尾少量字符，中间打码。"""
    if not value:
        return None
    text = str(value)
    if len(text) <= keep + 2:
        return "***"
    return f"{text[:keep]}***{text[-2:]}"


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ChuanglvjiaConfigEntry
) -> dict[str, Any]:
    """导出脱敏后的账号信息与云端设备数据。"""
    coordinator = entry.runtime_data.data_coordinator
    devices: dict[str, Any] = {}
    for code, data in (coordinator.data or {}).items():
        devices[code] = {
            "deviceConfig": data.get("deviceConfig"),
            "deviceStatus": data.get("deviceStatus"),
            "envView": data.get("envView"),
            "sleepMode": data.get("sleepMode"),
            "exceed": data.get("exceed"),
            "status": data.get("status"),
            "firmwareVersion": data.get("firmwareVersion"),
            "hardwareVersion": data.get("hardwareVersion"),
        }

    return {
        "entry": {
            "title": entry.title,
            "version": entry.version,
            "options": dict(entry.options),
            "open_id": _mask(entry.data.get(CONF_OPEN_ID)),
            "phone": _mask(entry.data.get(CONF_PHONE), keep=3),
            "token": "***" if entry.data.get(CONF_TOKEN) else None,
        },
        "last_update_success": coordinator.last_update_success,
        "update_interval_s": (
            coordinator.update_interval.total_seconds()
            if coordinator.update_interval
            else None
        ),
        "devices": devices,
    }
