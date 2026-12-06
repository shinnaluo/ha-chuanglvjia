"""创绿家除醛仪 Home Assistant 集成入口。"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ChuanglvjiaClient
from .const import (
    CONF_BIND_NAME,
    CONF_OPEN_ID,
    CONF_PHONE,
    CONF_TOKEN,
    DEFAULT_BIND_NAME,
    DEFAULT_SCAN_INTERVAL,
    OPT_SCAN_INTERVAL,
)
from .coordinator import ChuanglvjiaDataCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.FAN,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


@dataclass
class ChuanglvjiaRuntimeData:
    client: ChuanglvjiaClient
    data_coordinator: ChuanglvjiaDataCoordinator
    # 加载时生效的选项快照，用于区分「选项变更」和「token 轮换」
    applied_options: dict[str, Any]


type ChuanglvjiaConfigEntry = ConfigEntry[ChuanglvjiaRuntimeData]


async def async_setup_entry(hass: HomeAssistant, entry: ChuanglvjiaConfigEntry) -> bool:
    """加载一个配置项。"""
    session = async_get_clientsession(hass)
    client = ChuanglvjiaClient(
        session,
        open_id=entry.data[CONF_OPEN_ID],
        phone=entry.data[CONF_PHONE],
        bind_name=entry.data.get(CONF_BIND_NAME) or DEFAULT_BIND_NAME,
        token=entry.data.get(CONF_TOKEN),
    )
    options = dict(entry.options)
    scan_interval = options.get(OPT_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    data_coordinator = ChuanglvjiaDataCoordinator(hass, entry, client, scan_interval)

    await data_coordinator.async_config_entry_first_refresh()

    entry.runtime_data = ChuanglvjiaRuntimeData(client, data_coordinator, options)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ChuanglvjiaConfigEntry) -> bool:
    """卸载配置项。"""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_entry_updated(hass: HomeAssistant, entry: ChuanglvjiaConfigEntry) -> None:
    """仅在「选项」变化时重载集成。

    轮询过程中 token 会写回 entry.data，而单会话互踢场景下 token 换得很频繁。
    若这里无条件 reload，用户每开一次小程序都会看到实体短暂 unavailable，
    依赖 on→off 的自动化还可能被误触发。数据（token）更新无需重载。
    """
    runtime = getattr(entry, "runtime_data", None)
    if runtime is not None and runtime.applied_options == dict(entry.options):
        return
    await hass.config_entries.async_reload(entry.entry_id)