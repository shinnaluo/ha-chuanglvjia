"""空调式温控器实体：给巴法云 → 米家 / 小爱用的统一控制入口。

巴法云把 HA 的 climate 实体同步成米家「空调」，小爱侧的协议是
`开关#模式#温度#风速#左右扫风#上下扫风`，模式位 1自动 2制冷 3制热
4送风 5除湿 6睡眠 7节能（cloud.bemfa.com/docs/src/speaker_mi.html）。

设备本身没有温度设定能力，所以这里**不声明** TARGET_TEMPERATURE：
米家上调温度会被直接忽略，能在小爱里用的是 开关 / 模式 / 风速。
"""
from __future__ import annotations

import logging

from homeassistant.components.climate import (
    PRESET_NONE,
    PRESET_SLEEP,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ChuanglvjiaConfigEntry
from .const import (
    BABY_WORK_MODE,
    CLIMATE_MODE_MAP,
    CLIMATE_PRESET_BABY,
    HVAC_TO_WORK_MODE,
    MODE_SEND_PAYLOADS,
    POWER_OFF_PAYLOAD,
    STRONG_GEAR_MINUTES,
    as_bool,
    gear_from_fan_mode,
)
from .entity import ChuanglvjiaDeviceEntity, async_setup_dynamic_entities

_LOGGER = logging.getLogger(__name__)

# workMode → HVACMode（映射表在 const.py，纯数据、可单测）
_MODE_TO_HVAC = {mode: HVACMode(hvac) for mode, hvac in CLIMATE_MODE_MAP.items()}
# HVACMode → workMode 单独一张表：母婴在 _MODE_TO_HVAC 里也指向 auto，
# 直接反查会得到 4，点「自动」就会误进母婴。
_HVAC_TO_MODE = {HVACMode(hvac): mode for hvac, mode in HVAC_TO_WORK_MODE.items()}
_FAN_MODES = [f"{gear}档" for gear in sorted(STRONG_GEAR_MINUTES)]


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
    """设备的四种工作模式：智能 / 强效 / 母婴 / 睡眠。

    这是**兼容实体**，不是主实体：HA 里空气净化器归 fan（见 fan.py），
    climate 是给空调/热泵的。保留它只是因为巴法云的空调协议（005）
    是唯一能把「模式」送进米家的一条路，且小爱有现成的空调语料。

    新装用户默认不启用（老用户注册项里的启用状态不受影响）：
    免得一个净化器在设备页同时冒出「空气净化」和「温控器」两张卡。

    HA 的 hvac_mode 只能用枚举值，前端文案是官方翻译（自动、仅送风），改不成中文；
    所以模式拆成两类：智能、强效放 hvac_mode（自动、仅送风），
    母婴、睡眠放 preset（预设名可以随便写，能原样显示「母婴」「睡眠」）。
    档位只在强效下有意义，走 fan_mode（1–4 档）。
    """

    _attr_translation_key = "climate"
    _attr_entity_registry_enabled_default = False
    entity_key = "climate"

    # HA 2026 起，climate 写状态时会无条件读取 min_temp/max_temp，而这两个默认值
    # 要靠 native_temperature_unit 做单位换算。不声明单位 → AttributeError，
    # 实体在加入的瞬间被丢掉，界面上什么也看不到（日志里是 Error adding entity）。
    # 这里只给单位，不声明 TARGET_TEMPERATURE 特性，所以不会凭空长出调温能力。
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS

    _attr_hvac_modes = [
        HVACMode.OFF,
        HVACMode.AUTO,  # 智能（母婴在这一档时靠预设区分）
        HVACMode.FAN_ONLY,  # 强效
    ]
    _attr_fan_modes = _FAN_MODES
    # 母婴是 workMode 4，睡眠是设备顶层 sleepMode 字段，两者都不占 hvac_mode
    _attr_preset_modes = [PRESET_NONE, CLIMATE_PRESET_BABY, PRESET_SLEEP]
    _attr_supported_features = (
        ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
        | ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.PRESET_MODE
    )

    def __init__(self, coordinator, device_code: str) -> None:
        super().__init__(coordinator, device_code)
        # 未知 workMode 只告警一次，避免 60 秒一轮把日志刷满
        self._unknown_modes: set[int | None] = set()

    # ---- 读 ----

    @property
    def hvac_mode(self) -> HVACMode | None:
        if not self._device:
            return None
        if as_bool(self._device_status.get("openStatus")) is not True:
            return HVACMode.OFF
        mode = self.work_mode
        mapped = _MODE_TO_HVAC.get(mode)
        if mapped is None:
            # 固件多出模式、或字段格式变了：不能返回 None，
            # 否则卡片显示 unknown 且 turn_on 的判空逻辑会跟着失效。
            # 退回到 auto（= 智能）并在日志里说清楚，只报一次。
            self._note_unknown_mode(mode)
            return HVACMode.AUTO
        return mapped

    def _note_unknown_mode(self, mode: int | None) -> None:
        if mode in self._unknown_modes:
            return
        self._unknown_modes.add(mode)
        _LOGGER.warning(
            "设备 %s 上报的工作模式 %r 不在已知映射里（%s），温控器暂按「智能」显示",
            self.device_code,
            mode,
            sorted(_MODE_TO_HVAC),
        )

    @property
    def hvac_action(self) -> HVACAction | None:
        """设备只会净化送风，开机即为 FAN，关机为 OFF。"""
        if self.hvac_mode == HVACMode.OFF:
            return HVACAction.OFF
        return HVACAction.FAN

    @property
    def fan_mode(self) -> str | None:
        gear = self.gear
        return f"{gear}档" if gear else None

    @property
    def preset_mode(self) -> str | None:
        if not self._device:
            return None
        if as_bool(self._device_status.get("openStatus")) is not True:
            # 关机后云端 sleepMode 不会自动清零，继续返回 sleep 会让米家
            # 显示「睡眠中」而设备实际已关，状态自相矛盾。
            return None
        if as_bool(self._device.get("sleepMode")):
            return PRESET_SLEEP
        if self.work_mode == BABY_WORK_MODE:
            return CLIMATE_PRESET_BABY
        return PRESET_NONE

    # ---- 写 ----

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.OFF:
            await self.async_send_command(action="关机", **POWER_OFF_PAYLOAD)
            return
        if hvac_mode == HVACMode.FAN_ONLY:
            # 强效需要档位：沿用当前档位；不在强效时按最高档（与风扇实体一致，
            # 「说强效就是要最大风」，两个入口不能一个给 2 档一个给 4 档）
            await self.async_apply_strong_gear(self.gear or max(STRONG_GEAR_MINUTES))
            return

        mode_id = _HVAC_TO_MODE.get(hvac_mode)
        if mode_id is None:
            # 制冷 / 制热 / 节能等设备没有的模式，静默忽略
            _LOGGER.debug("设备 %s 不支持模式 %s，已忽略", self.device_code, hvac_mode)
            return
        payload = dict(MODE_SEND_PAYLOADS[mode_id])
        if as_bool(self._device_status.get("openStatus")) is not True:
            payload["openStatus"] = 1
        await self.async_send_command(action="切换工作模式", **payload)

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        gear = gear_from_fan_mode(fan_mode)
        if gear is None:
            _LOGGER.warning(
                "设备 %s 收到无法识别的风速值 %r（支持 %s），已忽略",
                self.device_code,
                fan_mode,
                _FAN_MODES,
            )
            return
        # 设风速本身即"进入强效并调到该档"
        await self.async_apply_strong_gear(gear)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """预设即设备的两种「附加模式」：母婴（workMode 4）与睡眠（sleepMode）。"""
        if preset_mode == CLIMATE_PRESET_BABY:
            payload = dict(MODE_SEND_PAYLOADS[BABY_WORK_MODE])
            if as_bool(self._device_status.get("openStatus")) is not True:
                payload["openStatus"] = 1
            # 母婴与睡眠互斥：先清睡眠，再切模式，避免两个预设同时为真
            if as_bool(self._device.get("sleepMode")):
                await self.async_send_command(action="关闭睡眠模式", sleepMode=0)
            await self.async_send_command(action="切换母婴模式", **payload)
            return

        if preset_mode == PRESET_SLEEP:
            payload: dict[str, int] = {"sleepMode": 1}
            if as_bool(self._device_status.get("openStatus")) is not True:
                # 关机时只写 sleepMode 不会开机，预设会立刻读回「无」
                payload["openStatus"] = 1
            await self.async_send_command(action="设置睡眠模式", **payload)
            return

        # 选「无」：把睡眠关掉；若停在母婴，退回智能（强效保持不动，档位还有意义）
        if as_bool(self._device.get("sleepMode")):
            await self.async_send_command(action="关闭睡眠模式", sleepMode=0)
        # 关机报文会把 workMode 固定写成 4，关机态不能据此当成母婴；
        # 否则选「无」会补 openStatus=1，把已经关机的设备误开机。
        if (
            self.work_mode == BABY_WORK_MODE
            and as_bool(self._device_status.get("openStatus")) is True
        ):
            payload = dict(MODE_SEND_PAYLOADS[0])
            await self.async_send_command(action="切换工作模式", **payload)

    async def async_turn_on(self) -> None:
        # 判据用 openStatus 而不是 hvac_mode：未知模式时 hvac_mode 会兜底成
        # AUTO，若拿它判空就会出现「设备明明关着、点开关却没反应」。
        if as_bool(self._device_status.get("openStatus")) is True:
            return
        # 关机报文会把 workMode 复位，开机统一回到智能模式
        await self.async_set_hvac_mode(HVACMode.AUTO)

    async def async_turn_off(self) -> None:
        if as_bool(self._device_status.get("openStatus")) is not True:
            return
        await self.async_set_hvac_mode(HVACMode.OFF)