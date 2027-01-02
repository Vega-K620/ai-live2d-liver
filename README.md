# AI Live2D Liver — 全自主 AI 虚拟主播系统

面向 **B站直播（OBS 单浏览器源）** 与 **本地模拟沙盒** 的高度自主 AI Live2D 主播框架。模型表演、舞台布景、科普白板、看屏解说、弹幕问答与暖场节奏均由 AI 自主驱动，人类仅需开关播或偶尔通过极简指挥台（支持手机局域网遥控）下达高层指令。

> 当前状态：**v1.0.0 正式交付版 — Phase 0 ~ Phase 6 全部完成并通过全量回归与真实浏览器双端验收**（涵盖在线密钥脱敏热配置与人设/违禁词表 0ms 热生效、系统健康体检与长时间无人值守压测自愈、Vite `manualChunks` 零告警分包，以及完整 B站 OBS 实播指引）。开播配置与排障请直接查阅 [`docs/OBS_GUIDE.md`](./docs/OBS_GUIDE.md)，详细架构与全阶段日志见 [`docs/ARCHITECTURE.md`](./docs/ARCHITECTURE.md) 与 [`DEVLOG.md`](./DEVLOG.md)。

---

## 核心特性

- **双页面分离架构**
  - `/stage`（OBS 全屏舞台）：一站式渲染 Live2D、程序化/本地场景、氛围光效与粒子、科普白板、字幕、礼物特效及「投影大屏」，也支持一键切透明背景叠加 OBS 图层。
  - `/control`（极简网页指挥台）：自适应布局支持手机局域网遥控，提供启停/急停静音、自然语言导演指令、预算与风控遥测、模拟弹幕/事件沙盒与配置热编辑。
- **双环路 AI 自主引擎**
  - **前台表演环（低延迟流式）**：流式生成口语台词与句级情绪/微动作标签，按标点分句送审并并行合成语音。
  - **后台自主导播环（异步事件/定时驱动）**：自主切换场景/光效/粒子/BGM、推拉运镜、更新舞台科普白板、规划话题、触发联网搜索与看屏解说。
- **多槽位统一 LLM 接口**：支持 OpenAI 兼容 API（DeepSeek / OpenAI / 中转站等）、原生 Gemini 与本地 Ollama，按职责拆分 `performer` / `director` / `vision` / `safety` 四个模型槽位。
- **深度适配现有 Live2D 模型（`model_gemini`）**：针对无 `.motion3.json` 动作文件的特点，构建程序化微动作状态机 + 8 种内置表情平滑混合 + `ParamA/I/U/E/O` 五元音融合口型同步。
- **本地声音克隆 + 情绪联动**：主打本地 **GPT-SoVITS（API v2）**，按 AI 情绪自动切换多组参考音频，内置 **Edge-TTS** 故障/超时自动兜底。
- **B站全事件双协议 + 本地模拟沙盒**：默认 Web 协议直连（房间号 + 可选 `SESSDATA`）+ 预置官方 OpenLive 身份码接入，支持弹幕、礼物、SC、上舰、关注与进房权重调度。
- **强合规双保险 + 成本护栏**：入脑防提示词注入清洗 → 本地违禁词库拦截 → 轻模型出口实时复检 → 极客风安全兜底话术；配套每小时调用与视觉预算上限。
- **极客科普人设 + 外挂能力 + SQLite 记忆**：默认内置可编辑「极客科普/知识少女」人设卡，搭配实时时钟、联网搜索、Windows 帧差节流屏幕视觉感知与本地 SQLite 常客/历次直播记忆。

---

## 系统架构概览

