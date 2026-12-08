"""云端 WebSocket 推送客户端。

只做一件事：维护一条到厂商云的长连接，把下行帧交给回调，数据本身不落地。

协议要点（逆向自官方小程序 v83，见 README「实时推送」）：
- 地址 wss://air.chuanglvjia.cn/ae_ins/hchoWebSocket
- 连上即发 {"keys": ["设备码", ...]} 完成订阅（多台设备共用一条连接）
- 每 120 秒发一个字面量 "1" 作应用层心跳
- 下行 {"id": 设备码, "object": {...}, "subType": 2, "type": 1}，约 3 秒一帧
- 无需 token / openId：凭设备码即可订阅（厂商接口的已知瑕疵，README 有说明）

为什么不复用轮询的 60 秒节奏：实测 3 秒一帧，比轮询快 20 倍；
但这是小程序私有长连接，随时可能失效，所以调用方必须保留轮询兜底。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time

import aiohttp

from .const import (
    PUSH_HEARTBEAT_INTERVAL,
    PUSH_RECONNECT_MAX,
    PUSH_RECONNECT_MIN,
    PUSH_URL,
    parse_push_payload,
)

_LOGGER = logging.getLogger(__name__)


class ChuanglvjiaPushClient:
    """一条推送长连接，断线自动重连。

    退避策略：2 秒起、翻倍到 60 秒，连上成功即归零。云端抖动或本机断网时
    不会疯狂重连；恢复后最多等 60 秒就能重连上，比 60 秒一轮的轮询还快。
    """

    def __init__(
        self,
        session: aiohttp.ClientSession,
        on_message,
        codes: list[str] | None = None,
        url: str = PUSH_URL,
        heartbeat: int = PUSH_HEARTBEAT_INTERVAL,
    ) -> None:
        self._session = session
        self._on_message = on_message
        self._url = url
        self._heartbeat = heartbeat
        self._codes = sorted({str(code) for code in codes or []})
        self._task: asyncio.Task[None] | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._stopped = False

        # 诊断用的运行计数，只增不减，由 diagnostics 读取
        self.connected = False
        self.message_count = 0
        self.reconnect_count = 0
        self.last_error: str | None = None
        self.last_message_at: float | None = None

    @property
    def url(self) -> str:
        return self._url

    @property
    def codes(self) -> list[str]:
        return self._codes

    @property
    def last_message_age(self) -> float | None:
        """距上一帧数据的秒数，没收到过返回 None。"""
        if self.last_message_at is None:
            return None
        return round(time.monotonic() - self.last_message_at, 1)

    async def async_start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        if not self._codes:
            _LOGGER.debug("没有设备码，跳过推送连接")
            return
        self._stopped = False
        self._task = asyncio.create_task(self._async_run())

    async def async_stop(self) -> None:
        """停止并关闭连接。卸载集成时调用，可重复调用。"""
        self._stopped = True
        if self._ws is not None and not self._ws.closed:
            await self._ws.close()
        self._ws = None
        self.connected = False
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 - 关闭阶段的异常不值得抛给上层
                pass

    async def async_update_codes(self, codes: list[str]) -> None:
        """设备增减后更新订阅。重新连一次最省事，也避免服务端不认增量 keys。"""
        new = sorted({str(code) for code in codes})
        if new == self._codes:
            return
        self._codes = new
        if not new:
            await self.async_stop()
            return
        if self._ws is not None and not self._ws.closed:
            # 主动断开，由重连循环带着新的 keys 重新订阅
            await self._ws.close()
        else:
            await self.async_start()

    async def _async_run(self) -> None:
        backoff = PUSH_RECONNECT_MIN
        while not self._stopped:
            try:
                await self._async_connected()
                backoff = PUSH_RECONNECT_MIN
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 - 长连接任何异常都只该触发重连
                self.last_error = f"{type(err).__name__}: {err}"
                self.connected = False
                _LOGGER.debug("推送连接中断: %s", self.last_error)
            if self._stopped:
                break
            self.reconnect_count += 1
            _LOGGER.debug("推送 %s 秒后重连（第 %s 次）", backoff, self.reconnect_count)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, PUSH_RECONNECT_MAX)

    async def _async_connected(self) -> None:
        async with self._session.ws_connect(self._url, heartbeat=30) as ws:
            self._ws = ws
            self.connected = True
            self.last_error = None
            _LOGGER.info("已连上云端推送（订阅 %s 台设备）", len(self._codes))
            await ws.send_str(json.dumps({"keys": self._codes}))

            heartbeat = asyncio.create_task(self._async_heartbeat(ws))
            try:
                async for msg in ws:
                    if msg.type == aiohttp.WSMsgType.TEXT:
                        self._handle(msg.data)
                    elif msg.type in (
                        aiohttp.WSMsgType.CLOSED,
                        aiohttp.WSMsgType.CLOSE,
                        aiohttp.WSMsgType.ERROR,
                    ):
                        break
            finally:
                heartbeat.cancel()
                self.connected = False
                self._ws = None

    async def _async_heartbeat(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        """应用层心跳：小程序发的是文本 "1"，不是协议层 ping 帧。"""
        while True:
            await asyncio.sleep(self._heartbeat)
            if ws.closed:
                return
            await ws.send_str("1")

    def _handle(self, text: str) -> None:
        parsed = parse_push_payload(text)
        if parsed is None:
            # 心跳回声/未知帧：debug 级别即可，别把日志刷满
            _LOGGER.debug("推送收到非数据帧: %.80s", text)
            return
        code, data = parsed
        self.message_count += 1
        self.last_message_at = time.monotonic()
        try:
            self._on_message(code, data)
        except Exception:  # noqa: BLE001 - 回调里的错误不能打断长连接
            _LOGGER.exception("处理推送数据失败（设备 %s）", code)


__all__ = ["ChuanglvjiaPushClient"]
