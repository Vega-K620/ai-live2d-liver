import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Activity,
  Camera,
  Check,
  Copy,
  Database,
  ExternalLink,
  Eye,
  LayoutGrid,
  Mic,
  Play,
  Radio,
  Settings,
  Sliders,
  Smile,
  Sparkles,
  Square,
  Tv,
  Upload,
  VolumeX,
} from 'lucide-react';
import {
  CAMERA_META_LIST,
  CONTROL_TAB_LIST,
  DANMAKU_PROTOCOL_META,
  DANMAKU_STATE_META,
  DEFAULT_VISION_STATUS,
  EXPRESSION_META_LIST,
  GAZE_META_LIST,
  MOTION_META_LIST,
  RUNTIME_STATE_META,
  VISION_DISPLAY_MODE_META,
  type AssetsManifest,
  type BgmState,
  type CameraPreset,
  type ConfigSummary,
  type ControlLogEntry,
  type ControlTabId,
  type ControlTelemetry,
  type DanmakuProtocol,
  type DanmakuStatus,
  type DanmakuStatusResponse,
  type ExpressionKey,
  type GazeTarget,
  type LightingState,
  type LipSyncMode,
  type ModelManifest,
  type MotionKey,
  type ParticlesState,
  type RuntimeState,
  type SceneState,
  type StageSnapshot,
  type TtsEngineName,
  type VisionStatus,
  type WhiteboardState,
} from '../shared/protocol';
import { ReconnectingWsClient, type WsConnectionStatus } from '../shared/wsClient';
import { AudioMixerCard } from './AudioMixerCard';
import { BrainControlCard } from './BrainControlCard';
import { DanmakuControlCard } from './DanmakuControlCard';
import { MemoryAuditCard } from './MemoryAuditCard';
import { SandboxStudioCard } from './SandboxStudioCard';
import { SettingsEditorCard } from './SettingsEditorCard';
import { StageAtmosphereCard } from './StageAtmosphereCard';
import { TtsControlCard, formatTtsEngineLabel } from './TtsControlCard';
import { VisionControlCard } from './VisionControlCard';
import { GiftFxControlCard, WhiteboardControlCard } from './WhiteboardGiftCard';
import './ControlPage.css';

interface UploadedClip {
  audio_id: string;
  audio_url: string;
  filename: string;
  size_bytes: number;
}

const DEFAULT_SCENE: SceneState = {
  theme_id: 'cyber_lab',
  asset_name: null,
  asset_url: null,
};

const DEFAULT_LIGHTING: LightingState = {
  tint_hex: '#1e293b',
  intensity: 0.35,
  mood: 'calm',
};

const DEFAULT_PARTICLES: ParticlesState = {
  preset: 'none',
  density: 0,
};

const DEFAULT_WHITEBOARD: WhiteboardState = {
  visible: false,
  title: '',
  bullets: [],
  footer: '',
};

const DEFAULT_BGM: BgmState = {
  track_name: 'none',
  track_url: null,
  volume: 0.35,
};

const DEFAULT_DANMAKU: DanmakuStatus = {
  mode: 'sandbox',
  protocol: 'sandbox',
  status: 'disconnected',
  room_id: 0,
  received_count: 0,
};

const DANMAKU_PROTOCOL_SHORT: Record<DanmakuProtocol, string> = {
  sandbox: '本地沙盒',
  web: 'B站 Web',
  openlive: 'OpenLive',
};

function formatTime(ts: number): string {
  const d = new Date(ts);
  return d.toTimeString().slice(0, 8);
}

function renderTabIcon(id: ControlTabId): React.ReactElement {
  switch (id) {
    case 'danmaku':
      return <Radio size={14} className="ctrl-icon-shrink" />;
    case 'stage':
      return <Sliders size={14} className="ctrl-icon-shrink" />;
    case 'memory':
      return <Database size={14} className="ctrl-icon-shrink" />;
    case 'settings':
      return <Settings size={14} className="ctrl-icon-shrink" />;
    default:
      return <Tv size={14} className="ctrl-icon-shrink" />;
  }
}

