"""数据更新协调器。"""
from __future__ import annotations

import logging
import time
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ChuanglvjiaApiError, ChuanglvjiaAuthError, ChuanglvjiaClient
from .const import CONF_TOKEN, DEFAULT_SCAN_INTERVAL, DEVICE_LIST_TTL, DOMAIN

_LOGGER = logging.getLogger(__name__)


class ChuanglvjiaDataCoordinator(DataUpdateCoordinator[dict[str, dict[str, Any]]]):
    """轮询设备详情 + 实时环境数据，按 deviceCode 索引。"""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: ChuanglvjiaClient, interval: int
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_device",
            update_interval=timedelta(seconds=interval or DEFAULT_SCAN_INTERVAL),
            config_entry=entry,
        )
        self.client = client
        self._entry = entry
        self._devices: list[dict[str, Any]] = []
        self._devices_at = 0.0

    async def _async_devices(self) -> list[dict[str, Any]]:
        """家庭 + 设备列表带缓存，避免每轮轮询都重拉（多设备时请求量线性增长）。"""
        now = time.monotonic()
        if not self._devices or now - self._devices_at > DEVICE_LIST_TTL:
            self._devices = await self.client.get_devices()
            self._devices_at = now
        return self._devices

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        try:
            devices = await self._async_devices()
            result: dict[str, dict[str, Any]] = {}
            for dev in devices:
                code = dev.get("code")
                if not code:
                    continue
                view: dict[str, Any] = {}
                try:
                    view = await self.client.get_device_view(str(dev.get("id"))) or {}
                except ChuanglvjiaApiError as err:
                    _LOGGER.warning("设备 %s 详情获取失败: %s", code, err)
                if not view:
                    # 复制一份，绝不要把 envView 写回列表缓存里的原始字典
                    view = dict(dev)
                try:
                    view["envView"] = await self.client.get_env_view(code)
                except ChuanglvjiaApiError as err:
                    _LOGGER.warning("设备 %s 实时环境数据获取失败: %s", code, err)
                    view.setdefault("envView", None)
                result[code] = view
        except ChuanglvjiaAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ChuanglvjiaApiError as err:
            raise UpdateFailed(str(err)) from err

        self._persist_token()
        return result

    def _persist_token(self) -> None:
        """token 轮换后写回 entry.data（update listener 不会因此重载集成）。"""
        token = self.client.token
        if token and token != self._entry.data.get(CONF_TOKEN):
            self.hass.config_entries.async_update_entry(
                self._entry, data={**self._entry.data, CONF_TOKEN: token}
            )