```mermaid
flowchart LR
  subgraph Inputs["输入源与感知"]
    SB["本地模拟沙盒"]
    BL["B站双协议 Web/OpenLive"]
    VS["Windows 截屏与帧差检测"]
    CTL["/control 极简指挥台"]
  end

  subgraph Core["Python 3.12 FastAPI 自主核心"]
    SG1["入脑清洗与事件权重队列"]
    PERF["前台表演环 Stream"]
    DIR["后台导播环 Async Tools"]
    MEM["SQLite 持久化记忆"]
    SRCH["实时时钟与联网搜索"]
    SG2["强合规双保险 词库+轻模型复检"]
    TTS["分句并行 TTS GPT-SoVITS/Edge"]
  end

  subgraph Stage["/stage OBS Web 舞台"]
    L2D["Live2D 程序化动作与五元音口型"]
    SCN["结构化全能舞台 场景/粒子/白板/投影大屏"]
    AUD["Web Audio 队列与 BGM/SFX 混音"]
  end

  SB --> SG1
  BL --> SG1
  CTL --> DIR
  VS --> DIR
  SG1 --> PERF
  SG1 --> DIR
  MEM <--> PERF
  MEM <--> DIR
  SRCH <--> DIR
  DIR --> PERF
  DIR --> SCN
  PERF --> SG2
  SG2 --> TTS
  TTS --> AUD
  AUD --> L2D
  PERF --> L2D
```

---

## 目录结构

```text
ai-live2d-liver/
├── README.md                          # 项目总览与开发指南
├── DEVLOG.md                          # 分阶段开发日志与交接记录
├── .gitignore                         # 忽略密钥、本地配置、运行库与重媒体文件
├── cubism/                            # [已有] Live2D Cubism Core Web SDK
│   └── live2dcubismcore.min.js
├── model_gemini/                      # [已有] Live2D 模型资源（物理 + 8 表情 + 五元音参数）
├── docs/
│   ├── ARCHITECTURE.md                # 技术规格蓝图（协议/工具/表结构/Live2D 映射）
│   └── OBS_GUIDE.md                   # B站实播 OBS 双模式配置、独立音频防回声、手机遥控与排障指南
├── config/
│   ├── config.example.yaml            # 完整配置模板（复制为 config.yaml 后生效）
│   ├── personas/
│   │   └── geek_girl.yaml             # 默认「极客科普/知识少女」人设卡
│   └── safety/
│       └── blocklist.example.txt      # 本地敏感词/防注入示例表
├── assets/                            # 本地自定义舞台与声音素材（自动扫描）
│   ├── backgrounds/                   # 自定义背景图/动态背景
│   ├── bgm/                           # 背景音乐
│   ├── sfx/                           # 礼物/提示/整活音效
│   └── voices/                        # GPT-SoVITS 各情绪参考音频
├── data/                              # 运行期 SQLite 记忆库与审计日志（已 gitignore）
├── backend/                           # Python 3.12 (FastAPI + WebSocket + Asyncio)
│   ├── app/
│   │   ├── api/                       # REST 与 WebSocket 端点
│   │   ├── brain/                     # 前台表演环、后台导播环、多槽位 LLM 客户端
│   │   ├── tts/                       # GPT-SoVITS v2 + Edge-TTS 兜底与分句队列
│   │   ├── danmaku/                   # 模拟沙盒 + B站 Web/OpenLive 双适配器
│   │   ├── vision/                    # Windows 屏幕/窗口采集与帧差节流
│   │   ├── safety/                    # 三层强合规护栏与预算限流
│   │   ├── memory/                    # SQLite 常客画像与往期直播摘要
│   │   ├── tools/                     # 联网搜索、时钟、白板与导播工具集
│   │   └── stage/                     # 舞台状态机与本地素材扫描
│   └── tests/                         # 后端单元测试
├── frontend/                          # React + TypeScript + Vite + PixiJS
│   └── src/
│       ├── stage/                     # /stage OBS 全屏舞台与投影大屏
│       ├── control/                   # /control 极简指挥台（支持手机遥控）
│       ├── live2d/                    # Cubism 4 加载、程序化微动作与五元音口型
│       └── shared/                    # 共享协议类型、WS 客户端与音频播放器
└── scripts/                           # Windows 一键安装（setup.ps1）与启动脚本（dev.ps1 / start.bat）
```

---

## 快速启动（Windows）

