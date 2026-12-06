# 多模态语音 / Live2D 桥接与离线主动触发器指南

## 1. 流式 TTS 切句（`StreamingTTSSentenceChunker`）

位于 `src/companion_core/extensions/multimodal.py`，用于在模型流式生成阶段把增量 `delta` 实时切分为低延迟语音合成句段（`TTSSentenceEvent`）：

- 按中英文句末标点（`。！？!?；;\n`）切分，同时自动保护 URL（`https://...`）、小数点（`3.14`）与省略号（`...`）不被误拆；
- 自动合并过短碎片（可配 `tts_min_chunk_chars`）并在超长句时优雅退回子句停顿切分；
- 支持用户打断：`chunker.interrupt(turn_id)` 清空缓存并立刻发送 `tts_interrupt` 停播信号。

## 2. Live2D & Open-LLM-VTuber 情绪标签桥接

`Live2DEmotionBridge` 将内核 `CompanionState`（`mood`、`mood_intensity`）与安全标记映射为标准表情事件：

- 生成 `Live2DEmotionEvent`（`expression` / `motion_group` / `intensity` / `lip_sync_text`）及兼容 **Open-LLM-VTuber** 的 `OpenLLMVTuberEvent`（`type="audio-text-sync"`, `actions.expressions`, `actions.motions`）。
- **心理危机安全约束（G5 联动）**：当 `ctx.crisis_triggered=True` 时，强制锁定温和关切表情（`expression="concerned"`, `motion_group="idle"`, `crisis_safe_mode=True`），绝不触发轻松或恋爱向动作。
- 通过 `MultimodalBridgeMiddleware`（继承 `BaseMiddleware`）可零侵入挂载到 `CompanionPipeline` 的 `on_output_pace` 阶段，完全不改变 Prompt Cache 段 1/2。

## 3. 离线主动触发调度器（`ProactiveTriggerScheduler`，默认关闭）

位于 `src/companion_core/extensions/proactive.py`，**`ProactiveConfig.enabled` 默认为 `False`**。启用后可基于 `VirtualClock` 评估两类触发条件：

1. **约定到期提醒（`promise_due`）**：检查 `state.active_promises` 中在 `promise_lead_minutes` 窗口内即将或已经到期的活跃约定；
2. **长时间静默问候（`idle_checkin`）**：当距 `state.last_interaction_at` 超过 `min_idle_hours` 时生成轻柔的问候候选。

内置防骚扰守卫：
- **夜间免打扰窗口（`quiet_hours_start` ~ `quiet_hours_end`）**：支持跨午夜区间（如 23:00–08:00）拦截主动打扰；
- **冷却与每日上限**：受 `min_interval_hours` 与 `max_proactive_per_day` 严格限制；
- **单一写入入口遵守**：调度器本身**绝不直写 `state.json`**，所有主动轮次的状态变化必须走 `CompanionPipeline` / `StateManager.propose_and_commit()`。
