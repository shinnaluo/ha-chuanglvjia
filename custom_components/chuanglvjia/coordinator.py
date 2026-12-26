"""数据更新协调器。"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ChuanglvjiaApiError, ChuanglvjiaAuthError, ChuanglvjiaClient, ChuanglvjiaError
from .const import (
    COMMAND_SETTLE_DELAY,
    CONF_TOKEN,
    DEFAULT_SCAN_INTERVAL,
    DEVICE_LIST_TTL,
    DOMAIN,
    MAX_CONCURRENT_REQUESTS,
    PLACES_TTL,
    STALE_DEVICE_ROUNDS,
    as_bool,
    device_capabilities,
    fallback_device_view,
    keep_env_when_offline,
    parse_places,
    should_query_offline_device,
)

_LOGGER = logging.getLogger(__name__)

# 下发报文的字段各属于哪一层，乐观更新时按这里归位。
# openStatus / workModeStatus / childrenLockStatus 在 deviceStatus，
# workMode / time(档位编码) 在 deviceConfig，sleepMode 在设备顶层。
_STATUS_FIELDS = frozenset({"openStatus", "workModeStatus", "childrenLockStatus"})
_CONFIG_FIELDS = frozenset({"workMode", "time"})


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
            # 数据没变就不通知实体：60 秒一轮、每轮都是新 dict，
            # 默认行为会把 state 原样重写一遍，长跑下来全是数据库写入。
            always_update=False,
        )
        self.client = client
        self._entry = entry
        self._devices: list[dict[str, Any]] = []
        self._devices_at = 0.0
        self._places: dict[str, str] = {}
        self._places_at = 0.0
        # 已经报警过的 (deviceCode, 项目)：同样的失败只 warning 一次
        self._reported: set[tuple[str, str]] = set()
        # 每台设备一把指令锁：四个入口（开关/选择器/风扇/温控器）+
        # 巴法云并发下发时，报文必须串行，否则会交错成「只生效一半」。
        self._locks: dict[str, asyncio.Lock] = {}
        # 指令后的延迟刷新任务，连续下指令时去抖成一次
        self._settle_task: asyncio.Task[None] | None = None
        # 每台设备已轮询的轮次，用于给离线设备降频
        self._rounds: dict[str, int] = {}
        # 连续几轮在云端设备列表里找不到的设备码（判定陈旧设备用）
        self._missing_rounds: dict[str, int] = {}
        # 本轮是否真的重拉了设备列表（缓存命中时不能据此判「设备没了」）
        self._devices_refreshed = False
        # 限制同时在飞的请求数，见 MAX_CONCURRENT_REQUESTS
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)
        # 云端推送长连接（可选，见 push.py）
        self._pusher: Any | None = None

    @property
    def pusher(self) -> Any | None:
        return self._pusher

    def async_set_pusher(self, pusher: Any | None) -> None:
        self._pusher = pusher

    @property
    def device_codes(self) -> list[str]:
        """当前快照里的设备码，推送订阅用。"""
        return [str(code) for code in (self.data or {})]

    def capabilities(self, code: str) -> frozenset[str]:
        """这台设备上报了哪些可选能力（纯函数在 const.py，可脱离 HA 单测）。"""
        return device_capabilities((self.data or {}).get(code) or {})

    def async_handle_push(self, code: str, values: dict[str, Any]) -> None:
        """把推送帧并进环境数据，只通知实体，不动轮询计时器。

        这里不能用 async_set_updated_data：它会重置 update_interval 的计时，
        3 秒一帧的推送会让 60 秒的轮询永远轮不到，开关状态/档位就全僵住了。
        推送只带甲醛这类实时值，状态字段仍然由轮询负责。
        """
        data = self.data or {}
        item = data.get(code)
        if not item or not values:
            return
        env = dict(item.get("envView") or {})
        changed = False
        for key, value in values.items():
            if env.get(key) == value:
                continue
            if not isinstance(value, (int, float, str, bool)) and value is not None:
                # 嵌套结构不属于环境数据，别塞进实体属性
                continue
            env[key] = value
            changed = True
        if not changed:
            return
        item["envView"] = env
        self.async_update_listeners()


    def device_lock(self, code: str) -> asyncio.Lock:
        """同一台设备的报文串行化。锁本身没有状态，按需创建即可。"""
        lock = self._locks.get(code)
        if lock is None:
            lock = self._locks[code] = asyncio.Lock()
        return lock

    def apply_optimistic(self, code: str, fields: dict[str, Any]) -> None:
        """把刚下发的字段先写进本地快照，界面立即响应。

        只是临时覆盖：设备把新状态写回云端后，schedule_settle_refresh
        拉到的真实值会把它替换掉。字段层级按 _STATUS_FIELDS / _CONFIG_FIELDS 归位，
        认不出的落到设备顶层（sleepMode 就是这一层）。
        """
        data = dict(self.data or {})
        item = dict(data.get(code) or {})
        if not item:
            return
        status = dict(item.get("deviceStatus") or {})
        config = dict(item.get("deviceConfig") or {})
        for key, value in fields.items():
            if key in _STATUS_FIELDS:
                status[key] = value
            elif key in _CONFIG_FIELDS:
                config[key] = value
            else:
                item[key] = value
        item["deviceStatus"] = status
        item["deviceConfig"] = config
        data[code] = item
        self.async_set_updated_data(data)

    def schedule_settle_refresh(self) -> None:
        """指令下发后延迟刷新一次，等设备把新状态写回云端。

        以前这里是 await sleep(1.5) + refresh，整个 service call 被阻塞
        两秒左右；巴法云是同步等 service 返回的，小爱那边就成了「说完要停
        两秒才应声」。现在改成后台任务，而且连续下指令只刷新一次。
        """
        if self._settle_task is not None and not self._settle_task.done():
            self._settle_task.cancel()
        self._settle_task = self.hass.async_create_task(self._async_settle_refresh())

    async def _async_settle_refresh(self) -> None:
        try:
            await asyncio.sleep(COMMAND_SETTLE_DELAY)
            await self.async_refresh()
        except asyncio.CancelledError:
            # 被下一条指令顶掉，交给新任务收尾
            raise
        except Exception:  # noqa: BLE001 - 后台任务里的异常必须自己吞掉，否则只留下一条 traceback
            _LOGGER.exception("指令后的延迟刷新失败")

    def async_cancel_pending_refresh(self) -> None:
        """卸载时取消未完成的刷新，避免 entry 已经没了还在跑。"""
        if self._settle_task is not None and not self._settle_task.done():
            self._settle_task.cancel()
        self._settle_task = None

    @property
    def places(self) -> dict[str, str]:
        """位置 id → 名称（账号级，供「设备位置」选择器使用）。"""
        return self._places

    @property
    def active_failures(self) -> list[str]:
        """当前仍处于失败状态的项目，诊断时用来判断问题在云端还是设备。"""
        return sorted(f"{scope}/{what}" for scope, what in self._reported)

    async def async_places(self) -> dict[str, str]:
        """带缓存地拉位置列表。

        之前只在平台 setup 时拉一次：失败就一直空到重启，小程序里新增的位置
        也永远不出现。现在按 TTL 刷新，失败时保留旧缓存并在下一轮重试。
        """
        now = time.monotonic()
        if self._places and now - self._places_at <= PLACES_TTL:
            return self._places
        try:
            places = await self.client.get_places()
        except ChuanglvjiaError as err:
            # 账号级请求，不针对某台设备，scope 用 * 占位
            self._note_failure("*", "位置列表", err)
            if self._places:
                # 已经有旧列表就继续用，按 TTL 退避，别每轮都去撞失败的接口
                self._places_at = now
            return self._places
        self._note_success("*", "位置列表")
        parsed = parse_places(places)
        if parsed:
            self._places = parsed
            self._places_at = now
        return self._places

    async def _async_devices(self) -> list[dict[str, Any]]:
        """家庭 + 设备列表带缓存，避免每轮轮询都重拉（多设备时请求量线性增长）。"""
        now = time.monotonic()
        if not self._devices or now - self._devices_at > DEVICE_LIST_TTL:
            # 先清标志：本轮若在拉到列表后、陈旧判定前抛异常，
            # True 不能残留到下一轮缓存命中的那轮被误判成「真刷过列表」。
            self._devices_refreshed = False
            devices = await self.client.get_devices()
            if not devices and self.data:
                # 账号里不可能突然一台设备都没有，这是云端抖动的典型症状。
                # 直接采信会让所有实体同时 unavailable，依赖 on→off 的自动化
                # 还会被误触发（同类集成有过整批设备被一次空列表清掉的先例）。
                # 所以本轮沿用上一份设备列表，也不判「设备消失」；
                # 缓存过期时间不刷新，下一轮会重试。
                self._note_failure("*", "设备列表", ChuanglvjiaApiError("云端返回空列表"))
                return self._devices
            self._note_success("*", "设备列表")
            if not devices:
                # 启动时也拿到空列表：不缓存这个结果，60 秒后重试，
                # 否则要白等 15 分钟 TTL 才有实体。
                return self._devices
            self._devices = devices
            self._devices_at = now
            self._devices_refreshed = True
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

        # 离线设备降频：状态没变就没必要每轮都问一遍云端。
        # 用上一轮快照里的 status 判断，比 15 分钟才更新一次的设备列表更准。
        round_no = self._rounds.get(code, 0) + 1
        self._rounds[code] = round_no
        offline = as_bool(previous.get("status")) is False or as_bool(dev.get("status")) is False
        if offline and previous and not should_query_offline_device(round_no):
            _LOGGER.debug("设备 %s 离线，第 %s 轮跳过请求", code, round_no)
            return code, previous

        async with self._semaphore:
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
                view = fallback_device_view(dev, previous)

            if as_bool(dev.get("status")) is False:
                # 设备离线时云端返回的环境数据必然是旧值，这次请求就是白跑的
                return code, keep_env_when_offline(view, previous)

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
            # 并发拉取各设备，整体耗时从「设备数 × 单次往返」降到「一批往返」。
            # 并发数由 _semaphore 兜住，不会一次把所有请求打出去。
            results = await asyncio.gather(
                *(self._async_device_data(dev) for dev in devices),
                return_exceptions=True,
            )
            result: dict[str, dict[str, Any]] = {}
            for item in results:
                if isinstance(item, BaseException):
                    # 认证失效要往上抛，其它设备的错误一并冒出去由外层归类
                    raise item
                if item is not None:
                    code, view = item
                    result[code] = view
        except ChuanglvjiaAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ChuanglvjiaApiError as err:
            raise UpdateFailed(str(err)) from err

        # 顺带维护位置列表缓存（未过期不会真发请求，失败也不影响本轮数据）
        await self.async_places()
        self._persist_token()
        self._sync_push_codes(result)
        self._async_check_stale_devices(set(result))
        return result

    def _async_check_stale_devices(self, live: set[str]) -> None:
        """注册表里有、云端设备列表里没有的设备 → 报一条非修复型 issue。

        只在「这一轮真去拉了设备列表」时判定，且连续 STALE_DEVICE_ROUNDS 轮
        都缺才报，避免一次抖动给用户弹「设备没了」。不自动删实体：
        设备可能只是从账号里临时移除，过两天又加回来。
        """
        if not self._devices_refreshed:
            return
        self._devices_refreshed = False

        registry = er.async_get(self.hass)
        registered: set[str] = set()
        for item in er.async_entries_for_config_entry(registry, self._entry.entry_id):
            code, sep, _key = (item.unique_id or "").rpartition("_")
            if sep and code:
                registered.add(code)

        for code in registered - live:
            rounds = self._missing_rounds.get(code, 0) + 1
            self._missing_rounds[code] = rounds
            if rounds >= STALE_DEVICE_ROUNDS:
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    f"stale_device_{code}",
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key="stale_device",
                    translation_placeholders={"code": code},
                )

        for code in list(self._missing_rounds):
            if code in live or code not in registered:
                # 设备回来了，或注册项已被用户删掉 —— 提示没意义了
                ir.async_delete_issue(self.hass, DOMAIN, f"stale_device_{code}")
                self._missing_rounds.pop(code, None)
                # 同时清掉这台设备的轮次 / 指令锁 / 失败记账，避免残留到诊断
                self._rounds.pop(code, None)
                self._locks.pop(code, None)
                self._reported = {
                    item for item in self._reported if item[0] != code
                }

    def _sync_push_codes(self, data: dict[str, dict[str, Any]]) -> None:
        """设备增减后同步推送订阅，别让新设备一直靠轮询、旧设备空订阅。"""
        pusher = self._pusher
        if pusher is None:
            return
        codes = sorted(data)
        if codes == pusher.codes:
            return
        # 重订阅要断连重连，不能在轮询里 await，扔给后台任务
        self.hass.async_create_task(pusher.async_update_codes(codes))

    def _persist_token(self) -> None:
        """token 轮换后写回 entry.data（update listener 不会因此重载集成）。"""
        token = self.client.token
        if token and token != self._entry.data.get(CONF_TOKEN):
            self.hass.config_entries.async_update_entry(
                self._entry, data={**self._entry.data, CONF_TOKEN: token}
            )
