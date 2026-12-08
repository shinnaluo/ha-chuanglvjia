"""设备实体基类 + 动态实体注册的公共样板。"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import ChuanglvjiaError
from .const import (
    COMMAND_SETTLE_DELAY,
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

    async def async_settle_and_refresh(self) -> None:
        """等设备把新状态写回云端，再主动拉一次。

        用 async_refresh 而不是 async_request_refresh：后者受 10 秒防抖冷却限制，
        刚轮询完就点按钮时请求会被直接丢弃，界面停在旧状态直到下个周期。
        """
        await asyncio.sleep(COMMAND_SETTLE_DELAY)
        await self.coordinator.async_refresh()

    async def async_send_command(self, *, action: str, **fields: Any) -> None:
        """下发指令 → 等设备回写 → 主动拉一次云端状态。

        异常统一转成 HomeAssistantError，前端才能弹出可读的错误而不是 Unknown error。
        """
        try:
            await self.coordinator.client.send_ins(self.device_code, **fields)
        except ChuanglvjiaError as err:
            raise HomeAssistantError(f"{action}失败: {err}") from err
        await self.async_settle_and_refresh()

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
    """
    known: set[str] = set()

    @callback
    def _add_new() -> None:
        new: list[Any] = []
        fresh: list[str] = []
        for code in coordinator.data or {}:
            if code in known:
                continue
            fresh.append(code)
            new.extend(factory(code))
        known.update(fresh)
        if new:
            async_add_entities(new)

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))
