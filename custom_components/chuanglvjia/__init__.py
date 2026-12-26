"""创绿家除醛仪 Home Assistant 集成入口。"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ChuanglvjiaClient
from .const import (
    CONF_BIND_NAME,
    CONF_OPEN_ID,
    CONF_PHONE,
    CONF_TOKEN,
    DEFAULT_BIND_NAME,
    DEFAULT_PUSH_ENABLED,
    DEFAULT_SCAN_INTERVAL,
    OPT_PUSH_ENABLED,
    OPT_SCAN_INTERVAL,
)
from .coordinator import ChuanglvjiaDataCoordinator
from .push import ChuanglvjiaPushClient

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.FAN,
    Platform.CLIMATE,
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

# 0.5.x 的 switch 实体没有 entity_key，unique_id 取的是类名
# （如 CJ123456_ChuanglvjiaPowerSwitch）；0.6.0 起改为语义化的 key。
# 若直接换 key，HA 会把它们当成新实体重新注册，老实体变孤儿、
# 绑定老 entity_id 的自动化全部失效——所以要在建实体之前先改注册表。
_LEGACY_ENTITY_KEYS: dict[str, str] = {
    "ChuanglvjiaPowerSwitch": "power",
    "ChuanglvjiaChildLockSwitch": "child_lock",
    "ChuanglvjiaSleepSwitch": "sleep",
    # 0.13.0：原来的「强效净化」风扇扩成整机主实体（模式 + 档位），
    # key 从 strong_fan 改成 fan。不迁移的话会被当成新实体，
    # 用户挂在旧 entity_id 上的自动化和巴法云同步会一起失效。
    "strong_fan": "fan",
}


@callback
def _async_migrate_unique_ids(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """把旧版「类名后缀」的 unique_id 迁到语义化 key，保留 entity_id。"""
    registry = er.async_get(hass)
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        device_code, sep, suffix = (item.unique_id or "").rpartition("_")
        if not sep or suffix not in _LEGACY_ENTITY_KEYS:
            continue
        new_unique_id = f"{device_code}_{_LEGACY_ENTITY_KEYS[suffix]}"
        taken_by = registry.async_get_entity_id(item.domain, item.platform, new_unique_id)

        if taken_by is None:
            # 正常升级路径：改名即可，entity_id 保持不变
            try:
                registry.async_update_entity(
                    item.entity_id, new_unique_id=new_unique_id
                )
            except ValueError as err:
                _LOGGER.warning("迁移 unique_id 失败（%s）: %s", item.entity_id, err)
            else:
                _LOGGER.debug("unique_id 迁移: %s → %s", item.unique_id, new_unique_id)
            continue

        # 已经装过 0.6.0：新旧两条记录并存，旧的那条是孤儿。
        # 删掉孤儿、把它的 entity_id 还给新实体，老自动化才接得上。
        legacy_id = item.entity_id
        try:
            registry.async_remove(legacy_id)
            registry.async_update_entity(taken_by, new_entity_id=legacy_id)
        except (KeyError, ValueError) as err:
            _LOGGER.warning("合并重复实体失败（%s / %s）: %s", legacy_id, taken_by, err)
        else:
            _LOGGER.info("合并重复实体: %s → %s", taken_by, legacy_id)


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

    # 实时推送：甲醛数据从 60 秒一轮的轮询换成云端 3 秒级下发。
    # 轮询照旧保留——推送是小程序私有长连接，失效时不能让实体跟着僵住。
    if options.get(OPT_PUSH_ENABLED, DEFAULT_PUSH_ENABLED):
        pusher = ChuanglvjiaPushClient(
            session,
            data_coordinator.async_handle_push,
            codes=data_coordinator.device_codes,
        )
        data_coordinator.async_set_pusher(pusher)
        await pusher.async_start()

    # 必须早于平台加载：先改名，再按新 unique_id 认领已有注册项
    _async_migrate_unique_ids(hass, entry)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ChuanglvjiaConfigEntry) -> bool:
    """卸载配置项。"""
    runtime = getattr(entry, "runtime_data", None)
    if runtime is not None:
        # 指令后的延迟刷新是后台任务，卸载时先取消，别让它拿着已失效的 entry 跑
        runtime.data_coordinator.async_cancel_pending_refresh()
        pusher = runtime.data_coordinator.pusher
        if pusher is not None:
            await pusher.async_stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_entry_updated(hass: HomeAssistant, entry: ChuanglvjiaConfigEntry) -> None:
    """仅在「选项」变化时重载集成。

    轮询过程中 token 会写回 entry.data，而单会话互踢场景下 token 换得很频繁。
    若这里无条件 reload，用户每开一次小程序都会看到实体短暂 unavailable，
    依赖 on→off 的自动化还可能被误触发。数据（token）更新无需重载。
    """
    runtime = getattr(entry, "runtime_data", None)
    if runtime is None:
        # 还在 setup 里：首次刷新就可能因 token 过期而重新登录并写回，
        # 此时 runtime_data 尚未挂上，reload 自己会造成重复装载。
        return
    if runtime.applied_options == dict(entry.options):
        return
    await hass.config_entries.async_reload(entry.entry_id)
