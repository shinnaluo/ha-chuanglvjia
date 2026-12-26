"""配置流：openId + 手机号 → 自动换 token。"""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    ChuanglvjiaApiError,
    ChuanglvjiaAuthError,
    ChuanglvjiaClient,
)
from .const import (
    CONF_BIND_NAME,
    CONF_OPEN_ID,
    CONF_PHONE,
    CONF_TOKEN,
    DEFAULT_BEMFA_COMPAT,
    DEFAULT_BIND_NAME,
    DEFAULT_PUSH_ENABLED,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
    OPT_BEMFA_COMPAT,
    OPT_PUSH_ENABLED,
    OPT_SCAN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_OPEN_ID): str,
        vol.Required(CONF_PHONE): str,
        vol.Optional(CONF_BIND_NAME, default=DEFAULT_BIND_NAME): str,
    }
)


async def validate_login(
    hass: HomeAssistant, data: dict[str, Any]
) -> tuple[str | None, list[dict[str, Any]]]:
    """尝试登录并拉取设备列表，返回 (token, 设备列表)。

    不往 data 里塞 token：user_input 是 HA 传进来的表单字典，
    原地修改属于隐式副作用，改起来容易踩坑。
    """
    session = async_get_clientsession(hass)
    client = ChuanglvjiaClient(
        session,
        open_id=data[CONF_OPEN_ID].strip(),
        phone=data[CONF_PHONE].strip(),
        bind_name=data.get(CONF_BIND_NAME) or DEFAULT_BIND_NAME,
    )
    await client.login()
    devices = await client.get_devices()
    return client.token, devices


class ChuanglvjiaConfigFlow(ConfigFlow, domain=DOMAIN):
    """配置流。"""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                token, devices = await validate_login(self.hass, user_input)
            except ChuanglvjiaAuthError:
                errors["base"] = "invalid_auth"
            except ChuanglvjiaApiError:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("配置校验失败")
                errors["base"] = "unknown"
            else:
                # openId 是大小写混合的不透明标识，只去空格、不转小写，
                # 否则 reload 后的自动登录可能对不上。
                open_id = user_input[CONF_OPEN_ID].strip()
                phone = user_input[CONF_PHONE].strip()
                await self.async_set_unique_id(open_id)
                self._abort_if_unique_id_configured()
                if not devices:
                    return self.async_abort(reason="no_devices")
                return self.async_create_entry(
                    title=f"创绿家除醛仪（{phone[-4:]}）",
                    data={
                        CONF_OPEN_ID: open_id,
                        CONF_PHONE: phone,
                        CONF_BIND_NAME: user_input.get(CONF_BIND_NAME) or DEFAULT_BIND_NAME,
                        CONF_TOKEN: token,
                    },
                )

        return self.async_show_form(step_id="user", data_schema=USER_SCHEMA, errors=errors)

    async def async_step_reauth(
        self, entry_data: dict[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """改账号信息（换手机号 / openId），不必删掉集成重建。

        以前只能靠 reauth —— 但 reauth 只在 token 失效时才会被触发，
        用户想主动换号是没入口的（质量分级 Gold 里 reconfiguration-flow 就是这条）。
        """
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            merged = {**entry.data, **user_input}
            try:
                token, _devices = await validate_login(self.hass, merged)
            except ChuanglvjiaAuthError:
                errors["base"] = "invalid_auth"
            except ChuanglvjiaApiError:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("修改账号信息失败")
                errors["base"] = "unknown"
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_OPEN_ID: merged[CONF_OPEN_ID].strip(),
                        CONF_PHONE: merged[CONF_PHONE].strip(),
                        CONF_BIND_NAME: merged.get(CONF_BIND_NAME) or DEFAULT_BIND_NAME,
                        CONF_TOKEN: token,
                    },
                )

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_OPEN_ID, default=entry.data.get(CONF_OPEN_ID, "")
                ): str,
                vol.Required(CONF_PHONE, default=entry.data.get(CONF_PHONE, "")): str,
                vol.Optional(
                    CONF_BIND_NAME,
                    default=entry.data.get(CONF_BIND_NAME) or DEFAULT_BIND_NAME,
                ): str,
            }
        )
        return self.async_show_form(
            step_id="reconfigure", data_schema=schema, errors=errors
        )

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            merged = {**entry.data, **user_input}
            try:
                token, _devices = await validate_login(self.hass, merged)
            except ChuanglvjiaAuthError:
                errors["base"] = "invalid_auth"
            except ChuanglvjiaApiError:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("重新登录失败")
                errors["base"] = "unknown"
            else:
                # 用户可能在这里更正了 openId / 手机号，三个字段都要写回，
                # 只回写 token 会让更正永远不生效。
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_OPEN_ID: merged[CONF_OPEN_ID].strip(),
                        CONF_PHONE: merged[CONF_PHONE].strip(),
                        CONF_TOKEN: token,
                    },
                )

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_OPEN_ID, default=entry.data.get(CONF_OPEN_ID, "")
                ): str,
                vol.Required(CONF_PHONE, default=entry.data.get(CONF_PHONE, "")): str,
            }
        )
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=schema, errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return ChuanglvjiaOptionsFlow()


class ChuanglvjiaOptionsFlow(OptionsFlow):
    """选项：轮询间隔、实时推送、巴法云兼容。"""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        schema = vol.Schema(
            {
                vol.Required(
                    OPT_SCAN_INTERVAL,
                    default=self.config_entry.options.get(
                        OPT_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL, max=600)),
                vol.Required(
                    OPT_PUSH_ENABLED,
                    default=self.config_entry.options.get(
                        OPT_PUSH_ENABLED, DEFAULT_PUSH_ENABLED
                    ),
                ): bool,
                vol.Required(
                    OPT_BEMFA_COMPAT,
                    default=self.config_entry.options.get(
                        OPT_BEMFA_COMPAT, DEFAULT_BEMFA_COMPAT
                    ),
                ): bool,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
