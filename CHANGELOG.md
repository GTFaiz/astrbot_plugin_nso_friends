# 更新日志

版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)，格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)。

## v2.5.5 — 2026-12-04

### 修复

- 修复 f 服务持续返回 `503 Service Unavailable`：请求头 `User-Agent` 里带有 `(+https://...)` 会被 Cloudflare/WAF 拦截，改用短 UA `astrbot-nso-friends/2.5.5`。
- 已实测恢复：登录成功、好友列表返回 4 位好友。

## v2.5.4 — 2026-12-03

### 适配

- NSO App 升级到 **3.6.0**（Coral 360）；`app_version` 默认值与配置改为 3.6.0。
- f / encrypt / decrypt 遇到 `502/503/504` 自动重试 4 次（间隔递增）。
- 轮询遇到 9427 或 f 服务 5xx 时退避到 1 小时，避免 nxapi 迁移/限流期间反复请求。

### 说明

- 3.6.0 上线后 nxapi 公共实例短暂出现 worker 不足，f 接口返回 503；服务恢复后无需重新登录，等待下一轮或 `/nso 检查` 即可。

## v2.5.3 — 2026-11-21

### 变更

- 登录后的自动订阅只对**群聊**生效。此前在私聊里执行 `/psn 登录` 或 `/nso 登录` 会把私聊会话也加入订阅，导致私聊收到所有好友的动态推送。
- 私聊登录成功后改为提示「私聊不会自动推送，需要接收请发送 /订阅」。

### 说明

- 已有的私聊订阅不会自动清除，在私聊里发一次 `/psn 退订`（或 `/nso 退订`）即可。

## v2.5.2 — 2026-11-20

### 新增

- `/psn 游玩记录 <好友>`：调用 `/gamelist/v2/users/{accountId}/titles`，列出该好友玩过的游戏、累计时长、启动次数与最近游玩日期，按最近游玩排序，渲染为 PSN 风格卡片。
- 支持 `playDuration` 的 ISO-8601 解析（`PT71H36M1S` → 4296 分钟）。
- 游玩记录卡片支持 `meta_label` / `meta_field` / `brand` 参数，NSO 与 PSN 共用同一套渲染。

### 说明

- 该接口对好友同样有效，但受对方「游戏与游玩时间」隐私设置限制；设为仅自己可见时返回空。
- 分页上限 500 条，足够覆盖绝大多数账号。

## v2.5.1 — 2026-11-20

### 修复

- 修正 PSN 的 `client_secret`（此前手抄错两个字符，导致 `invalid_client`），并补了一条与 psn-api 硬编码 Basic 头逐字节比对的回归测试。
- `/userProfile/v1/internal/users/me/profiles` 不接受 `me`：改为从 access_token 的 JWT claim `account_id` 解析真实 ID，再请求 `/users/{accountId}/profiles`。
- 适配 `/profiles` 的真实响应结构：顶层没有 `profile` 包裹，头像是在 `avatars[{size,url}]` 里（优先 `xl`）。

## v2.5.0 — 2026-11-20

### 新增

- 插件内新增 PlayStation Network 支持：`psn/` 包（`auth.py` / `client.py` / `models.py`），与 NSO 部分共用 store、monitor 与卡片渲染。
- `/psn` 指令组：登录（NPSSO）、登出、好友、查询、订阅、退订、订阅列表、状态、检查、我。
- PSN 好友动态推送：轮询 `basicPresences`，检测开始游玩 / 切换游戏 / 结束游玩，渲染卡片推送到订阅会话。
- 新增 10 项 PSN 配置（轮询间隔、请求间隔、推送开关、单轮上限等）。

### 说明

- PSN 的 presence 只能按单个 accountId 查询，因此好友数是每轮请求数的下限；插件在好友之间加了默认 0.15 秒间隔，并缓存昵称/头像。
- access_token 约 1 小时过期，用 refresh_token 静默续期；NPSSO/refresh_token 约 2 个月过期，只能重新登录。
- 卡片渲染复用 NSO 的 Pillow/T2I 双后端，新增 `platform_label` 参数用于显示 PS5/PS4 平台。

## v2.4.1 — 2026-11-15

### 修复

- `encrypt-request` / `decrypt-response` 遇到 Cloudflare 的 5xx（含 520–530）时自动退避重试，最多 3 次，不再让一次源站抖动导致整条 `/nso` 指令失败。
- `_raise_f_error` 对这类状态码给出明确提示（"f 服务暂时不可用，已重试仍失败"），响应体为空时显示"无响应体"而不是留白。

## v2.4.0 — 2026-11-07

### 新增

