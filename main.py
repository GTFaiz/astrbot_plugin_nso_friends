from __future__ import annotations

import asyncio
import json
import random
import re
import time
from datetime import timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import astrbot.api.message_components as Comp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, register
from astrbot.core.utils.astrbot_path import get_astrbot_data_path

from .nso.auth import (
    DEFAULT_APP_VERSION,
    DEFAULT_F_API_URL,
    DEFAULT_F_CLIENT_VERSION,
    DEFAULT_F_SCOPE,
    DEFAULT_F_TOKEN_URL,
    LoginChallenge,
    NintendoAuth,
    NsoAuthRequired,
    NsoError,
    create_login_challenge,
)
from .nso.client import NsoClient
from .nso.http import HttpxTransport
from .nso.images import ImageCache, to_data_uri
from .nso.models import (
    Friend,
    format_clock,
    format_date,
    format_duration,
    format_relative,
    format_ts,
    select_friends,
    sessions_between,
    split_name_filter,
    subscription_matches,
    total_minutes,
)
from .nso.monitor import Change, FriendMonitor, PollResult
from .nso.pil_render import render_card_png, render_playlog_png
from .nso.render import build_card_html, build_card_text, build_playlog_html, build_stopped_text
from .nso.store import JsonStore
from .psn.auth import (
    DEFAULT_USER_AGENT as DEFAULT_PSN_USER_AGENT,
    PsnApiError,
    PsnAuth,
    PsnAuthRequired,
    PsnError,
)
from .psn.client import PsnClient
from .psn.models import PsnFriend

PLUGIN_NAME = "astrbot_plugin_nso_friends"
_COMMAND_PREFIX = re.compile(r"^\s*[/／!！]?\s*(?:nso|任天堂)\s*", re.IGNORECASE)

_SUBCOMMANDS: dict[str, str] = {
    "login": "login",
    "登录": "login",
    "登陆": "login",
    "logout": "logout",
    "登出": "logout",
    "注销": "logout",
    "friends": "friends",
    "好友": "friends",
    "列表": "friends",
    "query": "query",
    "查询": "query",
    "查": "query",
    "history": "history",
    "记录": "history",
    "战绩": "history",
    "playlog": "playlog",
    "playlogs": "playlog",
    "游玩记录": "playlog",
    "游玩历史": "playlog",
    "历史": "playlog",
    "sub": "sub",
    "订阅": "sub",
    "subscribe": "sub",
    "unsub": "unsub",
    "退订": "unsub",
    "unsubscribe": "unsub",
    "subs": "subs",
    "订阅列表": "subs",
    "status": "status",
    "状态": "status",
    "check": "check",
    "检查": "check",
    "刷新": "check",
    "me": "me",
    "我": "me",
    "addfriend": "add_friend",
    "加好友": "add_friend",
    "添加好友": "add_friend",
    "confirmadd": "confirm_add",
    "确认加好友": "confirm_add",
    "canceladd": "cancel_add",
    "取消加好友": "cancel_add",
    "requests": "friend_requests",
    "好友申请": "friend_requests",
    "申请列表": "friend_requests",
    "sent": "sent_requests",
    "已发申请": "sent_requests",
    "accept": "accept_request",
    "接受申请": "accept_request",
    "reject": "reject_request",
    "拒绝申请": "reject_request",
    "cancelrequest": "cancel_request",
    "取消申请": "cancel_request",
    "help": "help",
    "帮助": "help",
    "": "help",
}

_HELP_TEXT = """🎮 任天堂好友监控 · NSO Friends

/nso 登录 — 获取 Nintendo 账号授权链接（管理员）
/nso 登录 <回调链接> — 粘贴回调链接完成绑定（管理员）
/nso 好友 — 好友在线 / 游玩概览
/nso 查询 <好友> — 好友当前游戏详情卡片
/nso 记录 <好友> — 官方累计时长 + 本插件观测到的游玩记录
/nso 游玩记录 <好友> — 官方游玩历史（最近玩过的游戏与累计时长）
/nso 订阅 [好友,…] — 本会话开启动态推送（可只监控指定好友）
/nso 退订 — 关闭本会话推送
/nso 订阅列表 — 查看本会话订阅状态
/nso 状态 — 登录 / 轮询 / 推送状态
/nso 检查 — 立即拉取一次好友状态（管理员）
/nso 我 — 当前绑定的账号

管理员 · 好友管理：
/nso 加好友 <好友码> — 查询并准备发送好友申请
/nso 确认加好友 — 确认发送（需先执行上一条）
/nso 取消加好友 — 放弃待发送的申请
/nso 好友申请 — 查看收到的申请
/nso 接受申请 <ID> — 接受申请
/nso 拒绝申请 <ID> — 拒绝申请
/nso 已发申请 — 查看已发送的申请
/nso 取消申请 <ID> — 取消已发送的申请

提示：检测到好友开始游玩或切换游戏时，会把游戏名、封面、累计时长渲染成卡片推送。"""

_PSN_COMMAND_PREFIX = re.compile(r"^\s*[/／!！]?\s*(?:psn|ps|playstation)\s*", re.IGNORECASE)

_PSN_SUBCOMMANDS: dict[str, str] = {
    "登录": "login",
    "login": "login",
    "绑定": "login",
    "登出": "logout",
    "logout": "logout",
    "解绑": "logout",
    "好友": "friends",
    "friends": "friends",
    "列表": "friends",
    "查询": "query",
    "查": "query",
    "query": "query",
    "游玩记录": "playlog",
    "记录": "playlog",
    "playlog": "playlog",
    "history": "playlog",
    "订阅": "sub",
    "sub": "sub",
    "退订": "unsub",
    "unsub": "unsub",
    "订阅列表": "subs",
    "subs": "subs",
    "状态": "status",
    "status": "status",
    "检查": "check",
    "刷新": "check",
    "check": "check",
    "我": "me",
    "me": "me",
    "help": "help",
    "帮助": "help",
    "": "help",
}

_PSN_HELP_TEXT = """🎮 PlayStation 好友监控 · PSN Friends

/psn 登录 — 查看 NPSSO 获取方法（管理员）
/psn 登录 <NPSSO> — 完成绑定（管理员）
/psn 登出 — 清除本地登录态与好友快照（管理员）
/psn 好友 — 好友在线 / 游玩概览
/psn 查询 <好友> — 好友当前游戏详情卡片
/psn 游玩记录 <好友> — 官方游玩记录（累计时长 / 次数 / 最近游玩）
/psn 订阅 [好友,…] — 本会话开启动态推送
/psn 退订 — 关闭本会话推送
/psn 订阅列表 — 查看本会话订阅状态
/psn 状态 — 登录 / 轮询 / 推送状态
/psn 检查 — 立即拉取一次好友状态（管理员）
/psn 我 — 当前绑定的 PSN 账号

提示：PSN 的 presence 接口只能按单个账号查询，好友较多时轮询会明显变慢，
建议用 /psn 订阅 只监控关心的几个人。"""


def _is_group_session(umo: str) -> bool:
    """群聊 UMO 形如 aiocqhttp:GroupMessage:123456，私聊没有 GroupMessage 段。"""

    return "GroupMessage" in str(umo or "")


def _psn_command_args(event: AstrMessageEvent) -> str:
    getter = getattr(event, "get_extra", None)
    raw = ""
    if callable(getter):
        try:
            raw = str(getter("astrbot_original_message_str") or "")
        except Exception:  # noqa: BLE001 - 兼容不同版本
            raw = ""
    raw = raw or str(getattr(event, "message_str", "") or "")
    return _PSN_COMMAND_PREFIX.sub("", raw, count=1).strip()


def _command_args(event: AstrMessageEvent) -> str:
    raw = ""
    getter = getattr(event, "get_extra", None)
    if callable(getter):
        try:
            raw = str(getter("astrbot_original_message_str") or "")
        except Exception:  # noqa: BLE001 - 兼容不同版本
            raw = ""
    raw = raw or str(getattr(event, "message_str", "") or "")
    return _COMMAND_PREFIX.sub("", raw, count=1).strip()


def _normalize_friend_code(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) != 12:
        return ""
    return f"{digits[:4]}-{digits[4:8]}-{digits[8:]}"


async def _empty() -> str:
    return ""


async def _none() -> None:
    return None


def _make_chain(components: list[Any]) -> Any:
    from astrbot.api.event import MessageChain  # 延迟导入，避免影响单测

    return MessageChain(components)


