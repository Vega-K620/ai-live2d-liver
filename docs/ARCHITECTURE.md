# Technical Architecture Blueprint (`docs/ARCHITECTURE.md`)

本文档为 **AI Live2D Liver** 的分阶段开发提供统一工程契约，确保跨对话实施时模块接口、数据模型与舞台协议保持一致。

---

## 1. Live2D 渲染与程序化动作规格（`model_gemini`）

### 1.1 资源托管路径
后端 FastAPI 以只读静态路由挂载工作区现有资源（不搬移原文件）：
- `/static/cubism/live2dcubismcore.min.js` → `cubism/live2dcubismcore.min.js`
- `/static/models/gemini/...` → `model_gemini/...`
- `/static/assets/...` → `assets/...`

### 1.2 8 种内置表情映射表
统一使用英文 key 作为 LLM/WS 协议中的标准表情标识：

| 协议 Key | 模型文件 | 特殊参数注意点 |
| :--- | :--- | :--- |
| `normal` | （复位默认表情） | 恢复自然眨眼与默认眉眼 |
| `happy` | `happy.exp3.json` | **`ParamEyeLOpen/ROpen = 0.0 (Overwrite)`**，激活时须暂停自动眨眼；含 `ParamMouthOpenY +0.35 (Add)`，口型输出需限幅防过张 |
| `blush` | `blush.exp3.json` | `ParamExpBlush` + `ParamCheek` |
| `star_eyes` | `star_eyes.exp3.json` | `ParamExpStarEyes` + 耳朵微动 `ParamEarTwitchL/R` |
| `heart_eyes` | `heart_eyes.exp3.json` | `ParamExpHeartEyes` + `ParamExpBlush` |
| `cry` | `cry.exp3.json` | `ParamExpCry` + 八字眉 + 嘴角下垂 |
| `dark` | `dark.exp3.json` | `ParamExpDark` + 清空 `ParamCheek` |
| `angry` | `angry.exp3.json` | `ParamExpAngry` + 压眉 + 鼓嘴 |
| `sweat` | `sweat.exp3.json` | `ParamExpSweat` + 不对称挑眉 |

### 1.3 程序化动作状态机（弥补无 `.motion3.json`）
按帧（`requestAnimationFrame` / Pixi Ticker）叠加计算，优先级从低到高：`待机层 → 情绪姿态偏置 → 说话重音/手势触发 → 表情混合 → 口型覆盖`：
- **自然呼吸**：`ParamBreath` 周期正弦波（~3.8s）+ 极轻微 `ParamBodyAngleY`。
- **自然眨眼**：2.5s~6.0s 随机间隔快速闭睁眼；当 `activeExpression === 'happy'` 时自动跳过。
- **视线游移**：`ParamEyeBallX/Y` 在「看镜头 / 看白板 / 思考微抬眼 / 看弹幕区」间平滑插值。
- **说话动态**：音频能量活跃时驱动轻微点头（`ParamAngleY`）、头部摇摆（`ParamAngleX/Z`）与身体跟随（`ParamBodyAngleX/Z`），借由 `gemini.physics3.json` 自动触发头发、马尾、衣摆与呆毛物理惯性。
- **语义微动作**：支持 `nod`（点头）、`shake`（摇头）、`tilt`（歪头思考）、`lean_in`（凑近镜头）、`surprised`（轻惊后仰）、`celebrate`（开心摇摆）。

### 1.4 五元音混合口型引擎
利用 Web Audio API `AnalyserNode` 获取实时 FFT 频谱与 RMS 音量包络：
- RMS 映射并平滑驱动 `ParamMouthOpenY`（说话时活跃，静音回落 `ParamSilence`）。
- 基于低/中/高频段能量比（简易共振峰近似：F1/F2 能量分布）实时混合驱动 `ParamA`、`ParamI`、`ParamU`、`ParamE`、`ParamO`，并做指数平滑避免抖动。

---

## 2. 双环路 AI 自主引擎设计

### 2.1 四槽位 LLM 适配层（`backend/app/brain/llm_client.py`）
统一封装异步接口（支持流式 `stream_chat` 与结构化/工具调用 `complete_json`）：
- `openai_compatible`：覆盖 DeepSeek、OpenAI、OpenRouter、硅基流动、各类中转站及本地 Ollama（`/v1`）。
- `gemini`：原生 Google Gemini API（支持多模态图片输入与流式输出）。
- 按槽位独立路由：`performer` / `director` / `vision` / `safety`，同时接入统一计数与每小时预算拦截器。

