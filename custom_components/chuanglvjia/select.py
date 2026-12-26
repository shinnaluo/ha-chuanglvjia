"""选择器：工作模式、设备位置。

工作模式选择器与 fan 的 preset 是同一份状态的第二个入口（巴法云 / 脚本里
用「选项」比用 preset 名更直观），0.13.0 起默认禁用，老用户已有的注册项不受影响。
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ChuanglvjiaConfigEntry
from .api import ChuanglvjiaError
from .const import (
    MODE_SEND_PAYLOADS,
    STRONG_WORK_MODE,
    WORK_MODES,
    as_int,
    parse_device_time,
    strong_payload,
)
from .entity import ChuanglvjiaDeviceEntity, async_setup_dynamic_entities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ChuanglvjiaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.data_coordinator

    def _entities(code: str) -> list[Any]:
        entities: list[Any] = [ChuanglvjiaModeSelect(coordinator, code)]
        if "place" in coordinator.capabilities(code):
            entities.append(ChuanglvjiaPlaceSelect(coordinator, code))
        return entities

    async_setup_dynamic_entities(entry, coordinator, async_add_entities, _entities)


class ChuanglvjiaModeSelect(ChuanglvjiaDeviceEntity, SelectEntity):
    """智能(0) / 强效(2,带档位时长) / 母婴(4)。"""

    _attr_translation_key = "mode"
    # 与 fan.preset_mode 重复的入口：默认禁用，需要时在实体设置里打开
    _attr_entity_registry_enabled_default = False
    entity_key = "mode"

    @property
    def options(self) -> list[str]:
        return list(WORK_MODES.values())

    @property
    def current_option(self) -> str | None:
        mode = self.work_mode
        if mode is None:
            mode = as_int(self._device.get("workMode"))
        if mode is None:
            return None
        return WORK_MODES.get(mode)

    async def async_select_option(self, option: str) -> None:
        mode_id = next((k for k, v in WORK_MODES.items() if v == option), None)
        if mode_id is None:
            return
        if mode_id == STRONG_WORK_MODE:
            # 强效：沿用云端当前时长，否则默认2档(30分钟)
            minutes = parse_device_time(self._device_config.get("time")) or 30
            payload = strong_payload(minutes)
        else:
            payload = MODE_SEND_PAYLOADS[mode_id]
        await self.async_send_command(action="切换工作模式", **payload)


class ChuanglvjiaPlaceSelect(ChuanglvjiaDeviceEntity, SelectEntity):
    """设备放置位置（PUT /ae_oss/wx/device 修改 placeId）。

    位置列表由协调器带 TTL 缓存：小程序里新增 / 改名后会在下一轮刷新自动出现，
    不再需要重启 HA；列表拉取失败时选择器仍能显示设备当前的位置名。
    属于设备配置项，归「配置」分类。
    """

    _attr_translation_key = "place"
    _attr_entity_category = EntityCategory.CONFIG
    entity_key = "place"

    @property
    def _place_map(self) -> dict[str, str]:
        return self.coordinator.places

    @property
    def current_option(self) -> str | None:
        place_id = self._device.get("placeId")
        name = self._place_map.get(str(place_id)) if place_id is not None else None
        # 列表没拉到、或该位置已从云端删除时，退回云端给的位置名，
        # 至少让选择器显示设备现在的实际位置，而不是 unknown
        return name or self._device.get("placeVal")

    @property
    def options(self) -> list[str]:
        names = list(self._place_map.values())
        current = self.current_option
        # 当前值必须出现在选项里，否则前端下拉会显示不出选中项
        if current and current not in names:
            names.insert(0, current)
        return names

    async def async_select_option(self, option: str) -> None:
        device_id = self._device.get("id")
        if not device_id:
            return
        place_id = next(
            (pid for pid, name in self._place_map.items() if name == option), None
        )
        if place_id is None:
            raise HomeAssistantError(
                "位置列表尚未加载完成或该位置已从云端删除，稍后重试"
            )
        try:
            await self.coordinator.client.update_device(str(device_id), placeId=place_id)
        except ChuanglvjiaError as err:
            raise HomeAssistantError(f"修改设备位置失败: {err}") from err
        # 位置改动不是下发报文，没有可乐观覆盖的字段，等设备写回后拉一次即可
        self.coordinator.schedule_settle_refresh()