@register(
    PLUGIN_NAME,
    "GTFaiz",
    "轮询 Nintendo Switch Online 与 PlayStation Network 好友状态，渲染游戏卡片推送到群，并支持查询好友游玩记录",
    "2.5.4",
)
class NsoFriendsPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig | None = None) -> None:
        super().__init__(context)
        self.context = context
        self.config: Any = config or {}
        self.data_dir = Path(get_astrbot_data_path()) / "plugin_data" / PLUGIN_NAME
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._cache_dir = self.data_dir / "images"
        self._tz = self._load_timezone()
        self.store = JsonStore(self.data_dir / "nso_state.json")
        self._transport = HttpxTransport(timeout=self._cfg_float("request_timeout", 30.0))
        self._auth = NintendoAuth(
            self._transport,
            app_version=self._cfg_str("app_version", DEFAULT_APP_VERSION),
            f_api_url=self._cfg_str("f_api_url", DEFAULT_F_API_URL),
            f_api_headers=self._f_api_headers(),
            f_api_client_id=self._cfg_str("f_api_client_id", ""),
            f_api_client_secret=self._cfg_str("f_api_client_secret", ""),
            f_api_shared_secret=self._cfg_str("f_api_shared_secret", ""),
            f_api_scope=self._cfg_str("f_api_scope", DEFAULT_F_SCOPE),
            f_api_token_url=self._cfg_str("f_api_token_url", DEFAULT_F_TOKEN_URL),
            f_api_client_version=self._cfg_str("f_api_client_version", DEFAULT_F_CLIENT_VERSION),
            on_session_token=self._on_session_token,
            on_account=self._on_account,
        )
        self._client = NsoClient(self._auth)
        self._monitor = FriendMonitor(self.store)
        self._images = ImageCache(self._cache_dir, self._transport)
        self._poll_task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._poll_lock = asyncio.Lock()
        self._login_challenges: dict[str, tuple[LoginChallenge, float]] = {}
        self._friends_cache: tuple[float, list[Friend]] | None = None
        self._last_poll_at: float = 0.0
        self._last_poll_ok: bool = True
        self._last_error: str = ""
        self._failures: int = 0
        self._last_auth_warning: float = 0.0
        self._pending_friend_requests: dict[str, dict[str, Any]] = {}
        self._loaded = False

        # ---------------------------------------------------------- PSN
        self.psn_store = JsonStore(self.data_dir / "psn_state.json")
        self._psn_auth = PsnAuth(
            self._transport,
            user_agent=self._cfg_str("psn_user_agent", "") or DEFAULT_PSN_USER_AGENT,
            on_tokens=self._on_psn_tokens,
            on_account=self._on_psn_account,
        )
        self._psn_client = PsnClient(
            self._psn_auth,
            presence_gap=max(0.0, self._cfg_float("psn_presence_gap", 0.15)),
        )
        self._psn_monitor = FriendMonitor(self.psn_store)
        self._psn_poll_task: asyncio.Task | None = None
        self._psn_poll_lock = asyncio.Lock()
        self._psn_last_poll_at: float = 0.0
        self._psn_last_poll_ok: bool = True
        self._psn_last_error: str = ""
        self._psn_failures: int = 0
        self._psn_friends_cache: tuple[float, list[PsnFriend]] | None = None
        self._psn_loaded = False

    # ------------------------------------------------------------ 生命周期
    async def initialize(self) -> None:
        await self.store.load()
        self._loaded = True
        self._auth.set_session_token(self.store.session_token)
        await self._ensure_default_subscriptions()
        self._poll_task = asyncio.create_task(self._poll_loop(), name=f"{PLUGIN_NAME}-poll")
        account = self.store.account
        if self.store.session_token:
            logger.info(
                "[NSO] 已加载 Nintendo 登录态（账号：%s），轮询间隔 %s 秒",
                account.get("nickname") or "未知",
                self._poll_interval(),
            )
        else:
            logger.info("[NSO] 尚未登录，发送 /nso 登录 绑定 Nintendo 账号")

        # ---------------------------------------------------------- PSN
        await self.psn_store.load()
        self._psn_loaded = True
        self._psn_auth.set_refresh_token(self.psn_store.session_token)
        if self.psn_store.session_token:
            self._psn_auth.account = self.psn_store.account
            self._psn_poll_task = asyncio.create_task(
                self._psn_poll_loop(), name=f"{PLUGIN_NAME}-psn-poll"
            )
            logger.info(
                "[PSN] 已加载 PlayStation 登录态（账号：%s），轮询间隔 %s 秒",
                self.psn_store.account.get("online_id") or "未知",
                self._psn_poll_interval(),
            )
        else:
            logger.info("[PSN] 尚未登录，发送 /psn 登录 绑定 PlayStation 账号")

    async def terminate(self) -> None:
        self._stop.set()
        task = self._poll_task
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._poll_task = None
        psn_task = self._psn_poll_task
        if psn_task is not None and not psn_task.done():
            psn_task.cancel()
            await asyncio.gather(psn_task, return_exceptions=True)
        self._psn_poll_task = None
        if self._loaded:
            try:
                await self.store.save()
            except Exception:  # noqa: BLE001
                logger.warning("[NSO] 退出时保存数据失败", exc_info=True)
        if self._psn_loaded:
            try:
                await self.psn_store.save()
            except Exception:  # noqa: BLE001
                logger.warning("[PSN] 退出时保存数据失败", exc_info=True)
        await self._transport.aclose()

    # -------------------------------------------------------------- 配置
    def _cfg(self, key: str, default: Any = None) -> Any:
        try:
            value = self.config.get(key, default)
        except Exception:  # noqa: BLE001
            value = getattr(self.config, key, default)
        return default if value is None or value == "" else value

    def _cfg_bool(self, key: str, default: bool) -> bool:
        value = self._cfg(key, default)
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        return str(value).strip().lower() in {"1", "true", "yes", "on", "是", "开启"}

    def _cfg_int(self, key: str, default: int) -> int:
        try:
            return int(self._cfg(key, default))
        except (TypeError, ValueError):
            return default

    def _cfg_float(self, key: str, default: float) -> float:
        try:
            return float(self._cfg(key, default))
        except (TypeError, ValueError):
            return default

    def _cfg_str(self, key: str, default: str) -> str:
        return str(self._cfg(key, default)).strip()

    def _f_api_headers(self) -> dict[str, str]:
        raw = self._cfg("f_api_headers", {})
        if isinstance(raw, dict):
            return {str(key): str(value) for key, value in raw.items()}
        if isinstance(raw, str) and raw.strip():
            try:
                parsed = json.loads(raw)
            except ValueError:
                logger.warning("[NSO] f_api_headers 不是合法 JSON，已忽略")
                return {}
            if isinstance(parsed, dict):
                return {str(key): str(value) for key, value in parsed.items()}
        return {}

    def _poll_interval(self) -> int:
        return max(60, min(3600, self._cfg_int("poll_interval", 300)))

    def _load_timezone(self):
        name = self._cfg_str("timezone", "Asia/Shanghai")
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            logger.warning("[NSO] 时区 %s 无效，回退 Asia/Shanghai", name)
        try:
            return ZoneInfo("Asia/Shanghai")
        except Exception:  # noqa: BLE001 - 系统缺少 tzdata 时退回 UTC
            logger.warning("[NSO] 系统缺少时区数据库，使用 UTC")
            return timezone.utc

    async def _ensure_default_subscriptions(self) -> None:
        raw = self._cfg("default_subscriptions", [])
        if isinstance(raw, str):
            raw = split_name_filter(raw)
        if not isinstance(raw, (list, tuple)):
            return
        for item in raw:
            umo = str(item).strip()
            if not umo:
                continue
            if self.store.subscription(umo) is None:
                await self.store.set_subscription(umo)

    # ------------------------------------------------------------ 鉴权回调
    async def _on_session_token(self, token: str) -> None:
        await self.store.set_session_token(token)

    async def _on_account(self, account: dict[str, Any]) -> None:
        await self.store.set_account(account)

    # -------------------------------------------------------------- 轮询
    async def _poll_loop(self) -> None:
        await asyncio.sleep(5)
        while not self._stop.is_set():
            interval = self._poll_interval()
            if not self.store.session_token:
                delay = 120
            elif not self._cfg_bool("enable_push", True):
                delay = 300
            else:
                try:
                    await self._poll_once(push=True)
                    self._last_poll_ok = True
                    self._last_error = ""
                    if self._failures:
                        logger.info("[NSO] 轮询恢复正常（此前连续失败 %s 次）", self._failures)
                    self._failures = 0
                    delay = interval
                except NsoAuthRequired as exc:
                    self._failures += 1
                    self._last_poll_ok = False
                    self._last_error = str(exc)
                    await self._warn_auth(str(exc))
                    delay = min(interval * (2 ** min(self._failures, 3)), 1800)
                except Exception as exc:  # noqa: BLE001 - 后台任务不能死
                    self._failures += 1
                    self._last_poll_ok = False
                    self._last_error = f"{type(exc).__name__}: {exc}"
                    logger.warning("[NSO] 轮询失败（连续 %s 次）：%s", self._failures, exc)
                    if getattr(exc, "status", None) == 9427 or getattr(exc, "http_status", None) in (502, 503, 504):
                        # App 强制升级 / f 服务过载或迁移中；降频到 1 小时，避免触发限流
                        delay = 3600
                    else:
                        delay = min(interval * (2 ** min(self._failures, 3)), 1800)
            delay = max(30.0, delay) * (0.95 + random.random() * 0.1)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=delay)
            except asyncio.TimeoutError:
                continue

    async def _poll_once(self, *, push: bool = True) -> PollResult:
        async with self._poll_lock:
            result = await self._monitor.poll(self._client)
            self._friends_cache = (time.time(), result.friends)
            self._last_poll_at = time.time()
            self._last_poll_ok = True
        if push and not result.seeded and result.changes:
            await self._dispatch(result.changes)
        return result

    async def _dispatch(self, changes: list[Change]) -> None:
        if not self._cfg_bool("enable_push", True):
            return
        max_push = max(1, min(20, self._cfg_int("max_push_per_cycle", 6)))
        notify_start = self._cfg_bool("notify_game_start", True)
        notify_change = self._cfg_bool("notify_game_change", True)
        notify_offline = self._cfg_bool("notify_game_stop", False)

        subscriptions = {
            umo: sub
            for umo, sub in self.store.subscriptions().items()
            if sub.get("enabled", True)
        }
        if not subscriptions:
            return

        skipped = 0
        pushed = 0
        for change in changes:
            if change.kind == "started" and not notify_start:
                continue
            if change.kind == "changed" and not notify_change:
                continue
            if change.kind == "stopped" and not notify_offline:
                continue
            recipients = [
                umo
                for umo, sub in subscriptions.items()
                if subscription_matches(sub, change.friend.name)
            ]
            if not recipients:
                continue
            if pushed >= max_push:
                skipped += 1
                continue
            try:
                chain = await self._build_change_chain(change)
            except Exception:  # noqa: BLE001
                logger.warning("[NSO] 构建推送消息失败：%s", change.friend.name, exc_info=True)
                continue
            pushed += 1
            for umo in recipients:
                await self._send(umo, chain)
                await asyncio.sleep(0.3)
        if skipped:
            logger.warning("[NSO] 单轮动态过多，已跳过 %s 条推送（可调大 max_push_per_cycle）", skipped)

    async def _build_change_chain(self, change: Change) -> Any:
        from astrbot.api.event import MessageChain  # 延迟导入，避免影响单测

        friend = change.friend
        if change.kind == "stopped":
            return MessageChain(
                [Comp.Plain(build_stopped_text(friend, game=change.previous_game, minutes=change.duration_minutes, tz=self._tz))]
            )
        if change.kind == "changed":
            title = "好友切换了游戏"
        else:
            title = "好友开始游玩"
        game_since = 0
        state = self.store.friend_state(friend.id)
        if state:
            game_since = int(state.get("game_since") or 0)
        image = await self._render_card(friend, title=title, started_at=game_since)
        if image:
            return MessageChain([Comp.Image.fromBytes(image)])
        components: list[Any] = [Comp.Plain(build_card_text(friend, tz=self._tz, title=f"🎮 {title}"))]
        if friend.game and friend.game.image_url:
            try:
                components.append(Comp.Image.fromURL(friend.game.image_url))
            except Exception:  # noqa: BLE001
                pass
        return MessageChain(components)

    async def _render_card(
        self,
        friend: Friend,
        *,
        title: str,
        started_at: int = 0,
        sessions: list[dict[str, Any]] | None = None,
        platform_label: str = "",
        brand: str = "nso",
    ) -> bytes | None:
        if not self._cfg_bool("render_card", True):
            return None
        backend = self._cfg_str("render_backend", "pillow").lower()
        avatar_bytes, cover_bytes = await asyncio.gather(
            self._images.image_bytes(friend.image_url),
            self._images.image_bytes(friend.game.image_url) if friend.game else _none(),
        )
        if backend == "pillow":
            local = self._render_card_local(
                friend,
                title=title,
                avatar_bytes=avatar_bytes,
                cover_bytes=cover_bytes,
                started_at=started_at,
                sessions=sessions,
                platform_label=platform_label,
                brand=brand,
            )
            if local:
                return local
            logger.warning("[NSO] 本地 Pillow 渲染不可用，尝试 T2I")

        avatar_uri = to_data_uri(avatar_bytes) if avatar_bytes else ""
        cover_uri = to_data_uri(cover_bytes) if cover_bytes else ""
        document = build_card_html(
            friend,
            title=title,
            tz=self._tz,
            avatar_uri=avatar_uri,
            cover_uri=cover_uri,
            started_at=started_at,
            sessions=sessions,
            platform_label=platform_label,
            brand=brand,
        )
        timeout = max(30.0, min(240.0, self._cfg_float("render_timeout", 90.0)))
        try:
            data = await asyncio.wait_for(
                self.html_render(
                    document,
                    {},
                    return_url=False,
                    options={"type": "png", "full_page": True, "device_scale_factor_level": "ultra"},
                ),
                timeout=timeout,
            )
        except Exception as exc:  # noqa: BLE001 - T2I 失败不阻塞推送
            logger.warning("[NSO] T2I 渲染失败，改用本地 Pillow 渲染：%s", exc)
            return self._render_card_local(
                friend,
                title=title,
                avatar_bytes=avatar_bytes,
                cover_bytes=cover_bytes,
                started_at=started_at,
                sessions=sessions,
                platform_label=platform_label,
                brand=brand,
            )
        image = await self._coerce_image(data)
        if image:
            return image
        logger.warning("[NSO] T2I 没有返回可用图片，改用本地 Pillow 渲染")
        return self._render_card_local(
            friend,
            title=title,
            avatar_bytes=avatar_bytes,
            cover_bytes=cover_bytes,
            started_at=started_at,
            sessions=sessions,
            platform_label=platform_label,
            brand=brand,
        )

    def _render_card_local(
        self,
        friend: Friend,
        *,
        title: str,
        avatar_bytes: bytes | None,
        cover_bytes: bytes | None,
        started_at: int = 0,
        sessions: list[dict[str, Any]] | None = None,
        platform_label: str = "",
        brand: str = "nso",
    ) -> bytes | None:
        try:
            return render_card_png(
                friend,
                title=title,
                tz=self._tz,
                avatar_bytes=avatar_bytes,
                cover_bytes=cover_bytes,
                started_at=started_at,
                sessions=sessions,
                platform_label=platform_label,
                brand=brand,
            )
        except Exception:  # noqa: BLE001 - Pillow 不可用时再降级文本
            logger.warning("[NSO] 本地 Pillow 渲染也失败，降级为文本", exc_info=True)
            return None

    async def _render_playlog_card(
        self,
        friend: Friend,
        entries: list[Any],
        *,
        title: str = "游玩记录",
        meta_label: str = "首次游玩",
        meta_field: str = "first_played_at",
        brand: str = "nso",
    ) -> bytes | None:
        if not self._cfg_bool("render_card", True):
            return None
        backend = self._cfg_str("render_backend", "pillow").lower()
        avatar_bytes = await self._images.image_bytes(friend.image_url)
        if backend == "pillow":
            local = self._render_playlog_local(
                friend,
                entries,
                title=title,
                avatar_bytes=avatar_bytes,
                meta_label=meta_label,
                meta_field=meta_field,
                brand=brand,
            )
            if local:
                return local
            logger.warning("[NSO] 本地 Pillow 渲染不可用，尝试 T2I")

        avatar_uri = to_data_uri(avatar_bytes) if avatar_bytes else ""
        document = build_playlog_html(
            friend,
            entries,
            title=title,
            tz=self._tz,
            avatar_uri=avatar_uri,
            meta_label=meta_label,
            meta_field=meta_field,
            brand=brand,
        )
        timeout = max(30.0, min(240.0, self._cfg_float("render_timeout", 90.0)))
        try:
            data = await asyncio.wait_for(
                self.html_render(
                    document,
                    {},
                    return_url=False,
                    options={"type": "png", "full_page": True, "device_scale_factor_level": "ultra"},
                ),
                timeout=timeout,
            )
        except Exception as exc:  # noqa: BLE001 - T2I 失败不阻塞查询
            logger.warning("[NSO] T2I 渲染游玩记录失败，改用本地 Pillow 渲染：%s", exc)
            return self._render_playlog_local(
                friend,
                entries,
                title=title,
                avatar_bytes=avatar_bytes,
                meta_label=meta_label,
                meta_field=meta_field,
                brand=brand,
            )
        image = await self._coerce_image(data)
        if image:
            return image
        logger.warning("[NSO] T2I 没有返回可用图片，改用本地 Pillow 渲染")
        return self._render_playlog_local(
            friend,
            entries,
            title=title,
            avatar_bytes=avatar_bytes,
            meta_label=meta_label,
            meta_field=meta_field,
            brand=brand,
        )

    def _render_playlog_local(
        self,
        friend: Friend,
        entries: list[Any],
        *,
        title: str,
        avatar_bytes: bytes | None,
        meta_label: str = "首次游玩",
        meta_field: str = "first_played_at",
        brand: str = "nso",
    ) -> bytes | None:
        try:
            return render_playlog_png(
                friend,
                entries,
                title=title,
                tz=self._tz,
                avatar_bytes=avatar_bytes,
                meta_label=meta_label,
                meta_field=meta_field,
                brand=brand,
            )
        except Exception:  # noqa: BLE001 - Pillow 不可用时再降级文本
            logger.warning("[NSO] 本地 Pillow 渲染游玩记录失败，降级为文本", exc_info=True)
            return None

    async def _coerce_image(self, data: Any) -> bytes | None:
        if isinstance(data, (bytes, bytearray)):
            return bytes(data)
        if isinstance(data, str):
            if data.startswith(("http://", "https://")):
                try:
                    response = await self._transport.request("GET", data)
                    if response.status_code == 200 and response.content:
                        return response.content
                except Exception:  # noqa: BLE001
                    return None
            else:
                path = Path(data)
                try:
                    if path.is_file():
                        return path.read_bytes()
                except OSError:
                    return None
        return None

    # ---------------------------------------------------------------- 发送
    async def _send(self, umo: str, chain: Any) -> bool:
        try:
            sent = await self.context.send_message(umo, chain)
        except Exception:  # noqa: BLE001
            logger.warning("[NSO] 推送到 %s 失败", umo, exc_info=True)
            return False
        if not sent:
            logger.warning("[NSO] 推送到 %s 未找到匹配的会话", umo)
            return False
        return True

    async def _warn_auth(self, detail: str) -> None:
        now = time.time()
        if now - self._last_auth_warning < 12 * 3600:
            return
        self._last_auth_warning = now
        subscriptions = [umo for umo, sub in self.store.subscriptions().items() if sub.get("enabled", True)]
        if not subscriptions:
            return
        text = f"⚠️ Nintendo 登录已失效，动态推送暂停。\n请管理员执行 /nso 登录 重新绑定。\n原因：{detail}"
        chain = _make_chain([Comp.Plain(text)])
        for umo in subscriptions[:20]:
            await self._send(umo, chain)

    # -------------------------------------------------------------- 好友数据
    async def _fetch_friends(self, *, force: bool = False) -> list[Friend]:
        now = time.time()
        if not force and self._friends_cache and now - self._friends_cache[0] < 30:
            return self._friends_cache[1]
        friends = await self._client.friends()
        self._friends_cache = (now, friends)
        return friends

    def _cached_friend_states(self) -> list[Friend]:
        friends: list[Friend] = []
        for fid, state in self.store.friend_states().items():
            try:
                friend_id = int(fid)
            except (TypeError, ValueError):
                continue
            friends.append(
                Friend(
                    id=friend_id,
                    name=str(state.get("name") or f"好友 {fid}"),
                    state=str(state.get("state") or "OFFLINE"),
                    updated_at=int(state.get("updated_at") or 0),
                )
            )
        return friends

    # ---------------------------------------------------------------- 指令
    @filter.command("nso", alias={"任天堂"})
    async def nso(self, event: AstrMessageEvent):
        args = _command_args(event)
        if " " in args:
            head, tail = args.split(" ", 1)
        else:
            head, tail = args, ""
        sub = _SUBCOMMANDS.get(head.casefold(), "")
        if not sub:
            # 允许 /nso 张三 直接查询
            tail = args
            sub = "query"
        arg = tail.strip()
        try:
            components = await self._run_subcommand(event, sub, arg)
        except NsoAuthRequired as exc:
            components = [Comp.Plain(f"🔐 {exc}")]
        except NsoError as exc:
            logger.warning("[NSO] 指令失败：%s", exc)
            components = [Comp.Plain(f"❌ {exc}")]
        except Exception as exc:  # noqa: BLE001
            logger.exception("[NSO] 指令执行异常")
            components = [Comp.Plain(f"❌ 执行失败：{type(exc).__name__}: {exc}")]
        if components:
            yield event.chain_result(components)

    async def _run_subcommand(self, event: AstrMessageEvent, sub: str, arg: str) -> list[Any]:
        handlers = {
            "help": self._cmd_help,
            "login": self._cmd_login,
            "logout": self._cmd_logout,
            "friends": self._cmd_friends,
            "query": self._cmd_query,
            "history": self._cmd_history,
            "playlog": self._cmd_playlog,
            "sub": self._cmd_sub,
            "unsub": self._cmd_unsub,
            "subs": self._cmd_subs,
            "status": self._cmd_status,
            "check": self._cmd_check,
            "me": self._cmd_me,
            "add_friend": self._cmd_add_friend,
            "confirm_add": self._cmd_confirm_add,
            "cancel_add": self._cmd_cancel_add,
            "friend_requests": self._cmd_friend_requests,
            "sent_requests": self._cmd_sent_requests,
            "accept_request": self._cmd_accept_request,
            "reject_request": self._cmd_reject_request,
            "cancel_request": self._cmd_cancel_request,
        }
        handler = handlers.get(sub, self._cmd_help)
        return await handler(event, arg)

    # ------------------------------------------------------------ 各子命令
    async def _cmd_help(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        return [Comp.Plain(_HELP_TEXT)]

    async def _cmd_login(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        if not self._is_admin(event):
            return [Comp.Plain("🔐 只有管理员可以绑定 / 解绑 Nintendo 账号。")]
        umo = self._umo(event)
        looks_like_link = bool(arg) and (
            "session_token_code" in arg
            or arg.startswith("npf")
            or "://auth" in arg
            or (len(arg) > 100 and " " not in arg)
        )
        if looks_like_link:
            record = self._login_challenges.pop(umo, None)
            if record is None:
                return [Comp.Plain("没有待完成的登录会话。请先发送 /nso 登录 获取授权链接。")]
            challenge, created_at = record
            if time.time() - created_at > 900:
                return [Comp.Plain("登录会话已超过 15 分钟，请重新发送 /nso 登录 获取新链接。")]
            account = await self._auth.login_with_redirect(arg, challenge)
            auto_subscribed = _is_group_session(umo)
            if auto_subscribed:
                await self.store.set_subscription(umo)
            self._friends_cache = None
            nickname = account.get("nickname") or "Nintendo 账号"
            friend_code = account.get("friend_code") or "未知"
            hint = (
                "已自动开启本群的动态推送。"
                if auto_subscribed
                else "私聊不会自动推送；需要接收请发送 /nso 订阅。"
            )
            return [
                Comp.Plain(
                    f"✅ 绑定成功：{nickname}（好友码 {friend_code}）\n"
                    f"{hint}发送 /nso 好友 查看好友列表。"
                )
            ]

        challenge = create_login_challenge()
        self._login_challenges[umo] = (challenge, time.time())
        return [
            Comp.Plain(
                "🔗 请在已登录 Nintendo 账号的浏览器中打开下面的链接：\n"
                f"{challenge.url}\n\n"
                "登录后点击「选择此人」（Select this person），\n"
                "在按钮上右键 →「复制链接地址」，把复制的 npf...://auth#... 链接\n"
                "用 /nso 登录 <链接> 发回来即可。\n"
                "（链接 15 分钟内有效；session_token 绑定后约 2 年有效）"
            )
        ]

    async def _cmd_logout(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        if not self._is_admin(event):
            return [Comp.Plain("🔐 只有管理员可以解绑 Nintendo 账号。")]
        await self.store.clear_session()
        self.store.reset_friend_states()
        await self.store.save()
        self._auth.set_session_token("")
        self._friends_cache = None
        return [Comp.Plain("✅ 已清除本地 Nintendo 登录态与好友状态快照。")]

    async def _cmd_friends(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        friends = await self._fetch_friends()
        if not friends:
            return [Comp.Plain("好友列表为空。请确认 Nintendo 账号已添加好友。")]
        playing = [friend for friend in friends if friend.playing]
        online = [friend for friend in friends if friend.online and not friend.playing]
        offline = [friend for friend in friends if not friend.online]
        offline.sort(key=lambda friend: friend.logout_at, reverse=True)
        ordered = playing + online + offline
        limit = max(5, min(50, self._cfg_int("friend_list_limit", 25)))
        lines = [f"👥 好友 {len(friends)} 位 · 在线 {len(playing) + len(online)} · 游玩 {len(playing)}"]
        for friend in ordered[:limit]:
            if friend.playing and friend.game:
                lines.append(f"🟢 {friend.name} — 正在游玩《{friend.game.name}》")
                lines.append(f"    累计 {format_duration(friend.game.total_minutes)}")
            elif friend.online:
                lines.append(f"🔵 {friend.name} — 在线")
            else:
                last_seen = format_relative(friend.logout_at, self._tz) if friend.logout_at else "未知"
                lines.append(f"⚫ {friend.name} — 最后在线 {last_seen}")
        if len(ordered) > limit:
            lines.append(f"… 仅显示前 {limit} 位（共 {len(ordered)} 位）")
        lines.append("\n用 /nso 查询 <好友名> 查看详情卡片。")
        return [Comp.Plain("\n".join(lines))]

    async def _cmd_query(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        query = arg or ""
        if not query:
            return [Comp.Plain("请指定好友名，例如：/nso 查询 张三")]
        friends = await self._fetch_friends()
        matches = select_friends(friends, query)
        if not matches:
            return [Comp.Plain(f"未找到匹配「{query}」的好友。发送 /nso 好友 查看好友列表。")]
        if len(matches) > 1:
            names = "\n".join(f"· {friend.name}" for friend in matches[:10])
            return [Comp.Plain(f"找到多位匹配的好友，请指定更完整的名字：\n{names}")]
        friend = matches[0]
        state = self.store.friend_state(friend.id) or {}
        started_at = int(state.get("game_since") or 0) if friend.playing else 0
        sessions = self.store.sessions_for(friend.id)
        image = await self._render_card(
            friend,
            title="好友游戏详情",
            started_at=started_at,
            sessions=sessions,
        )
        if image:
            components: list[Any] = [Comp.Image.fromBytes(image)]
            if friend.game and friend.game.shop_url:
                components.append(Comp.Plain(f"《{friend.game.name}》商店页：{friend.game.shop_url}"))
            return components
        text = build_card_text(friend, tz=self._tz, title="🎮 好友游戏详情", started_at=started_at)
        components = [Comp.Plain(text)]
        if friend.game and friend.game.image_url:
            try:
                components.append(Comp.Image.fromURL(friend.game.image_url))
            except Exception:  # noqa: BLE001
                pass
        return components

    async def _cmd_history(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        query = arg or ""
        if not query:
            return [Comp.Plain("请指定好友名，例如：/nso 记录 张三")]
        try:
            friends = await self._fetch_friends()
            source = "live"
        except NsoError as exc:
            friends = self._cached_friend_states()
            source = "cache"
            if not friends:
                raise exc
        matches = select_friends(friends, query)
        if not matches:
            return [Comp.Plain(f"未找到匹配「{query}」的好友。")]
        if len(matches) > 1:
            names = "\n".join(f"· {friend.name}" for friend in matches[:10])
            return [Comp.Plain(f"找到多位匹配的好友，请指定更完整的名字：\n{names}")]
        friend = matches[0]
        state = self.store.friend_state(friend.id) or {}
        sessions = sorted(
            self.store.sessions_for(friend.id),
            key=lambda item: float(item.get("end") or 0),
            reverse=True,
        )
        now = time.time()
        week = sessions_between(sessions, now - 7 * 86400)
        month = sessions_between(sessions, now - 30 * 86400)

        lines = [f"🎮 {friend.name} 的游玩记录"]
        if friend.playing and friend.game:
            game = friend.game
            lines.append(f"当前游戏：《{game.name}》")
            lines.append(
                f"官方累计：{format_duration(game.total_minutes)} · "
                f"首次游玩：{format_date(game.first_played_at, self._tz) if game.first_played_at else '未知'}"
            )
            game_since = int(state.get("game_since") or 0)
            if game_since:
                elapsed = max(1, int((now - game_since) // 60))
                lines.append(f"本次开始：{format_clock(game_since, self._tz)}（已观测 {format_duration(elapsed)}）")
        elif friend.online:
            lines.append("当前：在线，未公开正在游玩的游戏")
        else:
            last_seen = format_ts(friend.logout_at, self._tz) if friend.logout_at else "未知"
            lines.append(f"当前：离线（最后在线 {last_seen}）")
            if source == "cache":
                lines.append("（Nintendo 接口暂时不可用，以下仅为本地记录）")

        lines.append("")
        lines.append("—— 本插件观测 ——")
        lines.append(f"近 7 天：{len(week)} 次 · {format_duration(total_minutes(week))}")
        lines.append(f"近 30 天：{len(month)} 次 · {format_duration(total_minutes(month))}")
        if sessions:
            lines.append("最近记录：")
            for session in sessions[:8]:
                start = float(session.get("start") or 0)
                end = float(session.get("end") or 0)
                minutes = max(1, int((end - start) // 60))
                lines.append(
                    f"· {format_clock(start, self._tz)} – {format_clock(end, self._tz)} "
                    f"《{session.get('game') or '未知游戏'}》{format_duration(minutes)}"
                )
        else:
            lines.append("暂无本地记录（插件运行并轮询到游玩状态后才会积累）。")
        lines.append("")
        lines.append("说明：官方 /v4/User/PlayLog/Show 可以拉取最近玩过的游戏与累计时长，")
        lines.append("用 /nso 游玩记录 <好友> 查看；逐日时长仍需本插件轮询补充。")
        return [Comp.Plain("\n".join(lines))]

    async def _cmd_playlog(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        query = arg or ""
        if not query:
            return [Comp.Plain("请指定好友名，例如：/nso 游玩记录 张三")]
        friends = await self._fetch_friends()
        matches = select_friends(friends, query)
        if not matches:
            return [Comp.Plain(f"未找到匹配「{query}」的好友。发送 /nso 好友 查看好友列表。")]
        if len(matches) > 1:
            names = "\n".join(f"· {friend.name}" for friend in matches[:10])
            return [Comp.Plain(f"找到多位匹配的好友，请指定更完整的名字：\n{names}")]
        friend = matches[0]
        if not friend.nsa_id:
            return [Comp.Plain(f"没能拿到 {friend.name} 的 nsaId，无法查询官方游玩记录。")]

        entries = await self._client.play_log(friend.nsa_id)
        if not entries:
            return [
                Comp.Plain(
                    f"《{friend.name}》没有可用的官方游玩记录。\n"
                    "可能是对方把「游玩记录」设置为仅自己可见，或该账号从未上传游玩数据。"
                )
            ]

        ordered = sorted(
            entries,
            key=lambda game: (game.total_minutes, game.first_played_at),
            reverse=True,
        )
        total = sum(game.total_minutes for game in ordered)
        lines = [f"🎮 {friend.name} 的官方游玩记录（共 {len(ordered)} 款）"]
        for index, game in enumerate(ordered[:15], 1):
            first = format_date(game.first_played_at, self._tz) if game.first_played_at else "未知"
            lines.append(f"{index}. 《{game.name}》{format_duration(game.total_minutes)} · 首次 {first}")
        if len(ordered) > 15:
            lines.append(f"… 仅显示前 15 款（共 {len(ordered)} 款）")
        lines.append("")
        lines.append(f"合计已记录：{format_duration(total)}")
        lines.append("说明：数据来自任天堂 PlayLog，只含最近玩过的游戏，不提供逐日时长；")
        lines.append("对方若把「游玩记录」设为仅自己可见，这里会显示为空。")

        image = await self._render_playlog_card(friend, ordered)
        if image:
            return [Comp.Image.fromBytes(image)]

        components: list[Any] = [Comp.Plain("\n".join(lines))]
        if ordered[0].image_url:
            try:
                components.append(Comp.Image.fromURL(ordered[0].image_url))
            except Exception:  # noqa: BLE001
                pass
        return components

    async def _cmd_sub(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        umo = self._umo(event)
        names = split_name_filter(arg) if arg else []
        await self.store.set_subscription(umo, names)
        if names:
            return [Comp.Plain(f"✅ 已订阅本会话动态推送，仅监控：{'、'.join(names)}")]
        return [Comp.Plain("✅ 已订阅本会话动态推送（全部好友）。可用 /nso 订阅 好友A,好友B 限定范围。")]

    async def _cmd_unsub(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        umo = self._umo(event)
        removed = await self.store.remove_subscription(umo)
        if removed:
            return [Comp.Plain("✅ 已关闭本会话的动态推送。")]
        return [Comp.Plain("本会话原本就没有订阅推送。")]

    async def _cmd_subs(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        subscriptions = self.store.subscriptions()
        current = subscriptions.get(self._umo(event))
        lines = [f"📣 订阅会话：{len(subscriptions)} 个"]
        if current:
            friends = current.get("friends") or []
            lines.append(f"本会话：已订阅（{'全部好友' if not friends else '、'.join(friends)}）")
        else:
            lines.append("本会话：未订阅（发送 /nso 订阅 开启）")
        return [Comp.Plain("\n".join(lines))]

    async def _cmd_status(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        account = self.store.account
        now = time.time()
        lines = ["🛰 Nintendo 好友监控状态"]
        if self.store.session_token:
            nickname = account.get("nickname") or "未知"
            friend_code = account.get("friend_code") or "未知"
            lines.append(f"账号：{nickname}（好友码 {friend_code}）")
            lines.append("登录态：✅ session_token 已保存")
        else:
            lines.append("登录态：⚠️ 未登录（发送 /nso 登录）")

        if self._auth.credential_ready:
            remain = max(0, int((self._auth.credential_expires_at - now) // 60))
            lines.append(f"凭证：✅ 有效，剩余约 {remain} 分钟")
        else:
            lines.append("凭证：— 尚未获取（下次请求时自动登录）")

        lines.append(f"轮询：每 {self._poll_interval()} 秒 · 推送开关 {'开' if self._cfg_bool('enable_push', True) else '关'}")
        if self._last_poll_at:
            state = "成功" if self._last_poll_ok else "失败"
            lines.append(f"上次轮询：{format_relative(self._last_poll_at, self._tz)}（{state}）")
        elif self.store.last_poll_at:
            lines.append(f"上次轮询：{format_relative(self.store.last_poll_at, self._tz)}")
        else:
            lines.append("上次轮询：尚未开始")
        if self._failures:
            lines.append(f"连续失败：{self._failures} 次")
        if self._last_error:
            lines.append(f"最近错误：{self._last_error[:200]}")

        cached = self._friends_cache[1] if self._friends_cache else []
        if cached:
            playing = sum(1 for friend in cached if friend.playing)
            lines.append(f"好友缓存：{len(cached)} 位 · 正在游玩 {playing} 位")
        subscriptions = self.store.subscriptions()
        lines.append(f"订阅会话：{len(subscriptions)} 个")
        current = subscriptions.get(self._umo(event))
        lines.append(f"本会话：{'已订阅' if current else '未订阅'}")
        return [Comp.Plain("\n".join(lines))]

    async def _cmd_check(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        if not self._is_admin(event):
            return [Comp.Plain("🔐 只有管理员可以手动触发检查。")]
        if not self.store.session_token:
            return [Comp.Plain("尚未登录 Nintendo 账号，请先执行 /nso 登录。")]
        result = await self._poll_once(push=True)
        if result.seeded:
            return [Comp.Plain(f"✅ 已初始化 {len(result.friends)} 位好友的状态（首轮不推送）。")]
        if not result.changes:
            return [Comp.Plain(f"✅ 检查完成，共 {len(result.friends)} 位好友，暂无状态变化。")]
        lines = [f"✅ 检查完成，发现 {len(result.changes)} 条变化："]
        for change in result.changes[:10]:
            if change.kind == "stopped":
                lines.append(f"⚫ {change.friend.name} 结束了《{change.previous_game}》")
            elif change.kind == "changed":
                game = change.friend.game.name if change.friend.game else "未知游戏"
                lines.append(f"🔄 {change.friend.name} 切换到了《{game}》")
            else:
                game = change.friend.game.name if change.friend.game else "未知游戏"
                lines.append(f"🟢 {change.friend.name} 开始游玩《{game}》")
        return [Comp.Plain("\n".join(lines))]

    async def _cmd_me(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        account = self.store.account
        if not self.store.session_token:
            return [Comp.Plain("尚未登录 Nintendo 账号，请先执行 /nso 登录。")]
        lines = [
            "👤 当前 Nintendo 账号",
            f"昵称：{account.get('nickname') or '未知'}",
            f"好友码：{account.get('friend_code') or '未知'}",
            f"国家/地区：{account.get('country') or '未知'}",
            f"语言：{account.get('language') or '未知'}",
        ]
        return [Comp.Plain("\n".join(lines))]

    # ------------------------------------------------------------ 好友管理
    async def _cmd_add_friend(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        if not self._is_admin(event):
            return [Comp.Plain("🔐 只有管理员可以发送好友申请。")]
        code = _normalize_friend_code(arg)
        if not code:
            return [Comp.Plain("请提供 12 位好友码，例如：/nso 加好友 1234-5678-9012（SW- 前缀可省略）")]

        target = await self._client.lookup_friend_code(code)
        nsa_id = str(target.get("nsaId") or "").strip()
        name = str(target.get("name") or "未知用户")
        if not nsa_id:
            return [Comp.Plain("好友码查询没有返回 nsaId，无法发送申请。")]

        try:
            friends = await self._fetch_friends(force=True)
            if any(friend.nsa_id and friend.nsa_id == nsa_id for friend in friends):
                return [Comp.Plain(f"「{name}」已经是你的好友，无需重复申请。")]
        except NsoError:
            pass

        self._pending_friend_requests[self._umo(event)] = {
            "nsa_id": nsa_id,
            "name": name,
            "code": code,
            "created_at": time.time(),
        }
        return [
            Comp.Plain(
                f"找到用户：{name}\n好友码：{code}\n\n"
                "确认发送好友申请请执行：/nso 确认加好友\n"
                "放弃请执行：/nso 取消加好友（3 分钟内有效）"
            )
        ]

    async def _cmd_confirm_add(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        if not self._is_admin(event):
            return [Comp.Plain("🔐 只有管理员可以发送好友申请。")]
        umo = self._umo(event)
        record = self._pending_friend_requests.pop(umo, None)
        if not record:
            return [Comp.Plain("没有待确认的好友申请。请先执行 /nso 加好友 <好友码>。")]
        if time.time() - float(record.get("created_at") or 0) > 180:
            return [Comp.Plain("待确认的申请已超过 3 分钟，请重新执行 /nso 加好友 <好友码>。")]

        payload = await self._client.send_friend_request(str(record["nsa_id"]))
        request_id = str(((payload.get("result") or {}).get("id")) or "")
        suffix = f"\n申请 ID：{request_id}" if request_id else ""
        return [
            Comp.Plain(
                f"✅ 已向 {record.get('name')}（{record.get('code')}）发送好友申请。"
                f"对方接受后才会出现在好友列表。{suffix}"
            )
        ]

    async def _cmd_cancel_add(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        if not self._is_admin(event):
            return [Comp.Plain("🔐 只有管理员可以管理好友申请。")]
        record = self._pending_friend_requests.pop(self._umo(event), None)
        if not record:
            return [Comp.Plain("没有待确认的好友申请。")]
        return [Comp.Plain(f"已取消向 {record.get('name')} 发送好友申请。")]

    async def _cmd_friend_requests(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        if not self._is_admin(event):
            return [Comp.Plain("🔐 只有管理员可以查看好友申请。")]
        requests = await self._client.received_friend_requests()
        if not requests:
            return [Comp.Plain("📥 当前没有收到好友申请。")]
        lines = [f"📥 收到 {len(requests)} 条好友申请"]
        for item in requests[:10]:
            sender = item.get("sender") or {}
            name = str(sender.get("name") or "未知用户")
            request_id = str(item.get("id") or "")
            created = format_relative(float(item.get("createdAt") or 0), self._tz)
            unread = "" if item.get("hasRead") else " · 未读"
            lines.append(f"· {name} — {created}{unread}\n  ID：{request_id}")
        if len(requests) > 10:
            lines.append(f"… 仅显示前 10 条（共 {len(requests)} 条）")
        lines.append("\n用 /nso 接受申请 <ID> 或 /nso 拒绝申请 <ID> 处理。")
        return [Comp.Plain("\n".join(lines))]

    async def _cmd_sent_requests(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        if not self._is_admin(event):
            return [Comp.Plain("🔐 只有管理员可以查看好友申请。")]
        requests = await self._client.sent_friend_requests()
        if not requests:
            return [Comp.Plain("📤 当前没有已发送的好友申请。")]
        lines = [f"📤 已发送 {len(requests)} 条好友申请"]
        for item in requests[:10]:
            receiver = item.get("receiver") or {}
            name = str(receiver.get("name") or "未知用户")
            request_id = str(item.get("id") or "")
            created = format_relative(float(item.get("createdAt") or 0), self._tz)
            lines.append(f"· {name} — {created}\n  ID：{request_id}")
        if len(requests) > 10:
            lines.append(f"… 仅显示前 10 条（共 {len(requests)} 条）")
        lines.append("\n用 /nso 取消申请 <ID> 撤回申请。")
        return [Comp.Plain("\n".join(lines))]

    async def _cmd_accept_request(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        if not self._is_admin(event):
            return [Comp.Plain("🔐 只有管理员可以处理好友申请。")]
        request_id = (arg or "").strip()
        if not request_id:
            return [Comp.Plain("请提供申请 ID，例如：/nso 接受申请 0123456789abcdef")]
        await self._client.accept_friend_request(request_id)
        self._friends_cache = None
        return [Comp.Plain(f"✅ 已接受好友申请（ID：{request_id}）。好友列表会在下一轮刷新。")]

    async def _cmd_reject_request(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        if not self._is_admin(event):
            return [Comp.Plain("🔐 只有管理员可以处理好友申请。")]
        request_id = (arg or "").strip()
        if not request_id:
            return [Comp.Plain("请提供申请 ID，例如：/nso 拒绝申请 0123456789abcdef")]
        await self._client.reject_friend_request(request_id)
        return [Comp.Plain(f"✅ 已拒绝好友申请（ID：{request_id}）。")]

    async def _cmd_cancel_request(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        if not self._is_admin(event):
            return [Comp.Plain("🔐 只有管理员可以处理好友申请。")]
        request_id = (arg or "").strip()
        if not request_id:
            return [Comp.Plain("请提供申请 ID，例如：/nso 取消申请 0123456789abcdef")]
        await self._client.cancel_friend_request(request_id)
        return [Comp.Plain(f"✅ 已撤回好友申请（ID：{request_id}）。")]

    # ---------------------------------------------------------------- 工具
    @staticmethod
    def _umo(event: AstrMessageEvent) -> str:
        return str(getattr(event, "unified_msg_origin", "") or "unknown")

    @staticmethod
    def _is_admin(event: AstrMessageEvent) -> bool:
        checker = getattr(event, "is_admin", None)
        if callable(checker):
            try:
                return bool(checker())
            except Exception:  # noqa: BLE001
                pass
        role = str(getattr(event, "role", "") or "").strip().lower()
        if role:
            return role in {"admin", "owner"}
        return True

    # ================================================================ PSN
    async def _on_psn_tokens(self, refresh_token: str) -> None:
        store = getattr(self, "psn_store", None)
        if store is not None:
            await store.set_session_token(refresh_token)

    async def _on_psn_account(self, account: dict[str, Any]) -> None:
        store = getattr(self, "psn_store", None)
        if store is not None:
            await store.set_account(account)

    def _psn_poll_interval(self) -> float:
        return max(60.0, self._cfg_float("psn_poll_interval", 120.0))

    async def _psn_sleep(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            return

    async def _psn_poll_loop(self) -> None:
        interval = self._psn_poll_interval()
        await self._psn_sleep(3.0)
        while not self._stop.is_set():
            delay = interval
            try:
                await self._psn_poll_once()
                self._psn_failures = 0
            except PsnAuthRequired as exc:
                logger.warning("[PSN] %s", exc)
                delay = 1800
            except Exception as exc:  # noqa: BLE001 - 后台任务不能死
                self._psn_failures += 1
                self._psn_last_poll_ok = False
                self._psn_last_error = f"{type(exc).__name__}: {exc}"
                logger.warning("[PSN] 轮询失败（连续 %s 次）：%s", self._psn_failures, exc)
                delay = min(interval * (2 ** min(self._psn_failures, 3)), 1800)
            delay = max(60.0, delay) * (0.95 + random.random() * 0.1)
            await self._psn_sleep(delay)

    async def _psn_poll_once(self, *, push: bool = True) -> PollResult:
        async with self._psn_poll_lock:
            result = await self._psn_monitor.poll(self._psn_client)
            self._psn_friends_cache = (time.time(), result.friends)
            self._psn_last_poll_at = time.time()
            self._psn_last_poll_ok = True
        if push and not result.seeded and result.changes:
            await self._psn_dispatch(result.changes)
        return result

    async def _psn_fetch_friends(self) -> list[PsnFriend]:
        cached = self._psn_friends_cache
        if cached and time.time() - cached[0] < 30:
            return cached[1]
        friends = await self._psn_client.friends()
        self._psn_friends_cache = (time.time(), friends)
        return friends

    async def _psn_dispatch(self, changes: list[Change]) -> None:
        if not self._cfg_bool("psn_enable_push", True):
            return
        max_push = max(1, min(20, self._cfg_int("psn_max_push_per_cycle", 6)))
        notify_start = self._cfg_bool("psn_notify_game_start", True)
        notify_change = self._cfg_bool("psn_notify_game_change", True)
        notify_stop = self._cfg_bool("psn_notify_game_stop", False)

        subscriptions = {
            umo: sub
            for umo, sub in self.psn_store.subscriptions().items()
            if sub.get("enabled", True)
        }
        if not subscriptions:
            return

        pushed = 0
        skipped = 0
        for change in changes:
            if change.kind == "started" and not notify_start:
                continue
            if change.kind == "changed" and not notify_change:
                continue
            if change.kind == "stopped" and not notify_stop:
                continue
            recipients = [
                umo
                for umo, sub in subscriptions.items()
                if subscription_matches(sub, change.friend.name)
            ]
            if not recipients:
                continue
            if pushed >= max_push:
                skipped += 1
                continue
            try:
                chain = await self._build_psn_change_chain(change)
            except Exception:  # noqa: BLE001
                logger.warning("[PSN] 构建推送消息失败：%s", change.friend.name, exc_info=True)
                continue
            pushed += 1
            for umo in recipients:
                await self._send(umo, chain)
                await asyncio.sleep(0.3)
        if skipped:
            logger.warning("[PSN] 单轮动态过多，已跳过 %s 条推送", skipped)

    async def _build_psn_change_chain(self, change: Change) -> Any:
        friend = change.friend
        if change.kind == "stopped":
            return _make_chain(
                [
                    Comp.Plain(
                        build_stopped_text(
                            friend,
                            game=change.previous_game,
                            minutes=change.duration_minutes,
                            tz=self._tz,
                        )
                    )
                ]
            )
        title = "好友切换了游戏" if change.kind == "changed" else "好友开始游玩"
        state = self.psn_store.friend_state(friend.id)
        game_since = int(state.get("game_since") or 0) if state else 0
        image = await self._render_card(
            friend,
            title=title,
            started_at=game_since,
            platform_label=getattr(friend, "platform", "") or "",
            brand="psn",
        )
        if image:
            return _make_chain([Comp.Image.fromBytes(image)])
        components: list[Any] = [
            Comp.Plain(build_card_text(friend, tz=self._tz, title=f"🎮 {title}"))
        ]
        if friend.game and friend.game.image_url:
            try:
                components.append(Comp.Image.fromURL(friend.game.image_url))
            except Exception:  # noqa: BLE001
                pass
        return _make_chain(components)

    # ------------------------------------------------------------ 指令
    @filter.command("psn", alias={"playstation"})
    async def psn(self, event: AstrMessageEvent):
        args = _psn_command_args(event)
        if " " in args:
            head, tail = args.split(" ", 1)
        else:
            head, tail = args, ""
        sub = _PSN_SUBCOMMANDS.get(head.casefold(), "")
        if not sub:
            tail = args
            sub = "query"
        arg = tail.strip()
        try:
            components = await self._psn_run_subcommand(event, sub, arg)
        except PsnAuthRequired as exc:
            components = [Comp.Plain(f"🔐 {exc}")]
        except PsnError as exc:
            logger.warning("[PSN] 指令失败：%s", exc)
            components = [Comp.Plain(f"❌ {exc}")]
        except Exception as exc:  # noqa: BLE001
            logger.exception("[PSN] 指令执行异常")
            components = [Comp.Plain(f"❌ 执行失败：{type(exc).__name__}: {exc}")]
        if components:
            yield event.chain_result(components)

    async def _psn_run_subcommand(
        self, event: AstrMessageEvent, sub: str, arg: str
    ) -> list[Any]:
        handlers = {
            "help": self._psn_cmd_help,
            "login": self._psn_cmd_login,
            "logout": self._psn_cmd_logout,
            "friends": self._psn_cmd_friends,
            "query": self._psn_cmd_query,
            "playlog": self._psn_cmd_playlog,
            "sub": self._psn_cmd_sub,
            "unsub": self._psn_cmd_unsub,
            "subs": self._psn_cmd_subs,
            "status": self._psn_cmd_status,
            "check": self._psn_cmd_check,
            "me": self._psn_cmd_me,
        }
        handler = handlers.get(sub, self._psn_cmd_help)
        return await handler(event, arg)

    async def _psn_cmd_help(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        return [Comp.Plain(_PSN_HELP_TEXT)]

    async def _psn_cmd_login(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        if not self._is_admin(event):
            return [Comp.Plain("🔐 只有管理员可以绑定 / 解绑 PSN 账号。")]
        if not arg:
            return [
                Comp.Plain(
                    "🔗 获取 NPSSO 的步骤：\n"
                    "1. 浏览器登录 https://www.playstation.com/\n"
                    "2. 同一个浏览器打开 https://ca.account.sony.com/api/v1/ssocookie\n"
                    '3. 页面会显示 {"npsso":"<64 位字符串>"}\n'
                    "4. 把 npsso 的值用「/psn 登录 <NPSSO>」发给我\n\n"
                    "⚠️ NPSSO 等同账号密码，建议私聊发送。有效期约 2 个月，"
                    "过期后需要重新获取。"
                )
            ]
        if len(arg) < 40:
            return [Comp.Plain("NPSSO 看起来不完整（应为 64 位字符串），请检查后重试。")]
        account = await self._psn_auth.login_with_npsso(arg)
        self._psn_friends_cache = None
        if self._cfg_bool("psn_enable_poll", True) and (
            self._psn_poll_task is None or self._psn_poll_task.done()
        ):
            self._psn_poll_task = asyncio.create_task(
                self._psn_poll_loop(), name=f"{PLUGIN_NAME}-psn-poll"
            )
        umo = self._umo(event)
        auto_subscribed = _is_group_session(umo)
        if auto_subscribed:
            await self.psn_store.set_subscription(umo)
        online_id = account.get("online_id") or "未知"
        account_id = account.get("account_id") or "未知"
        hint = (
            "已自动开启本群的动态推送。"
            if auto_subscribed
            else "私聊不会自动推送；需要接收请发送 /psn 订阅。"
        )
        return [
            Comp.Plain(
                f"✅ 绑定成功：{online_id}（accountId {account_id}）\n"
                f"{hint}发送 /psn 好友 查看好友列表。"
            )
        ]

    async def _psn_cmd_logout(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        if not self._is_admin(event):
            return [Comp.Plain("🔐 只有管理员可以绑定 / 解绑 PSN 账号。")]
        self._psn_auth.set_refresh_token("")
        self._psn_friends_cache = None
        task = self._psn_poll_task
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._psn_poll_task = None
        await self.psn_store.clear_session()
        self.psn_store.reset_friend_states()
        await self.psn_store.save()
        return [Comp.Plain("✅ 已清除 PSN 登录态与好友快照。")]

    async def _psn_cmd_friends(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        friends = await self._psn_fetch_friends()
        if not friends:
            return [Comp.Plain("好友列表为空（或对方都未公开在线状态）。")]
        ordered = sorted(
            friends,
            key=lambda item: (0 if item.playing else (1 if item.online else 2), item.name.casefold()),
        )
        limit = max(1, min(60, self._cfg_int("psn_friend_list_limit", 30)))
        lines = [f"🎮 PSN 好友 {len(friends)} 位"]
        for friend in ordered[:limit]:
            if friend.playing and friend.game:
                platform = f"[{friend.platform}] " if friend.platform else ""
                lines.append(f"🟢 {friend.name} — {platform}《{friend.game.name}》")
            elif friend.online:
                lines.append(f"🔵 {friend.name} — 在线")
            else:
                last_seen = (
                    format_relative(friend.logout_at, self._tz) if friend.logout_at else "未知"
                )
                lines.append(f"⚫ {friend.name} — 最后在线 {last_seen}")
        if len(ordered) > limit:
            lines.append(f"… 仅显示前 {limit} 位（共 {len(ordered)} 位）")
        lines.append("\n用 /psn 查询 <好友名> 查看详情卡片。")
        return [Comp.Plain("\n".join(lines))]

    async def _psn_cmd_query(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        query = arg or ""
        if not query:
            return [Comp.Plain("请指定好友名，例如：/psn 查询 张三")]
        friends = await self._psn_fetch_friends()
        matches = select_friends(friends, query)
        if not matches:
            return [Comp.Plain(f"未找到匹配「{query}」的好友。发送 /psn 好友 查看好友列表。")]
        if len(matches) > 1:
            names = "\n".join(f"· {friend.name}" for friend in matches[:10])
            return [Comp.Plain(f"找到多位匹配的好友，请指定更完整的名字：\n{names}")]
        friend = matches[0]
        state = self.psn_store.friend_state(friend.id) or {}
        started_at = int(state.get("game_since") or 0) if friend.playing else 0
        image = await self._render_card(
            friend,
            title="好友游戏详情",
            started_at=started_at,
            platform_label=friend.platform,
            brand="psn",
        )
        if image:
            return [Comp.Image.fromBytes(image)]
        text = build_card_text(friend, tz=self._tz, title="🎮 好友游戏详情", started_at=started_at)
        components: list[Any] = [Comp.Plain(text)]
        if friend.game and friend.game.image_url:
            try:
                components.append(Comp.Image.fromURL(friend.game.image_url))
            except Exception:  # noqa: BLE001
                pass
        return components

    async def _psn_cmd_playlog(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        query = arg or ""
        if not query:
            return [Comp.Plain("请指定好友名，例如：/psn 游玩记录 张三")]
        friends = await self._psn_fetch_friends()
        matches = select_friends(friends, query)
        if not matches:
            return [Comp.Plain(f"未找到匹配「{query}」的好友。发送 /psn 好友 查看好友列表。")]
        if len(matches) > 1:
            names = "\n".join(f"· {friend.name}" for friend in matches[:10])
            return [Comp.Plain(f"找到多位匹配的好友，请指定更完整的名字：\n{names}")]
        friend = matches[0]

        games = await self._psn_client.played_games(friend.id)
        if not games:
            return [
                Comp.Plain(
                    f"《{friend.name}》没有可用的游玩记录。\n"
                    "可能是对方把「游戏与游玩时间」设置为仅自己可见，或该账号从未上传数据。"
                )
            ]

        ordered = sorted(
            games,
            key=lambda game: (game.last_played_at, game.total_minutes),
            reverse=True,
        )
        total = sum(game.total_minutes for game in ordered)
        lines = [f"🎮 {friend.name} 的游玩记录（共 {len(ordered)} 款）"]
        for index, game in enumerate(ordered[:15], 1):
            last = format_date(game.last_played_at, self._tz) if game.last_played_at else "未知"
            lines.append(
                f"{index}. 《{game.name}》{format_duration(game.total_minutes)} · "
                f"{game.play_count} 次 · 最近 {last}"
            )
        if len(ordered) > 15:
            lines.append(f"… 仅显示前 15 款（共 {len(ordered)} 款）")
        lines.append("")
        lines.append(f"合计已记录：{format_duration(total)}")
        lines.append("说明：数据来自 PSN，只含最近玩过的游戏；对方设为仅自己可见时会为空。")

        image = await self._render_playlog_card(
            friend,
            ordered,
            title="游玩记录",
            meta_label="最近游玩",
            meta_field="last_played_at",
            brand="psn",
        )
        if image:
            return [Comp.Image.fromBytes(image)]

        components: list[Any] = [Comp.Plain("\n".join(lines))]
        if ordered[0].image_url:
            try:
                components.append(Comp.Image.fromURL(ordered[0].image_url))
            except Exception:  # noqa: BLE001
                pass
        return components

    async def _psn_cmd_sub(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        umo = self._umo(event)
        names = split_name_filter(arg) if arg else []
        await self.psn_store.set_subscription(umo, names)
        if names:
            return [Comp.Plain(f"✅ 已订阅 PSN 动态推送，仅监控：{'、'.join(names)}")]
        return [Comp.Plain("✅ 已订阅 PSN 动态推送（全部好友）。可用 /psn 订阅 好友A,好友B 限定范围。")]

    async def _psn_cmd_unsub(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        removed = await self.psn_store.remove_subscription(self._umo(event))
        if removed:
            return [Comp.Plain("✅ 已关闭本会话的 PSN 动态推送。")]
        return [Comp.Plain("本会话原本就没有订阅 PSN 推送。")]

    async def _psn_cmd_subs(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        subscriptions = self.psn_store.subscriptions()
        current = subscriptions.get(self._umo(event))
        lines = [f"📣 订阅会话：{len(subscriptions)} 个"]
        if current:
            friends = current.get("friends") or []
            lines.append(
                f"本会话：已订阅（{'全部好友' if not friends else '、'.join(friends)}）"
            )
        else:
            lines.append("本会话：未订阅（发送 /psn 订阅 开启）")
        return [Comp.Plain("\n".join(lines))]

    async def _psn_cmd_status(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        account = self.psn_store.account
        lines = ["🛰 PlayStation 好友监控状态"]
        if self.psn_store.session_token:
            lines.append(f"账号：{account.get('online_id') or '未知'}")
            lines.append(f"accountId：{account.get('account_id') or '未知'}")
            lines.append("登录态：✅ refresh_token 已保存")
        else:
            lines.append("登录态：⚠️ 未登录（发送 /psn 登录）")
        if self._psn_auth.token_ready:
            lines.append("凭证：✅ access_token 有效")
        else:
            lines.append("凭证：— 尚未获取（下次请求时自动刷新）")
        lines.append(
            f"轮询：每 {self._psn_poll_interval():.0f} 秒 · "
            f"推送开关 {'开' if self._cfg_bool('psn_enable_push', True) else '关'}"
        )
        if self._psn_last_poll_at:
            state = "成功" if self._psn_last_poll_ok else "失败"
            lines.append(
                f"上次轮询：{format_relative(self._psn_last_poll_at, self._tz)}（{state}）"
            )
            if not self._psn_last_poll_ok and self._psn_last_error:
                lines.append(f"最近错误：{self._psn_last_error[:160]}")
        else:
            lines.append("上次轮询：尚未开始")
        cached = self._psn_friends_cache
        if cached:
            lines.append(f"好友缓存：{len(cached[1])} 位")
        return [Comp.Plain("\n".join(lines))]

    async def _psn_cmd_check(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        if not self._is_admin(event):
            return [Comp.Plain("🔐 只有管理员可以触发立即刷新。")]
        if not self._psn_auth.logged_in:
            return [Comp.Plain("尚未登录 PSN，请先发送 /psn 登录。")]
        result = await self._psn_poll_once()
        return [
            Comp.Plain(
                f"✅ 已刷新：好友 {len(result.friends)} 位，"
                f"本轮变化 {len(result.changes)} 条。"
            )
        ]

    async def _psn_cmd_me(self, event: AstrMessageEvent, arg: str) -> list[Any]:
        account = self.psn_store.account
        if not account:
            return [Comp.Plain("尚未绑定 PSN 账号，发送 /psn 登录 开始。")]
        return [
            Comp.Plain(
                f"🎮 PSN 账号：{account.get('online_id') or '未知'}\n"
                f"accountId：{account.get('account_id') or '未知'}"
            )
        ]
