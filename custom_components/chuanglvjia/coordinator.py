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
from .const import (
    CONF_TOKEN,
    DEFAULT_SCAN_INTERVAL,
    DEVICE_LIST_TTL,
    DOMAIN,
    as_bool,
)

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
        # 已经报警过的 (deviceCode, 项目)：同样的失败只 warning 一次
        self._reported: set[tuple[str, str]] = set()

    async def _async_devices(self) -> list[dict[str, Any]]:
        """家庭 + 设备列表带缓存，避免每轮轮询都重拉（多设备时请求量线性增长）。"""
        now = time.monotonic()
        if not self._devices or now - self._devices_at > DEVICE_LIST_TTL:
            self._devices = await self.client.get_devices()
            self._devices_at = now
        return self._devices

    def _note_failure(self, code: str, what: str, err: Exception) -> None:
        """同一种失败只 warning 一次，后续降为 debug；恢复时补一条 info。

        云端抖动或设备长期离线时，60 秒一轮的 warning 会把日志刷满，
        真正有用的那条反而被冲掉。
        """
        key = (code, what)
        if key in self._reported:
            _LOGGER.debug("设备 %s %s仍失败: %s", code, what, err)
            return
        _LOGGER.warning("设备 %s %s获取失败: %s", code, what, err)
        self._reported.add(key)

    def _note_success(self, code: str, what: str) -> None:
        key = (code, what)
        if key in self._reported:
            self._reported.discard(key)
            _LOGGER.info("设备 %s %s已恢复", code, what)

    async def _async_device_data(
        self, dev: dict[str, Any]
    ) -> tuple[str, dict[str, Any]] | None:
        """拉单台设备的详情 + 环境数据；没有设备码时跳过。"""
        raw_code = dev.get("code")
        if not raw_code:
            return None
        code = str(raw_code)
        previous = (self.data or {}).get(code) or {}

        try:
            view = await self.client.get_device_view(str(dev.get("id"))) or {}
        except ChuanglvjiaApiError as err:
            self._note_failure(code, "详情", err)
            view = {}
        else:
            if view:
                self._note_success(code, "详情")
            else:
                self._note_failure(code, "详情", ChuanglvjiaApiError("云端返回空详情"))

        if not view:
            # 复制一份，绝不要把 envView 写回列表缓存里的原始字典
            view = dict(dev)
            # 详情拉失败时沿用上一轮的环境数据，别把甲醛显示打回 unknown
            view["envView"] = previous.get("envView")

        if as_bool(dev.get("status")) is False:
            # 设备离线时云端返回的环境数据必然是旧值，这次请求就是白跑的
            view["envView"] = view.get("envView") or previous.get("envView")
            return code, view

        try:
            view["envView"] = await self.client.get_env_view(code)
        except ChuanglvjiaApiError as err:
            self._note_failure(code, "环境数据", err)
            view["envView"] = view.get("envView") or previous.get("envView")
        else:
            self._note_success(code, "环境数据")
        return code, view

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        try:
            devices = await self._async_devices()
            result: dict[str, dict[str, Any]] = {}
            for dev in devices:
                item = await self._async_device_data(dev)
                if item is not None:
                    code, view = item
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
