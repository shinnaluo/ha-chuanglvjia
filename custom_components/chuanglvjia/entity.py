"""设备实体基类。"""
from __future__ import annotations

import asyncio
from typing import Any

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import ChuanglvjiaError
from .const import COMMAND_SETTLE_DELAY, DOCUMENTATION_URL, DOMAIN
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
        """下发指令 → 等设备回写 → 主动拉一次云端状态。

        这里用 async_refresh 而不是 async_request_refresh：后者受 10 秒防抖
        冷却限制，刚轮询完就点按钮时请求会被直接丢弃，界面停在旧状态直到下个周期。
        异常统一转成 HomeAssistantError，前端才能弹出可读的错误而不是 Unknown error。
        """
        try:
            await self.coordinator.client.send_ins(self.device_code, **fields)
        except ChuanglvjiaError as err:
            raise HomeAssistantError(f"{action}失败: {err}") from err
        await asyncio.sleep(COMMAND_SETTLE_DELAY)
        await self.coordinator.async_refresh()