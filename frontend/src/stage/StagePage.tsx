import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Volume2 } from 'lucide-react';
import { Live2DStageEngine } from '../live2d/Live2DStageEngine';
import type { ProceduralDebugState } from '../live2d/proceduralEngine';
import { StageAudioPlayer } from '../shared/audioPlayer';
import { StageAudioMixer, type StageMixerState } from '../shared/stageMixer';
import {
  DEFAULT_VISION_STATUS,
  type BgmState,
  type CameraState,
  type ExpressionKey,
  type GazeTarget,
  type GiftFxPayload,
  type LightingState,
  type LipSyncMode,
  type ModelManifest,
  type MotionKey,
  type ParticlesState,
  type SceneState,
  type SfxPayload,
  type SpeechEnqueuePayload,
  type StageSnapshot,
  type VisionDisplayMode,
  type VisionFramePayload,
  type VisionStatus,
  type WhiteboardState,
} from '../shared/protocol';
import { ReconnectingWsClient, type WsConnectionStatus } from '../shared/wsClient';
import { GiftFxBanner } from './GiftFxBanner';
import { LightingLayer } from './LightingLayer';
import { ParticleLayer, type ParticleBurstTrigger } from './ParticleLayer';
import { SceneLayer } from './SceneLayer';
import { VisionProjectionPanel } from './VisionProjectionPanel';
import { WhiteboardCard } from './WhiteboardCard';
import './StagePage.css';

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

function mergeVisionStatus(base: VisionStatus, patch: Partial<VisionStatus>): VisionStatus {
  const nextMode: VisionDisplayMode =
    patch.mode === 'projection' || patch.mode === 'transparent' ? patch.mode : base.mode;
  const nextTargetMode =
    patch.target_mode === 'window' || patch.target_mode === 'monitor'
      ? patch.target_mode
      : base.target_mode;
  const nextEnabled = typeof patch.enabled === 'boolean' ? patch.enabled : base.enabled;
  const rawVisible = typeof patch.visible === 'boolean' ? patch.visible : base.visible;
  const nextVisible = nextMode === 'transparent' ? false : rawVisible;

  return {
    ...base,
    enabled: nextEnabled,
    visible: nextVisible,
    mode: nextMode,
    target_mode: nextTargetMode,
    target_window_keyword:
      typeof patch.target_window_keyword === 'string'
        ? patch.target_window_keyword
        : base.target_window_keyword,
    target_monitor_index:
      typeof patch.target_monitor_index === 'number'
        ? patch.target_monitor_index
        : base.target_monitor_index,
    target_label:
      typeof patch.target_label === 'string' ? patch.target_label : base.target_label,
    poll_interval_sec:
      typeof patch.poll_interval_sec === 'number'
        ? patch.poll_interval_sec
        : base.poll_interval_sec,
    diff_threshold:
      typeof patch.diff_threshold === 'number' ? patch.diff_threshold : base.diff_threshold,
    min_llm_interval_sec:
      typeof patch.min_llm_interval_sec === 'number'
        ? patch.min_llm_interval_sec
        : base.min_llm_interval_sec,
    preview_fps:
      typeof patch.preview_fps === 'number' ? patch.preview_fps : base.preview_fps,
    last_diff: typeof patch.last_diff === 'number' ? patch.last_diff : base.last_diff,
    last_observation:
      typeof patch.last_observation === 'string'
        ? patch.last_observation
        : base.last_observation,
    last_observation_at:
      'last_observation_at' in patch
        ? (patch.last_observation_at ?? null)
        : base.last_observation_at,
    last_frame_at:
      'last_frame_at' in patch ? (patch.last_frame_at ?? null) : base.last_frame_at,
    last_error: 'last_error' in patch ? (patch.last_error ?? null) : base.last_error,
    frame_width:
      typeof patch.frame_width === 'number' ? patch.frame_width : base.frame_width,
    frame_height:
      typeof patch.frame_height === 'number' ? patch.frame_height : base.frame_height,
    mock_mode: typeof patch.mock_mode === 'boolean' ? patch.mock_mode : base.mock_mode,
  };
}

