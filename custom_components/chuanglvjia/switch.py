"""开关实体：电源、童锁、睡眠、母婴。"""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ChuanglvjiaConfigEntry
from .const import BABY_WORK_MODE, MODE_SEND_PAYLOADS, POWER_OFF_PAYLOAD, as_bool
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
            ChuanglvjiaBabySwitch(coordinator, code),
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


class ChuanglvjiaBabySwitch(ChuanglvjiaDeviceEntity, SwitchEntity):
    """母婴模式（workMode 4）。

    单独做成开关是为了巴法云：它的空调协议只认 hvac_mode，不转发 preset，
    所以温控器里的「母婴」进不了米家。开关能被巴法云同步成米家开关，
    小爱说「打开母婴模式」就能触发。

    开 = 关掉睡眠 + 切 workMode 4（关机时顺带开机）；关 = 退回智能。
    """

    _attr_name = "母婴模式"
    entity_key = "baby"

    @property
    def is_on(self) -> bool | None:
        if not self._device:
            return None
        # 关机报文会把 workMode 固定写成 4，只看模式位会误判成「母婴开着」
        if as_bool(self._device_status.get("openStatus")) is not True:
            return False
        return self.work_mode == BABY_WORK_MODE

    async def async_turn_on(self, **kwargs: Any) -> None:
        payload = dict(MODE_SEND_PAYLOADS[BABY_WORK_MODE])
        if as_bool(self._device_status.get("openStatus")) is not True:
            payload["openStatus"] = 1
        # 母婴与睡眠互斥，先关睡眠再切模式
        if as_bool(self._device.get("sleepMode")):
            await self.async_send_command(action="关闭睡眠模式", sleepMode=0)
        await self.async_send_command(action="开启母婴模式", **payload)

    async def async_turn_off(self, **kwargs: Any) -> None:
        if self.work_mode != BABY_WORK_MODE:
            return
        payload = dict(MODE_SEND_PAYLOADS[0])
        await self.async_send_command(action="关闭母婴模式", **payload)
