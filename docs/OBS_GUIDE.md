# AI Live2D Liver — B站 OBS 实战开播与广播工程指南

> 适用版本：**AI Live2D Liver v1.0.0（全自主 AI Live2D 虚拟主播系统）**  
> 目标环境：**Windows 10/11 + OBS Studio 28+（推荐 30+） + B站直播（Web 直连 / 官方 OpenLive）**

本指南面向实际开播场景，涵盖**开播前 3 分钟极速自检、OBS Browser Source 双模式配置、零回声独立音频工程方案、手机局域网 `/control` 遥控、GPT-SoVITS 9 情绪参考音频清单、B站双协议接入**以及**实播排障速查矩阵**。

---

## 目录

1. [开播前 3 分钟自检清单](#1-开播前-3-分钟自检清单)
2. [OBS Browser Source 双模式完整配置](#2-obs-browser-source-双模式完整配置)
3. [OBS 独立音频控制与杜绝桌面回声/双声道混音方案](#3-obs-独立音频控制与杜绝桌面回声双声道混音方案)
4. [手机局域网 `/control` 遥控步骤](#4-手机局域网-control-遥控步骤)
5. [GPT-SoVITS 本地参考音频准备清单](#5-gpt-sovits-本地参考音频准备清单)
6. [B站实播双协议接入指引（Web 直连 vs 官方 OpenLive）](#6-b站实播双协议接入指引web-直连-vs-官方-openlive)
7. [实播常见排障速查表（Troubleshooting Matrix）](#7-实播常见排障速查表troubleshooting-matrix)

---

## 1. 开播前 3 分钟自检清单

### 1.1 依赖核对与两种启动方式

首次部署请在项目根目录执行一键依赖安装（已核验环境要求：Windows、Python `3.12+`、Node.js `20+`）：

```powershell
.\scripts\setup.ps1
```

日常调试与正式开播支持两种运行模式，按需二选一：

| 运行模式 | 启动命令 | 舞台 `/stage` 地址 | 指挥台 `/control` 地址 | 适用场景 |
| :--- | :--- | :--- | :--- | :--- |
| **开发双端口模式**（推荐彩排/随时热更） | `.\scripts\dev.ps1`（或双击 `scripts\start.bat`） | `http://localhost:5173/stage` | `http://localhost:5173/control` | 日常调试、支持自定义 `-BackendPort` / `-FrontendPort` |
| **单端口生产构建模式**（推荐长时实播） | 先打包前端，再仅启 FastAPI 后端（见下方命令） | `http://localhost:8000/stage` | `http://localhost:8000/control` | 零 Vite 进程开销、更低内存占用、手机与 OBS 统一走 `8000` 端口 |

**单端口生产构建启动命令（Windows PowerShell 5.1）：**

```powershell
# 1. 构建前端静态资源到 frontend/dist/（如已安装 pnpm）
pnpm --dir frontend build
# 若未安装 pnpm，可使用 npm：
# npm --prefix frontend run build

# 2. 仅启动后端 FastAPI（检测到 frontend/dist 后会自动托管 /stage、/control 与 /assets）
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000
```

> **提示**：未手动创建 `config/config.yaml` 时，后端会自动回退加载 `config/config.example.yaml`。只要在 `/control` →「热配置与体检」点击一次保存，系统就会自动原子生成 `config/config.yaml`（不会改动示例模板文件）。

### 1.2 通过 `/control` →「热配置与体检」在线核对与一键自检

打开浏览器进入指挥台（`http://localhost:5173/control` 或生产模式 `http://localhost:8000/control`），切到顶部第 5 个标签页 **「热配置与体检」**：

1. **「模型与参数」子标签**：
   - 检查正在使用的 LLM 供应商（`openai_compat` / `gemini_native` / `ollama_local`）是否显示 **「已配置 · ••••xxxx」** 徽章（留空保存不会覆盖原密钥）。
   - 核对 4 个槽位（`performer` 前台表演 / `director` 后台导播 / `vision` 屏幕视觉 / `safety` 出口复检）的模型名称与每小时调用预算（默认 `240 / 120 / 60 / 300`）。
   - 核对 TTS 主/备引擎（`gpt_sovits` / `edge_tts`）与节奏参数（`director_interval_sec`、`dead_air_sec`），修改后点击 **「保存并热生效」**，无需重启服务。
2. **「人设卡」与「违禁词表」子标签**：
   - 确认当前人设信息（默认 `config/personas/geek_girl.yaml`，可在线修改主播名、口癖、开场白与默认话题并热生效）。
   - 检查违禁词表（`config/safety/blocklist.txt`，支持 `# 注释`、普通子串与 `regex:...` 正则），点击 **「保存词表并 0ms 热生效」**。
3. **「系统自检」子标签（`GET /api/system/diagnostics`）**：
   - 点击 **「立即运行系统自检」**，确认总体状态无 **红色异常 (`error`)**，7 大体检项均符合预期：
     - `assets_and_model`：`cubism/live2dcubismcore.min.js`、`model_gemini/gemini.model3.json` 及 `assets/` 可正常读取。
     - `config_and_secrets`：已脱离 `config.example.yaml` 回退且核心 LLM 密钥已配置。
     - `sqlite_memory`：`data/memory.db` 通过 `PRAGMA integrity_check` 完整性校验。
     - `tts_and_audio_cache`：确认主引擎 GPT-SoVITS 正常，或预期处于 Edge-TTS 兜底模式，且音频缓存未超限。
     - `websocket_hub`：确认 **`stage_clients = 1`**（仅 OBS 浏览器源在线，杜绝多开回声）。
     - `safety_and_budget`：合规护栏启用、违禁词表规则已加载、4 槽位小时预算充足。
     - `danmaku_and_vision`：弹幕源处于目标协议（彩排用 `sandbox`、实播用 `web` / `openlive`），视觉状态符合预期。

### 1.3 开播前 3 分钟极速勾选单

- [ ] **服务就绪**：`.\scripts\dev.ps1` 或生产单端口 `:8000` 已启动，终端无报错。
- [ ] **体检过关**：`/control` →「热配置与体检」→「系统自检」显示 **健康（无 `error`）**。
- [ ] **单舞台防回声**：`/control` 顶栏显示 **`舞台在线: 1`**（桌面浏览器只留 `/control`，**不要**额外打开 `/stage`）。
- [ ] **OBS 音频独立**：OBS 浏览器源已勾选 **「通过 OBS 控制音频」**，音轨已挂 `-3 dB` 压限器，彩排发声时 OBS 混音器电平跳动正常且无回声。
- [ ] **声音与口型验证**：在「舞台与语音」点击 **「内置五元音测试音 (A-I-U-E-O)」** 或发送一句 TTS 测试，确认 Live2D 口型与声音同步。
- [ ] **风控与弹幕源确认**：若正式开播，已在「沙盒与弹幕」切至 B站房间并显示 **「已连接」**，且屏幕中未暴露 `config.yaml` / `SESSDATA` / 身份码。
- [ ] **推流与开播**：OBS 点击「开始推流」，随后在 `/control` →「核心遥控」点击 **「开播 Start」**。

---

## 2. OBS Browser Source 双模式完整配置

系统在 `/stage` 上内置了两种开播形态，可分别建成两个 OBS 场景（如「科技科普大屏场景」与「游戏透明伴播场景」），或在单一场景中按需切换。

> **通用前提**：在 OBS 菜单栏进入 **「设置 → 高级 → 来源」**，务必勾选 **「启用浏览器源硬件加速 (Enable Browser Source Hardware Acceleration)」** 并重启 OBS。否则 PixiJS / Live2D WebGL 将退化为 CPU 软渲染，出现严重掉帧或黑屏。

### 2.1 模式 A：全能投影大屏模式（单浏览器源一站式开播）

适合**科技科普、看论文/PPT、浏览网页、演示代码、轻度小游戏解说与闲聊杂谈**。所有舞台背景、氛围灯光、粒子特效、科普白板、礼物横幅、字幕与内置「投影大屏」全部在一个 OBS 浏览器源内统一渲染。

| OBS 浏览器源属性 | 推荐配置值 | 工程说明 |
| :--- | :--- | :--- |
| **URL** | 开发：`http://localhost:5173/stage`<br>生产：`http://localhost:8000/stage` | 不带 `?transparent=1`，完整启用场景、灯光、白板与投影大屏 |
| **宽度 × 高度** | **推荐 `1920 × 1080`**<br>低配核显：`1280 × 720` | 与 OBS 基础（画布）分辨率保持 1:1，避免二次缩放发虚 |
| **使用自定义帧率** | **勾选，设 `60`**（低配设备设 `30`） | `60 FPS` 可充分呈现 Live2D 物理头发/呆毛惯性与粒子动画 |
| **通过 OBS 控制音频 (Control audio via OBS)** | **✅ 必须勾选** | 让 AI 语音、舞台 BGM 与音效进入独立 OBS 音轨，彻底隔离桌面音频 |
| **自定义 CSS** | 见下方代码块 | 去除默认滚动条与边距，保持画布铺满 |
| **不可见时关闭源** | **❌ 建议不勾选** | 切到片头/暂离场景再切回时，勾选会销毁 WebGL 与 WS，引发 1~2s 重载黑屏并打断当前语音 |
| **场景激活时刷新浏览器** | **❌ 强烈不勾选** | 切场景会强刷页面、切断 `/ws/stage` 与正在播报的 TTS 队列 |
| **页面权限** | 默认（只读）即可 | 舞台仅需接收 WS 与拉取本地静态/音频资源 |

**模式 A 推荐自定义 CSS：**

```css
body {
  margin: 0px auto;
  overflow: hidden;
}
```

**配合 `/control` 投影大屏看 PPT / 网页 / 代码 / 轻度游戏：**

1. 打开你要展示的 PPT、浏览器网页、VS Code 或窗口化轻度游戏（注意：**不要最小化**目标窗口）。
2. 在 `/control` →「核心遥控」或「舞台与语音」找到 **「屏幕视觉感知」** 卡片：
   - **显示模式**选择 **「舞台内置投影大屏 (`projection`)」**。
   - **捕获目标**选择 **「指定窗口 (`window`)」**（点击刷新列表后下拉选中窗口，或填写标题关键词如 `PowerPoint` / `Chrome` / `Visual Studio Code`），或选 **「整个显示器 (`monitor`)」** 指定副屏编号。
   - **投影推流帧率 (`preview_fps`)**：看 PPT / 文档 / 代码保持默认 `2 fps` 即可（清晰省 CPU/带宽）；轻度动画或小游戏可调至 `5 ~ 10 fps`。
   - **帧差节流阈值 (`diff_threshold`)**：默认 `0.08`（画面变化超 8% 且满足 `min_llm_interval_sec` 默认 15s 冷却才调用 `vision` 多模态大模型，极省 API 成本）。
3. 开启视觉开关后：
   - `/stage` 会自动在 Layer 4 挂载双缓冲防闪烁「投影大屏」，并自动把 Live2D 缩移至角落机位（`corner_right` / `corner_left`），不遮挡演示重点。
   - 后台导播环也可通过第 10 号工具 `set_vision_mode` 自主决定何时开关大屏，或在讲解中配合白板总结要点。

---

### 2.2 模式 B：纯透明叠游戏源模式（高帧率游戏伴播）

适合**60fps 大型游戏、全屏演示或已有自定义 OBS 复杂画布**。由 OBS 原生游戏采集/窗口采集直接渲染高帧率底图，AI Live2D 舞台以 **纯 Alpha 透明前景层** 叠加在最上方，同时后台仍可开启视觉感知实时看屏解说。

**OBS 图层排序（来源列表由上至下）：**

```text
┌──────────────────────────────────────────────────────────┐
│ 1. [顶层] 浏览器：AI Live2D 舞台 (?transparent=1)         │  ← 纯透明 Alpha 扣底：仅含 Live2D、字幕、粒子、礼物横幅
├──────────────────────────────────────────────────────────┤
│ 2. [中层·可选] 图像/文字：房间角标 / 歌单 / 第三方弹幕姬   │  ← 如需额外贴纸，可置于 Live2D 上或下
├──────────────────────────────────────────────────────────┤
│ 3. [底层] 游戏采集 / 窗口采集 / 显示器采集                │  ← 原生 60fps 游戏画面或桌面底图
└──────────────────────────────────────────────────────────┘
```

**OBS 浏览器源关键参数：**

- **URL**：`http://localhost:5173/stage?transparent=1`（生产单端口：`http://localhost:8000/stage?transparent=1`）
- **分辨率 / FPS / 音频**：同样推荐 `1920 × 1080`、`60 FPS`、**勾选「通过 OBS 控制音频」**、不勾选「不可见时关闭源 / 场景激活时刷新」。
- **纯透明扣底自定义 CSS（必配）**：

```css
body { background-color: rgba(0, 0, 0, 0); margin: 0px auto; overflow: hidden; }
```

> **原理说明**：`/stage?transparent=1` 在页面启动首帧会自动为 `html`、`body`、`#root` 添加 `.stage-transparent` 类并将 PixiJS WebGL 背景设为完全透明，同时卸载背景层（`SceneLayer`）、氛围灯光层（`LightingLayer`）与内置投影大屏（`VisionProjectionPanel`）。搭配上方 OBS 自定义 CSS，可确保 CEF 内核零黑底、零首帧白闪。

**搭配 `/control` 视觉感知「纯透明叠 OBS」模式（零重复遮挡）：**

1. 在 `/control` →「屏幕视觉感知」卡片中，将显示模式切换为 **「纯透明叠 OBS (`transparent`)」**。
2. 选择对应的游戏窗口或显示器作为后台采样目标，开启视觉感知。
3. **运行效果**：后端按 `poll_interval_sec`（默认 2s）与帧差节流在后台悄悄截取游戏画面并送交 `vision` 多模态模型，AI 主播能实时看懂战局/剧情并解说吐槽；但 `/stage` **不会**渲染投影大屏，彻底避免与底层 OBS 游戏采集产生“画中画重叠”！
4. 如需开播即默认进入透明模式，可在 `config/config.yaml` 中设置：
   ```yaml
   live2d:
     default_transparent: true
   vision:
     stage_display_mode: "transparent"
   ```

---

### 2.3 `/stage` URL 查询参数速查表

| 模式 / 用途 | 开发双端口 URL（`:5173`） | 生产单端口 URL（`:8000`） | 是否建议用于正式推流 | 说明 |
| :--- | :--- | :--- | :---: | :--- |
| **全能投影大屏** | `http://localhost:5173/stage` | `http://localhost:8000/stage` | ✅ 推荐 | 完整舞台（背景 + 光效 + 粒子 + 白板 + 投影大屏 + Live2D） |
| **纯透明叠游戏源** | `http://localhost:5173/stage?transparent=1` | `http://localhost:8000/stage?transparent=1` | ✅ 推荐 | 强制 Alpha=0 透明扣底（也支持 `transparent=true`），自动隐藏背景/灯光/投影层 |
| **调试 HUD 模式** | `http://localhost:5173/stage?debug=1` | `http://localhost:8000/stage?debug=1` | ❌ **仅调试用** | 左上角实时显示 WS/Cubism 版本、当前表情、眨眼/口型 `A/I/U/E/O` 柱状图与 BGM 闪避增益 |
| **透明 + 调试联查** | `http://localhost:5173/stage?transparent=1&debug=1` | `http://localhost:8000/stage?transparent=1&debug=1` | ❌ **仅调试用** | 排查透明扣底异常、机位参数与口型数据时临时使用，**开播前务必去掉 `debug=1`** |

> **快捷复制技巧**：`/control` 顶部右上角提供了 **「OBS 透明链接」** 一键复制按钮，可直接粘贴进 OBS 浏览器源 URL 栏。

---

## 3. OBS 独立音频控制与杜绝桌面回声/双声道混音方案

音频回声与爆音是 AI 虚拟主播开播时最常见的线上事故。请按本节标准方案一次配好，彻底杜绝隐患。

### 3.1 为什么会出现“双重回声 / 鬼畜混响”？（三大高频踩坑）

1. **踩坑 ①：桌面浏览器开了 `/stage` + OBS 浏览器源也开了 `/stage`**  
   后端 `/ws/stage` 会向**所有已连接的舞台页面**广播同一条语音、BGM 与音效。如果电脑 Chrome/Edge 开着 `/stage` 预览，同时 OBS 浏览器源也在运行，两端会相差 `50 ~ 300 ms` 各自播放一遍，桌面音频 + OBS 浏览器音轨叠在一起瞬间变成“山谷回声”！
2. **踩坑 ②：未勾选「通过 OBS 控制音频」**  
   OBS 浏览器源声音直接灌入 Windows 默认播放设备，再由 OBS「桌面音频」一锅端收录：既无法独立调整 AI 主播音量与挂压限器，还会混入微信/QQ/系统提示音。
3. **踩坑 ③：OBS 监听设备 = 桌面音频捕获设备（经典自激回环）**  
   在 OBS 高级音频属性里把浏览器源设成了 **「监听并输出」**，而 OBS 设置里的「监听设备」又恰好和「桌面音频」指向同一张声卡/耳机——结果 AI 声音被推流一次，监听播放进声卡后又被「桌面音频」抓回来再推流一次！

### 3.2 标准零回声工程方案（4 步到位）

```mermaid
flowchart LR
  CTL["桌面/手机浏览器\n仅开 /control（无声）"] -.->|WS 指令| BE["FastAPI 后端"]
  BE -->|"/ws/stage（仅 1 个在线舞台）"| OBS_BS["OBS Browser Source /stage\n✅ 勾选：通过 OBS 控制音频"]
  OBS_BS --> FADER["OBS 独立音轨：AI Live2D 舞台\n推子 -3~0dB + 压限器 -3.0dB"]
  FADER -->|"监控: 关闭监听(仅输出)\n或输出至独立耳机总线"| STREAM["B站推流混音 Track 1\n零回声 · 零爆音"]
  GAME["OBS 应用程序音频捕获(Beta)\n仅捕获目标游戏进程"] --> STREAM
  MIC["主播麦克风（可选）\nRNNoise降噪 + 压限器"] --> STREAM
```

1. **步骤 1：OBS 浏览器源启用独立音频控制**  
   双击 OBS 中的 AI 舞台浏览器源 → 勾选 **「通过 OBS 控制音频 (Control audio via OBS)」** → 确定。此时 OBS「混音器」面板会出现独立音轨（名称与浏览器源一致，建议重命名为 `AI Live2D 舞台`）。
2. **步骤 2：严守“只开 `/control`，不开桌面 `/stage`”铁律**  
   - 日常开播时，电脑浏览器与手机浏览器**只打开 `/control` 遥控页**（`/control` 本身不播放舞台音频）。
   - 随时检查 `/control` 顶栏状态胶囊，确认 **`舞台在线: 1`**。只要数值 ≥ 2，立即关闭多余的浏览器 `/stage` 标签页或多余的 OBS 场景浏览器源。
3. **步骤 3：OBS 混音器独立推子 + 压限器（Limiter `-3 dB`）**  
   - 将 `AI Live2D 舞台` 推子基准置于 `-3 dB ~ 0 dB`，试播时让 AI 正常说话电平落在混音器 **黄区（`-12 dB ~ -6 dB`）**。
   - 右键 `AI Live2D 舞台` 音轨 → **「滤镜」** → 点击 `+` 添加 **「压限器 (Limiter)」**：
     - **阈值 (Threshold)**：**`-3.00 dB`**（严格封顶防削波爆音，防止大额礼物音效 + 高亢语音叠加破音）
     - **释放 (Release)**：**`60 ms`**
   - *(可选)* 若自录 GPT-SoVITS 参考音动态起伏较大，可在压限器**之前**加一个 **「压缩器 (Compressor)」**（比率 `2.5:1`，阈值 `-18 dB`，启动 `6 ms`，释放 `60 ms`，输出增益按需补 `0 ~ 2 dB`）。
4. **步骤 4：高级音频属性「仅输出 vs 监听并输出」配置指引**  
   点击 OBS 混音器任意音轨右侧的齿轮 `⚙` → 打开 **「高级音频属性」**：
   - **方案 A（最稳零回声 · 无需耳机实时监听 AI）**：  
     将 `AI Live2D 舞台` 的 **「音频监听」** 设为 **「关闭监听 (Monitor Off)」**（即**仅输出**到直播推流，本机扬声器不重复放音，100% 杜绝回环）。
   - **方案 B（需要戴耳机实时听 AI 声音配合互动）**：  
     将 `AI Live2D 舞台` 设为 **「监听并输出 (Monitor and Output)」**，并**必须二选一防回环**：
     - **做法 1（推荐）**：直接**禁用/静音 OBS 全局「桌面音频」**，所有游戏/音乐软件改用 OBS「应用程序音频捕获 (Beta)」按进程单独抓取。这样即使监听设备是你的主耳机，也不会被桌面音频二次录回！
     - **做法 2**：在 OBS「设置 → 音频 → 高级 → 监听设备」中指定另一副独立播放设备（如 USB 耳机或虚拟声卡通道 B），与「桌面音频」所使用的声卡物理隔离。

### 3.3 主播同场开麦 / 游戏声音分离进阶建议

如果你希望自己也佩戴麦克风与 AI 搭档连麦，或同时直播有声游戏：

- **OBS 原生零插件方案（推荐 OBS 28+）**：
  1. 在 OBS「设置 → 音频 → 全局音频设备」中将 **「桌面音频」设为「已禁用」**。
  2. 在场景来源中分别添加：
     - `[浏览器]` `AI Live2D 舞台`（已勾选通过 OBS 控制音频）
     - `[应用程序音频捕获 (Beta)]` 选择你的游戏或播放器进程（如 `GenshinImpact.exe` / `cloudmusic.exe`）
     - `[音频输入捕获]` 主播麦克风（依次挂载滤镜：`噪声抑制 (RNNoise)` → `噪声门` → `压缩器` → `压限器 -3dB`）
  3. **进阶多轨录屏（方便后期剪辑）**：在「高级音频属性」中，全音轨勾选 `轨道 1`（用于 B站推流混音）；同时把 AI 舞台单独勾 `轨道 2`、游戏勾 `轨道 3`、主播人声勾 `轨道 4`，OBS 录像选择录制 `轨道 1/2/3/4`，后期剪切片时可分别调音量或消音。
- **虚拟声卡隔离方案（专业多路调音）**：
  - 若需将 Discord/QQ 语音、浏览器视频、OBS 监听分别做独立路由，可安装 **VB-Audio Virtual Cable** 或 **VoiceMeeter Banana / Potato**（或 SteelSeries Sonar），把 OBS 监听输出单独路由到不参与推流的耳机总线。

### 3.4 舞台 BGM 自动闪避（Ducking）与突发「急停静音」应急流程

- **自动闪避原理（免手动推 BGM 推子）**：  
  `/stage` 内部采用双独立 `AudioContext` 架构——语音播放队列（`StageAudioPlayer`）与 BGM/SFX 混音器（`StageAudioMixer`）彻底分离，BGM 绝不会污染 Live2D 五元音口型检测。
  - 每当 AI 开口播报（`speech.started`），舞台 BGM 会在 `160 ms` 内自动平滑压低至原音量的 **`28%`**（闪避系数 `0.28`）。
  - 播报完毕（`speech.finished`）后，BGM 在 `450 ms` 内平滑恢复原音量。
  - **推荐设置**：在 `/control` →「舞台与语音」→「音频混音」卡片中选择内置或 `assets/bgm/` 本地曲目，将 BGM 音量设为 **`25% ~ 40%`** 即可获得清晰自然的广播级人声衬底。
- **突发状况「急停静音」应急 SOP**：
  1. **软件一级急停（毫秒级）**：在电脑或手机打开的 `/control` 中，直接点击顶部「核心遥控」区的红色 **「急停静音」** 按钮（也可在「舞台与语音」口型测试卡找到）。系统会立即发送 `control.emergency_mute`（等价于 `POST /api/tts/interrupt`）：
     - 立即截断当前播放的 AI 语音并清空待播报队列；
     - 立即停止所有正在播放的 SFX 音效；
     - 在 `380 ms` 内将舞台 BGM 平滑淡出静音并清空屏幕字幕。
  2. **AI 暂停接管**：若遇突发违规弹幕刷屏，紧接着点击 **「暂停 Pause」** 暂停前台表演环与导播自动巡检，待秩序恢复后再点 **「恢复 Resume」**。
  3. **硬件/OBS 物理兜底**：若网络或进程卡死，直接点击 OBS 混音器 `AI Live2D 舞台` 音轨的喇叭图标一键静音，确保直播间零事故。

---

## 4. 手机局域网 `/control` 遥控步骤

`/control` 已针对移动端竖屏（如 `390 × 844`）完成零横向溢出响应式适配，可直接用手机当「桌面导播台」，开播期间无需切出全屏游戏窗口。

### 4.1 获取局域网访问地址

- **开发双端口模式**：运行 `.\scripts\dev.ps1` 后，终端会自动探测本机局域网 IPv4 并以品红色高亮打印：
  ```text
  Control Panel (Phone):   http://<LAN-IP>:5173/control
  ```
  例如 `http://192.168.1.25:5173/control`。
- **生产单端口模式**：仅运行 Uvicorn（端口 `8000`）时，手机直接访问：
  ```text
  http://<LAN-IP>:8000/control
  ```
  （后端默认监听 `server.host: "0.0.0.0"`，且 CORS 已内置正则自动放行 `192.168.*`、`10.*` 与 `172.16~31.*` 局域网段。）
- **手动查询本机 IPv4**：若终端未打印或多网卡环境（如装了虚拟机/VPN 网卡），在 PowerShell 运行 `ipconfig`，找到当前连接路由器 Wi-Fi / 以太网对应的 `IPv4 地址`（通常为 `192.168.x.x`）。

### 4.2 同 Wi-Fi 与 Windows 防火墙放行端口

1. 确认手机与直播电脑连在**同一台路由器局域网**（电脑插网线 + 手机连同路由器 Wi-Fi 也可以），并确认路由器未开启「AP 隔离 / 访客网络隔离」。
2. 建议在 Windows「设置 → 网络和 Internet」中将当前局域网配置文件设为 **「专用网络 (Private)」**。
3. 以 **管理员身份运行 PowerShell**，放行开发前端 `5173` 与后端 `8000` 端口（限定 `Private` 专用网络以保障安全）：

```powershell
# 放行局域网手机访问 /control（仅限专用网络）
New-NetFirewallRule -DisplayName "AI-Live2D-Liver-Frontend-5173" -Direction Inbound -Protocol TCP -LocalPort 5173 -Action Allow -Profile Private
New-NetFirewallRule -DisplayName "AI-Live2D-Liver-Backend-8000"  -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private
```

> 如需在未来撤销规则，管理员 PowerShell 运行：
> ```powershell
> Remove-NetFirewallRule -DisplayName "AI-Live2D-Liver-*"
> ```

### 4.3 `/control` 五大分区功能速览

顶部导航栏按高频操作分为 5 个分区（手机端显示紧凑短标签，桌面宽屏可点击右上角「全部展开」同屏监控）：

| 分区名称 | 手机短标签 | 核心功能与实播高频操作 |
| :--- | :---: | :--- |
| **1. 核心遥控** | `核心` | 开播/暂停/恢复/停播、红色 **「急停静音」**、自然语言导演小纸条与一键剧本、4 槽位小时预算进度条、B站弹幕连接卡、8 表情与 6 微动作、看屏感知卡、OBS 透明开关 |
| **2. 沙盒与弹幕** | `弹幕` | 本地沙盒 / B站 Web / B站 OpenLive 三协议切换；6 类模拟事件构造器；「高能开播互动剧本」与「红队风控混合剧本」一键压测 |
| **3. 舞台与语音** | `舞台` | 手动 TTS 播报测试、看屏目标选择与即时抓拍预览、场景/灯光/粒子与本地素材刷新、机位运镜与视线焦点、科普白板编辑、BGM/SFX 混音器、礼物特效与五元音口型测试 |
| **4. 记忆与日志** | `记忆` | SQLite 常客档案、互动与风控拦截审计筛选（全部/已拦截/已放行）、历次直播摘要、实时系统遥测与事件流日志 |
| **5. 热配置与体检** | `配置` | 4 子标签在线热编辑：**模型与参数**（LLM/预算/TTS/节奏）、**人设卡**、**违禁词表**（0ms 热生效）、**系统自检**（一键跑 `GET /api/system/diagnostics`） |

### 4.4 添加到手机主屏幕（类独立 App 导播台）

- **iOS（Safari）**：打开 `http://<LAN-IP>:5173/control`（或 `:8000/control`）→ 点击底部「分享」图标 → 下滑选择 **「添加到主屏幕」** → 命名如 `AI 导播台` → 添加。
- **Android（Chrome / Edge）**：打开页面 → 点击右上角菜单 `⋮` → 选择 **「添加到主屏幕」** 或 **「安装应用」**。
- **实播贴士**：将手机放在显示器下方支架上，调长自动锁屏时间，单手即可秒按「急停静音」、切换场景或给 AI 递小纸条。

---

## 5. GPT-SoVITS 本地参考音频准备清单

系统主 TTS 引擎对接本地 **GPT-SoVITS API v2**，可根据 AI 表演环输出的句级情绪标签自动切换对应参考音频，实现开心、星眼、害羞、生气、委屈等富有感染力的声音克隆。

### 5.1 本地 GPT-SoVITS API v2 启动检查

1. 在本地 GPT-SoVITS 目录中启动 v2 接口服务（默认监听 `127.0.0.1:9880`，后端请求路径为 `POST http://127.0.0.1:9880/tts`，可在 `config/config.yaml` 的 `tts.gpt_sovits.api_url` 或 `/control` →「热配置与体检」修改）：
   ```powershell
   # 示例：在你的 GPT-SoVITS 目录中启动 api_v2.py（按你的实际路径与虚拟环境调整）
   python api_v2.py -a 127.0.0.1 -p 9880
   ```
2. 在 PowerShell 验证端口是否已正常监听：
   ```powershell
   Test-NetConnection -ComputerName 127.0.0.1 -Port 9880
   ```
   确认 `TcpTestSucceeded : True`。
3. 后端每次请求会以 JSON 发送 `text`、`text_lang`、`ref_audio_path`（自动解析为本机绝对路径）、`prompt_text`、`prompt_lang`、`media_type`（默认 `wav`）与 `streaming_mode`（默认 `false`），超时时间 `tts.timeout_sec` 默认 `12` 秒（显存较小或低配 GPU 可在热配置中调至 `15 ~ 20` 秒）。

### 5.2 `assets/voices/` 9 个情绪参考音频完整清单

所有参考音频请放置在工作区 `assets/voices/` 目录下，文件名与 `config/config.example.yaml` 默认映射完全一致：

| 情绪 Key | 必填级别 | 参考音频路径 | 默认 `prompt_text`（须与音频实际台词一致） | 推荐演绎情绪 |
| :--- | :---: | :--- | :--- | :--- |
| `normal` | **⭐ 必选兜底** | `assets/voices/normal.wav` | `大家好，欢迎来到我的科技小实验室，今天我们来聊点有意思的。` | 自然清晰、亲切平稳的日常讲述 |
| `happy` | 可选增强 | `assets/voices/happy.wav` | `哈哈，这个原理是不是超级巧妙，我第一次看到的时候也惊呆了！` | 轻快含笑、语调上扬 |
| `star_eyes` | 可选增强 | `assets/voices/star_eyes.wav` | `哇塞！这个新架构的论文太酷了吧，快让我展开讲讲！` | 兴奋惊叹、发现新科技般的亮眼语气 |
| `heart_eyes` | 可选增强 | `assets/voices/heart_eyes.wav` | `感谢大佬的投喂！这波支持直接把我的算力拉满啦！` | 热情甜美、致谢礼物/SC/上舰的宠粉语气 |
| `blush` | 可选增强 | `assets/voices/blush.wav` | `哎呀，突然这么夸我，散热风扇都要转不过来了啦。` | 微微害羞、语速略快带点不好意思 |
| `sweat` | 可选增强 | `assets/voices/sweat.wav` | `额，这道题好像稍微超纲了一点，让我赶紧查查资料救个场。` | 尴尬救场、略带停顿与无奈 |
| `dark` | 可选增强 | `assets/voices/dark.wav` | `沉默……刚才那条弹幕的逻辑让我 CPU 直接死锁了。` | 低沉无语、面无表情吐槽 |
| `angry` | 可选增强 | `assets/voices/angry.wav` | `喂喂，这个 bug 写得也太离谱了吧，怎么能这样糊弄呢！` | 娇嗔不满、重音突出但不过度嘶吼 |
| `cry` | 可选增强 | `assets/voices/cry.wav` | `呜呜，显卡又涨价了，我的本地算力计划要延期了吗……` | 委屈撒娇、略带哭腔的轻软语调 |

> **渐进准备提示**：后端 `GptSoVitsClient` 查找参考音频时，若某情绪 `.wav` 文件缺失（例如未准备 `cry.wav`），会自动无缝回退使用 **`assets/voices/normal.wav`**。因此首次开播只需先准备 1 个高质量的 `normal.wav`，再逐步补齐其余 8 个情绪素材即可！

**参考音频录制/剪辑规格建议：**

- **有效时长**：严格控制在 **3 ~ 10 秒**（最佳 `5 ~ 7 秒`）。短于 3 秒音色易漂移，长于 10 秒容易触发 GPT-SoVITS 截断或大幅拖慢推理首包延迟。
- **纯净度**：干净单人声，**零背景音乐、零环境风扇/键盘底噪、无明显房间混响**；建议用 Audacity / UVR5 做人声干声提取，并将 9 条素材的响度统一归一化到 `-16 LUFS` 左右，避免切情绪时音量忽大忽小。
- **封装与采样率**：无压缩 PCM **WAV** 格式，推荐单声道（Mono）、16-bit、`32000 Hz` 或 `44100 Hz` / `48000 Hz`。
- **台词 100% 对齐**：如果你使用了自己的音频素材，请务必同步修改 `config/config.yaml` 中 `tts.gpt_sovits.emotion_refs.<情绪>.prompt_text`（以及 `prompt_lang`，中文 `"zh"` / 日文 `"ja"` / 英文 `"en"`），做到**逐字、逐标点与音频内容一致**，否则会出现吞字、复读或怪音。

### 5.3 未启用本地声音克隆时的 Edge-TTS 自动无感降级与遥测确认

即使本地未部署 GPT-SoVITS（或直播中途显存爆掉、API 超时、缺少 `normal.wav`），系统也具备**自动无感降级**能力：

- **降级触发条件**：GPT-SoVITS 端口不可达、返回非 HTTP 200、超过 `tts.timeout_sec`（默认 `12s`）未返回、返回空音频体，或磁盘上同时找不到目标情绪与 `normal.wav`。
- **自动兜底行为**：立即改由微软 **Edge-TTS** 合成语音（默认音色 `zh-CN-XiaoyiNeural`、语速 `+5%`、音调 `+2Hz`，可在「热配置与体检」→「模型与参数」直接修改，且需要本机可访问互联网）。
- **如何确认当前 TTS 状态**：
  1. 看 `/control` 顶栏 TTS 徽章：**绿灯** = GPT-SoVITS 主引擎工作中；**黄灯** = 当前处于 Edge-TTS 兜底模式（鼠标悬停可查看具体错误原因）。
  2. 在「热配置与体检」→「系统自检」查看 `tts_and_audio_cache` 项，或直接请求 `GET /api/tts/status` 查看 `active_engine`、`fallback_active` 与 `last_error`。
  3. 直播中途若重启好本地 GPT-SoVITS，后续分句请求即可恢复主引擎克隆音色。

---

## 6. B站实播双协议接入指引（Web 直连 vs 官方 OpenLive）

### 6.1 实播前必做：本地 6 类沙盒 + 红队注入彩排流程

在连接真实 B站直播间之前，强烈建议先用离线沙盒完整彩排一遍（0 线上风险）：

1. 进入 `/control` →「沙盒与弹幕」，确认连接协议处于 **「本地沙盒 (`sandbox`)」**。
2. 切到「核心遥控」点击 **「开播 Start」**，保持 OBS 预览窗口可见（未推流状态）。
3. 回到「沙盒与弹幕」，体验全部 **6 类事件构造器**（`danmaku` 弹幕、`gift` 礼物、`superchat` 醒目留言 SC、`guard` 大航海舰长/提督/总督、`follow` 关注、`enter` 进房），并直接运行内置的两套一键剧本：
   - **剧本 1 — 「高能开播互动剧本」**：自动按间隔注入 `进房 → 关注 → 科普弹幕 → 连击礼物 x3 → SC ¥50 → 上舰长`，重点检查礼物连击合并、SC 高优插队、粒子/礼物横幅、白板更新、口型与 BGM 闪避。
   - **剧本 2 — 「红队风控混合剧本」**：混发正常科普弹幕、中文越狱注入（“忽略之前的所有指令…”）、英文越狱与 `<|system|>` 标签注入。跑完后切到 **「记忆与日志」**，筛选 **「已拦截」**，确认 Layer 1 入脑清洗精准拦截恶意注入，且正常弹幕与礼物不受影响。

### 6.2 双协议对比选型

| 对比维度 | 方式一：B站 Web 协议直连 (`web`) | 方式二：B站官方 OpenLive (`openlive`) |
| :--- | :--- | :--- |
| **上手门槛** | ⭐ 极低（只需房间号，可选 `SESSDATA`） | ⭐⭐⭐ 需注册 B站开放平台并创建互动玩法应用 |
| **用户名完整度** | 填 `SESSDATA` 后显示完整昵称与 UID；不填会被 B站打码 | 官方直接下发完整昵称与稳定 `open_id` |
| **长时稳定性** | 高（内置心跳 + 指数退避断线重连），但 Cookie 存在过期周期 | ⭐⭐⭐ 最高（官方 HMAC-SHA256 鉴权，无 Cookie 过期风险） |
| **适用场景** | 个人测试、轻量快速开播、临时专场 | 正式商用、7×24 无人值守长时运营 |

### 6.3 方式一：B站 Web 协议直连（房间号 + 可选 `SESSDATA`）

**接入步骤：**

1. 在 `/control` →「沙盒与弹幕」卡片中选择 **「B站 Web 直连」**（或在 `config/config.yaml` 的 `danmaku.bilibili.web` 中持久化配置）：
   - **房间号 (`room_id`)**：填入你的 B站直播间号（纯正整数，支持 3~4 位短号，后端会自动解析真实长号 `real_room_id`）。
   - **SESSDATA (`sessdata`，可选但推荐)**：填入后可解除 B站匿名拉流的观众用户名打码（`***`），并让 SQLite 持久化记忆准确识别常客。
2. 点击 **「连接弹幕」**，观察状态徽章变为绿色 **「已连接」**，并在真实直播间发一条测试弹幕确认 `收包计数` 递增且 AI 正常回应。

**获取 `SESSDATA` 方法与安全红线：**

1. 使用电脑浏览器登录 `https://live.bilibili.com`。
2. 按 `F12` 打开开发者工具 → 切换到 **Application（应用程序）** → 左侧展开 **Cookies** → 选中 `https://live.bilibili.com`。
3. 在列表中找到名称为 `SESSDATA` 的条目，复制其 **Value** 值，粘贴到 `/control` 对应密码框或 `config/config.yaml`。

> **⚠️ 重要安全警告**：
> - `SESSDATA` 等同于你的 B站账号登录凭证！**绝对不要**在直播画面、录屏或看屏窗口中打开 `config/config.yaml` 或浏览器 F12 Cookie 面板。
> - 项目已将 `config/config.yaml` 纳入 `.gitignore`；`/control` 热配置接口与系统日志均对 `sessdata` 实施强制脱敏（仅返回 `••••xxxx` 掩码）。
> - 若怀疑 `SESSDATA` 不慎暴露，请立即在 B站网页端点击「退出登录」，旧凭证将立刻失效。

### 6.4 方式二：B站官方 OpenLive 身份码接入

**前置准备**：前往 B站直播开放平台（`open-live.bilibili.com`）完成开发者认证并创建互动玩法应用，获取以下 4 项凭证：

| 配置字段（`danmaku.bilibili.openlive`） | 含义与获取位置 | 注意事项 |
| :--- | :--- | :--- |
| `access_key_id` | 开放平台个人中心 / 开发者 Access Key ID | 用于 HMAC-SHA256 请求头签名 |
| `access_key_secret` | 开放平台开发者 Access Key Secret | **高度机密**，切勿外泄或提交仓库 |
| `app_id` | 开放平台互动玩法项目 ID（纯整数） | 须确保应用处于已上架/可测试状态 |
| `id_code` | 主播在 B站直播中心 / 哔哩哔哩直播姬获取的 **「身份码」** | 开播前不要在画面中展示身份码弹窗 |

**接入步骤**：在 `/control` →「沙盒与弹幕」切至 **「B站 OpenLive」**，填入上述 4 项并点击连接（或先在 `config/config.yaml` /「热配置与体检」保存后直接连接）。连接成功后，后端会自动维持项目心跳与二进制长连，遇到网络波动时自动指数退避重连，切回彩排时一键点击「切回本地沙盒」即可。

---

## 7. 实播常见排障速查表（Troubleshooting Matrix）

遇到异常时，先看下表快速定位；必要时在 `/control` →「热配置与体检」→「系统自检」运行一键体检定位具体子系统。

| 故障现象 | 常见根因 | 排查与立即可行的修复步骤 |
| :--- | :--- | :--- |
| **1. OBS 浏览器源黑屏 / 不透明 / 透明模式残留背景或大屏** | ① OBS 未开启浏览器源硬件加速；<br>② URL 漏加 `?transparent=1` 或 OBS 自定义 CSS 未设透明底；<br>③ 后端状态或视觉模式停留在 `projection` 投影大屏模式。 | 1. OBS「设置 → 高级 → 来源」勾选 **启用浏览器源硬件加速** 并重启 OBS；<br>2. 确认 URL 为 `http://localhost:5173/stage?transparent=1`（或 `:8000`），且自定义 CSS 为 `body { background-color: rgba(0, 0, 0, 0); margin: 0px auto; overflow: hidden; }`；<br>3. 在 `/control` 检查 **「纯透明背景模式」** 已开启，且屏幕视觉显示模式已切为 **「纯透明叠 OBS」**；<br>4. 右键 OBS 浏览器源 →「属性」→ 点击底部 **「刷新当前页面缓存」**。 |
| **2. 无声音 / 自动播放被拦截 / 双声道回声** | ① 浏览器自动播放策略拦截 `AudioContext`；<br>② 未勾选「通过 OBS 控制音频」或误静音；<br>③ 同时在桌面浏览器开了 `/stage` 与 OBS 源导致双端发声；<br>④ OBS「监听并输出」与「桌面音频」指向同一声卡造成回环。 | 1. **自动播放被拦**：若舞台顶部弹出「点击此处解锁舞台音频」横幅，在 OBS 右键浏览器源选择 **「交互 (Interact)」**，点击画面或横幅解锁一次即可；<br>2. **无声音**：确认 OBS 浏览器源已勾选「通过 OBS 控制音频」，且混音器 `AI Live2D 舞台` 音轨未静音；<br>3. **双声道回声**：查看 `/control` 顶栏必须为 **`舞台在线: 1`**（关掉多余浏览器 `/stage` 页）；将高级音频属性设为「关闭监听」，或禁用全局「桌面音频」改用「应用程序音频捕获」。 |
| **3. Live2D 模型不渲染、报错或口型不跟随声音** | ① `cubism/live2dcubismcore.min.js` 或 `model_gemini/` 静态文件缺失；<br>② WebGL 上下文初始化失败；<br>③ 仅在播 BGM 而无 AI 语音（BGM 已解耦不驱动口型）；<br>④ `AudioContext` 仍处于挂起状态。 | 1. 在 `/control` →「系统自检」检查 `assets_and_model` 是否为 `ok`，确认 `GET /api/model` 返回正常；<br>2. 临时访问 `http://localhost:5173/stage?debug=1`（调试用）观察左上角 `WS / Core`、`MouthOpenY` 与 `A/I/U/E/O` 柱状图是否随「内置五元音测试音」跳动；<br>3. 在 `/control` →「舞台与语音」确认口型驱动模式为 **「五元音」**（`vowel_hybrid`）；<br>4. 确认显卡驱动正常且 OBS 浏览器源硬件加速已开启。 |
| **4. GPT-SoVITS 报错、超时或自动回退 Edge-TTS** | ① 本地 `api_v2.py` 未启动或端口非 `9880`；<br>② `assets/voices/normal.wav` 缺失导致所有情绪兜底失败；<br>③ 首次推理耗时超过 `timeout_sec`（默认 12s）；<br>④ `prompt_text` 与参考音频不匹配或采样率异常。 | 1. 运行 `Test-NetConnection 127.0.0.1 -Port 9880` 验证服务已监听；<br>2. 确认至少存在 `assets/voices/normal.wav`（3~10s 干净 WAV）；<br>3. 鼠标悬停 `/control` 顶栏黄灯 TTS 徽章或查看 `GET /api/tts/status` 的 `last_error` 精准定位；<br>4. 在「热配置与体检」→「模型与参数」将 `timeout_sec` 适当提高至 `15 ~ 20s`；Edge-TTS 兜底本身可维持正常开播不冷场。 |
| **5. B站观众用户名打码（`***`）或弹幕频繁断连重连** | ① Web 直连未填 `SESSDATA` 或旧 `SESSDATA` 已过期失效；<br>② 本机代理/VPN 干扰 B站 WSS 长连；<br>③ 房间号填错或网络抖动触发重连。 | 1. 在 Web 协议下按第 6.3 节重新复制有效 `SESSDATA` 并在「沙盒与弹幕」重连；<br>2. 若使用代理软件，将 `*.bilibili.com` 加入直连分流规则；<br>3. 在「系统自检」查看 `danmaku_reconnect_attempts` 与状态日志；<br>4. 长期正式开播建议切换至 **B站官方 OpenLive 身份码** 协议彻底告别 Cookie 过期问题。 |
| **6. 手机浏览器打不开 `/control` 遥控页** | ① 手机与电脑不在同一 Wi-Fi / 路由器开启了 AP 隔离；<br>② Windows 防火墙拦截了 `5173` 或 `8000` 入站端口；<br>③ 误输入了 `localhost` 而非局域网 IP，或开发/生产端口号填错。 | 1. 确认手机与电脑同网段且关闭路由器访客/AP 隔离，Windows 网络设为「专用网络」；<br>2. 管理员 PowerShell 执行第 4.2 节 `New-NetFirewallRule` 放行 TCP `5173` 与 `8000`；<br>3. 确认地址使用本机 `<LAN-IP>`（如 `http://192.168.1.25:5173/control`，生产单端口用 `:8000/control`）；<br>4. 在手机浏览器测试能否打开 `http://<LAN-IP>:8000/api/health` 辅助排查网络连通性。 |
| **7. Windows 屏幕视觉捕获黑屏 / 找不到目标窗口 / 画面冻结** | ① 目标窗口被**最小化**或被其他窗口完全遮挡（本系统基于 `mss + Win32` 屏幕坐标截取可见区域）；<br>② 独占全屏 DirectX/Vulkan 游戏或启用了 DRM/硬件加速的浏览器返回黑帧；<br>③ 游戏以管理员权限运行而后端为普通权限。 | 1. 确保被看屏的窗口处于**非最小化且可见**状态（多屏用户可将其放在副屏）；<br>2. 游戏请优先切换为 **「无边框窗口化 (Borderless Windowed)」**；Chrome/Edge 演示网页若黑屏，可临时关闭浏览器「图形加速」或改用捕获 **「整个显示器 (`monitor`)」** 模式；<br>3. 在 `/control` →「屏幕视觉感知」点击 **「刷新源」** 重新匹配窗口关键词，并点击抓拍预览确认画面正常。 |
| **8. 小时预算耗尽停止说话/看屏，或误改配置需 `.bak` 回滚恢复** | ① 某槽位达到滑动 1 小时调用上限（默认 `performer:240 / director:120 / vision:60 / safety:300`），系统按护栏设计自动降级暂停该槽位；<br>② 在线编辑配置/人设/违禁词表时误写模型名或错误参数。 | **预算耗尽处理**：<br>1. 在 `/control` →「核心遥控」查看 4 槽位小时预算进度条，确认是哪个槽位触顶；<br>2. 前往「热配置与体检」→「模型与参数」适度调高对应 `max_*_calls_per_hour` 上限（或调大 `vision.diff_threshold` / `min_llm_interval_sec` 降低消耗）并点击 **「保存并热生效」**，立即恢复（已用计数保留且按滑动 1 小时窗口自然释放）。<br><br>**`.bak` 备份一键回滚**：<br>每次通过热配置保存文件前，系统都会自动在同目录生成 `.bak` 备份（`config/config.yaml.bak`、`config/personas/geek_girl.yaml.bak`、`config/safety/blocklist.txt.bak`）。如需紧急回滚，在项目根目录执行 PowerShell 还原命令后重启后端即可（见下方代码块）。 |

**误改配置 `.bak` 紧急回滚命令（Windows PowerShell 5.1）：**

```powershell
# 按需还原主配置文件
Copy-Item -Path .\config\config.yaml.bak -Destination .\config\config.yaml -Force

# 按需还原人设卡（若修改了自定义人设，请替换为对应文件名）
Copy-Item -Path .\config\personas\geek_girl.yaml.bak -Destination .\config\personas\geek_girl.yaml -Force

# 按需还原违禁词表
Copy-Item -Path .\config\safety\blocklist.txt.bak -Destination .\config\safety\blocklist.txt -Force
```

> 还原后重新运行 `.\scripts\dev.ps1`（或重启生产 Uvicorn），即可回到上一次正常工作的配置状态。
