"""传感器：甲醛浓度（实时）、运行状态、按云端返回情况自动生成的 PM2.5/TVOC/CO₂。

两条原则沿用自成熟集成：
1. device_class 不许造假。甲醛不是 PM2.5，以前把 hcho 标成 pm25 会让长时统计、
   语音查询、能量面板全按 PM2.5 解释它；巴法云兼容改由**独立实体**承担。
2. 冷门/噪音实体默认禁用（参考官方 xiaomi_miio 把 use_time、purify_volume 关掉），
   别让一个状态实体拖着十几个属性把数据库撑大。
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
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

    def _env_entities(code: str) -> list[ChuanglvjiaEnvSensor]:
        """云端这一轮真给了值，才为它建实体。

        重复创建不用在这里挡：async_setup_dynamic_entities 按
        (设备码, entity_key) 记账，同一个实体只会被加进平台一次。
        """
        env = ((coordinator.data or {}).get(code) or {}).get("envView") or {}
        return [
            ChuanglvjiaEnvSensor(coordinator, code, env_key, spec)
            for env_key, spec in ENV_SENSOR_SPECS.items()
            if has_env_value(spec, env.get(env_key))
        ]

    def _entities(code: str) -> list[Any]:
        entities: list[Any] = [
            ChuanglvjiaStatusSensor(coordinator, code),
            ChuanglvjiaDeviceInfoSensor(coordinator, code),
            ChuanglvjiaHchoSensor(coordinator, code),
        ]
        if bemfa_compat:
            entities.append(ChuanglvjiaHchoCompatSensor(coordinator, code))
        entities.extend(_env_entities(code))
        return entities

    async_setup_dynamic_entities(entry, coordinator, async_add_entities, _entities)


class ChuanglvjiaStatusSensor(ChuanglvjiaDeviceEntity, SensorEntity):
    """运行状态摘要（诊断）。

    只留会变的字段：固件/硬件/位置/WiFi 名这类静态信息搬到
    「设备信息」传感器里，避免每次状态刷新都把十几个属性重写一遍。
    """

    _attr_translation_key = "status"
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
        status = self._device_status
        return {
            "workMode": self.work_mode,
            "time": self._device_config.get("time"),
            ATTR_WORK_MODE_STATUS: status.get("workModeStatus"),
            ATTR_WORK_STATUS: status.get("workStatus"),
            ATTR_FAN_STATUS: status.get("fanStatus"),
            ATTR_UPDATE_TIME: status.get("updateDate"),
        }


class ChuanglvjiaDeviceInfoSensor(ChuanglvjiaDeviceEntity, SensorEntity):
    """设备静态信息（诊断，默认禁用）。装机信息不常看，别占主界面。"""

    _attr_translation_key = "device_info"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    entity_key = "device_info"

    @property
    def native_value(self) -> str | None:
        dev = self._device
        if not dev:
            return None
        return dev.get("typeVal") or dev.get("name")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        dev = self._device
        return {
            ATTR_FIRMWARE: dev.get("firmwareVersion"),
            ATTR_HARDWARE: dev.get("hardwareVersion"),
            ATTR_WORK_DURATION: dev.get("workDuration"),
            ATTR_PLACE: dev.get("placeVal"),
            ATTR_WIFI_NAME: dev.get("wifiName"),
        }


class ChuanglvjiaHchoSensor(ChuanglvjiaDeviceEntity, SensorEntity):
    """甲醛浓度（云端实时数据 environmentalData/view，单位 μg/m³）。

    不声明 device_class：HA 的 SensorDeviceClass 里没有 hcho，
    硬塞个 pm25 只会让统计把它当颗粒物。巴法云需要 PM2.5 类别时，
    用单独的兼容实体（下一类），两者读的是同一个值。
    """

    _attr_translation_key = "hcho"
    _attr_native_unit_of_measurement = _UG_PER_M3
    _attr_state_class = SensorStateClass.MEASUREMENT
    entity_key = "hcho"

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


class ChuanglvjiaHchoCompatSensor(ChuanglvjiaDeviceEntity, SensorEntity):
    """甲醛的巴法云兼容副本：device_class 标成 pm25，名字写明是兼容用。

    巴法云只认 temperature/humidity/illuminance/pm25/co2 五类设备，
    甲醛不在其中。与其污染原始实体的语义，不如多给一个明确标注过的副本：
    统计、语音查询都会优先选名字干净的原始实体，巴法云同步这个副本即可。
    """

    _attr_translation_key = "hcho_compat"
    _attr_native_unit_of_measurement = _UG_PER_M3
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_device_class = SensorDeviceClass.PM25
    entity_key = "hcho_compat"

    @property
    def native_value(self) -> float | None:
        return as_float((self._device.get("envView") or {}).get("hcho"))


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
        self._attr_translation_key = env_key
        if spec["unit"]:
            self._attr_native_unit_of_measurement = _ENV_UNITS[spec["unit"]]
            self._attr_state_class = SensorStateClass.MEASUREMENT
        if spec["device_class"]:
            self._attr_device_class = SensorDeviceClass(spec["device_class"])

    @property
    def native_value(self) -> float | None:
        env = self._device.get("envView") or {}
        return as_float(env.get(self.entity_key))
