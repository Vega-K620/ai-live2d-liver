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

## Phase 1 — 工程底座 + Live2D 舞台核心渲染与程序化动作（2027-01-01）

### 完成项
1. **后端底座（Python 3.12 + FastAPI + WebSocket）**
   - 建立 `backend/pyproject.toml`、`backend/requirements.txt` 与 `backend/README.md`，并在 `backend/.venv` 完成依赖安装。
   - 实现 `backend/app/config.py`：支持 YAML 配置加载（不存在 `config/config.yaml` 时自动回退读取 `config/config.example.yaml` 并标记回退状态）与人设卡加载（默认 `config/personas/geek_girl.yaml`）。
   - 挂载只读静态资源：`/static/cubism`、` /static/models/gemini`、`/static/assets`，并提供 `/api/health`、`/api/config/summary`、`/api/model`、`/api/assets`、`/api/stage/state` 接口，同时支持在构建产物 `frontend/dist` 存在时直出 SPA 路由。
   - 实现内存态 `StageState`（`backend/app/stage/state.py`）与 `/ws/stage` + `/ws/control` 实时通信枢纽（`backend/app/api/ws_hub.py`），支持 `stage.snapshot`、`live2d.expression`、`live2d.motion`、`live2d.camera`、`live2d.gaze`、`live2d.lip_sync_mode`、`stage.transparent`、`speech.enqueue`、`speech.interrupt`、`control.manual_stage` 及舞台回执（`stage.ready` / `speech.started` / `speech.finished`）。
   - 实现零外部依赖的五元音共振峰测试音频合成（`GET /api/debug/sample-audio`）与临时上传音频缓存接口（`POST /api/debug/audio` + `GET /api/debug/audio/{audio_id}`）。
2. **前端底座与 Live2D 舞台渲染（React + TypeScript + Vite + PixiJS v7）**
   - 初始化 `frontend/` 工程，拆分 `/`（入口页）、`/stage`（OBS 全屏舞台，支持 `?transparent=1` 与 `?debug=1` HUD）与 `/control`（移动端自适应调试指挥台，按需懒加载舞台避免移动端加载 PixiJS/WASM）。
   - 针对工作区实测版本为 **Live2D Cubism SDK Core 6.0.1（`0x6000001`）** 的关键特性（Emscripten WASM 异步初始化、`drawables.renderOrders` 迁移至 `model.renderOrders`），在 `frontend/src/live2d/cubismCore.ts` 实现动态加载、WASM 就绪探测与 `renderOrders` 兼容层，并在 `pixi-live2d-display-lipsyncpatch/cubism4` 动态导入前完成挂载。
   - 将程序化微动作引擎挂载至 `Cubism4InternalModel.updateNaturalMovements`（严格位于 `physics.evaluate()` 之前），完整保留 `gemini.physics3.json` 全部 18 组头发/马尾/领结/衣摆/裙摆/呆毛/虹膜果冻物理惯性。
   - 实现五层程序化微动作状态机（`frontend/src/live2d/proceduralEngine.ts`）：自然呼吸、自然眨眼（**`happy` 表情激活或过渡时自动暂停眨眼，零闪烁穿帮**）、视线游移（镜头/白板/思考/弹幕区）、说话动态晃动，以及 6 种语义微动作（`nod` / `shake` / `tilt` / `lean_in` / `surprised` / `celebrate`）。
   - 实现 8 种内置 `.exp3.json` 表情平滑混合器（`FadeInTime/FadeOutTime = 0.25s`，支持 `Overwrite/Add/Multiply`）与 Web Audio `AnalyserNode` 五元音混合口型引擎（驱动 `ParamMouthOpenY` + `ParamA/I/U/E/O` + `ParamSilence`，并在 `happy` 的 `+0.35 (Add)` 基础上进行 `<= 0.92` 安全限幅）。
   - 实现 5 档平滑镜头运镜（`closeup` / `bust` / `full` / `corner_right` / `corner_left`）与 OBS 纯透明背景实时切换。
3. **Phase 1 调试面板与 Windows 一键脚本**
   - `/control` 提供 9 表情网格、6 语义动作与幅度滑块、5 运镜与过渡时长滑块、视线切换、透明背景开关、急停静音、内置五元音测试音（含「Happy + 说话限幅联测」）、上传音频播放与实时遥测/事件日志。
   - 新增 `scripts/setup.ps1`、`scripts/dev.ps1` 与 `scripts/start.bat`，支持一键安装与并发启停前后端并打印局域网手机遥控地址。

