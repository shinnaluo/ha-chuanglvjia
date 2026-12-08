"""创绿家云端 API 客户端（基于抓包逆向，供自用集成）。"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from .const import API_BASE, DEFAULT_BIND_NAME

_LOGGER = logging.getLogger(__name__)

REQUEST_TIMEOUT = 20
MAX_ERROR_BODY = 200
# GET 偶发 502 / 超时不该让整轮轮询失败，退避后重试一次即可。
RETRY_DELAY = 0.5
# 登录接口返回这些字样时才算凭证问题；其余业务错误一律按临时故障处理，
# 否则云端一次限流/维护就会把用户推进「需要重新认证」的流程。
_CREDENTIAL_HINTS = ("手机号", "用户不存在", "未注册", "openId", "未授权", "账号")

PATH_LOGIN = "/ae_oss/wx/user/oneKeyEmpower"
PATH_HOME_LIST = "/ae_oss/wx/home/list"
PATH_DEVICE_LIST = "/ae_oss/wx/device/list"
PATH_DEVICE = "/ae_oss/wx/device"
PATH_DEVICE_VIEW = "/ae_oss/wx/device/view/{device_id}"
PATH_PLACE_LIST = "/ae_oss/wx/place/list"
PATH_SEND_INS = "/ae_oss/wx/operate/sendIns"
PATH_ENV_VIEW = "/ae_oss/wx/environmentalData/view/{device_code}"


class ChuanglvjiaError(Exception):
    """基类异常。"""


class ChuanglvjiaAuthError(ChuanglvjiaError):
    """登录失效且无法自动续期。"""


class ChuanglvjiaApiError(ChuanglvjiaError):
    """云端返回业务错误或网络失败。

    retryable 标记「换一次可能就好了」的错误（超时、5xx、429），
    GET 会据此自动重试；业务错误不重试，免得把无效请求刷成风控。
    """

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class ChuanglvjiaClient:
    """异步云端客户端，token 失效时自动重新登录一次。"""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        open_id: str,
        phone: str,
        bind_name: str = DEFAULT_BIND_NAME,
        token: str | None = None,
    ) -> None:
        self._session = session
        self._open_id = open_id
        self._phone = phone
        self._bind_name = bind_name or DEFAULT_BIND_NAME
        self._token = token
        self._login_lock = asyncio.Lock()

    @property
    def token(self) -> str | None:
        return self._token

    async def _raw_request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        with_token: bool = True,
        retries: int = 0,
    ) -> dict[str, Any]:
        """发一次请求；retries>0 时对可重试错误做线性退避。"""
        attempt = 0
        while True:
            try:
                return await self._raw_request_once(
                    method, path, json_body=json_body, with_token=with_token
                )
            except ChuanglvjiaApiError as err:
                if attempt >= retries or not err.retryable:
                    raise
                attempt += 1
                _LOGGER.debug("请求 %s 失败，第 %s 次重试: %s", path, attempt, err)
                await asyncio.sleep(RETRY_DELAY * attempt)

    async def _raw_request_once(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        with_token: bool = True,
    ) -> dict[str, Any]:
        url = API_BASE + path
        headers: dict[str, str] = {
            "content-type": "application/json;charset=UTF-8",
            # 不写版本号：每次发版都要改一次，早晚漂移
            "User-Agent": "HomeAssistant-Chuanglvjia",
        }
        if with_token and self._token:
            headers["tokenwx"] = self._token
        try:
            async with self._session.request(
                method,
                url,
                json=json_body,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as resp:
                # 网关 5xx / 502 时云端返回的是 HTML，必须先判状态码，
                # 否则 json() 抛出的 ValueError 会绕过下面所有异常处理。
                if resp.status != 200:
                    body = (await resp.text())[:MAX_ERROR_BODY]
                    raise ChuanglvjiaApiError(
                        f"HTTP {resp.status}: {body}",
                        retryable=resp.status >= 500 or resp.status == 429,
                    )
                try:
                    data = await resp.json(content_type=None)
                except ValueError as err:
                    raise ChuanglvjiaApiError("云端返回的不是合法 JSON") from err
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise ChuanglvjiaApiError(f"请求失败: {err}", retryable=True) from err

        if not isinstance(data, dict):
            raise ChuanglvjiaApiError(f"响应格式异常: {data!r}")
        return data

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        # 只重试 GET：sendIns 这类写操作重发会变成「同一条指令下发两次」。
        retries = 1 if method == "GET" else 0
        data = await self._raw_request(
            method, path, json_body=json_body, retries=retries
        )
        code = data.get("code")
        if code == 9:
            _LOGGER.info("token 已失效，自动重新登录")
            await self.login()
            data = await self._raw_request(
                method, path, json_body=json_body, retries=retries
            )
            code = data.get("code")
        if code == 9:
            raise ChuanglvjiaAuthError(data.get("message") or "请重新登录")
        if code != 0:
            raise ChuanglvjiaApiError(data.get("message") or f"接口错误 code={code}")
        return data.get("data")

    async def login(self) -> str:
        """用静态 openId + 手机号换 token（无需微信参与）。"""
        async with self._login_lock:
            payload = {
                "name": self._bind_name,
                "openId": self._open_id,
                "sysUser": {"phone": self._phone},
            }
            data = await self._raw_request(
                "POST", PATH_LOGIN, json_body=payload, with_token=False
            )
            if data.get("code") != 0:
                message = str(data.get("message") or "登录失败")
                # 只有明确指向凭证的问题才算认证失败；云端限流、维护这类
                # 临时错误归 ApiError，让下一轮自然重试，而不是弹重认证。
                if any(hint in message for hint in _CREDENTIAL_HINTS):
                    raise ChuanglvjiaAuthError(message)
                raise ChuanglvjiaApiError(f"登录失败: {message}", retryable=True)
            token = (data.get("data") or {}).get("sysUser", {}).get("token")
            if not token:
                raise ChuanglvjiaAuthError("登录响应中没有 token")
            self._token = token
            # 不打印 token 片段：日志会被用户贴到 issue 里
            _LOGGER.debug("创绿家账号登录成功")
            return token

    async def get_homes(self) -> list[dict[str, Any]]:
        data = await self._request("GET", f"{PATH_HOME_LIST}?pageCurrent=1&pageSize=50")
        return list((data or {}).get("list") or [])

    async def get_devices(self) -> list[dict[str, Any]]:
        """拉取全部家庭下的设备（device/list 必须带 homeId）。

        家庭之间互不依赖，并发拉取；单个家庭失败不影响其他家庭，
        但全部失败时抛错，让协调器保留上一轮的设备列表而不是清空。
        """
        homes = await self.get_homes()
        home_ids = [str(home["id"]) for home in homes if home.get("id")]
        if not home_ids:
            return []

        pages = await asyncio.gather(
            *(
                self._request(
                    "GET",
                    f"{PATH_DEVICE_LIST}?pageCurrent=1&pageSize=50&homeId={home_id}",
                )
                for home_id in home_ids
            ),
            return_exceptions=True,
        )

        result: list[dict[str, Any]] = []
        seen: set[str] = set()
        failures: list[BaseException] = []
        for page in pages:
            if isinstance(page, BaseException):
                failures.append(page)
                _LOGGER.debug("某个家庭的设备列表获取失败: %s", page)
                continue
            for dev in (page or {}).get("list") or []:
                code = dev.get("code")
                if code and code not in seen:
                    seen.add(code)
                    result.append(dev)

        if not result and failures:
            raise ChuanglvjiaApiError(f"设备列表获取失败: {failures[0]}", retryable=True)
        return result

    async def get_device_view(self, device_id: str) -> dict[str, Any]:
        data = await self._request("GET", PATH_DEVICE_VIEW.format(device_id=device_id))
        return data or {}

    async def send_ins(self, device_code: str, **fields: Any) -> None:
        body: dict[str, Any] = {"deviceCode": device_code, **fields}
        await self._request("POST", PATH_SEND_INS, json_body=body)

    async def get_places(self) -> list[dict[str, Any]]:
        data = await self._request("GET", PATH_PLACE_LIST)
        return list(data or [])

    async def update_device(self, device_id: str, **fields: Any) -> None:
        """PUT /ae_oss/wx/device，用于修改位置等设备属性。"""
        await self._request("PUT", PATH_DEVICE, json_body={"id": device_id, **fields})

    async def get_env_view(self, device_code: str) -> dict[str, Any] | None:
        """实时环境数据（hcho 等，随设备上报更新）。"""
        data = await self._request("GET", PATH_ENV_VIEW.format(device_code=device_code))
        return data or None
