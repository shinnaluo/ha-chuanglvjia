"""空调式温控器实体：给巴法云 → 米家 / 小爱用的统一控制入口。

巴法云把 HA 的 climate 实体同步成米家「空调」，小爱侧的协议是
`开关#模式#温度#风速#左右扫风#上下扫风`，模式位 1自动 2制冷 3制热
4送风 5除湿 6睡眠 7节能（cloud.bemfa.com/docs/src/speaker_mi.html）。

设备本身没有温度设定能力，所以这里**不声明** TARGET_TEMPERATURE：
米家上调温度会被直接忽略，能在小爱里用的是 开关 / 模式 / 风速。
"""
from __future__ import annotations

from homeassistant.components.climate import (
    PRESET_NONE,
    PRESET_SLEEP,
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ChuanglvjiaConfigEntry
from .const import (
    CLIMATE_MODE_MAP,
    MODE_SEND_PAYLOADS,
    POWER_OFF_PAYLOAD,
    STRONG_GEAR_MINUTES,
    as_bool,
)
from .entity import ChuanglvjiaDeviceEntity, async_setup_dynamic_entities

# workMode ↔ HVACMode（映射表在 const.py，纯数据、可单测）
_MODE_TO_HVAC = {mode: HVACMode(hvac) for mode, hvac in CLIMATE_MODE_MAP.items()}
_HVAC_TO_MODE = {hvac: mode for mode, hvac in CLIMATE_MODE_MAP.items()}
_FAN_MODES = [f"{gear}档" for gear in sorted(STRONG_GEAR_MINUTES)]


def _fan_gear(fan_mode: str) -> int | None:
    """把「2档」解析成 2；认不出来返回 None（脏值不要乱发指令）。"""
    digits = "".join(ch for ch in fan_mode if ch.isdigit())
    if not digits:
        return None
    gear = int(digits)
    return gear if gear in STRONG_GEAR_MINUTES else None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ChuanglvjiaConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data.data_coordinator
    async_setup_dynamic_entities(
        entry,
        coordinator,
        async_add_entities,
        lambda code: [ChuanglvjiaClimate(coordinator, code)],
    )


class ChuanglvjiaClimate(ChuanglvjiaDeviceEntity, ClimateEntity):
    """开/关 + 智能·强效·母婴 + 强效档位 + 睡眠预设。

    与现有的 switch / select / fan 是**同一份云端状态的不同入口**，
    不存在独立状态：读的都是设备上报值，写的都是同一组报文。
    """

    _attr_name = "空气净化"
    entity_key = "climate"

    _attr_hvac_modes = [
        HVACMode.OFF,
        HVACMode.AUTO,  # 智能
        HVACMode.FAN_ONLY,  # 强效
        HVACMode.DRY,  # 母婴
    ]
    _attr_fan_modes = _FAN_MODES
    _attr_preset_modes = [PRESET_NONE, PRESET_SLEEP]
    _attr_supported_features = (
        ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
        | ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.PRESET_MODE
    )

    # ---- 读 ----

    @property
    def hvac_mode(self) -> HVACMode | None:
        if not self._device:
            return None
        if as_bool(self._device_status.get("openStatus")) is not True:
            return HVACMode.OFF
        return _MODE_TO_HVAC.get(self.work_mode)

    @property
    def fan_mode(self) -> str | None:
        gear = self.gear
        return f"{gear}档" if gear else None

    @property
    def preset_mode(self) -> str | None:
        if not self._device:
            return None
        return PRESET_SLEEP if as_bool(self._device.get("sleepMode")) else PRESET_NONE

    # ---- 写 ----

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.OFF:
            await self.async_send_command(action="关机", **POWER_OFF_PAYLOAD)
            return
        if hvac_mode == HVACMode.FAN_ONLY:
            # 强效需要档位：沿用当前档位，没在强效时默认 2 档（30 分钟）
            await self.async_apply_strong_gear(self.gear or 2)
            return

        mode_id = _HVAC_TO_MODE.get(hvac_mode)
        if mode_id is None:
            # 制冷 / 制热 / 节能等设备没有的模式，静默忽略
            return
        payload = dict(MODE_SEND_PAYLOADS[mode_id])
        if as_bool(self._device_status.get("openStatus")) is not True:
            payload["openStatus"] = 1
        await self.async_send_command(action="切换工作模式", **payload)

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        gear = _fan_gear(fan_mode)
        if gear is None:
            return
        # 设风速本身即"进入强效并调到该档"
        await self.async_apply_strong_gear(gear)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        value = 1 if preset_mode == PRESET_SLEEP else 0
        await self.async_send_command(action="设置睡眠模式", sleepMode=value)

    async def async_turn_on(self) -> None:
        if self.hvac_mode != HVACMode.OFF:
            return
        # 关机报文会把 workMode 复位，开机统一回到智能模式
        await self.async_set_hvac_mode(HVACMode.AUTO)

    async def async_turn_off(self) -> None:
        if self.hvac_mode == HVACMode.OFF:
            return
        await self.async_set_hvac_mode(HVACMode.OFF)