"""选择器：工作模式、设备位置。"""
from __future__ import annotations

import logging

from homeassistant.components.select import SelectEntity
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

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ChuanglvjiaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.data_coordinator
    client = entry.runtime_data.client
    try:
        places = await client.get_places()
    except ChuanglvjiaError as err:
        # 位置接口挂了不影响其余实体，只是「设备位置」下拉为空
        _LOGGER.debug("位置列表拉取失败: %s", err)
        places = []
    place_map = {str(p.get("id")): p.get("name") for p in places if p.get("id")}

    async_setup_dynamic_entities(
        entry,
        coordinator,
        async_add_entities,
        lambda code: [
            ChuanglvjiaModeSelect(coordinator, code),
            ChuanglvjiaPlaceSelect(coordinator, code, place_map),
        ],
    )


class ChuanglvjiaModeSelect(ChuanglvjiaDeviceEntity, SelectEntity):
    """智能(0) / 强效(2,带档位时长) / 母婴(4)。"""

    _attr_name = "工作模式"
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
    """设备放置位置（PUT /ae_oss/wx/device 修改 placeId）。"""

    _attr_name = "设备位置"
    entity_key = "place"

    def __init__(self, coordinator, device_code: str, place_map: dict[str, str]) -> None:
        super().__init__(coordinator, device_code)
        self._place_map = place_map

    @property
    def options(self) -> list[str]:
        return list(self._place_map.values())

    @property
    def current_option(self) -> str | None:
        place_id = str(self._device.get("placeId"))
        return self._place_map.get(place_id)

    async def async_select_option(self, option: str) -> None:
        place_id = next(
            (pid for pid, name in self._place_map.items() if name == option), None
        )
        device_id = self._device.get("id")
        if place_id is None or not device_id:
            return
        try:
            await self.coordinator.client.update_device(str(device_id), placeId=place_id)
        except ChuanglvjiaError as err:
            raise HomeAssistantError(f"修改设备位置失败: {err}") from err
        await self.async_settle_and_refresh()
