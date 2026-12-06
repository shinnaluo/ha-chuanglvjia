# 更新日志

## 0.6.1 - 2026-12-06

修一个 0.6.0 引入的升级问题：三个开关实体的 `unique_id` 变了。

### 修复

- **升级后「电源 / 童锁 / 睡眠模式」不再重复出现**：0.5.x 这三个实体没有 `entity_key`，`unique_id` 取的是类名（`<deviceCode>_ChuanglvjiaPowerSwitch`）；0.6.0 统一成语义化 key 后，HA 会当成新实体重新注册，老实体残留为不可用、绑在旧 `entity_id` 上的自动化直接断。现在加载集成时先把注册表里的旧 `unique_id` 改名，`entity_id` 与自动化保持原样。
- 迁移是幂等的，两条升级路径都覆盖：从 0.5.x 直接升上来就改名（`entity_id` 不变）；已经装过 0.6.0（新旧记录并存）则删掉 0.6.0 遗留的孤儿条目，并把原 `entity_id` 还给新实体。重复启动/重载不会再改动任何东西。

## 0.6.0 - 2026-12-06

一次以「稳定性 + HA 规范」为主的整理，实体与自动化接口保持兼容（option 取值、实体名称与 `entity_id` 不变）。

### 修复

- **token 轮换不再重载整个集成**：之前每次自动重新登录都会写回 `entry.data`，而 update listener 无条件 `async_reload`。在单会话互踢场景下，开一次小程序就可能让实体短暂 `unavailable`，依赖 `on → off` 的自动化会被误触发。现在 listener 只对「选项」变化重载。
- **重新登录时会保存更正后的账号**：之前 reauth 只回写 token，用户在弹窗里改的 openId / 手机号被丢弃。
- **openId 不再转小写**：微信 openId 是大小写混合的不透明串，转小写后续自动登录可能对不上（首次配置正常，重启后才暴露）。
- **HTTP 层兜住异常**：先判状态码、再解析 JSON。云端返回 502 的 HTML 页面时不再抛裸 `JSONDecodeError` 穿透到日志。
- **下发指令后必定刷新状态**：改用 `async_refresh()`，绕开 `async_request_refresh()` 的 10 秒防抖冷却（之前刚轮询完点按钮，刷新会被丢弃，界面停在旧状态）。
- **指令失败显示可读报错**：统一抛 `HomeAssistantError`，前端不再只显示 Unknown error。
- **不再污染设备列表缓存**：设备详情拉取失败时复制一份 `dict(dev)` 再写 `envView`。
- **甲醛传感器关闭巴法云兼容时不再声明非法 device_class**：`hcho` 不是合法的 `SensorDeviceClass`，改为不声明（只保留单位与 `state_class`）。

### 改进

- 家庭 / 设备列表加 15 分钟缓存，轮询请求数从每轮 4 次降到 2 次，也降低触发厂商风控的概率。
- 所有实体显式声明 `entity_key`，`unique_id` 不再依赖类名（重命名类不会产生重复实体）。开关三个实体的 key 因此由类名变为 `power` / `child_lock` / `sleep`，注册表迁移见 0.6.1。
- 「强效档位」归入「配置」分类，避免和「强效净化」风扇在主界面抢同一个状态。
- 设备页增加 `configuration_url`，可直接跳到项目主页。
- 新增 `diagnostics.py`：集成页面一键下载脱敏诊断数据。
- 新增 GitHub Actions：hassfest + HACS 双校验。
- 删除未接入的趋势接口死代码（`api.get_trend_latest` / `ATTR_BUCKET_TIME`），并同步修正 README 里的过期描述。

### 兼容性

- HA ≥ 2024.8，Python ≥ 3.12（`type` 语句）。
- `option` 取值、实体名称、服务调用方式均未变；`unique_id` 的改动已由 0.6.1 的注册表迁移兜住，`entity_id` 不变。