### 2.2 前台表演环（Performer Loop）
- **触发源**：事件权重队列（高优事件优先）或后台导播下发的「暖场/解说小纸条」。
- **流式输出协议**：要求模型以轻量标签开头或行内标注表情与微动作，例如：
  `[star_eyes][lean_in] 哇，这个新推理架构把 KV Cache 压缩了一大半！[happy] 简单说就像把厚字典换成了速查索引卡。`
- **分句流水线**：按中文/英文句末标点（`。！？!?…\n`）切分短句 → 送入安全合规检查 → 通过后并发请求 TTS → 按序入队推送给 `/stage` 播放（同时下发字幕与表情/动作指令）。

### 2.3 后台自主导播环（Director Loop）
- **触发源**：定时器（默认 30s）或关键事件（大额礼物/SC、冷场超过 `dead_air_sec`、人类导演自然语言指令、视觉模块检测到画面显著变化）。
- **可调用工具集（Structured Tool Calls）**：
  1. `set_scene(theme_id | asset_name)`：切换内置主题或本地 `assets/backgrounds/` 背景。
  2. `set_lighting(tint_hex, intensity, mood)`：调节舞台氛围灯光与暗角。
  3. `set_particles(preset, density)`：触发粒子（`none` / `starlight` / `matrix` / `bokeh` / `sakura` / `snow` / `confetti` / `hearts`）。
  4. `set_camera(preset | {scale, x, y, duration_ms})`：切换镜头机位（`closeup` / `bust` / `full` / `corner_right` / `corner_left`）。
  5. `update_whiteboard(visible, title, bullets[], footer?)`：更新科普白板/话题卡。
  6. `set_bgm(track_name | "none", volume)` & `play_sfx(sfx_name)`：控制音乐与音效。
  7. `web_search(query)`：执行联网检索，并将摘要写入导播上下文及可选同步到白板。
  8. `set_vision_mode(enabled, display_mode)`：切换看屏解说与投影大屏/透明布局。
  9. `inject_director_note(instruction, priority)`：给前台表演环递小纸条，引导下一段话术。

---

## 3. WebSocket 实时通信协议

所有消息统一封装为 JSON：
```json
{
  "type": "namespace.action",
  "ts": 1767260000000,
  "payload": {}
}
```

### 3.1 `/ws/stage`（后端 → 舞台单向为主 + 心跳/播放完回执）
- `stage.snapshot`：首连/重连时下发完整舞台状态（当前场景、光效、粒子、机位、透明开关、白板、投影状态、当前表情）。
- `speech.enqueue`：`{ utterance_id, text, expression, motion, audio_url, duration_ms?, reply_to?: {user, text} }`。
- `speech.interrupt`：急停静音或高优先级打断，立即清空舞台音频队列。
- `live2d.expression` / `live2d.motion` / `live2d.camera`：独立触发模型表现。
- `stage.scene` / `stage.lighting` / `stage.particles` / `stage.whiteboard` / `stage.bgm` / `stage.sfx` / `stage.transparent`：舞台全能控制指令。
- `stage.gift_fx`：`{ user, gift_name, count, tier }`（触发粒子与致谢横幅）。
- `stage.vision_frame`：`{ visible, mode, image_b64, width, height }`（投影大屏帧更新）。
- 舞台回执（舞台 → 后端）：`speech.started`、`speech.finished`（用于精准同步队列背压与冷场计时器）。

### 3.2 `/ws/control`（双向：指挥台与后端）
- 后端 → 指挥台：`control.telemetry`（在线状态、当前状态机、预算消耗、队列长度、当前场景/心情）、`control.log`（导播决策、弹幕事件、风控拦截日志）。
- 指挥台 → 后端：`control.power`（start/pause/resume/stop）、`control.emergency_mute`、`control.director_command`（自然语言指令）、`sandbox.emit`（注入模拟弹幕/礼物/SC/上舰/进房/提示词注入）、`control.manual_stage`（调试手动切表情/场景/机位/看屏）。

---

