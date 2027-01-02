import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Eye, Monitor, Radio } from 'lucide-react';
import type { VisionFramePayload, VisionStatus } from '../shared/protocol';
import './VisionProjectionPanel.css';

export interface VisionProjectionPanelProps {
  vision: VisionStatus;
  frame: VisionFramePayload | null;
  transparent: boolean;
}

interface PendingLoad {
  slot: 0 | 1;
  url: string;
  seq: number;
}

interface DisplayMeta {
  targetLabel: string;
  width: number;
  height: number;
  lastDiff: number;
  observation: string;
}

const EXIT_DURATION_MS = 360;

function buildFrameDataUrl(frame: VisionFramePayload | null): string {
  if (!frame || !frame.visible || frame.mode !== 'projection') {
    return '';
  }
  const raw = (frame.image_b64 || '').trim();
  if (!raw) {
    return '';
  }
  if (raw.startsWith('data:')) {
    return raw;
  }
  const mime = (frame.mime_type || 'image/jpeg').trim() || 'image/jpeg';
  return `data:${mime};base64,${raw}`;
}

function resolveDisplayMeta(vision: VisionStatus, frame: VisionFramePayload | null): DisplayMeta {
  const targetLabel = (frame?.target_label || vision.target_label || '').trim() || '屏幕信号源';
  const width =
    typeof frame?.width === 'number' && frame.width > 0
      ? frame.width
      : typeof vision.frame_width === 'number' && vision.frame_width > 0
        ? vision.frame_width
        : 0;
  const height =
    typeof frame?.height === 'number' && frame.height > 0
      ? frame.height
      : typeof vision.frame_height === 'number' && vision.frame_height > 0
        ? vision.frame_height
        : 0;
  const rawDiff =
    typeof frame?.last_diff === 'number'
      ? frame.last_diff
      : typeof vision.last_diff === 'number'
        ? vision.last_diff
        : 0;
  const lastDiff = Number.isFinite(rawDiff) ? Math.max(0, Math.min(1, rawDiff)) : 0;
  const observation = (frame?.last_observation || vision.last_observation || '').trim();

  return {
    targetLabel,
    width,
    height,
    lastDiff,
    observation,
  };
}