export interface StageDebugSnapshot {
  ready: boolean;
  wsStatus: WsConnectionStatus;
  transparent: boolean;
  cubismCoreVersion: string | null;
  procedural: ProceduralDebugState | null;
  isPlayingAudio: boolean;
  scene: SceneState;
  lighting: LightingState;
  particles: ParticlesState;
  whiteboard: WhiteboardState;
  bgm: BgmState;
  mixerState: StageMixerState | null;
  activeGiftFx: GiftFxPayload | null;
  vision: VisionStatus;
  hasVisionFrame: boolean;
}

declare global {
  interface Window {
    __STAGE_DEBUG__?: () => StageDebugSnapshot;
  }
}

export function StagePage(): React.ReactElement {
  const [searchParams] = useSearchParams();
  const queryTransparent = searchParams.get('transparent') === '1' || searchParams.get('transparent') === 'true';
  const showDebugHud = searchParams.get('debug') === '1' || searchParams.get('debug') === 'true';

  const containerRef = useRef<HTMLDivElement | null>(null);
  const engineRef = useRef<Live2DStageEngine | null>(null);
  const wsRef = useRef<ReconnectingWsClient | null>(null);
  const audioRef = useRef<StageAudioPlayer | null>(null);
  const mixerRef = useRef<StageAudioMixer | null>(null);

  const [transparent, setTransparent] = useState<boolean>(queryTransparent);
  const [ready, setReady] = useState<boolean>(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [wsStatus, setWsStatus] = useState<WsConnectionStatus>('connecting');
  const [autoplayBlocked, setAutoplayBlocked] = useState<boolean>(false);
  const [subtitle, setSubtitle] = useState<string>('');
  const [coreVersion, setCoreVersion] = useState<string | null>(null);
  const [hudState, setHudState] = useState<ProceduralDebugState | null>(null);
  const [hudMixerState, setHudMixerState] = useState<StageMixerState | null>(null);

  // Phase 2 structured stage states
  const [scene, setScene] = useState<SceneState>(DEFAULT_SCENE);
  const [lighting, setLighting] = useState<LightingState>(DEFAULT_LIGHTING);
  const [particles, setParticles] = useState<ParticlesState>(DEFAULT_PARTICLES);
  const [whiteboard, setWhiteboard] = useState<WhiteboardState>(DEFAULT_WHITEBOARD);
  const [bgm, setBgm] = useState<BgmState>(DEFAULT_BGM);
  const [incomingGift, setIncomingGift] = useState<GiftFxPayload | null>(null);
  const [activeGiftFx, setActiveGiftFx] = useState<GiftFxPayload | null>(null);
  const [particleBurst, setParticleBurst] = useState<ParticleBurstTrigger | null>(null);

  // Phase 5 vision projection screen states
  const [vision, setVision] = useState<VisionStatus>(DEFAULT_VISION_STATUS);
  const [visionFrame, setVisionFrame] = useState<VisionFramePayload | null>(null);
  const visionRef = useRef<VisionStatus>(DEFAULT_VISION_STATUS);

  const handleTriggerBurst = useCallback((burst: ParticleBurstTrigger) => {
    setParticleBurst(burst);
  }, []);

  const handleActiveGiftChange = useCallback((active: GiftFxPayload | null) => {
    setActiveGiftFx(active);
  }, []);

  // Sync transparent class immediately for OBS zero-flash startup
  useEffect(() => {
    document.documentElement.classList.toggle('stage-transparent', transparent);
    document.body.classList.toggle('stage-transparent', transparent);
    return () => {
      document.documentElement.classList.remove('stage-transparent');
      document.body.classList.remove('stage-transparent');
    };
  }, [transparent]);

  // Unlock both speech player and decoupled BGM/SFX mixer on first pointer interaction
  useEffect(() => {
    const handlePointerUnlock = () => {
      const tasks: Array<Promise<boolean>> = [];
      if (audioRef.current) {
        tasks.push(audioRef.current.unlock());
      }
      if (mixerRef.current) {
        tasks.push(mixerRef.current.unlock());
      }
      if (tasks.length === 0) return;
      void Promise.all(tasks).then((results) => {
        if (results.some(Boolean)) {
          setAutoplayBlocked(false);
        }
      });
    };
    window.addEventListener('pointerdown', handlePointerUnlock, { passive: true });
    return () => window.removeEventListener('pointerdown', handlePointerUnlock);
  }, []);

  useEffect(() => {
    let cancelled = false;

    const ws = new ReconnectingWsClient('/ws/stage');
    wsRef.current = ws;

    const mixer = new StageAudioMixer({
      onAutoplayBlocked: () => {
        if (!cancelled) setAutoplayBlocked(true);
      },
      onError: (reason) => {
        console.warn('[StageAudioMixer]', reason);
      },
    });
    mixerRef.current = mixer;

    const audioPlayer = new StageAudioPlayer({
      onStarted: (item) => {
        setAutoplayBlocked(false);
        mixer.setSpeaking(true);
        if (item.expression) {
          engineRef.current?.setExpression(item.expression);
        }
        if (item.motion) {
          engineRef.current?.triggerMotion(item.motion);
        }
        if (item.text) {
          setSubtitle(item.text);
        }
        ws.send('speech.started', { utterance_id: item.utterance_id });
      },
      onFinished: (item) => {
        mixer.setSpeaking(false);
        setSubtitle('');
        ws.send('speech.finished', { utterance_id: item.utterance_id });
      },
      onAutoplayBlocked: () => {
        setAutoplayBlocked(true);
      },
      onError: (_item, reason) => {
        console.warn('[StageAudioPlayer] playback error:', reason);
      },
    });
    audioRef.current = audioPlayer;

    const unsubStatus = ws.onStatus((status) => {
      if (!cancelled) setWsStatus(status);
    });

    let firstSnapshot = true;
    const unsubMsg = ws.onMessage((msg) => {
      const engine = engineRef.current;
      switch (msg.type) {
        case 'stage.snapshot': {
          const snap = msg.payload as unknown as StageSnapshot;
          const effectiveTransparent = firstSnapshot && queryTransparent ? true : Boolean(snap.transparent);
          setTransparent(effectiveTransparent);
          engine?.applySnapshot(
            { ...snap, transparent: effectiveTransparent },
            firstSnapshot,
          );

          if (snap.scene) {
            setScene({
              theme_id: snap.scene.theme_id ?? DEFAULT_SCENE.theme_id,
              asset_name: snap.scene.asset_name ?? null,
              asset_url: snap.scene.asset_url ?? null,
            });
          }
          if (snap.lighting) {
            setLighting({
              tint_hex: snap.lighting.tint_hex ?? DEFAULT_LIGHTING.tint_hex,
              intensity:
                typeof snap.lighting.intensity === 'number'
                  ? snap.lighting.intensity
                  : DEFAULT_LIGHTING.intensity,
              mood: snap.lighting.mood ?? DEFAULT_LIGHTING.mood,
            });
          }
          if (snap.particles) {
            setParticles({
              preset: snap.particles.preset ?? DEFAULT_PARTICLES.preset,
              density:
                typeof snap.particles.density === 'number'
                  ? snap.particles.density
                  : DEFAULT_PARTICLES.density,
            });
          }
          if (snap.whiteboard) {
            setWhiteboard({
              visible: Boolean(snap.whiteboard.visible),
              title: typeof snap.whiteboard.title === 'string' ? snap.whiteboard.title : '',
              bullets: Array.isArray(snap.whiteboard.bullets) ? [...snap.whiteboard.bullets] : [],
              footer: typeof snap.whiteboard.footer === 'string' ? snap.whiteboard.footer : '',
            });
          }
          if (snap.bgm) {
            const syncedBgm: BgmState = {
              track_name: snap.bgm.track_name ?? 'none',
              track_url: snap.bgm.track_url ?? null,
              volume: typeof snap.bgm.volume === 'number' ? snap.bgm.volume : DEFAULT_BGM.volume,
            };
            setBgm(syncedBgm);
            void mixer.applyBgm(syncedBgm);
          }
          if (snap.vision) {
            const syncedVision = mergeVisionStatus(DEFAULT_VISION_STATUS, snap.vision);
            const effectiveVisible = syncedVision.mode === 'projection' && syncedVision.visible;
            visionRef.current = syncedVision;
            setVision(syncedVision);
            if (!effectiveVisible || effectiveTransparent) {
              setVisionFrame(null);
            }
          } else if (effectiveTransparent) {
            setVisionFrame(null);
          }

          firstSnapshot = false;
          break;
        }
        case 'live2d.expression': {
          const expr = msg.payload.expression as ExpressionKey | undefined;
          if (expr) engine?.setExpression(expr);
          break;
        }
        case 'live2d.motion': {
          const motion = msg.payload.motion as MotionKey | undefined;
          const intensity = typeof msg.payload.intensity === 'number' ? msg.payload.intensity : 1.0;
          const durationMs = typeof msg.payload.duration_ms === 'number' ? msg.payload.duration_ms : undefined;
          if (motion) engine?.triggerMotion(motion, intensity, durationMs);
          break;
        }
        case 'live2d.camera': {
          engine?.setCamera(msg.payload as Partial<CameraState>, false);
          break;
        }
        case 'live2d.gaze': {
          const target = (msg.payload.target as GazeTarget | undefined) ?? 'auto';
          const x = typeof msg.payload.x === 'number' ? msg.payload.x : undefined;
          const y = typeof msg.payload.y === 'number' ? msg.payload.y : undefined;
          engine?.setGaze(target, x, y);
          break;
        }
        case 'live2d.lip_sync_mode': {
          const mode = msg.payload.mode as LipSyncMode | undefined;
          if (mode) engine?.setLipSyncMode(mode);
          break;
        }
        case 'stage.transparent': {
          const enabled = Boolean(msg.payload.transparent ?? msg.payload.enabled);
          setTransparent(enabled);
          engine?.setTransparent(enabled);
          if (enabled) {
            setVisionFrame(null);
          }
          break;
        }
        case 'stage.scene': {
          const p = msg.payload as Partial<SceneState>;
          setScene((prev) => ({
            theme_id: p.theme_id ?? prev.theme_id,
            asset_name: 'asset_name' in p ? (p.asset_name ?? null) : prev.asset_name,
            asset_url:
              'asset_url' in p
                ? (p.asset_url ?? null)
                : 'asset_name' in p
                  ? null
                  : prev.asset_url,
          }));
          break;
        }
        case 'stage.lighting': {
          const p = msg.payload as Partial<LightingState>;
          setLighting((prev) => ({
            tint_hex: typeof p.tint_hex === 'string' ? p.tint_hex : prev.tint_hex,
            intensity: typeof p.intensity === 'number' ? p.intensity : prev.intensity,
            mood: p.mood ?? prev.mood,
          }));
          break;
        }
        case 'stage.particles': {
          const p = msg.payload as Partial<ParticlesState>;
          setParticles((prev) => ({
            preset: p.preset ?? prev.preset,
            density: typeof p.density === 'number' ? p.density : prev.density,
          }));
          break;
        }
        case 'stage.whiteboard': {
          const p = msg.payload as Partial<WhiteboardState> & { clear?: boolean };
          if (p.clear) {
            setWhiteboard(DEFAULT_WHITEBOARD);
          } else {
            setWhiteboard((prev) => ({
              visible: typeof p.visible === 'boolean' ? p.visible : prev.visible,
              title: typeof p.title === 'string' ? p.title : prev.title,
              bullets: Array.isArray(p.bullets) ? [...p.bullets] : prev.bullets,
              footer: typeof p.footer === 'string' ? p.footer : prev.footer,
            }));
          }
          break;
        }
        case 'stage.bgm': {
          const p = msg.payload as Partial<BgmState>;
          setBgm((prev) => ({
            track_name: typeof p.track_name === 'string' ? p.track_name : prev.track_name,
            track_url:
              'track_url' in p
                ? (p.track_url ?? null)
                : typeof p.track_name === 'string'
                  ? null
                  : prev.track_url,
            volume: typeof p.volume === 'number' ? p.volume : prev.volume,
          }));
          void mixer.applyBgm(p);
          break;
        }
        case 'stage.sfx': {
          const sfx = msg.payload as unknown as SfxPayload;
          if (sfx?.sfx_name) {
            void mixer.playSfx(sfx);
          }
          break;
        }
        case 'stage.gift_fx': {
          const raw = msg.payload as unknown as Partial<GiftFxPayload>;
          if (raw?.user && raw?.gift_name) {
            const normalized: GiftFxPayload = {
              fx_id: raw.fx_id || `gift_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
              user: raw.user,
              gift_name: raw.gift_name,
              count: typeof raw.count === 'number' && raw.count > 0 ? raw.count : 1,
              tier: raw.tier ?? 'small',
              message: typeof raw.message === 'string' ? raw.message : '',
              triggered_at_ms:
                typeof raw.triggered_at_ms === 'number' ? raw.triggered_at_ms : Date.now(),
            };
            setIncomingGift(normalized);
          }
          break;
        }
        case 'stage.vision': {
          const p = msg.payload as Partial<VisionStatus>;
          const nextVision = mergeVisionStatus(visionRef.current, p);
          visionRef.current = nextVision;
          setVision(nextVision);
          if (nextVision.mode === 'transparent' || !nextVision.visible) {
            setVisionFrame(null);
          }
          break;
        }
        case 'stage.vision_frame': {
          const raw = msg.payload as unknown as Partial<VisionFramePayload>;
          const mode: VisionDisplayMode =
            raw.mode === 'transparent' || raw.mode === 'projection'
              ? raw.mode
              : visionRef.current.mode;
          const visible = mode === 'transparent' ? false : Boolean(raw.visible);
          const width = typeof raw.width === 'number' && raw.width >= 0 ? raw.width : 0;
          const height = typeof raw.height === 'number' && raw.height >= 0 ? raw.height : 0;
          const imageB64 = typeof raw.image_b64 === 'string' ? raw.image_b64 : '';
          const mimeType =
            typeof raw.mime_type === 'string' && raw.mime_type.trim()
              ? raw.mime_type.trim()
              : 'image/jpeg';
          const frameAt = typeof raw.frame_at === 'number' ? raw.frame_at : Date.now();

          const patch: Partial<VisionStatus> = {
            visible,
            mode,
            last_frame_at: visible && imageB64 ? frameAt : visionRef.current.last_frame_at,
            frame_width: width > 0 ? width : visionRef.current.frame_width,
            frame_height: height > 0 ? height : visionRef.current.frame_height,
          };
          if (typeof raw.target_label === 'string') {
            patch.target_label = raw.target_label;
          }
          if (typeof raw.last_diff === 'number') {
            patch.last_diff = raw.last_diff;
          }
          if (typeof raw.last_observation === 'string') {
            patch.last_observation = raw.last_observation;
          }

          const nextVision = mergeVisionStatus(visionRef.current, patch);
          visionRef.current = nextVision;
          setVision(nextVision);

          if (!visible || mode === 'transparent') {
            setVisionFrame(null);
          } else {
            setVisionFrame({
              visible: true,
              mode,
              image_b64: imageB64,
              mime_type: mimeType,
              width,
              height,
              target_label:
                typeof raw.target_label === 'string'
                  ? raw.target_label
                  : nextVision.target_label,
              last_diff:
                typeof raw.last_diff === 'number' ? raw.last_diff : nextVision.last_diff,
              last_observation:
                typeof raw.last_observation === 'string'
                  ? raw.last_observation
                  : nextVision.last_observation,
              frame_at: frameAt,
            });
          }
          break;
        }
        case 'speech.enqueue': {
          const speech = msg.payload as unknown as SpeechEnqueuePayload;
          if (speech?.audio_url) {
            audioPlayer.enqueue(speech);
          }
          break;
        }
        case 'speech.interrupt': {
          const reason =
            typeof msg.payload.reason === 'string' ? msg.payload.reason : 'speech.interrupt';
          audioPlayer.interrupt();
          mixer.handleInterrupt(reason);
          setSubtitle('');
          break;
        }
        default:
          break;
      }
    });

    const bootstrap = async () => {
      try {
        let cubismCoreUrl = '/static/cubism/live2dcubismcore.min.js';
        let modelJsonUrl = '/static/models/gemini/gemini.model3.json';
        let initialTransparent = queryTransparent;
        let initialLipMode: LipSyncMode = 'vowel_hybrid';

        try {
          const res = await fetch('/api/model');
          if (res.ok) {
            const manifest = (await res.json()) as ModelManifest;
            cubismCoreUrl = manifest.cubism_core_url || cubismCoreUrl;
            modelJsonUrl = manifest.model_json_url || modelJsonUrl;
            initialLipMode = manifest.lip_sync_mode || initialLipMode;
            if (!queryTransparent) {
              initialTransparent = Boolean(manifest.default_transparent);
            }
          }
        } catch {
          // Fall back to default static paths when API is starting up
        }

        if (cancelled || !containerRef.current) return;
        setTransparent(initialTransparent);

        const engine = new Live2DStageEngine({
          container: containerRef.current,
          cubismCoreUrl,
          modelJsonUrl,
          transparent: initialTransparent,
          lipSyncMode: initialLipMode,
          getAudioTap: () => audioPlayer.getAnalyzerTap(),
          onReady: (info) => {
            if (cancelled) return;
            setCoreVersion(info.cubismCoreVersion);
            setReady(true);
            setLoadError(null);
            ws.send('stage.ready', {
              cubism_core_version: info.cubismCoreVersion,
              model_width: info.width,
              model_height: info.height,
            });
            ws.send('stage.request_snapshot');
          },
          onError: (err) => {
            if (cancelled) return;
            console.error('[Live2DStageEngine] error:', err);
            setLoadError(err.message);
          },
        });
        engineRef.current = engine;

        ws.connect();
        await engine.mount();
      } catch (err) {
        if (!cancelled) {
          setLoadError(err instanceof Error ? err.message : String(err));
        }
      }
    };

    void bootstrap();

    return () => {
      cancelled = true;
      unsubStatus();
      unsubMsg();
      ws.close();
      audioPlayer.dispose();
      mixer.dispose();
      mixerRef.current = null;
      engineRef.current?.dispose();
      engineRef.current = null;
    };
  }, [queryTransparent]);

  // Expose live diagnostic getter (Phase 1 + Phase 2 + Phase 5 telemetry) & optional ?debug=1 HUD ticker
  useEffect(() => {
    const hasVisionFrame = Boolean(
      !transparent &&
        vision.mode === 'projection' &&
        visionFrame?.visible &&
        visionFrame.mode === 'projection' &&
        visionFrame.image_b64.trim().length > 0,
    );

    window.__STAGE_DEBUG__ = () => ({
      ready,
      wsStatus,
      transparent,
      cubismCoreVersion: coreVersion,
      procedural: engineRef.current ? engineRef.current.getDebugState() : null,
      isPlayingAudio: audioRef.current ? audioRef.current.isPlaying() : false,
      scene,
      lighting,
      particles,
      whiteboard,
      bgm,
      mixerState: mixerRef.current ? mixerRef.current.getState() : null,
      activeGiftFx,
      vision,
      hasVisionFrame,
    });

    if (!showDebugHud) return;
    const timer = window.setInterval(() => {
      if (engineRef.current) {
        setHudState(engineRef.current.getDebugState());
      }
      if (mixerRef.current) {
        setHudMixerState(mixerRef.current.getState());
      }
    }, 80);
    return () => window.clearInterval(timer);
  }, [
    ready,
    wsStatus,
    transparent,
    coreVersion,
    showDebugHud,
    scene,
    lighting,
    particles,
    whiteboard,
    bgm,
    activeGiftFx,
    vision,
    visionFrame,
  ]);

  const handleUnlockAudio = async () => {
    const results = await Promise.all([
      audioRef.current ? audioRef.current.unlock() : Promise.resolve(false),
      mixerRef.current ? mixerRef.current.unlock() : Promise.resolve(false),
    ]);
    if (results.some(Boolean)) {
      setAutoplayBlocked(false);
    }
  };

  return (
    <div className={`stage-root ${transparent ? 'is-transparent' : ''}`}>
      {/* Layer 1: Procedural & Local Background Scene (hidden when transparent === true) */}
      <SceneLayer scene={scene} transparent={transparent} />

      {/* Layer 4: Built-in Vision Projection Screen (projection mode only; unmounted in transparent mode) */}
      <VisionProjectionPanel vision={vision} frame={visionFrame} transparent={transparent} />

      {/* Layer 5: Live2D Cubism WebGL Canvas */}
      <div ref={containerRef} className="stage-canvas-host" data-testid="live2d-stage-canvas" />

      {/* Layer 7: Ambient Lighting, Rim Glow & Vignette (hidden when transparent === true) */}
      <LightingLayer lighting={lighting} transparent={transparent} />

      {/* Layer 9: DPR-aware Canvas Particle & Gift Burst Effects */}
      <ParticleLayer particles={particles} burst={particleBurst} />

      {/* Layer 12: Left-side Science Whiteboard / Topic Card */}
      <WhiteboardCard whiteboard={whiteboard} />

      {/* Layer 14: Upper-right Gift Appreciation FX Banner */}
      <GiftFxBanner
        incomingGift={incomingGift}
        onTriggerBurst={handleTriggerBurst}
        onActiveGiftChange={handleActiveGiftChange}
      />

      {!ready && !loadError && (
        <div className="stage-loading-overlay">
          <div className="stage-loading-card">正在加载 Live2D Cubism Core 与模型资源…</div>
        </div>
      )}

      {loadError && (
        <div className="stage-error-overlay">
          <div className="stage-error-card">
            <div style={{ fontWeight: 700, marginBottom: '6px' }}>舞台渲染初始化失败</div>
            <div style={{ fontSize: '12px', opacity: 0.9 }}>{loadError}</div>
          </div>
        </div>
      )}

      {autoplayBlocked && (
        <button type="button" className="stage-audio-unlock-btn" onClick={() => void handleUnlockAudio()}>
          <Volume2 size={16} />
          <span>浏览器已拦截自动播放，点击此处解锁舞台音频与口型同步</span>
        </button>
      )}

      {subtitle && <div className="stage-subtitle-wrap">{subtitle}</div>}

      {showDebugHud && hudState && (
        <div className="stage-debug-hud">
          <div className="stage-debug-row">
            <span>WS / Core</span>
            <span>
              {wsStatus} · {coreVersion ?? '...'}
            </span>
          </div>
          <div className="stage-debug-row">
            <span>Expr / HappyW</span>
            <span>
              {hudState.expression} ({hudState.happyWeight.toFixed(2)})
            </span>
          </div>
          <div className="stage-debug-row">
            <span>EyeOpen / Blink</span>
            <span>
              {hudState.eyeOpenValue.toFixed(2)} ({hudState.blinkPaused ? 'PAUSED' : 'AUTO'})
            </span>
          </div>
          <div className="stage-debug-row">
            <span>MouthOpenY</span>
            <span>{hudState.mouthOpenY.toFixed(2)}</span>
          </div>
          <div className="stage-debug-row">
            <span>Motion / Gaze</span>
            <span>
              {hudState.activeMotion ?? 'idle'} · {hudState.gazeTarget}
            </span>
          </div>
          <div className="stage-debug-divider" />
          <div className="stage-debug-row">
            <span>Scene / Mood</span>
            <span>
              {scene.asset_name || scene.theme_id} · {lighting.mood}
            </span>
          </div>
          <div className="stage-debug-row">
            <span>Particles / WB</span>
            <span>
              {particles.preset} ({particles.density.toFixed(2)}) · {whiteboard.visible ? 'ON' : 'OFF'}
            </span>
          </div>
          <div className="stage-debug-row">
            <span>BGM / Duck</span>
            <span>
              {hudMixerState
                ? `${hudMixerState.bgmTrack} (${hudMixerState.effectiveBgmGain.toFixed(2)})`
                : bgm.track_name}
            </span>
          </div>
          <div className="stage-debug-row">
            <span>Vision</span>
            <span>
              {vision.mode} ·{' '}
              {!transparent &&
              vision.mode === 'projection' &&
              (vision.visible || Boolean(visionFrame?.visible && visionFrame.mode === 'projection'))
                ? 'visible'
                : 'hidden'}{' '}
              · {Math.round(Math.max(0, Math.min(1, vision.last_diff)) * 100)}%
            </span>
          </div>
          <div className="stage-vowel-bars">
            {(
              [
                ['A', hudState.vowels.a],
                ['I', hudState.vowels.i],
                ['U', hudState.vowels.u],
                ['E', hudState.vowels.e],
                ['O', hudState.vowels.o],
                ['M', hudState.mouthOpenY],
              ] as const
            ).map(([label, val]) => (
              <div key={label} className="stage-vowel-col">
                <div
                  className="stage-vowel-fill"
                  style={{ height: `${Math.max(3, Math.round(val * 30))}px` }}
                />
                <span>{label}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
