"""Pluggable IM channel adapters (OneBot v11, Telegram, Discord, compliant WeCom)."""

from companion_core.extensions.channels.base import (
    ChannelAdapter,
    ChannelDeliveryResult,
    ChannelDispatcher,
    ChannelDispatchReport,
    InboundChannelEvent,
    OutboundChannelMessage,
    create_channel_webhook_router,
)
from companion_core.extensions.channels.discord import DiscordAdapter
from companion_core.extensions.channels.onebot import OneBotV11Adapter
from companion_core.extensions.channels.telegram import TelegramAdapter
from companion_core.extensions.channels.wecom import WeComWebhookAdapter

__all__ = [
    "ChannelAdapter",
    "ChannelDeliveryResult",
    "ChannelDispatchReport",
    "ChannelDispatcher",
    "DiscordAdapter",
    "InboundChannelEvent",
    "OneBotV11Adapter",
    "OutboundChannelMessage",
    "TelegramAdapter",
    "WeComWebhookAdapter",
    "create_channel_webhook_router",
]