## 4. 语音流水线与强合规三层护栏

### 4.1 强合规双保险（`backend/app/safety/`）
1. **Layer 1（入脑清洗）**：清洗进入 LLM 的弹幕与用户名，剥离常见越狱/提示词注入模式与本地敏感词；命中高危直接丢弃并记审计日志。
2. **Layer 2（出口本地词库）**：前台分句结果在进 TTS 前先过本地正则/子串词表（0ms 级即时拦截）。
3. **Layer 3（轻模型出口实时复检）**：`safety` 槽位以 `temperature=0` 返回结构化判定 `{ safe: bool, reason: str }`，拦截隐蔽政治/违规/引战/诱导内容。
4. **安全兜底**：Layer 2 或 Layer 3 任一拦截时，自动替换为 `config.safety.fallback_lines` 中的预置极客风打圆场话术并正常播报，绝不冷场也不透传违禁内容。
5. **预算与频率护栏**：滑动 1 小时窗口统计 4 个槽位调用次数；超限时自动降级（暂停视觉/降低导播频次/提示指挥台）。

### 4.2 TTS 流式分句队列（`backend/app/tts/`）
- 主引擎调用本地 **GPT-SoVITS API v2**，根据句子携带的 `expression` 自动查 `emotion_refs` 匹配参考音频与提示文本（未配置则回落 `normal`）。
- 若 GPT-SoVITS 未启动、返回非 200 或超时，自动无缝降级至 **Edge-TTS** 合成，并在遥测面板标记当前处于兜底模式。
- 音频生成后以临时内存/短生命周期文件 URL 提供给 `/stage`，播放完毕自动清理。

---

## 5. SQLite 轻量持久化记忆（`data/memory.db`）

核心表设计（Phase 3 建表）：
- `viewers(uid TEXT PRIMARY KEY, username TEXT, platform TEXT, traits_json TEXT, notes TEXT, interaction_count INTEGER, last_seen_at TEXT)`
- `stream_sessions(id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT, ended_at TEXT, title TEXT, summary TEXT, highlights_json TEXT)`
- `interaction_logs(id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER, event_type TEXT, user TEXT, content TEXT, ai_reply TEXT, blocked INTEGER, created_at TEXT)`
- `budget_events(id INTEGER PRIMARY KEY AUTOINCREMENT, slot TEXT, tokens_est INTEGER, created_at TEXT)`

---

## 6. B站双协议与事件优先级队列

统一内部事件模型 `StreamEvent(event_type, user_id, username, content, value_score, timestamp, raw)`，优先级调度：
1. `EMERGENCY / DIRECTOR_COMMAND`（人类最高优先级指令）
2. `SUPERCHAT` / `GUARD`（醒目留言、上舰）
3. `GIFT`（按价值合并连击，避免刷屏逐条念）
4. `DANMAKU`（超过 `stale_danmaku_sec` 自动过期，高频时按批次抽选高信息量弹幕）
5. `FOLLOW` / `ENTER`（带冷却防刷屏）
6. `DEAD_AIR`（`speech.finished` 后静默超 `dead_air_sec` 触发自主科普/暖场）

双协议适配器：
- `BilibiliWebAdapter`：房间号 + 可选 `SESSDATA`（解析 B站 WebSocket 二进制协议与 zlib/brotli 压缩包，带心跳与断线重连）。
- `BilibiliOpenLiveAdapter`：对接 B站官方开放平台鉴权、长连心跳与标准事件解码。

---

## 7. 屏幕视觉感知（Windows）

- 枚举当前 Windows 显示器与可见窗口列表，供 `/control` 下拉选择或由配置文件指定。
- 后台采集线程按 `poll_interval_sec` 捕获目标区域 → 缩小为灰度图计算均方/像素变化率（frame-diff）。
- 仅当 `diff >= diff_threshold` 且距上次视觉推理间隔 `>= min_llm_interval_sec` 且预算允许时，才压缩为 JPEG 发给 `vision` 多模态槽位，生成简洁画面观察写入导播/表演上下文。
- 当舞台处于 `projection` 模式时，按 `preview_fps`（默认 2 fps）将低带宽压缩帧通过 `stage.vision_frame` 推至舞台内置「投影大屏」，同时自动将 Live2D 缩移至角落机位。
