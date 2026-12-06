"""数字实体：强效档位 1–4。"""
from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ChuanglvjiaConfigEntry
from .const import STRONG_GEAR_MINUTES, strong_payload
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
        lambda code: [ChuanglvjiaGearNumber(coordinator, code)],
    )


class ChuanglvjiaGearNumber(ChuanglvjiaDeviceEntity, NumberEntity):
    """强效档位 1–4（协议编码：15/30/60/120；界面剩余时长恒为30分钟）。

    与「强效净化」风扇的风量写的是同一组字段，属于冗余控制入口，
    因此归入「配置」分类，避免在主界面和风扇抢同一个状态。
    """

    _attr_name = "强效档位"
    _attr_native_min_value = 1
    _attr_native_max_value = 4
    _attr_native_step = 1
    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG
    entity_key = "gear"

    @property
    def native_value(self) -> int | None:
        return self.gear

    async def async_set_native_value(self, value: float) -> None:
        minutes = STRONG_GEAR_MINUTES.get(int(value))
        if minutes is None:
            return
        await self.async_send_command(
            action="设置强效档位", **strong_payload(minutes)
        )
