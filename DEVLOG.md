# Development Log (`DEVLOG.md`)

本文件用于跨对话追踪 **AI Live2D Liver** 的每一阶段架构决策、实施进度、验证结果与交接约定。每次开启新对话实施下一阶段时，应先阅读本文件与 [`docs/ARCHITECTURE.md`](./docs/ARCHITECTURE.md)。

---

## Phase 0 — 架构对齐与标准开发脚手架（2027-01-01）

### 1. 已确认的核心需求与架构决策（后续阶段直接遵循，无需重复提问）
1. **核心模式**：高度自主 AI 虚拟主播（模型动作表情、舞台场景布置、白板笔记、弹幕问答、暖场话题、看屏解说均由 AI 自主运行；人类仅做启停与偶尔下达高层导演指令）。
2. **双页形态**：
   - `/stage`：面向 OBS 的单浏览器源全屏舞台（集成 Live2D、背景/光效/粒子、科普白板、字幕、礼物特效与投影大屏，并支持切纯透明背景叠加 OBS 图层）。
   - `/control`：独立极简网页指挥台，自适应移动端，支持手机局域网遥控（开播/暂停/急停静音、自然语言指令框、预算与决策遥测、本地模拟沙盒）。
3. **弹幕与平台接入**：**本地模拟沙盒 + B站真实直播间双协议**（默认房间号 + 可选 `SESSDATA` 的 Web 协议直连，预置官方 OpenLive 身份码接入），完整响应普通弹幕、礼物、SC、上舰、关注与进房事件。
4. **舞台布景边界**：**结构化全能舞台**（内置多套程序化主题场景 + 本地素材文件夹 `assets/` 自动扫描 + 氛围光效与粒子 + 推拉运镜站位 + 科普白板/话题卡 + BGM/音效；不含不稳定自由代码生成）。
5. **LLM 接入与双环路引擎**：
   - 统一 **OpenAI 兼容协议 + 原生 Gemini + 本地 Ollama** 可选，拆分 `performer` / `director` / `vision` / `safety` 四个独立模型槽位。
   - **前台表演环（低延迟流式发言 + 内嵌表情/微动作）+ 后台自主导播环（异步事件与定时控场）**双环路。
6. **语音合成（TTS）**：主打本地 **GPT-SoVITS（API v2）**，支持情绪标签联动切换多组参考音频；内置 **Edge-TTS** 故障/超时自动回退。
7. **默认人设与外挂能力**：
   - 默认内置可编辑人设卡：**极客科普 / 知识少女**（[`config/personas/geek_girl.yaml`](./config/personas/geek_girl.yaml)）。
   - 配备**实时时钟 + 联网搜索**（默认免 Key 搜索，支持配置商业搜索 API Key）。
   - 配备**屏幕视觉感知**：Windows 指定窗口/屏幕采集 + 帧差变化检测与冷却节流；舞台支持**内置「投影大屏」+ 纯透明背景**双模式。
8. **记忆系统**：本地 **SQLite 轻量持久化记忆**（常客观众画像/昵称梗 + 历次直播摘要 + 本场滑动上下文）。
9. **强合规双保险与成本护栏**：入脑防提示词注入清洗 → 出口本地违禁词库拦截 → 轻模型实时合规复检 → 拦截时自动切换安全极客风打圆场话术；叠加每小时调用/视觉频率与预算上限、断线自恢复。
10. **技术栈**：**Python 3.12（FastAPI + WebSocket + SQLite 后端）+ React / TypeScript / Vite / PixiJS 前端**。

### 2. 工作区资源与环境勘察结论（避免后续对话重复排查）
- **运行环境**：Windows；`Python 3.12.10`、`Node.js v24.19.0`、`npm 11.17.0`、`pnpm` 均已安装可用；工作区尚未初始化 `.git`。
- **Live2D SDK**：`cubism/live2dcubismcore.min.js` 已就位。
- **Live2D 模型（`model_gemini/gemini.model3.json`）**：
  - 含完整物理配置 `gemini.physics3.json` 与 3 张 4096 贴图。
  - **无 `.motion3.json` 动作文件** → 必须由前端程序化微动作状态机驱动待机与说话肢体表现。
  - **8 个内置表情（`.exp3.json`，均为 `FadeInTime/FadeOutTime = 0.25`）**：
    - `blush.exp3.json`（害羞脸红）
    - `star_eyes.exp3.json`（星星眼）
    - `heart_eyes.exp3.json`（爱心眼）
    - `cry.exp3.json`（委屈泪眼）
    - `dark.exp3.json`（黑脸无语）
    - `angry.exp3.json`（生气鼓嘴）
    - `sweat.exp3.json`（汗颜流汗）
    - `happy.exp3.json`（眯眼开心笑）— **关键注意**：唯一使用 `ParamEyeLOpen: 0.0 (Overwrite)` / `ParamEyeROpen: 0.0 (Overwrite)` 与 `ParamMouthOpenY: 0.35 (Add)` 的表情，程序化眨眼需在 `happy` 激活时自动让位，避免眼睛闪烁穿帮。
  - **口型参数**：除基础 `ParamMouthOpenY`、`ParamMouthForm` 外，完整内置五元音参数 `ParamA` / `ParamI` / `ParamU` / `ParamE` / `ParamO` / `ParamSilence`。

### 3. 本阶段创建的文件与目录
- 项目标准目录骨架：`backend/app/{api,brain,tts,danmaku,vision,safety,memory,tools,stage}`、`backend/tests`、`frontend/src/{stage,control,live2d,shared}`、`assets/{backgrounds,bgm,sfx,voices}`、`config/{personas,safety}`、`data/`、`docs/`、`scripts/`。
- 核心文档与模板：
  - [`README.md`](./README.md)
  - [`DEVLOG.md`](./DEVLOG.md)
  - [`docs/ARCHITECTURE.md`](./docs/ARCHITECTURE.md)
  - [`.gitignore`](./.gitignore)
  - [`config/config.example.yaml`](./config/config.example.yaml)
  - [`config/personas/geek_girl.yaml`](./config/personas/geek_girl.yaml)
  - [`config/safety/blocklist.example.txt`](./config/safety/blocklist.example.txt)

### 4. 下一阶段目标（Phase 1：工程底座 + Live2D 舞台核心渲染与程序化动作）
- 搭建 Python 3.12 FastAPI + WebSocket 后端基础骨架、YAML 配置/人设卡加载器、以及 `cubism/`、`model_gemini/`、`assets/` 静态文件托管。
- 搭建 React + TypeScript + Vite + PixiJS 前端，拆分 `/stage` 与 `/control` 路由。
- 在 `/stage` 完成 `model_gemini` 加载、程序化待机/说话动作、8 表情混合（兼容 `happy` 闭眼）、五元音音频口型引擎、基础运镜与背景透明切换。
- 在 `/control` 提供阶段 1 调试面板（触发 8 表情、动作/运镜、透明切换、本地音频/麦克风测试音口型同步）及 Windows 一键启动脚本。

---

## 后续阶段日志模板（复制使用）

```markdown
## Phase X — <阶段名称>（YYYY-MM-DD）

### 完成项
- ...

### 新增与修改的关键文件
- ...

### 验证结果
- [ ] 后端检查 / 单测结果
- [ ] 前端构建 / 类型检查结果
- [ ] 端到端联调验收结果

### 遗留问题与技术债
- ...

### 下一阶段目标（Phase X+1）
- ...
```