export function VisionProjectionPanel({
  vision,
  frame,
  transparent,
}: VisionProjectionPanelProps): React.ReactElement | null {
  const shouldShow =
    !transparent &&
    vision.mode === 'projection' &&
    (vision.visible || Boolean(frame?.visible && frame.mode === 'projection'));

  const [mounted, setMounted] = useState<boolean>(shouldShow);
  const [visibleClass, setVisibleClass] = useState<boolean>(shouldShow);
  const [slotUrls, setSlotUrls] = useState<[string, string]>(['', '']);
  const [activeSlot, setActiveSlot] = useState<0 | 1>(0);
  const [hasLoadedFrame, setHasLoadedFrame] = useState<boolean>(false);
  const [displayMeta, setDisplayMeta] = useState<DisplayMeta>(() =>
    resolveDisplayMeta(vision, frame),
  );

  const isMountedRef = useRef<boolean>(true);
  const mountedRef = useRef<boolean>(shouldShow);
  const exitTimerRef = useRef<number | null>(null);
  const enterRafRef = useRef<number | null>(null);

  const slotUrlsRef = useRef<[string, string]>(['', '']);
  const loadedSlotsRef = useRef<[string, string]>(['', '']);
  const activeSlotRef = useRef<0 | 1>(0);
  const hasLoadedFrameRef = useRef<boolean>(false);
  const pendingRef = useRef<PendingLoad | null>(null);
  const loadSeqRef = useRef<number>(0);

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  const resetFrameBuffers = useCallback(() => {
    loadSeqRef.current += 1;
    pendingRef.current = null;
    slotUrlsRef.current = ['', ''];
    loadedSlotsRef.current = ['', ''];
    activeSlotRef.current = 0;
    hasLoadedFrameRef.current = false;
    setSlotUrls(['', '']);
    setActiveSlot(0);
    setHasLoadedFrame(false);
  }, []);

  // Preserve metadata while exiting so the panel glides out cleanly without flashing defaults
  useEffect(() => {
    if (!shouldShow) return;
    setDisplayMeta(resolveDisplayMeta(vision, frame));
  }, [
    shouldShow,
    vision.target_label,
    vision.frame_width,
    vision.frame_height,
    vision.last_diff,
    vision.last_observation,
    frame,
  ]);

  // Enter / exit lifecycle with immediate unmount guarantee in OBS transparent mode
  useEffect(() => {
    if (exitTimerRef.current !== null) {
      window.clearTimeout(exitTimerRef.current);
      exitTimerRef.current = null;
    }
    if (enterRafRef.current !== null) {
      window.cancelAnimationFrame(enterRafRef.current);
      enterRafRef.current = null;
    }

    if (transparent) {
      mountedRef.current = false;
      setMounted(false);
      setVisibleClass(false);
      resetFrameBuffers();
      return;
    }

    if (shouldShow) {
      if (!mountedRef.current) {
        mountedRef.current = true;
        setMounted(true);
      }
      enterRafRef.current = window.requestAnimationFrame(() => {
        enterRafRef.current = window.requestAnimationFrame(() => {
          if (isMountedRef.current) {
            setVisibleClass(true);
          }
          enterRafRef.current = null;
        });
      });
    } else {
      setVisibleClass(false);
      if (mountedRef.current) {
        exitTimerRef.current = window.setTimeout(() => {
          mountedRef.current = false;
          setMounted(false);
          resetFrameBuffers();
          exitTimerRef.current = null;
        }, EXIT_DURATION_MS);
      }
    }

    return () => {
      if (exitTimerRef.current !== null) {
        window.clearTimeout(exitTimerRef.current);
        exitTimerRef.current = null;
      }
      if (enterRafRef.current !== null) {
        window.cancelAnimationFrame(enterRafRef.current);
        enterRafRef.current = null;
      }
    };
  }, [shouldShow, transparent, resetFrameBuffers]);

  // Anti-flicker double-buffered frame staging into the inactive <img> slot
  const nextFrameUrl = shouldShow ? buildFrameDataUrl(frame) : '';

  useEffect(() => {
    if (!shouldShow || !nextFrameUrl) {
      return;
    }

    const currentActive = activeSlotRef.current;
    if (hasLoadedFrameRef.current && slotUrlsRef.current[currentActive] === nextFrameUrl) {
      return;
    }

    const targetSlot: 0 | 1 = hasLoadedFrameRef.current ? (currentActive === 0 ? 1 : 0) : 0;

    if (
      pendingRef.current &&
      pendingRef.current.slot === targetSlot &&
      pendingRef.current.url === nextFrameUrl
    ) {
      return;
    }

    // If the inactive slot already decoded this exact image URL, swap immediately
    if (
      slotUrlsRef.current[targetSlot] === nextFrameUrl &&
      loadedSlotsRef.current[targetSlot] === nextFrameUrl
    ) {
      pendingRef.current = null;
      activeSlotRef.current = targetSlot;
      hasLoadedFrameRef.current = true;
      setActiveSlot(targetSlot);
      setHasLoadedFrame(true);
      return;
    }

    const seq = ++loadSeqRef.current;
    pendingRef.current = { slot: targetSlot, url: nextFrameUrl, seq };

    const nextSlots: [string, string] = [slotUrlsRef.current[0], slotUrlsRef.current[1]];
    nextSlots[targetSlot] = nextFrameUrl;
    slotUrlsRef.current = nextSlots;
    setSlotUrls(nextSlots);
  }, [shouldShow, nextFrameUrl]);

  const handleSlotLoad = useCallback(
    (slotIndex: 0 | 1, url: string, imgEl: HTMLImageElement) => {
      const pending = pendingRef.current;
      if (!pending || pending.slot !== slotIndex || pending.url !== url) {
        return;
      }
      const expectedSeq = pending.seq;
      const commitSwap = () => {
        if (!isMountedRef.current) return;
        const latest = pendingRef.current;
        if (!latest || latest.seq !== expectedSeq || latest.slot !== slotIndex) {
          return;
        }
        loadedSlotsRef.current[slotIndex] = url;
        activeSlotRef.current = slotIndex;
        hasLoadedFrameRef.current = true;
        pendingRef.current = null;
        setActiveSlot(slotIndex);
        setHasLoadedFrame(true);
      };

      if (typeof imgEl.decode === 'function') {
        void imgEl.decode().then(commitSwap, commitSwap);
      } else {
        commitSwap();
      }
    },
    [],
  );

  const handleSlotError = useCallback((slotIndex: 0 | 1, url: string) => {
    const pending = pendingRef.current;
    if (pending && pending.slot === slotIndex && pending.url === url) {
      pendingRef.current = null;
    }
  }, []);

  // Strict OBS transparent guarantee: never render any DOM or shading when transparent === true
  if (transparent || !mounted) {
    return null;
  }

  const diffPercent = Math.round(displayMeta.lastDiff * 100);
  const diffAlert =
    typeof vision.diff_threshold === 'number' && displayMeta.lastDiff >= vision.diff_threshold;
  const hasResolution = displayMeta.width > 0 && displayMeta.height > 0;

  return (
    <section
      className={`stage-vision-projection ${visibleClass ? 'is-visible' : 'is-exiting'}`}
      data-testid="stage-vision-projection"
      data-visible={String(shouldShow)}
      data-mode={vision.mode}
      data-has-frame={String(hasLoadedFrame)}
      aria-label="舞台实时投影大屏"
    >
      <div className="vp-top-accent" />

      <header className="vp-header">
        <div className="vp-header-left">
          <span
            className={`vp-live-dot ${hasLoadedFrame ? 'is-live' : 'is-standby'}`}
            aria-hidden="true"
          />
          <span className="vp-pill">
            <Monitor size={12} />
            <span>投影大屏</span>
          </span>
          <span className="vp-target-label" title={displayMeta.targetLabel}>
            {displayMeta.targetLabel}
          </span>
        </div>

        <div className="vp-meta-badges">
          {hasResolution && (
            <span className="vp-meta-chip">
              {displayMeta.width}×{displayMeta.height}
            </span>
          )}
          <span className={`vp-meta-chip vp-diff-chip ${diffAlert ? 'is-active-diff' : ''}`}>
            Δ {diffPercent}%
          </span>
        </div>
      </header>

      <div className="vp-viewport-shell">
        <div className="vp-viewport">
          {([0, 1] as const).map((slotIndex) => {
            const url = slotUrls[slotIndex];
            if (!url) return null;
            const isSlotActive = hasLoadedFrame && activeSlot === slotIndex;
            return (
              <img
                key={slotIndex}
                src={url}
                alt={displayMeta.targetLabel}
                draggable={false}
                decoding="async"
                className={`vp-frame-img ${isSlotActive ? 'is-active' : 'is-buffer'}`}
                onLoad={(e) => handleSlotLoad(slotIndex, url, e.currentTarget)}
                onError={() => handleSlotError(slotIndex, url)}
              />
            );
          })}

          {!hasLoadedFrame && (
            <div className="vp-standby-slate" data-testid="stage-vision-standby">
              <div className="vp-standby-grid" aria-hidden="true" />
              <div className="vp-standby-content">
                <div className="vp-standby-icon">
                  <Radio size={24} />
                </div>
                <div className="vp-standby-title">投影通道已就绪 · 等待捕获画面…</div>
                <div className="vp-standby-sub">{displayMeta.targetLabel}</div>
              </div>
            </div>
          )}

          <div className="vp-corner-brackets" aria-hidden="true">
            <span className="vp-bracket vp-bracket-tl" />
            <span className="vp-bracket vp-bracket-tr" />
            <span className="vp-bracket vp-bracket-bl" />
            <span className="vp-bracket vp-bracket-br" />
          </div>

          {displayMeta.observation && (
            <div
              className="vp-observation-bar"
              data-testid="stage-vision-observation"
              aria-live="polite"
            >
              <span className="vp-observation-tag">
                <Eye size={12} />
                <span>AI 视觉观察</span>
              </span>
              <p className="vp-observation-text" key={displayMeta.observation}>
                {displayMeta.observation}
              </p>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
