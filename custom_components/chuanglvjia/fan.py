"""净化器主实体：一个 fan 覆盖 开关 + 四种模式 + 强效 1–4 档。

为什么是 fan 而不是 climate：HA 官方文档明确「独立风扇、吊扇、**空气净化器的风扇**
都用 fan 实体」，climate 是给空调/热泵的。fan 的 preset 接受任意字符串，
四种模式（智能 / 母婴 / 睡眠 / 强效）可以原样显示中文；档位走 percentage，
只在强效下有意义 —— 这与 VeSync(Levoit) 「预设 + 换档进手动模式」是同一套语义。
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ChuanglvjiaConfigEntry
from .const import (
    FAN_PRESETS,
    MODE_SEND_PAYLOADS,
    POWER_OFF_PAYLOAD,
    PRESET_BABY,
    PRESET_SLEEP,
    PRESET_STRONG,
    PRESET_TO_WORK_MODE,
    STRONG_GEAR_MINUTES,
    as_bool,
    gear_from_percentage,
    percentage_from_gear,
    preset_from_state,
)
from .entity import ChuanglvjiaDeviceEntity, async_setup_dynamic_entities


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
        lambda code: [ChuanglvjiaPurifierFan(coordinator, code)],
    )


class ChuanglvjiaPurifierFan(ChuanglvjiaDeviceEntity, FanEntity):
    """除醛仪本体：开关、四模式预设、强效档位。"""

    _attr_translation_key = "purifier"
    _attr_speed_count = len(STRONG_GEAR_MINUTES)
    _attr_preset_modes = FAN_PRESETS
    _attr_supported_features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.PRESET_MODE
        | FanEntityFeature.TURN_ON
        | FanEntityFeature.TURN_OFF
    )
    # 老版本这个实体叫「强效净化」，unique_id 后缀是 strong_fan。
    # 换 key 等于换实体，会让绑定它的自动化/巴法云同步全部失效，
    # 所以 0.13.0 在 __init__ 里做了一次 unique_id 迁移（见 _LEGACY_ENTITY_KEYS）。
    entity_key = "fan"

    @property
    def is_on(self) -> bool | None:
        if not self._device:
            return None
        return as_bool(self._device_status.get("openStatus"))

    @property
    def preset_mode(self) -> str | None:
        return preset_from_state(
            self.work_mode,
            self._device.get("sleepMode"),
            self._device_status.get("openStatus"),
        )

    @property
    def percentage(self) -> int | None:
        """档位只在强效下有意义；其余模式返回 None（前端显示「不适用」而不是 0）。"""
        if self.preset_mode != PRESET_STRONG:
            return None
        return percentage_from_gear(self.gear)

    # ---- 写 ----

    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs: Any,
    ) -> None:
        # 服务调用会把参数塞进 kwargs，两种写法都要认
        pct = kwargs.get("percentage", percentage)
        preset = kwargs.get("preset_mode", preset_mode)
        if preset:
            await self.async_set_preset_mode(preset)
            return
        if pct is not None:
            await self.async_set_percentage(pct)
            return
        if self.is_on is True:
            return
        # 只按开关：保留云端当前模式，显式补 openStatus
        await self.async_send_command(action="开机", openStatus=1)

    async def async_turn_off(self, **kwargs: Any) -> None:
        if as_bool(self._device_status.get("openStatus")) is not True:
            return
        await self.async_send_command(action="关机", **POWER_OFF_PAYLOAD)

    async def async_set_percentage(self, percentage: int) -> None:
        gear = gear_from_percentage(percentage)
        if gear is None:
            # percentage=0 即关机（HA 语义）
            await self.async_turn_off()
            return
        # 调档本身就是「进强效并设到该档」，与 VeSync 换档进手动模式一致
        await self.async_apply_strong_gear(gear)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        if preset_mode == PRESET_STRONG:
            # 沿用当前档位；不在强效时默认 4 档（用户说「强效」就是要最大风）
            await self.async_apply_strong_gear(self.gear or max(STRONG_GEAR_MINUTES))
            return

        if preset_mode == PRESET_SLEEP:
            already_on = as_bool(self._device_status.get("openStatus")) is True
            # 关机后云端 sleepMode 不会清零，只看它会导致「选睡眠没反应」
            if already_on and as_bool(self._device.get("sleepMode")):
                return
            payload: dict[str, int] = {"sleepMode": 1}
            if not already_on:
                payload["openStatus"] = 1
            await self.async_send_command(action="开启睡眠模式", **payload)
            return

        mode_id = PRESET_TO_WORK_MODE.get(preset_mode)
        if mode_id is None:
            return

        # 母婴与睡眠互斥：切模式前先清睡眠，避免两个预设同时为真
        if preset_mode == PRESET_BABY and as_bool(self._device.get("sleepMode")):
            await self.async_send_command(action="关闭睡眠模式", sleepMode=0)
        payload = dict(MODE_SEND_PAYLOADS[mode_id])
        if as_bool(self._device_status.get("openStatus")) is not True:
            payload["openStatus"] = 1
        await self.async_send_command(action=f"切换到{preset_mode}模式", **payload)


# 兼容旧的导入名（外部脚本 / 旧测试可能还引用）
ChuanglvjiaStrongFan = ChuanglvjiaPurifierFan

__all__ = ["ChuanglvjiaPurifierFan", "ChuanglvjiaStrongFan", "async_setup_entry"]
