"""二元传感器：甲醛超标、在线状态。"""
from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ChuanglvjiaConfigEntry
from .const import as_bool
from .entity import ChuanglvjiaDeviceEntity, async_setup_dynamic_entities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ChuanglvjiaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.data_coordinator

    def _entities(code: str) -> list[Any]:
        entities: list[Any] = [ChuanglvjiaOnlineBinary(coordinator, code)]
        # 超标标志只有部分机型 / 部分固件上报，没这个字段就不建
        if "exceed" in coordinator.capabilities(code):
            entities.append(ChuanglvjiaExceedBinary(coordinator, code))
        return entities

    async_setup_dynamic_entities(entry, coordinator, async_add_entities, _entities)


class ChuanglvjiaExceedBinary(ChuanglvjiaDeviceEntity, BinarySensorEntity):
    """甲醛超标（云端 exceed 字段）。"""

    _attr_translation_key = "exceed"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    entity_key = "exceed"

    @property
    def is_on(self) -> bool | None:
        if not self._device:
            return None
        return as_bool(self._device.get("exceed"))


class ChuanglvjiaOnlineBinary(ChuanglvjiaDeviceEntity, BinarySensorEntity):
    """设备在线。"""

    _attr_translation_key = "online"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    entity_key = "online"

    @property
    def is_on(self) -> bool | None:
        if not self._device:
            return None
        return as_bool(self._device.get("status"))
