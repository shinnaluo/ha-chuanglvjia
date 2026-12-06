"""强效模式风扇实体：开关 + 4 档调速。"""
from __future__ import annotations

from typing import Any

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ChuanglvjiaConfigEntry
from .const import (
    MODE_SEND_PAYLOADS,
    STRONG_GEAR_MINUTES,
    STRONG_WORK_MODE,
    as_bool,
    strong_payload,
)
from .entity import ChuanglvjiaDeviceEntity, async_setup_dynamic_entities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ChuanglvjiaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.data_coordinator
    async_setup_dynamic_entities(
        entry,
        coordinator,
        async_add_entities,
        lambda code: [ChuanglvjiaStrongFan(coordinator, code)],
    )


def _gear_from_percentage(percentage: int | None) -> int | None:
    if percentage is None or percentage <= 0:
        return None
    return max(1, min(4, round(percentage / 25)))


class ChuanglvjiaStrongFan(ChuanglvjiaDeviceEntity, FanEntity):
    """强效模式：开=进入强效（默认4档），关=切回智能；4 档对应 25/50/75/100%。"""

    _attr_name = "强效净化"
    _attr_speed_count = 4
    _attr_supported_features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.TURN_ON
        | FanEntityFeature.TURN_OFF
    )
    entity_key = "strong_fan"

    @property
    def is_on(self) -> bool | None:
        if not self._device:
            return None
        open_status = as_bool(self._device_status.get("openStatus"))
        mode = self.work_mode
        if open_status is None or mode is None:
            return None
        return open_status and mode == STRONG_WORK_MODE

    @property
    def percentage(self) -> int | None:
        if not self.is_on:
            return 0
        gear = self.gear
        return gear * 25 if gear else None

    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs: Any,
    ) -> None:
        pct = kwargs.get("percentage", percentage)
        # 未指定档位时默认 4 档
        await self._send_strong(_gear_from_percentage(pct) or 4)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.async_send_command(action="退出强效模式", **MODE_SEND_PAYLOADS[0])

    async def async_set_percentage(self, percentage: int) -> None:
        if percentage == 0:
            await self.async_turn_off()
            return
        gear = _gear_from_percentage(percentage)
        if gear is None:
            return
        await self._send_strong(gear)

    async def _send_strong(self, gear: int) -> None:
        payload = strong_payload(STRONG_GEAR_MINUTES[gear])
        # 关机状态下切强效要先开机，否则云端只改模式不开机
        if as_bool(self._device_status.get("openStatus")) is not True:
            payload["openStatus"] = 1
        await self.async_send_command(action="切换强效模式", **payload)
