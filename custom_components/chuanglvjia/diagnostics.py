"""诊断信息导出（设置 → 设备与服务 → 集成 → 下载诊断文件）。

只导出排错需要的字段：集成版本 / 当前选项 / 轮询状态 / 仍在失败的项目 /
云端原始设备数据；手机号、openId 打码，token 直接抹掉。
"""
from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from . import ChuanglvjiaConfigEntry
from .const import CONF_OPEN_ID, CONF_PHONE, CONF_TOKEN, DOMAIN


def _mask(value: Any, keep: int = 4) -> str | None:
    """保留首尾少量字符，中间打码。"""
    if not value:
        return None
    text = str(value)
    if len(text) <= keep + 2:
        return "***"
    return f"{text[:keep]}***{text[-2:]}"


def _mask_device_code(code: Any) -> str:
    """设备码只留后 6 位。

    云端有几个接口只凭设备码就能读到环境数据（厂商侧未做鉴权），
    诊断文件又常常被贴到 issue 里，完整设备码等于把家里的甲醛历史公开。
    """
    text = str(code or "")
    return f"***{text[-6:]}" if len(text) > 6 else "***"


def _entry_info(entry: ChuanglvjiaConfigEntry) -> dict[str, Any]:
    return {
        "title": entry.title,
        "version": entry.version,
        "options": dict(entry.options),
        "open_id": _mask(entry.data.get(CONF_OPEN_ID)),
        "phone": _mask(entry.data.get(CONF_PHONE), keep=3),
        "token": "***" if entry.data.get(CONF_TOKEN) else None,
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ChuanglvjiaConfigEntry
) -> dict[str, Any]:
    """导出脱敏后的集成状态与云端设备数据。"""
    integration = await async_get_integration(hass, DOMAIN)
    result: dict[str, Any] = {
        "integration": {
            "version": integration.version,
            "integration_type": integration.integration_type,
            "requirements": integration.requirements,
        },
        "entry": _entry_info(entry),
    }

    coordinator = getattr(getattr(entry, "runtime_data", None), "data_coordinator", None)
    if coordinator is None:
        # setup 失败 / 已卸载时也能下载诊断，这时最需要看的就是这句话
        result["coordinator"] = {"error": "集成尚未完成初始化（setup 失败或已卸载）"}
        result["devices"] = {}
        return result

    devices: dict[str, Any] = {}
    for code, data in (coordinator.data or {}).items():
        devices[_mask_device_code(code)] = {
            "deviceConfig": data.get("deviceConfig"),
            "deviceStatus": data.get("deviceStatus"),
            "envView": data.get("envView"),
            "sleepMode": data.get("sleepMode"),
            "exceed": data.get("exceed"),
            "status": data.get("status"),
            "firmwareVersion": data.get("firmwareVersion"),
            "hardwareVersion": data.get("hardwareVersion"),
        }

    result["coordinator"] = {
        "last_update_success": coordinator.last_update_success,
        "update_interval_s": (
            coordinator.update_interval.total_seconds()
            if coordinator.update_interval
            else None
        ),
        "device_count": len(devices),
        # 设备码已打码，见 _mask_device_code
        "device_codes": sorted(devices),
        "places_loaded": len(coordinator.places),
        # 现在仍在失败的项（* 表示账号级请求，如位置列表）
        "active_failures": coordinator.active_failures,
        "last_exception": (
            str(coordinator.last_exception) if coordinator.last_exception else None
        ),
    }
    pusher = coordinator.pusher
    result["push"] = {
        "enabled": pusher is not None,
        "url": pusher.url if pusher is not None else None,
        "connected": pusher.connected if pusher is not None else None,
        # 设备码不落诊断文件，只报订阅数量
        "subscribed_devices": len(pusher.codes) if pusher is not None else 0,
        "messages": pusher.message_count if pusher is not None else 0,
        "last_message_age_s": pusher.last_message_age if pusher is not None else None,
        "reconnects": pusher.reconnect_count if pusher is not None else 0,
        "last_error": pusher.last_error if pusher is not None else None,
    }
    result["devices"] = devices
    return result