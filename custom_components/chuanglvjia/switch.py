"""开关实体：电源、童锁、睡眠。"""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ChuanglvjiaConfigEntry
from .const import POWER_OFF_PAYLOAD, as_bool
from .entity import ChuanglvjiaDeviceEntity, async_setup_dynamic_entities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ChuanglvjiaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """按协调器中的设备动态添加。"""
    coordinator = entry.runtime_data.data_coordinator
    async_setup_dynamic_entities(
        entry,
        coordinator,
        async_add_entities,
        lambda code: [
            ChuanglvjiaPowerSwitch(coordinator, code),
            ChuanglvjiaChildLockSwitch(coordinator, code),
            ChuanglvjiaSleepSwitch(coordinator, code),
        ],
    )


class ChuanglvjiaPowerSwitch(ChuanglvjiaDeviceEntity, SwitchEntity):
    """电源开关。"""

    _attr_name = "电源"
    entity_key = "power"

    @property
    def is_on(self) -> bool | None:
        status = self._device_status
        if not status:
            return None
        return as_bool(status.get("openStatus"))

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.async_send_command(action="开机", openStatus=1)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.async_send_command(action="关机", **POWER_OFF_PAYLOAD)


class ChuanglvjiaChildLockSwitch(ChuanglvjiaDeviceEntity, SwitchEntity):
    """童锁。"""

    _attr_name = "童锁"
    entity_key = "child_lock"

    @property
    def is_on(self) -> bool | None:
        status = self._device_status
        if not status:
            return None
        return as_bool(status.get("childrenLockStatus"))

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.async_send_command(action="开启童锁", childrenLockStatus=1)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.async_send_command(action="关闭童锁", childrenLockStatus=0)


class ChuanglvjiaSleepSwitch(ChuanglvjiaDeviceEntity, SwitchEntity):
    """睡眠模式（sendIns sleepMode 0/1，位于设备顶层字段）。"""

    _attr_name = "睡眠模式"
    entity_key = "sleep"

    @property
    def is_on(self) -> bool | None:
        if not self._device:
            return None
        return as_bool(self._device.get("sleepMode"))

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.async_send_command(action="开启睡眠模式", sleepMode=1)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.async_send_command(action="关闭睡眠模式", sleepMode=0)