```powershell
# 1. 一键安装前后端依赖（自动创建 backend/.venv 并安装前端依赖）
.\scripts\setup.ps1

# 2. 一键并发启动后端 FastAPI (8000) 与前端 Vite (5173)
.\scripts\dev.ps1
# 或直接双击运行 scripts\start.bat
```

启动后访问：
- OBS 舞台：`http://localhost:5173/stage`（透明叠层模式：`http://localhost:5173/stage?transparent=1`，调试 HUD：`http://localhost:5173/stage?debug=1`）
- 调试指挥台：`http://localhost:5173/control`（局域网手机使用终端打印的 `http://<LAN-IP>:5173/control` 访问，内置「热配置与体检」支持在线修改密钥/模型/人设/违禁词表并一键系统自检）
- 未创建 `config/config.yaml` 时，后端将自动回退读取 `config/config.example.yaml`；在 `/control` 保存热配置后将自动原子生成 `config/config.yaml` 并保留 `.bak` 备份。
- **B站实播完整指引**（OBS 双模式 Browser Source 参数、独立音频控制防回声、手机局域网防火墙放行、GPT-SoVITS 9 情绪参考音频清单与排障表）：详见 [`docs/OBS_GUIDE.md`](./docs/OBS_GUIDE.md)。

---

## 环境要求（已验证本机就绪）

- **OS**：Windows（用于桌面窗口/屏幕采集与本地运行）
- **Python**：`3.12+`（本机实测 `3.12.10`）
- **Node.js**：`20+`（本机实测 `v24.19.0`，含 `npm 11.17.0` 与 `pnpm`）
- **可选本地服务**：GPT-SoVITS API v2（未启动时自动回退至 Edge-TTS）

---

## 分阶段实施路线图

| 阶段 | 目标与核心交付 | 状态 |
| :--- | :--- | :--- |
| **Phase 0** | 需求对齐、技术架构定稿、标准项目目录、`README.md` / `DEVLOG.md` / `docs/ARCHITECTURE.md` 与配置模板 | ✅ 已完成 |
| **Phase 1** | FastAPI + React/Vite/PixiJS 底座、`/stage` 渲染 `model_gemini`、程序化动作、8 表情与五元音口型测试、一键启动脚本 | ✅ 已完成 |
| **Phase 2** | GPT-SoVITS v2（情绪参考音频）+ Edge-TTS 兜底流式分句队列 + 结构化全能舞台（主题场景/光效/粒子/白板/BGM/音效） | ✅ 已完成 |
| **Phase 3** | 多槽位 LLM 适配 + 前台/导播双环路引擎 + 强合规三层风控与预算限流 + 联网搜索 + SQLite 持久记忆 | ✅ 已完成 |
| **Phase 4** | `/control` 极简指挥台（含手机局域网遥控与模拟沙盒）+ B站 Web/OpenLive 全事件双适配与优先级调度 | ✅ 已完成 |
| **Phase 5** | Windows 屏幕/窗口采集 + 帧差节流视觉感知 + 舞台内置「投影大屏」与纯透明双模式 | ✅ 已完成 |
| **Phase 6** | 在线热配置编辑与人设/违禁词表 0ms 热生效、系统自检与长跑压测自愈、前端 `manualChunks` 分包优化、[`docs/OBS_GUIDE.md`](./docs/OBS_GUIDE.md) 完整开播指南与 v1.0.0 交付收口 | ✅ 已完成 |

---

## 多对话协作规范

本项目按阶段分对话迭代，每个开发对话结束时必须完成三项收尾动作：
1. 在 [`DEVLOG.md`](./DEVLOG.md) 追加本阶段开发日志（完成项、验证结果、遗留问题、文件清单）。
2. 生成**下一阶段新对话的启动提示词**（明确上下文入口、目标范围与验收标准）。
3. 生成**本阶段 GitHub Pushlog**（使用 `text` 代码块，标题英文 Conventional Commits、正文中文，详见 [`DEVLOG.md`](./DEVLOG.md) 规范），方便即时提交与推送。
