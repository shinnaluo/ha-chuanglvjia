"""设备实体基类 + 动态实体注册的公共样板。"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import ChuanglvjiaError
from .const import (
    DOCUMENTATION_URL,
    DOMAIN,
    STRONG_GEAR_MINUTES,
    STRONG_WORK_MODE,
    as_bool,
    as_int,
    minutes_to_gear,
    parse_device_time,
    strong_payload,
)
from .coordinator import ChuanglvjiaDataCoordinator


class ChuanglvjiaDeviceEntity(CoordinatorEntity[ChuanglvjiaDataCoordinator]):
    """绑定到单台除醛仪的实体。"""

    _attr_has_entity_name = True

    # 每个子类都要显式声明：unique_id 不能依赖类名，否则重命名类会造出重复实体。
    entity_key: str = ""

    def __init__(self, coordinator: ChuanglvjiaDataCoordinator, device_code: str) -> None:
        super().__init__(coordinator)
        self.device_code = device_code
        key = self.entity_key or self.__class__.__name__
        self._attr_unique_id = f"{device_code}_{key}"

    @property
    def _device(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get(self.device_code) or {}

    @property
    def _device_status(self) -> dict[str, Any]:
        return self._device.get("deviceStatus") or {}

    @property
    def _device_config(self) -> dict[str, Any]:
        return self._device.get("deviceConfig") or {}

    @property
    def work_mode(self) -> int | None:
        """当前工作模式 id（0 智能 / 2 强效 / 4 母婴），解析失败为 None。"""
        return as_int(self._device_config.get("workMode"))

    @property
    def gear(self) -> int | None:
        """当前强效档位；不在强效模式时返回 None。"""
        if self.work_mode != STRONG_WORK_MODE:
            return None
        return minutes_to_gear(parse_device_time(self._device_config.get("time")))

    @property
    def available(self) -> bool:
        return super().available and bool(self._device)

    @property
    def device_info(self) -> DeviceInfo:
        dev = self._device
        model = dev.get("typeVal") or "除醛仪"
        hardware = dev.get("hardwareVersion")
        if hardware:
            model = f"{model} ({hardware})"
        info = DeviceInfo(
            identifiers={(DOMAIN, self.device_code)},
            manufacturer="创绿家",
            model=model,
            name=dev.get("name") or f"除醛仪 {self.device_code[-6:]}",
            configuration_url=DOCUMENTATION_URL,
        )
        if dev.get("firmwareVersion"):
            info["sw_version"] = dev["firmwareVersion"]
        return info

    async def async_send_command(self, *, action: str, **fields: Any) -> None:
        """下发指令，立刻返回；真实状态由后台刷新补回。

        三件事都在这一个入口上收口：
        1. 同一台设备的指令串行——四个入口 + 巴法云并发时，报文不会交错
           成「只生效一半」（温控器一次要发 openStatus 和 workMode 两组字段）。
        2. 乐观更新——把刚发的字段写进本地快照，界面和小爱不用干等两秒。
        3. 后台延迟刷新——等设备写回云端再拉真实值，连续下指令只刷一次。

        异常统一转成 HomeAssistantError，前端才能弹出可读的错误而不是 Unknown error。
        """
        async with self.coordinator.device_lock(self.device_code):
            try:
                await self.coordinator.client.send_ins(self.device_code, **fields)
            except ChuanglvjiaError as err:
                raise HomeAssistantError(f"{action}失败: {err}") from err
            self.coordinator.apply_optimistic(self.device_code, fields)
        self.coordinator.schedule_settle_refresh()

    async def async_apply_strong_gear(
        self, gear: int, *, action: str = "切换强效模式"
    ) -> None:
        """进入强效模式并设到指定档位；关机状态下顺带开机。

        风扇实体的开/调速和 climate 实体的风速档位写的是同一组字段，
        原先只在 fan.py 里实现过一遍，收敛到这里。
        """
        payload = strong_payload(STRONG_GEAR_MINUTES[gear])
        if as_bool(self._device_status.get("openStatus")) is not True:
            # 关机时云端只改模式不开机，必须显式带 openStatus
            payload["openStatus"] = 1
        await self.async_send_command(action=action, **payload)


@callback
def async_setup_dynamic_entities(
    entry: ConfigEntry,
    coordinator: ChuanglvjiaDataCoordinator,
    async_add_entities: AddEntitiesCallback,
    factory: Callable[[str], list[Any]],
) -> None:
    """按设备码动态建实体；设备列表刷新后给新出现的设备补上。

    之前 6 个平台各抄一遍同样的 known/_add_new 样板，现在集中在这里。

    记录粒度是 (设备码, entity_key) 而不是设备码：可选实体按设备能力创建，
    首轮快照未必带齐字段（详情接口失败时只能拿设备列表的字段顶上），
    用设备码记账会让这台设备永久少几个实体。按单个实体记账，字段到了就补。

    「已存在」以实体注册表为准：用户在 HA 里手动删掉的实体要允许重建，
    闭包 known 只用来挡同一轮内的重复产出。
    """
    known: set[tuple[str, str]] = set()

    @callback
    def _add_new() -> None:
        registry = er.async_get(coordinator.hass)
        existing = {
            item.unique_id
            for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        }
        new: list[Any] = []
        fresh: set[tuple[str, str]] = set()
        for code in coordinator.data or {}:
            for entity in factory(code):
                key = (code, getattr(entity, "entity_key", "") or type(entity).__name__)
                unique_id = f"{code}_{key[1]}"
                if key in known or key in fresh or unique_id in existing:
                    continue
                fresh.add(key)
                new.append(entity)
        known.update(fresh)
        if new:
            async_add_entities(new)

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))
