import React, { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Volume2 } from 'lucide-react';
import { Live2DStageEngine } from '../live2d/Live2DStageEngine';
import type { ProceduralDebugState } from '../live2d/proceduralEngine';
import { StageAudioPlayer } from '../shared/audioPlayer';
import type {
  CameraState,
  ExpressionKey,
  GazeTarget,
  LipSyncMode,
  ModelManifest,
  MotionKey,
  SpeechEnqueuePayload,
  StageSnapshot,
} from '../shared/protocol';
import { ReconnectingWsClient, type WsConnectionStatus } from '../shared/wsClient';
import './StagePage.css';

declare global {
  interface Window {
    __STAGE_DEBUG__?: () => {
      ready: boolean;
      wsStatus: WsConnectionStatus;
      transparent: boolean;
      cubismCoreVersion: string | null;
      procedural: ProceduralDebugState | null;
      isPlayingAudio: boolean;
    };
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

  const [transparent, setTransparent] = useState<boolean>(queryTransparent);
  const [ready, setReady] = useState<boolean>(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [wsStatus, setWsStatus] = useState<WsConnectionStatus>('connecting');
  const [autoplayBlocked, setAutoplayBlocked] = useState<boolean>(false);
  const [subtitle, setSubtitle] = useState<string>('');
  const [coreVersion, setCoreVersion] = useState<string | null>(null);
  const [hudState, setHudState] = useState<ProceduralDebugState | null>(null);

  // Sync transparent class immediately for OBS zero-flash startup
  useEffect(() => {
    document.documentElement.classList.toggle('stage-transparent', transparent);
    document.body.classList.toggle('stage-transparent', transparent);
    return () => {
      document.documentElement.classList.remove('stage-transparent');
      document.body.classList.remove('stage-transparent');
    };
  }, [transparent]);

  // Unlock Web Audio on first pointer interaction if user interacts with stage
  useEffect(() => {
    const handlePointerUnlock = () => {
      if (audioRef.current) {
        void audioRef.current.unlock().then((ok) => {
          if (ok) setAutoplayBlocked(false);
        });
      }
    };
    window.addEventListener('pointerdown', handlePointerUnlock, { passive: true });
    return () => window.removeEventListener('pointerdown', handlePointerUnlock);
  }, []);

  useEffect(() => {
    let cancelled = false;

    const ws = new ReconnectingWsClient('/ws/stage');
    wsRef.current = ws;

    const audioPlayer = new StageAudioPlayer({
      onStarted: (item) => {
        setAutoplayBlocked(false);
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
          audioPlayer.interrupt();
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
      engineRef.current?.dispose();
      engineRef.current = null;
    };
  }, [queryTransparent]);

  // Expose live diagnostic getter & optional ?debug=1 HUD ticker
  useEffect(() => {
    window.__STAGE_DEBUG__ = () => ({
      ready,
      wsStatus,
      transparent,
      cubismCoreVersion: coreVersion,
      procedural: engineRef.current ? engineRef.current.getDebugState() : null,
      isPlayingAudio: audioRef.current ? audioRef.current.isPlaying() : false,
    });

    if (!showDebugHud) return;
    const timer = window.setInterval(() => {
      if (engineRef.current) {
        setHudState(engineRef.current.getDebugState());
      }
    }, 80);
    return () => window.clearInterval(timer);
  }, [ready, wsStatus, transparent, coreVersion, showDebugHud]);

  const handleUnlockAudio = async () => {
    if (!audioRef.current) return;
    const ok = await audioRef.current.unlock();
    if (ok) setAutoplayBlocked(false);
  };

  return (
    <div className={`stage-root ${transparent ? 'is-transparent' : ''}`}>
      {!transparent && <div className="stage-backdrop-grid" />}

      <div ref={containerRef} className="stage-canvas-host" data-testid="live2d-stage-canvas" />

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