export function ControlPage(): React.ReactElement {
  const wsRef = useRef<ReconnectingWsClient | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [wsStatus, setWsStatus] = useState<WsConnectionStatus>('connecting');
  const [snapshot, setSnapshot] = useState<StageSnapshot | null>(null);
  const [telemetry, setTelemetry] = useState<ControlTelemetry | null>(null);
  const [danmakuOverride, setDanmakuOverride] = useState<DanmakuStatus | null>(null);
  const [visionOverride, setVisionOverride] = useState<VisionStatus | null>(null);
  const [configSummary, setConfigSummary] = useState<ConfigSummary | null>(null);
  const [modelManifest, setModelManifest] = useState<ModelManifest | null>(null);
  const [assets, setAssets] = useState<AssetsManifest | null>(null);
  const [assetsLoading, setAssetsLoading] = useState<boolean>(false);
  const [logs, setLogs] = useState<ControlLogEntry[]>([]);

  const [activeTab, setActiveTab] = useState<ControlTabId>('core');
  const [showAllDesktop, setShowAllDesktop] = useState<boolean>(false);
  const [memoryRefreshToken, setMemoryRefreshToken] = useState<number>(0);

  const [motionIntensity, setMotionIntensity] = useState<number>(1.0);
  const [cameraDurationMs, setCameraDurationMs] = useState<number>(600);
  const [uploading, setUploading] = useState<boolean>(false);
  const [uploadedClips, setUploadedClips] = useState<UploadedClip[]>([]);
  const [notice, setNotice] = useState<{ text: string; isError?: boolean } | null>(null);
  const [copiedObs, setCopiedObs] = useState<boolean>(false);

  const pushNotice = useCallback((text: string, isError = false) => {
    setNotice({ text, isError });
    window.setTimeout(() => {
      setNotice((prev) => (prev?.text === text ? null : prev));
    }, 3800);
  }, []);

  const handleEventsEmitted = useCallback(() => {
    setMemoryRefreshToken((prev) => prev + 1);
  }, []);

  const refreshConfigSummary = useCallback(async () => {
    try {
      const cfgRes = await fetch('/api/config/summary');
      if (cfgRes.ok) {
        setConfigSummary((await cfgRes.json()) as ConfigSummary);
      }
    } catch {
      // Ignore transient refresh failure
    }
  }, []);

  const loadAssets = useCallback(
    async (showToast = false) => {
      setAssetsLoading(true);
      try {
        const res = await fetch('/api/assets');
        if (!res.ok) {
          throw new Error(`素材清单加载失败 (HTTP ${res.status})`);
        }
        const manifest = (await res.json()) as AssetsManifest;
        setAssets(manifest);
        if (showToast) {
          pushNotice(
            `素材已刷新：背景 ${manifest.counts.backgrounds} · BGM ${manifest.counts.bgm} · SFX ${manifest.counts.sfx}`,
          );
        }
      } catch (err) {
        if (showToast) {
          pushNotice(err instanceof Error ? err.message : '刷新素材清单失败。', true);
        }
      } finally {
        setAssetsLoading(false);
      }
    },
    [pushNotice],
  );

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia('(min-width: 1024px)');
    const handleMqChange = (e: MediaQueryListEvent) => {
      if (!e.matches) {
        setShowAllDesktop(false);
      }
    };
    mq.addEventListener('change', handleMqChange);
    return () => mq.removeEventListener('change', handleMqChange);
  }, []);

  useEffect(() => {
    const loadMeta = async () => {
      try {
        const [cfgRes, modelRes, danmakuRes, visionRes] = await Promise.all([
          fetch('/api/config/summary'),
          fetch('/api/model'),
          fetch('/api/danmaku/status').catch(() => null),
          fetch('/api/vision/status').catch(() => null),
        ]);
        if (cfgRes.ok) setConfigSummary((await cfgRes.json()) as ConfigSummary);
        if (modelRes.ok) setModelManifest((await modelRes.json()) as ModelManifest);
        if (danmakuRes && danmakuRes.ok) {
          setDanmakuOverride((await danmakuRes.json()) as DanmakuStatusResponse);
        }
        if (visionRes && visionRes.ok) {
          setVisionOverride((await visionRes.json()) as VisionStatus);
        }
      } catch {
        // Ignore transient startup failure
      }
    };
    void loadMeta();
    void loadAssets(false);

    const ws = new ReconnectingWsClient('/ws/control');
    wsRef.current = ws;

    const unsubStatus = ws.onStatus(setWsStatus);
    const unsubMsg = ws.onMessage((msg) => {
      if (msg.type === 'stage.snapshot') {
        const nextSnapshot = msg.payload as unknown as StageSnapshot;
        setSnapshot(nextSnapshot);
        if (nextSnapshot.vision) {
          setVisionOverride(nextSnapshot.vision);
        }
      } else if (msg.type === 'control.telemetry') {
        const nextTelemetry = msg.payload as unknown as ControlTelemetry;
        setTelemetry(nextTelemetry);
        if (nextTelemetry.danmaku) {
          setDanmakuOverride(nextTelemetry.danmaku);
        }
        if (nextTelemetry.vision) {
          setVisionOverride(nextTelemetry.vision);
        }
      } else if (msg.type === 'control.log') {
        const entry: ControlLogEntry = {
          ts: msg.ts,
          source: String(msg.payload.source ?? 'sys'),
          level: String(msg.payload.level ?? 'info'),
          message: String(msg.payload.message ?? ''),
        };
        setLogs((prev) => [entry, ...prev].slice(0, 40));
      } else if (msg.type === 'control.error') {
        pushNotice(String(msg.payload.message ?? '控制指令校验失败'), true);
      }
    });

    ws.connect();
    return () => {
      unsubStatus();
      unsubMsg();
      ws.close();
    };
  }, [loadAssets, pushNotice]);

  const sendCommand = useCallback(
    (type: string, payload: Record<string, unknown> = {}) => {
      const ok = wsRef.current?.send(type, payload);
      if (!ok) {
        pushNotice('WebSocket 尚未连接，请稍后重试。', true);
      }
    },
    [pushNotice],
  );

  const handleSelectTab = (tabId: ControlTabId) => {
    setShowAllDesktop(false);
    setActiveTab(tabId);
    if (tabId === 'memory') {
      setMemoryRefreshToken((prev) => prev + 1);
    }
  };

  const handleToggleShowAllDesktop = () => {
    setShowAllDesktop((prev) => {
      const next = !prev;
      if (next) {
        setMemoryRefreshToken((n) => n + 1);
      }
      return next;
    });
  };

  const handleExpression = (expression: ExpressionKey) => {
    sendCommand('live2d.expression', { expression });
  };

  const handleMotion = (motion: MotionKey) => {
    sendCommand('live2d.motion', { motion, intensity: motionIntensity });
  };

  const handleCamera = (preset: CameraPreset) => {
    sendCommand('live2d.camera', { preset, duration_ms: cameraDurationMs });
  };

  const handleGaze = (target: GazeTarget) => {
    sendCommand('live2d.gaze', { target });
  };

  const handleToggleTransparent = () => {
    const next = !(snapshot?.transparent ?? false);
    sendCommand('stage.transparent', { transparent: next });
  };

  const handleLipSyncMode = (mode: LipSyncMode) => {
    sendCommand('live2d.lip_sync_mode', { mode });
  };

  const handlePlaySampleAudio = (withHappy = false) => {
    if (withHappy) {
      sendCommand('live2d.expression', { expression: 'happy' });
    }
    sendCommand('speech.enqueue', {
      utterance_id: `demo_${Date.now().toString(36)}`,
      text: withHappy
        ? '【happy 限幅测试】五元音口型：啊 (A) · 依 (I) · 乌 (U) · 诶 (E) · 哦 (O)'
        : '五元音混合口型测试：啊 (A) · 依 (I) · 乌 (U) · 诶 (E) · 哦 (O)',
      audio_url: '/api/debug/sample-audio',
      motion: withHappy ? 'celebrate' : 'nod',
    });
    pushNotice('已向 /stage 推送内置五元音测试音频。');
  };

  const handlePlayClip = (clip: UploadedClip) => {
    sendCommand('speech.enqueue', {
      utterance_id: `clip_${clip.audio_id}_${Date.now().toString(36)}`,
      text: `正在播放测试音频：${clip.filename}`,
      audio_url: clip.audio_url,
    });
    pushNotice(`已推送音频「${clip.filename}」至舞台播放。`);
  };

  const handleUploadFile = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;

    setUploading(true);
    try {
      const formData = new FormData();
      formData.append('file', file);
      const res = await fetch('/api/debug/audio', {
        method: 'POST',
        body: formData,
      });
      if (!res.ok) {
        const errData = (await res.json().catch(() => ({}))) as { detail?: string };
        throw new Error(errData.detail || `上传失败 (HTTP ${res.status})`);
      }
      const clip = (await res.json()) as UploadedClip;
      setUploadedClips((prev) =>
        [clip, ...prev.filter((c) => c.audio_id !== clip.audio_id)].slice(0, 6),
      );
      handlePlayClip(clip);
    } catch (err) {
      pushNotice(err instanceof Error ? err.message : String(err), true);
    } finally {
      setUploading(false);
    }
  };

  const handleInterruptAudio = useCallback(() => {
    sendCommand('control.emergency_mute', { reason: 'control_emergency_mute' });
    void fetch('/api/tts/interrupt', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason: 'control_emergency_mute' }),
    }).catch(() => {
      // Fallback already covered by WS control.emergency_mute
    });
    pushNotice('已发送急停静音指令。');
  }, [sendCommand, pushNotice]);

  const handleWsFallbackInterrupt = useCallback(() => {
    sendCommand('speech.interrupt', { reason: 'control_tts_interrupt_fallback' });
  }, [sendCommand]);

  const handleCopyObsUrl = async () => {
    const obsUrl = `${window.location.origin}/stage?transparent=1`;
    try {
      await navigator.clipboard.writeText(obsUrl);
      setCopiedObs(true);
      pushNotice(`已复制 OBS 透明舞台链接：${obsUrl}`);
      window.setTimeout(() => setCopiedObs(false), 2000);
    } catch {
      pushNotice(`OBS 链接：${obsUrl}`);
    }
  };

  const activeExpression = snapshot?.expression ?? 'normal';
  const activeCamera = snapshot?.camera?.preset ?? 'bust';
  const activeGaze = snapshot?.gaze?.target ?? 'auto';
  const activeLipMode = snapshot?.lip_sync_mode ?? 'vowel_hybrid';
  const isTransparent = snapshot?.transparent ?? false;
  const stageCount = telemetry?.stage_clients ?? 0;
  const isSpeaking = snapshot?.speaking ?? telemetry?.speaking ?? false;

  const activeScene = snapshot?.scene ?? DEFAULT_SCENE;
  const activeLighting = snapshot?.lighting ?? DEFAULT_LIGHTING;
  const activeParticles = snapshot?.particles ?? DEFAULT_PARTICLES;
  const activeWhiteboard = snapshot?.whiteboard ?? DEFAULT_WHITEBOARD;
  const activeBgm = snapshot?.bgm ?? DEFAULT_BGM;
  const lastSfx = snapshot?.last_sfx ?? null;
  const lastGiftFx = snapshot?.last_gift_fx ?? null;

  const ttsEngine: TtsEngineName = telemetry?.tts_engine ?? 'gpt_sovits';
  const ttsFallbackActive = telemetry?.tts_fallback_active ?? false;
  const ttsQueueSize = telemetry?.tts_queue_size ?? 0;
  const ttsLastError = telemetry?.tts_last_error ?? null;
  const ttsBadge = formatTtsEngineLabel(ttsEngine, ttsFallbackActive);

  const runtimeState: RuntimeState = telemetry?.runtime_state ?? 'stopped';
  const runtimeMeta = RUNTIME_STATE_META[runtimeState] ?? RUNTIME_STATE_META.stopped;
  const safetyBlockedCount = telemetry?.safety_blocked_count ?? 0;
  const memoryViewerCount = telemetry?.memory_viewer_count ?? 0;
  const eventQueueSize = telemetry?.event_queue_size ?? 0;
  const brainLastError = telemetry?.brain_last_error ?? null;

  const danmakuStatus: DanmakuStatus = danmakuOverride ?? telemetry?.danmaku ?? DEFAULT_DANMAKU;
  const danmakuStateMeta =
    DANMAKU_STATE_META[danmakuStatus.status] ?? DANMAKU_STATE_META.disconnected;
  const danmakuProtoMeta =
    DANMAKU_PROTOCOL_META[danmakuStatus.protocol] ?? DANMAKU_PROTOCOL_META.sandbox;
  const danmakuProtoShort =
    DANMAKU_PROTOCOL_SHORT[danmakuStatus.protocol] ?? danmakuProtoMeta.label;

  const visionStatus: VisionStatus =
    visionOverride ?? telemetry?.vision ?? snapshot?.vision ?? DEFAULT_VISION_STATUS;
  const visionModeMeta =
    VISION_DISPLAY_MODE_META[visionStatus.mode] ?? VISION_DISPLAY_MODE_META.projection;
  const visionLastError = visionStatus.last_error ?? null;
  const visionPillLabel = visionStatus.enabled
    ? visionStatus.mode === 'projection'
      ? '看屏 · 投影大屏'
      : '看屏 · 纯透明'
    : '看屏待机';
  const visionPillClass = visionStatus.enabled
    ? visionStatus.mode === 'projection'
      ? 'vision-projection'
      : 'vision-transparent'
    : 'vision-off';

  const expressionsCard = (
    <section className="ctrl-card">
      <div className="ctrl-card-head">
        <h2 className="ctrl-card-title">
          <Smile size={16} />
          <span>内置表情平滑切换（8 种 + 默认）</span>
        </h2>
        <span className="ctrl-card-meta">当前：{activeExpression}</span>
      </div>
      <div className="ctrl-btn-grid-3">
        {EXPRESSION_META_LIST.map((item) => (
          <button
            key={item.key}
            type="button"
            className={`ctrl-btn ${activeExpression === item.key ? 'active' : ''}`}
            onClick={() => handleExpression(item.key)}
          >
            <span className="ctrl-truncate">{item.label}</span>
            <span className="ctrl-btn-sub">
              {item.key === 'happy' ? '闭眼暂停眨眼 · 限幅' : item.key}
            </span>
          </button>
        ))}
      </div>
    </section>
  );

  const motionsCard = (
    <section className="ctrl-card">
      <div className="ctrl-card-head">
        <h2 className="ctrl-card-title">
          <Sparkles size={16} />
          <span>程序化语义微动作（带动头发与衣摆物理）</span>
        </h2>
        <span className="ctrl-card-meta">强度 {motionIntensity.toFixed(1)}x</span>
      </div>
      <div className="ctrl-btn-grid-3">
        {MOTION_META_LIST.map((m) => (
          <button
            key={m.key}
            type="button"
            className="ctrl-btn"
            onClick={() => handleMotion(m.key)}
          >
            <span className="ctrl-truncate">{m.label}</span>
            <span className="ctrl-btn-sub">
              {m.hint} · {m.key}
            </span>
          </button>
        ))}
      </div>
      <div className="ctrl-slider-row">
        <span>动作幅度</span>
        <input
          type="range"
          min={0.5}
          max={1.6}
          step={0.1}
          value={motionIntensity}
          onChange={(e) => setMotionIntensity(parseFloat(e.target.value))}
        />
        <span className="ctrl-slider-val">{motionIntensity.toFixed(1)}x</span>
      </div>
    </section>
  );

  const cameraGazeCard = (
    <section className="ctrl-card">
      <div className="ctrl-card-head">
        <h2 className="ctrl-card-title">
          <Camera size={16} />
          <span>镜头运镜与视线目标</span>
        </h2>
        <span className="ctrl-card-meta">机位：{activeCamera}</span>
      </div>

      <div className="ctrl-btn-wrap">
        {CAMERA_META_LIST.map((cam) => (
          <button
            key={cam.preset}
            type="button"
            className={`ctrl-btn inline ${activeCamera === cam.preset ? 'active' : ''}`}
            onClick={() => handleCamera(cam.preset)}
          >
            <span>{cam.label}</span>
          </button>
        ))}
      </div>

      <div className="ctrl-slider-row">
        <span>运镜平滑时长</span>
        <input
          type="range"
          min={250}
          max={1400}
          step={50}
          value={cameraDurationMs}
          onChange={(e) => setCameraDurationMs(parseInt(e.target.value, 10))}
        />
        <span className="ctrl-slider-val">{cameraDurationMs} ms</span>
      </div>

      <div className="ctrl-card-head" style={{ marginTop: '4px' }}>
        <span className="ctrl-card-title" style={{ fontSize: '13px' }}>
          <Eye size={15} />
          <span>视线焦点</span>
        </span>
        <span className="ctrl-card-meta">{activeGaze}</span>
      </div>
      <div className="ctrl-btn-wrap">
        {GAZE_META_LIST.map((g) => (
          <button
            key={g.target}
            type="button"
            className={`ctrl-btn inline ${activeGaze === g.target ? 'active' : ''}`}
            onClick={() => handleGaze(g.target)}
          >
            <span>{g.label}</span>
          </button>
        ))}
      </div>
    </section>
  );

  const lipSyncCard = (
    <section className="ctrl-card">
      <div className="ctrl-card-head">
        <h2 className="ctrl-card-title">
          <Mic size={16} />
          <span>五元音口型同步测试</span>
        </h2>
        <span className="ctrl-card-meta">{isSpeaking ? '舞台播放中…' : '待机静音'}</span>
      </div>

      <div className="ctrl-btn-wrap">
        <button
          type="button"
          className="ctrl-btn inline primary"
          onClick={() => handlePlaySampleAudio(false)}
        >
          <Play size={15} className="ctrl-icon-shrink" />
          <span>内置五元音测试音 (A-I-U-E-O)</span>
        </button>

        <button
          type="button"
          className="ctrl-btn inline"
          onClick={() => handlePlaySampleAudio(true)}
          title="切换 happy 表情同时播放语音，验证闭眼不闪烁与口型安全限幅"
        >
          <Smile size={15} className="ctrl-icon-shrink" />
          <span>Happy + 说话限幅联测</span>
        </button>

        <button type="button" className="ctrl-btn inline danger" onClick={handleInterruptAudio}>
          <VolumeX size={15} className="ctrl-icon-shrink" />
          <span>急停静音</span>
        </button>
      </div>

      <div className="ctrl-upload-box">
        <input
          ref={fileInputRef}
          type="file"
          accept="audio/*,.wav,.mp3,.ogg,.m4a,.webm,.flac"
          style={{ display: 'none' }}
          onChange={(e) => void handleUploadFile(e)}
        />
        <button
          type="button"
          className="ctrl-btn inline"
          disabled={uploading}
          onClick={() => fileInputRef.current?.click()}
        >
          <Upload size={15} className="ctrl-icon-shrink" />
          <span>{uploading ? '正在上传…' : '上传音频并同步口型'}</span>
        </button>
        <span className="ctrl-card-meta">支持 WAV / MP3 / OGG / M4A，上传后立即在 /stage 播放</span>
      </div>

      {uploadedClips.length > 0 && (
        <div className="ctrl-clip-list">
          {uploadedClips.map((clip) => (
            <div key={clip.audio_id} className="ctrl-clip-item">
              <span className="ctrl-truncate">
                {clip.filename} ({Math.max(1, Math.round(clip.size_bytes / 1024))} KB)
              </span>
              <button
                type="button"
                className="ctrl-btn inline compact"
                onClick={() => handlePlayClip(clip)}
              >
                <Play size={13} className="ctrl-icon-shrink" />
                <span>重播</span>
              </button>
            </div>
          ))}
        </div>
      )}

      <div className="ctrl-toggle-row">
        <div className="ctrl-toggle-label">
          <span className="ctrl-toggle-title">口型驱动模式</span>
          <span className="ctrl-toggle-desc">五元音共振峰混合 vs 纯音量包络</span>
        </div>
        <div className="ctrl-btn-wrap">
          <button
            type="button"
            className={`ctrl-btn inline compact ${activeLipMode === 'vowel_hybrid' ? 'active' : ''}`}
            onClick={() => handleLipSyncMode('vowel_hybrid')}
          >
            五元音
          </button>
          <button
            type="button"
            className={`ctrl-btn inline compact ${activeLipMode === 'volume_only' ? 'active' : ''}`}
            onClick={() => handleLipSyncMode('volume_only')}
          >
            纯音量
          </button>
        </div>
      </div>
    </section>
  );

  const obsTransparentCard = (
    <section className="ctrl-card">
      <div className="ctrl-card-head">
        <h2 className="ctrl-card-title">
          <Square size={16} />
          <span>舞台模式与 OBS 透明叠加</span>
        </h2>
      </div>

      <div className="ctrl-toggle-row">
        <div className="ctrl-toggle-label">
          <span className="ctrl-toggle-title">纯透明背景模式（OBS 扣底）</span>
          <span className="ctrl-toggle-desc">
            开启后 /stage 画布与文档底色完全透明，可直接叠在 OBS 游戏源上方
          </span>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={isTransparent}
          aria-label="切换透明背景模式"
          className={`ctrl-switch ${isTransparent ? 'on' : ''}`}
          onClick={handleToggleTransparent}
        >
          <span className="ctrl-switch-thumb" />
        </button>
      </div>
    </section>
  );

  const telemetryLogsCard = (
    <section className="ctrl-card">
      <div className="ctrl-card-head">
        <h2 className="ctrl-card-title">
          <Activity size={16} />
          <span>运行遥测与事件日志</span>
        </h2>
        <span className="ctrl-card-meta">
          {configSummary?.using_example_fallback
            ? '配置回退: example.yaml'
            : configSummary?.config_source ?? '加载中'}
        </span>
      </div>

      <div className="ctrl-kv-grid">
        <div className="ctrl-kv">
          <div className="ctrl-kv-k">自主大脑 / 队列</div>
          <div className="ctrl-kv-v">
            {runtimeMeta.label} · 队列 {eventQueueSize}
          </div>
        </div>
        <div className="ctrl-kv">
          <div className="ctrl-kv-k">弹幕接入源 / 收包</div>
          <div className="ctrl-kv-v">
            {danmakuProtoShort} · {danmakuStateMeta.label} ({danmakuStatus.received_count})
          </div>
        </div>
        <div className="ctrl-kv">
          <div className="ctrl-kv-k">屏幕视觉 / 模式</div>
          <div className="ctrl-kv-v">
            {visionStatus.enabled ? '已开启' : '待机'} · {visionModeMeta.shortLabel}
            {visionStatus.target_label ? ` · ${visionStatus.target_label}` : ''}
            {visionStatus.mock_mode ? ' · Mock' : ''}
          </div>
        </div>
        <div className="ctrl-kv">
          <div className="ctrl-kv-k">风控拦截 / 常客记忆</div>
          <div className="ctrl-kv-v">
            拦截 {safetyBlockedCount} 次 · 常客 {memoryViewerCount} 人
          </div>
        </div>
        <div className="ctrl-kv">
          <div className="ctrl-kv-k">TTS 语音引擎</div>
          <div className="ctrl-kv-v">
            {ttsBadge.label} · 队列 {ttsQueueSize}
          </div>
        </div>
        <div className="ctrl-kv">
          <div className="ctrl-kv-k">当前场景 / BGM</div>
          <div className="ctrl-kv-v">
            {activeScene.asset_name ?? activeScene.theme_id} · {activeBgm.track_name}
          </div>
        </div>
        <div className="ctrl-kv">
          <div className="ctrl-kv-k">人设卡</div>
          <div className="ctrl-kv-v">
            {configSummary ? `${configSummary.persona.name} (${configSummary.persona.id})` : '—'}
          </div>
        </div>
        <div className="ctrl-kv">
          <div className="ctrl-kv-k">Live2D 模型</div>
          <div className="ctrl-kv-v">
            {modelManifest
              ? `${modelManifest.parameter_count} 参数 · ${modelManifest.has_physics ? '物理开启' : '无物理'}`
              : '—'}
          </div>
        </div>
        <div className="ctrl-kv">
          <div className="ctrl-kv-k">五元音参数 / 舞台</div>
          <div className="ctrl-kv-v">
            {modelManifest ? `${modelManifest.vowel_params.length}/7` : '—'} · {activeExpression} ·{' '}
            {activeCamera} · {isTransparent ? '透明' : '实景'}
          </div>
        </div>
      </div>

      {ttsLastError && (
        <div className="ctrl-warn-box compact">
          <span>TTS 最近错误：{ttsLastError}</span>
        </div>
      )}

      {brainLastError && (
        <div className="ctrl-warn-box compact">
          <span>大脑最近错误：{brainLastError}</span>
        </div>
      )}

      {danmakuStatus.last_error && (
        <div className="ctrl-warn-box compact">
          <span>弹幕接入错误：{danmakuStatus.last_error}</span>
        </div>
      )}

      {visionLastError && (
        <div className="ctrl-warn-box compact">
          <span>屏幕视觉错误：{visionLastError}</span>
        </div>
      )}

      <div className="ctrl-log-list">
        {logs.length === 0 ? (
          <div className="ctrl-log-item">
            <span className="ctrl-log-time">--:--:--</span>
            <span>等待舞台与控制指令日志…</span>
          </div>
        ) : (
          logs.map((entry, idx) => (
            <div key={`${entry.ts}-${idx}`} className="ctrl-log-item">
              <span className="ctrl-log-time">{formatTime(entry.ts)}</span>
              <span className="ctrl-log-src">{entry.source}</span>
              <span className="ctrl-log-msg">{entry.message}</span>
            </div>
          ))
        )}
      </div>
    </section>
  );

  return (
    <div className="ctrl-page">
      <div className="ctrl-shell">
        <header className="ctrl-header">
          <div className="ctrl-brand">
            <div className="ctrl-title-row">
              <h1 className="ctrl-title">
                {configSummary?.persona.name ?? '小星'} · Live2D 舞台指挥台
              </h1>
              <span className="ctrl-badge">v1.0 · Full Autonomous Console</span>
            </div>
            <p className="ctrl-subtitle">
              {configSummary?.persona.role_title ?? '全自主极客科普 AI 虚拟主播'} · 支持手机局域网实时遥控
            </p>
          </div>

          <div className="ctrl-header-actions">
            <div
              className={`ctrl-status-pill runtime-${runtimeMeta.tone}`}
              title={`自主大脑运行状态：${runtimeMeta.label}（队列 ${eventQueueSize}）`}
            >
              <span className={`ctrl-dot ${runtimeMeta.tone}`} />
              <span>{runtimeMeta.label}</span>
            </div>

            <div
              className={`ctrl-status-pill danmaku-${danmakuStateMeta.tone}`}
              title={`弹幕接入：${danmakuProtoMeta.label} · ${danmakuStateMeta.label}（累计收包 ${danmakuStatus.received_count}）`}
            >
              <span className={`ctrl-dot ${danmakuStateMeta.tone}`} />
              <span>
                {danmakuProtoShort} · {danmakuStateMeta.label}
                {danmakuStatus.room_id > 0 ? ` #${danmakuStatus.room_id}` : ''}
              </span>
            </div>

            <div
              className={`ctrl-status-pill ${visionPillClass}`}
              title={
                visionLastError
                  ? `屏幕视觉异常：${visionLastError}`
                  : `屏幕视觉：${visionStatus.enabled ? '已开启' : '待机'} · ${visionModeMeta.label}${visionStatus.target_label ? ` (${visionStatus.target_label})` : ''}`
              }
            >
              <span
                className={`ctrl-dot ${
                  visionLastError ? 'warn' : visionStatus.enabled ? 'online' : 'offline'
                }`}
              />
              <span>{visionPillLabel}</span>
            </div>

            <div className="ctrl-status-pill" title="指挥台 WebSocket 连接状态">
              <span
                className={`ctrl-dot ${
                  wsStatus === 'connected' ? 'online' : wsStatus === 'connecting' ? 'warn' : 'offline'
                }`}
              />
              <span>
                指挥台 {wsStatus === 'connected' ? '已连接' : wsStatus === 'connecting' ? '连接中' : '已断开'}
              </span>
            </div>

            <div className="ctrl-status-pill" title="当前在线的 /stage 页面数">
              <span className={`ctrl-dot ${stageCount > 0 ? 'online' : 'warn'}`} />
              <span>舞台在线: {stageCount}</span>
            </div>

            <div
              className={`ctrl-status-pill tts-${ttsBadge.tone}`}
              title={ttsLastError ? `最近 TTS 错误：${ttsLastError}` : `TTS 引擎：${ttsEngine}`}
            >
              <span
                className={`ctrl-dot ${
                  ttsBadge.tone === 'primary'
                    ? 'online'
                    : ttsBadge.tone === 'fallback'
                      ? 'warn'
                      : 'offline'
                }`}
              />
              <span>
                {ttsBadge.label} · 队列 {ttsQueueSize}
              </span>
            </div>

            <a
              href="/stage?debug=1"
              target="_blank"
              rel="noreferrer"
              className="ctrl-btn inline"
              style={{ textDecoration: 'none' }}
            >
              <ExternalLink size={15} className="ctrl-icon-shrink" />
              <span>打开舞台</span>
            </a>

            <button type="button" className="ctrl-btn inline" onClick={() => void handleCopyObsUrl()}>
              {copiedObs ? (
                <Check size={15} className="ctrl-icon-shrink" />
              ) : (
                <Copy size={15} className="ctrl-icon-shrink" />
              )}
              <span>{copiedObs ? '已复制' : 'OBS 透明链接'}</span>
            </button>
          </div>
        </header>

        {/* Sticky Mobile-First Top Tab Navigation */}
        <nav className="ctrl-tab-bar" aria-label="指挥台功能分区">
          <div className="ctrl-tab-list" role="tablist">
            {CONTROL_TAB_LIST.map((tab) => {
              const isSelected = !showAllDesktop && activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={isSelected}
                  aria-controls="ctrl-panel-content"
                  data-testid={`ctrl-tab-${tab.id}`}
                  className={`ctrl-tab-btn ${isSelected ? 'active' : ''}`}
                  onClick={() => handleSelectTab(tab.id)}
                >
                  {renderTabIcon(tab.id)}
                  <span className="ctrl-tab-label-full">{tab.label}</span>
                  <span className="ctrl-tab-label-short">{tab.shortLabel}</span>
                </button>
              );
            })}
          </div>

          <button
            type="button"
            className={`ctrl-tab-expand-btn ctrl-desktop-only ${showAllDesktop ? 'active' : ''}`}
            aria-pressed={showAllDesktop}
            onClick={handleToggleShowAllDesktop}
            title="宽屏桌面视图：同屏展开全部控制卡片"
          >
            <LayoutGrid size={14} className="ctrl-icon-shrink" />
            <span>{showAllDesktop ? '返回分页视图' : '全部展开'}</span>
          </button>
        </nav>

        {notice && <div className={`ctrl-toast ${notice.isError ? 'error' : ''}`}>{notice.text}</div>}

        <main id="ctrl-panel-content" className="ctrl-panel-content">
          {showAllDesktop ? (
            <div className="ctrl-grid">
              <div className="ctrl-col-main">
                <BrainControlCard
                  telemetry={telemetry}
                  onSendCommand={sendCommand}
                  onEmergencyMute={handleInterruptAudio}
                  onNotice={pushNotice}
                />
                <DanmakuControlCard
                  telemetry={telemetry}
                  onSendCommand={sendCommand}
                  onNotice={pushNotice}
                  onStatusChange={setDanmakuOverride}
                />
                <SandboxStudioCard
                  onSendCommand={sendCommand}
                  onNotice={pushNotice}
                  onEventsEmitted={handleEventsEmitted}
                />
                <TtsControlCard
                  activeExpression={activeExpression}
                  isSpeaking={isSpeaking}
                  ttsEngine={ttsEngine}
                  ttsFallbackActive={ttsFallbackActive}
                  ttsQueueSize={ttsQueueSize}
                  ttsLastError={ttsLastError}
                  onWsInterrupt={handleWsFallbackInterrupt}
                  onNotice={pushNotice}
                />
                {expressionsCard}
                {motionsCard}
                <StageAtmosphereCard
                  scene={activeScene}
                  lighting={activeLighting}
                  particles={activeParticles}
                  assets={assets}
                  assetsLoading={assetsLoading}
                  onRefreshAssets={() => void loadAssets(true)}
                  onSendCommand={sendCommand}
                />
                {cameraGazeCard}
              </div>

              <div className="ctrl-col-side">
                <MemoryAuditCard
                  telemetry={telemetry}
                  onNotice={pushNotice}
                  refreshToken={memoryRefreshToken}
                />
                <WhiteboardControlCard
                  whiteboard={activeWhiteboard}
                  onSendCommand={sendCommand}
                  onNotice={pushNotice}
                />
                <AudioMixerCard
                  bgm={activeBgm}
                  lastSfx={lastSfx}
                  assets={assets}
                  assetsLoading={assetsLoading}
                  onRefreshAssets={() => void loadAssets(true)}
                  onSendCommand={sendCommand}
                />
                <GiftFxControlCard
                  lastGiftFx={lastGiftFx}
                  onSendCommand={sendCommand}
                  onNotice={pushNotice}
                />
                {lipSyncCard}
                <VisionControlCard
                  telemetry={telemetry}
                  visionSnapshot={visionStatus}
                  onSendCommand={sendCommand}
                  onNotice={pushNotice}
                  onStatusChange={setVisionOverride}
                />
                {obsTransparentCard}
                {telemetryLogsCard}
              </div>

              <div className="ctrl-col-full">
                <SettingsEditorCard
                  onNotice={pushNotice}
                  onConfigUpdated={() => void refreshConfigSummary()}
                />
              </div>
            </div>
          ) : activeTab === 'core' ? (
            <div className="ctrl-grid">
              <div className="ctrl-col-main">
                <BrainControlCard
                  telemetry={telemetry}
                  onSendCommand={sendCommand}
                  onEmergencyMute={handleInterruptAudio}
                  onNotice={pushNotice}
                />
                <DanmakuControlCard
                  telemetry={telemetry}
                  onSendCommand={sendCommand}
                  onNotice={pushNotice}
                  onStatusChange={setDanmakuOverride}
                />
              </div>
              <div className="ctrl-col-side">
                {expressionsCard}
                {motionsCard}
                <VisionControlCard
                  telemetry={telemetry}
                  visionSnapshot={visionStatus}
                  onSendCommand={sendCommand}
                  onNotice={pushNotice}
                  onStatusChange={setVisionOverride}
                />
                {obsTransparentCard}
              </div>
            </div>
          ) : activeTab === 'danmaku' ? (
            <div className="ctrl-grid">
              <div className="ctrl-col-danmaku-left">
                <DanmakuControlCard
                  telemetry={telemetry}
                  onSendCommand={sendCommand}
                  onNotice={pushNotice}
                  onStatusChange={setDanmakuOverride}
                />
              </div>
              <div className="ctrl-col-danmaku-right">
                <SandboxStudioCard
                  onSendCommand={sendCommand}
                  onNotice={pushNotice}
                  onEventsEmitted={handleEventsEmitted}
                />
              </div>
            </div>
          ) : activeTab === 'stage' ? (
            <div className="ctrl-grid">
              <div className="ctrl-col-main">
                <TtsControlCard
                  activeExpression={activeExpression}
                  isSpeaking={isSpeaking}
                  ttsEngine={ttsEngine}
                  ttsFallbackActive={ttsFallbackActive}
                  ttsQueueSize={ttsQueueSize}
                  ttsLastError={ttsLastError}
                  onWsInterrupt={handleWsFallbackInterrupt}
                  onNotice={pushNotice}
                />
                <VisionControlCard
                  telemetry={telemetry}
                  visionSnapshot={visionStatus}
                  onSendCommand={sendCommand}
                  onNotice={pushNotice}
                  onStatusChange={setVisionOverride}
                />
                <StageAtmosphereCard
                  scene={activeScene}
                  lighting={activeLighting}
                  particles={activeParticles}
                  assets={assets}
                  assetsLoading={assetsLoading}
                  onRefreshAssets={() => void loadAssets(true)}
                  onSendCommand={sendCommand}
                />
                {cameraGazeCard}
              </div>
              <div className="ctrl-col-side">
                <WhiteboardControlCard
                  whiteboard={activeWhiteboard}
                  onSendCommand={sendCommand}
                  onNotice={pushNotice}
                />
                <AudioMixerCard
                  bgm={activeBgm}
                  lastSfx={lastSfx}
                  assets={assets}
                  assetsLoading={assetsLoading}
                  onRefreshAssets={() => void loadAssets(true)}
                  onSendCommand={sendCommand}
                />
                <GiftFxControlCard
                  lastGiftFx={lastGiftFx}
                  onSendCommand={sendCommand}
                  onNotice={pushNotice}
                />
                {lipSyncCard}
                {obsTransparentCard}
              </div>
            </div>
          ) : activeTab === 'memory' ? (
            <div className="ctrl-grid">
              <div className="ctrl-col-main">
                <MemoryAuditCard
                  telemetry={telemetry}
                  onNotice={pushNotice}
                  refreshToken={memoryRefreshToken}
                />
              </div>
              <div className="ctrl-col-side">{telemetryLogsCard}</div>
            </div>
          ) : (
            <div className="ctrl-grid">
              <div className="ctrl-col-full">
                <SettingsEditorCard
                  onNotice={pushNotice}
                  onConfigUpdated={() => void refreshConfigSummary()}
                />
              </div>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