- `/nso 游玩记录` 改为渲染卡片：`nso/render.py` 的 `build_playlog_html()` 与 `nso/pil_render.py` 的 `render_playlog_png()`。
- 卡片包含好友头像、游戏行（序号 / 名称 / 累计时长 / 首次游玩日期）、合计时长与说明，列表超过 10 款时折叠并标注剩余数量。
- 复用现有的 `render_backend` 配置：`pillow` 走本地渲染，`t2i` 走 HTML；任一后端失败都会自动回退，最终降级为纯文本。

### 说明

- 卡片高度按条目数自适应，1 款和 10 款的布局都经过渲染验证。

## v2.3.0 — 2026-11-07

### 新增

- `/nso 游玩记录 <好友>`（别名：`游玩历史`、`历史`、`playlog`）：调用官方 `/v4/User/PlayLog/Show`，列出该好友最近玩过的游戏与各自累计时长。
- `NsoClient.play_log(nsa_id)` 与 `Game.from_play_log()`，复用现有的 Coral 加密请求通道，无需本地 nxapi 实例。
- 读取失败时区分"接口不可用"与"对方把游玩记录设为仅自己可见"，后者会明确提示空结果的可能原因。

### 变更

- `/nso 记录` 底部的说明改为指向新增的 `/nso 游玩记录`，不再声称"无法直接拉取完整历史"。

## v2.0.0 — 2026-10-26

**破坏性变更**：协议从 v3 明文接口迁移到 Coral 3.5.0 / nxapi 加密协议，v1 的配置与登录方式不再适用。

### 新增

- 支持 Coral 3.5.0 加密协议：请求体经 f 服务的 `encrypt-request` 加密，响应经 `decrypt-response` 解密。
- 登录改为 `POST /v4/Account/Login`（`application/octet-stream`），业务接口改为 `/v4/Friend/List`。
- f / 加解密服务支持 OAuth 2 `client_credentials`：自动换取并缓存 access token，支持 `f_api_client_id`、`f_api_client_secret`、`f_api_scope`（默认 `ca:gf ca:er ca:dr`）、`f_api_token_url` 配置。
- 新增 `f_api_client_version` 配置，对应 `X-znca-Client-Version` 请求头。
- 凭证过期时自动恢复：HTTP 401 或业务码 9404 会用现有 `id_token` 重新换取 `webApiServerCredential` 并重试一次，连续失败才要求 `/nso 登录`。
- `f_api_url` 指向自建服务时，自动推导同源的 `encrypt-request` / `decrypt-response` 地址。

### 变更

- 默认 f 服务由 imink 公共实例 `https://api.imink.app/f` 改为 nxapi 公共实例 `https://nxapi-znca-api.fancy.org.uk/api/znca/f`。
- 默认 `app_version` 由 `2.11.0` 提升至 `3.5.0`，`X-znca-Version` 等请求头同步。
- `f_api_headers` 说明改为"自建服务/需额外授权时填写"，不再作为对接 nxapi 的主要方式。
- README 重写：新增协议版本说明、nxapi OAuth 客户端准备步骤、升级与排错指引；插件市场元数据描述同步为 Coral 3.5 / nxapi。

### 测试

- 测试用假服务升级为 nxapi + Coral v4 仿真，覆盖 OAuth `client_credentials`、f 请求、加解密、v4 登录、好友列表、401/9404 重登、状态差分与卡片渲染，共 54 个用例。

### 升级提示

1. 重新配置 `f_api_url`，填入 nxapi 公共实例或自建服务地址。
2. 使用公共实例时，在 <https://nxapi-auth.fancy.org.uk/oauth/clients> 创建 Confidential 客户端并申请 scopes，把 `client_id` / `client_secret` 填入插件配置。
3. `session_token` 仍然有效，**不需要**重新走一遍 Nintendo 授权；但 f 服务不可用时无法完成登录换取。
4. 旧的 `app_version`、`f_api_headers` 值请按新默认值调整。

## v1.0.0 — 2026-10-25

首个公开版本。

### 新增

- 轮询 `/v3/Friend/List`，与上一轮快照差分：好友开始游玩、切换游戏、结束游玩时推送卡片或文本。
- T2I 游戏卡片：封面、头像、游戏名、官方累计时长、首次游玩、本次开始时间；渲染失败自动降级为文本 + 封面图。
- 指令：`/nso 登录`、`登出`、`好友`、`查询`、`记录`、`订阅`、`退订`、`订阅列表`、`状态`、`检查`、`我`、`帮助`。
- 分群订阅与指定好友监控；多账号数据隔离；重启后续接快照。
- PKCE 授权登录，`session_token` 持久化，自动换取 2 小时有效的 `webApiServerCredential`。
