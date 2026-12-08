"""传感器：甲醛浓度（实时）、运行状态、按云端返回情况自动生成的 PM2.5/TVOC/CO₂。"""
from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

try:  # 新版 HA 把浓度/比例单位迁到 UnitOfDensity / UnitOfRatio，
    # 旧的 CONCENTRATION_* 常量已标废弃（2027.8 移除），新版上别再用。
    from homeassistant.const import UnitOfDensity, UnitOfRatio

    _UG_PER_M3 = UnitOfDensity.MICROGRAMS_PER_CUBIC_METER
    _PPM = UnitOfRatio.PARTS_PER_MILLION
except ImportError:  # 老版本 HA 只有旧常量
    from homeassistant.const import (
        CONCENTRATION_MICROGRAMS_PER_CUBIC_METER as _UG_PER_M3,
        CONCENTRATION_PARTS_PER_MILLION as _PPM,
    )

from . import ChuanglvjiaConfigEntry
from .const import (
    ATTR_FAN_STATUS,
    ATTR_FIRMWARE,
    ATTR_HARDWARE,
    ATTR_PLACE,
    ATTR_UPDATE_TIME,
    ATTR_WIFI_NAME,
    ATTR_WORK_DURATION,
    ATTR_WORK_MODE_STATUS,
    ATTR_WORK_STATUS,
    DEFAULT_BEMFA_COMPAT,
    ENV_SENSOR_SPECS,
    OPT_BEMFA_COMPAT,
    STRONG_WORK_MODE,
    WORK_MODES,
    as_bool,
    as_float,
    as_int,
    has_env_value,
)
from .entity import ChuanglvjiaDeviceEntity, async_setup_dynamic_entities

# const.py 里只存单位 token，真正的单位字符串取自 HA 的常量，保证与设备类别校验一致
_ENV_UNITS = {
    "ugm3": _UG_PER_M3,
    "ppm": _PPM,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ChuanglvjiaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.data_coordinator
    bemfa_compat = entry.options.get(OPT_BEMFA_COMPAT, DEFAULT_BEMFA_COMPAT)
    # 已经建过的 (deviceCode, envKey)，防止每轮刷新重复添加
    created_env: set[tuple[str, str]] = set()

    def _env_entities(code: str) -> list[ChuanglvjiaEnvSensor]:
        """云端这一轮真给了值，才为它建实体。"""
        env = ((coordinator.data or {}).get(code) or {}).get("envView") or {}
        entities: list[ChuanglvjiaEnvSensor] = []
        for env_key, spec in ENV_SENSOR_SPECS.items():
            if (code, env_key) in created_env:
                continue
            if not has_env_value(spec, env.get(env_key)):
                continue
            created_env.add((code, env_key))
            entities.append(ChuanglvjiaEnvSensor(coordinator, code, env_key, spec))
        return entities

    async_setup_dynamic_entities(
        entry,
        coordinator,
        async_add_entities,
        lambda code: [
            ChuanglvjiaStatusSensor(coordinator, code),
            ChuanglvjiaHchoSensor(coordinator, code, bemfa_compat),
            *_env_entities(code),
        ],
    )

    @callback
    def _pick_up_env_later() -> None:
        """首轮环境数据没拿到（云端抖动）时，后续轮次出现就补建。"""
        new_entities: list[ChuanglvjiaEnvSensor] = []
        for code in coordinator.data or {}:
            new_entities.extend(_env_entities(code))
        if new_entities:
            async_add_entities(new_entities)

    entry.async_on_unload(coordinator.async_add_listener(_pick_up_env_later))


class ChuanglvjiaStatusSensor(ChuanglvjiaDeviceEntity, SensorEntity):
    """运行状态摘要（诊断）。"""

    _attr_name = "运行状态"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    entity_key = "status"

    @property
    def native_value(self) -> str | None:
        status = self._device_status
        if not status:
            return None
        open_flag = as_bool(status.get("openStatus"))
        open_val = status.get("openStatusVal") or ("开机" if open_flag else "关机")
        if open_flag is not True:
            return open_val

        extras = []
        work_status = as_int(status.get("workStatus"))
        if work_status == 1:
            extras.append("运行中")
        elif work_status == 0:
            extras.append("待机")
        if as_int(status.get("workModeStatus")) == 3:
            extras.append("定时中")
        suffix = f"（{'、'.join(extras)}）" if extras else ""

        mode_part = ""
        mode = self.work_mode
        if mode in WORK_MODES:
            mode_part = f" {WORK_MODES[mode]}"
            if mode == STRONG_WORK_MODE and self.gear:
                mode_part = f" 强效{self.gear}档"
        return f"{open_val}{mode_part}{suffix}"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        dev = self._device
        status = self._device_status
        return {
            "workMode": self.work_mode,
            "time": self._device_config.get("time"),
            ATTR_WORK_MODE_STATUS: status.get("workModeStatus"),
            ATTR_WORK_STATUS: status.get("workStatus"),
            ATTR_FAN_STATUS: status.get("fanStatus"),
            ATTR_FIRMWARE: dev.get("firmwareVersion"),
            ATTR_HARDWARE: dev.get("hardwareVersion"),
            ATTR_WORK_DURATION: dev.get("workDuration"),
            ATTR_PLACE: dev.get("placeVal"),
            ATTR_WIFI_NAME: dev.get("wifiName"),
            ATTR_UPDATE_TIME: status.get("updateDate"),
        }


class ChuanglvjiaHchoSensor(ChuanglvjiaDeviceEntity, SensorEntity):
    """甲醛浓度（云端实时数据 environmentalData/view，单位 μg/m³）。

    bemfa_compat=True 时 device_class=pm25（巴法云免补丁可识别，显示为PM2.5）；
    False 时不声明 device_class——"hcho" 不是合法的 SensorDeviceClass，
    声明了 HA 只会记一条 unknown device class 告警，反而不如留空。
    """

    _attr_name = "甲醛浓度"
    _attr_native_unit_of_measurement = _UG_PER_M3
    _attr_state_class = SensorStateClass.MEASUREMENT
    entity_key = "hcho"

    def __init__(self, coordinator, device_code: str, bemfa_compat: bool) -> None:
        super().__init__(coordinator, device_code)
        self._attr_device_class = SensorDeviceClass.PM25 if bemfa_compat else None

    @property
    def _env(self) -> dict[str, Any] | None:
        return self._device.get("envView")

    @property
    def native_value(self) -> float | None:
        return as_float((self._env or {}).get("hcho"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        env = self._env or {}
        return {
            ATTR_UPDATE_TIME: env.get("updateDate"),
            "newData": env.get("newData"),
        }


class ChuanglvjiaEnvSensor(ChuanglvjiaDeviceEntity, SensorEntity):
    """环境数据里的其他指标（PM2.5 / TVOC / CO₂），口径见 ENV_SENSOR_SPECS。"""

    def __init__(
        self,
        coordinator,
        device_code: str,
        env_key: str,
        spec: dict[str, Any],
    ) -> None:
        # entity_key 决定 unique_id，必须在 super().__init__ 之前赋值
        self.entity_key = env_key
        self._spec = spec
        super().__init__(coordinator, device_code)
        self._attr_name = spec["name"]
        if spec["unit"]:
            self._attr_native_unit_of_measurement = _ENV_UNITS[spec["unit"]]
            self._attr_state_class = SensorStateClass.MEASUREMENT
        if spec["device_class"]:
            self._attr_device_class = SensorDeviceClass(spec["device_class"])

    @property
    def native_value(self) -> float | None:
        env = self._device.get("envView") or {}
        return as_float(env.get(self.entity_key))