### 新增与修改的关键文件
- 后端：`backend/pyproject.toml`、`backend/requirements.txt`、`backend/README.md`、`backend/app/config.py`、`backend/app/main.py`、`backend/app/stage/state.py`、`backend/app/stage/assets.py`、`backend/app/stage/debug_audio.py`、`backend/app/api/ws_hub.py`、`backend/app/api/routes.py`、`backend/tests/test_config.py`、`backend/tests/test_api_and_ws.py`。
- 前端：`frontend/package.json`、`frontend/pnpm-workspace.yaml`、`frontend/tsconfig.json`、`frontend/vite.config.ts`、`frontend/index.html`、`frontend/src/App.tsx`、`frontend/src/shared/{protocol,wsClient,audioPlayer}.ts`、`frontend/src/live2d/{cubismCore,vowelLipSync,expressionBlender,cameraController,proceduralEngine,Live2DStageEngine}.ts`、`frontend/src/live2d/live2dEngines.test.ts`、`frontend/src/stage/{StagePage.tsx,StagePage.css}`、`frontend/src/control/{ControlPage.tsx,ControlPage.css}`。
- 脚本：`scripts/setup.ps1`、`scripts/dev.ps1`、`scripts/start.bat`。

### 验证结果
- [x] **后端单测**：`backend\.venv\Scripts\pytest.exe backend\tests -v` — **5 passed**（配置回退与覆盖、健康/模型/资产与静态路径、内置测试音与上传回环、`/ws/stage` + `/ws/control` 完整事件转发与异常保护）。
- [x] **前端单测与生产构建**：`pnpm --dir frontend test`（Vitest **4 passed**，覆盖五元音分离、`happy` 持续 8 秒闭眼不闪烁、`happy` 大音量口型安全限幅 `<= 0.92`、语义微动作曲线）与 `pnpm --dir frontend build`（`tsc --noEmit` + `vite build` 零错误通过）。
- [x] **浏览器真实渲染与联调验收**：启动本地 Uvicorn 实测 `/stage?debug=1` 与 `/control` — 零控制台错误；Cubism Core `0x6000001` 与 `model_gemini` 清晰渲染无遮罩异常；`happy` 实测 `EyeOpen=0.00 (PAUSED)` 且静默 `MouthOpenY=0.35`、说话时限幅在 `<= 0.92`；`star_eyes` + `celebrate` + `closeup` + 透明背景切换生效；内置五元音音频驱动 `A/I/U/E/O` 与 `MouthOpenY` 实时起伏；`/control` 在 `390×844` 移动端视口下 0 元素横向溢出。

### 遗留问题与技术债
- 普通浏览器打开 `/stage` 且未发生点击交互前，Web Audio 自动播放策略可能拦截首条音频（已提供顶部一键「解锁舞台音频」浮条；OBS Browser Source 无此限制）。
- 本阶段 `StageState` 中的场景/光效/粒子/白板/BGM 字段已预留协议结构，实际舞台渲染组件、音频混音器与 TTS 流水线将在 Phase 2 完整落地。
- 后端 `fastapi.testclient` 运行时伴随 1 条来自新版 Starlette 的 `httpx2` 弃用提示（不影响功能与生产运行，后续可按需升级测试依赖）。

### 下一阶段目标（Phase 2）
- 落地本地 **GPT-SoVITS v2**（按情绪切换 `assets/voices/` 参考音频）+ **Edge-TTS** 故障/超时自动兜底引擎与流式分句并发队列。
- 在 `/stage` 构建**结构化全能舞台**：多套内置程序化主题场景 + 本地 `assets/backgrounds/` 渲染、氛围光效与粒子系统（`starlight/matrix/bokeh/sakura/snow/confetti/hearts`）、科普白板/话题卡、礼物致谢特效、BGM 渐入渐出与 SFX 混音播放器，并在 `/control` 补充 Phase 2 联调入口。

---

## GitHub Pushlog 规范（每阶段结束必出）

每个开发阶段结束时，除更新本日志与生成下一阶段提示词外，必须额外输出一段 **GitHub Pushlog**，严格遵循以下格式：
- **包裹形式**：直接使用纯 `text` 代码块输出，方便直接复制为 Commit Message 或推送记录。
- **标题语言**：第一行使用**英文 Conventional Commits 格式**（`<type>(<scope>): <concise english title> (Phase X)`），便于 Git 历史检索与版本管理。
- **正文语言**：主体内容使用**中文**编写，按 `【概述】`、`【主要变更】`、`【验证情况】`、`【下一阶段】` 分节，方便快速查阅。

标准模板：

```text
<type>(<scope>): <concise english title> (Phase X)

【概述】
一句话总结本阶段完成的里程碑目标。

【主要变更】
- 新增/修改模块或文件及核心能力说明。

【验证情况】
- 构建、单测或端到端联调结果简述。

【下一阶段】
- Phase X+1 的核心实施目标。
```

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
