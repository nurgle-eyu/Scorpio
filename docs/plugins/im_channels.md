# IM 通道适配器开发与接入指南

`src/companion_core/extensions/channels/` 提供统一基类 `ChannelAdapter` 与运行时分发器 `ChannelDispatcher`，将外部聊天平台事件标准化为内核 `IncomingMessage`，并把日常多气泡 `OutputBubble` 平滑推送回目标会话。

## 已内置标准适配器

1. **QQ / NapCat / Lagrange（OneBot v11）**：`OneBotV11Adapter`
   - 入站校验：`X-Signature: sha1=<hmac>`（通过 `webhook_secret_env` 配置环境变量）。
   - 消息解析：兼容纯文本与 CQ 码/消息段数组，自动过滤机器人自身 `self_id` 防自循环，群聊可配置 `require_at_in_group=True` 仅在被 `@` 时触发。
   - 出站投递：`POST /send_private_msg` 与 `POST /send_group_msg`（`access_token_env` 注入 `Bearer` 鉴权）。
2. **Telegram Bot API**：`TelegramAdapter`
   - 入站校验：常量时间比对 `X-Telegram-Bot-Api-Secret-Token`（`webhook_secret_env`）。
   - 消息解析：解析 `message` / `edited_message`，自动忽略 `from.is_bot=True`，支持群聊 `@bot_username` 过滤与 `/writing`、`/rp`、`/ws <id>` 模式指令前缀。
   - 出站投递：`POST /bot<token>/sendMessage`（自动按 4096 字符分片，首条气泡附带 `reply_to_message_id`）。
3. **Discord Bot / Interaction**：`DiscordAdapter`
   - 入站校验：支持 Interaction `PING (type=1)` 同步握手与 Ed25519 验签（可注入校验器或使用 `PyNaCl`）。
   - 消息解析：支持 Gateway `MESSAGE_CREATE` 与 Slash Command 参数提取，忽略 `author.bot=True`，支持频道白名单 `allowed_channel_ids`。
   - 出站投递：`POST /channels/{channel_id}/messages`（自动按 2000 字符上限安全切分）。
4. **合规企业微信群机器人（WeCom）**：`WeComWebhookAdapter`
   - 仅支持官方群机器人 Webhook（`qyapi.weixin.qq.com/cgi-bin/webhook/send`）与官方 SHA1 签名回调；配置校验层明确拒绝个人微信号逆向协议（`itchat`、`wxauto`、`wxhook` 等）。

## 会话隔离与作用域安全

每个通道入站事件均通过 `build_safe_session_id(channel, chat_type, chat_id, user_id)` 生成确定性、无路径穿越字符的 `session_id`（`<= 64` 字符），确保不同私聊用户与群聊成员之间不会串台。

挂载入站 Webhook 前需配置对应的验签密钥或公钥。凭据缺失时，Webhook 返回 401。`/writing` 和 `/rp` 未指定 `/ws <id>` 时，使用各通道会话下按模式分开的工作区。

## 代码挂载示例

```python
from companion_core.extensions import (
    ChannelDispatcher,
    ExtensionsConfig,
    ExtensionRegistry,
    create_channel_webhook_router,
)

cfg = ExtensionsConfig()
registry = ExtensionRegistry(cfg)
registry.set_plugin_enabled("channel.onebot", True)

dispatcher = registry.build_channel_dispatcher(runtime=runtime)
# 可选：向 FastAPI app 挂载统一 Webhook 路由 /extensions/channels/{channel}/webhook
app.include_router(create_channel_webhook_router(dispatcher))
```
