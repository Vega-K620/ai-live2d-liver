import React, { useEffect, useRef, useState } from 'react';
import type { SceneState, SceneThemeId } from '../shared/protocol';
import './SceneLayer.css';

export interface SceneLayerProps {
  scene: SceneState;
  transparent: boolean;
}

interface MediaCandidate {
  url: string;
  kind: 'image' | 'video';
}

function resolveMediaUrl(scene: SceneState): string | null {
  if (scene.asset_url && scene.asset_url.trim()) {
    return scene.asset_url.trim();
  }
  if (scene.asset_name && scene.asset_name.trim() && scene.asset_name.trim().toLowerCase() !== 'none') {
    return `/static/assets/backgrounds/${encodeURIComponent(scene.asset_name.trim())}`;
  }
  return null;
}

function detectMediaKind(url: string): 'image' | 'video' {
  const clean = url.split('?')[0].split('#')[0].toLowerCase();
  if (clean.endsWith('.mp4') || clean.endsWith('.webm')) {
    return 'video';
  }
  return 'image';
}

function ProceduralThemeCanvas({ themeId }: { themeId: SceneThemeId }): React.ReactElement {
  switch (themeId) {
    case 'cozy_study':
      return (
        <div className="scene-theme scene-theme-cozy-study" aria-hidden="true">
          <div className="cozy-lamp-bloom" />
          <div className="cozy-lamp-core" />
          <div className="cozy-bokeh-orb cozy-bokeh-1" />
          <div className="cozy-bokeh-orb cozy-bokeh-2" />
          <div className="cozy-bokeh-orb cozy-bokeh-3" />
          <div className="cozy-bokeh-orb cozy-bokeh-4" />
          <svg
            className="scene-svg-art cozy-room-svg"
            viewBox="0 0 1920 1080"
            preserveAspectRatio="xMidYMid slice"
          >
            <defs>
              <linearGradient id="cozyWindowGlow" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#1e293b" stopOpacity="0.65" />
                <stop offset="55%" stopColor="#312e81" stopOpacity="0.45" />
                <stop offset="100%" stopColor="#78350f" stopOpacity="0.35" />
              </linearGradient>
              <linearGradient id="cozyWoodDesk" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#3b1f0e" stopOpacity="0.88" />
                <stop offset="100%" stopColor="#1c0d06" stopOpacity="0.96" />
              </linearGradient>
            </defs>
            {/* Left bookshelf silhouette */}
            <g opacity="0.42" fill="#1b0e08">
              <rect x="42" y="120" width="320" height="720" rx="8" />
              <rect x="64" y="160" width="276" height="12" fill="#3a2010" />
              <rect x="64" y="310" width="276" height="12" fill="#3a2010" />
              <rect x="64" y="460" width="276" height="12" fill="#3a2010" />
              <rect x="64" y="610" width="276" height="12" fill="#3a2010" />
              <rect x="78" y="210" width="28" height="100" rx="3" fill="#452414" />
              <rect x="112" y="232" width="22" height="78" rx="3" fill="#5b2c15" />
              <rect x="142" y="198" width="32" height="112" rx="3" fill="#372018" />
              <rect x="182" y="220" width="26" height="90" rx="3" fill="#6b3416" />
              <rect x="228" y="205" width="36" height="105" rx="3" fill="#422114" />
              <rect x="82" y="355" width="30" height="105" rx="3" fill="#512714" />
              <rect x="120" y="370" width="24" height="90" rx="3" fill="#3e2014" />
              <rect x="152" y="346" width="34" height="114" rx="3" fill="#643118" />
              <rect x="206" y="366" width="28" height="94" rx="3" fill="#492416" />
            </g>
            {/* Right arched evening window */}
            <g opacity="0.55">
              <path
                d="M1420 690 V310 C1420 190 1510 110 1630 110 C1750 110 1840 190 1840 310 V690 Z"
                fill="url(#cozyWindowGlow)"
                stroke="#4a2813"
                strokeWidth="12"
              />
              <line x1="1630" y1="114" x2="1630" y2="690" stroke="#4a2813" strokeWidth="8" />
              <line x1="1420" y1="360" x2="1840" y2="360" stroke="#4a2813" strokeWidth="8" />
              <line x1="1420" y1="525" x2="1840" y2="525" stroke="#4a2813" strokeWidth="8" />
              <circle cx="1715" cy="230" r="36" fill="#fef3c7" opacity="0.34" />
            </g>
            {/* Warm wood desk surface */}
            <rect x="0" y="855" width="1920" height="225" fill="url(#cozyWoodDesk)" />
            <line x1="0" y1="855" x2="1920" y2="855" stroke="#f59e0b" strokeOpacity="0.24" strokeWidth="2" />
          </svg>
        </div>
      );

    case 'starry_observatory':
      return (
        <div className="scene-theme scene-theme-starry-observatory" aria-hidden="true">
          <div className="observatory-stars-far" />
          <div className="observatory-stars-near" />
          <div className="observatory-aurora observatory-aurora-1" />
          <div className="observatory-aurora observatory-aurora-2" />
          <div className="observatory-aurora observatory-aurora-3" />
          <svg
            className="scene-svg-art observatory-dome-svg"
            viewBox="0 0 1920 1080"
            preserveAspectRatio="xMidYMid slice"
          >
            <defs>
              <linearGradient id="domeRim" x1="0" y1="0" x2="1" y2="0">
                <stop offset="0%" stopColor="#6366f1" stopOpacity="0.4" />
                <stop offset="50%" stopColor="#a78bfa" stopOpacity="0.7" />
                <stop offset="100%" stopColor="#38bdf8" stopOpacity="0.4" />
              </linearGradient>
            </defs>
            {/* Outer dome frame silhouette leaving center wide open */}
            <path
              d="M0 0 H1920 V1080 H1770 C1720 620 1440 200 960 150 C480 200 200 620 150 1080 H0 Z"
              fill="#040713"
              fillOpacity="0.62"
            />
            <path
              d="M150 1080 C200 620 480 200 960 150 C1440 200 1720 620 1770 1080"
              fill="none"
              stroke="url(#domeRim)"
              strokeWidth="3"
              strokeOpacity="0.5"
            />
            {/* Celestial latitude arcs */}
            <ellipse
              cx="960"
              cy="520"
              rx="660"
              ry="320"
              fill="none"
              stroke="#a78bfa"
              strokeOpacity="0.12"
              strokeDasharray="6 14"
              strokeWidth="1.5"
            />
            <ellipse
              cx="960"
              cy="520"
              rx="480"
              ry="230"
              fill="none"
              stroke="#38bdf8"
              strokeOpacity="0.14"
              strokeDasharray="4 10"
              strokeWidth="1.5"
            />
          </svg>
        </div>
      );

    case 'neon_stage':
      return (
        <div className="scene-theme scene-theme-neon-stage" aria-hidden="true">
          <div className="neon-beam neon-beam-left" />
          <div className="neon-beam neon-beam-right" />
          <div className="neon-horizon-glow" />
          <div className="neon-pulse-ring neon-pulse-ring-1" />
          <div className="neon-pulse-ring neon-pulse-ring-2" />
          <div className="neon-pulse-ring neon-pulse-ring-3" />
          <div className="neon-floor-perspective">
            <div className="neon-floor-grid" />
          </div>
          <div className="neon-equalizer-glow" />
        </div>
      );

    case 'cyber_lab':
    default:
      return (
        <div className="scene-theme scene-theme-cyber-lab" aria-hidden="true">
          <div className="cyber-horizon-glow" />
          <div className="cyber-horizon-line" />
          <div className="cyber-floor-perspective">
            <div className="cyber-floor-grid" />
          </div>
          <svg
            className="scene-svg-art cyber-telemetry-svg"
            viewBox="0 0 1920 1080"
            preserveAspectRatio="xMidYMid slice"
          >
            {/* Concentric holographic rings behind avatar */}
            <g className="cyber-ring-slow" style={{ transformOrigin: '960px 460px' }}>
              <circle
                cx="960"
                cy="460"
                r="340"
                fill="none"
                stroke="#38bdf8"
                strokeOpacity="0.16"
                strokeWidth="1.5"
                strokeDasharray="24 14 6 14"
              />
            </g>
            <g className="cyber-ring-reverse" style={{ transformOrigin: '960px 460px' }}>
              <circle
                cx="960"
                cy="460"
                r="265"
                fill="none"
                stroke="#818cf8"
                strokeOpacity="0.2"
                strokeWidth="1.5"
                strokeDasharray="80 30 12 30"
              />
            </g>
            {/* Circuit traces left & right */}
            <g stroke="#38bdf8" strokeOpacity="0.22" strokeWidth="1.5" fill="none">
              <path d="M60 220 H240 L290 270 H410" />
              <path d="M90 310 H210 L250 350 H350" />
              <path d="M1860 240 H1670 L1620 290 H1500" />
              <path d="M1820 350 H1690 L1640 400 H1540" />
              <circle cx="410" cy="270" r="4" fill="#38bdf8" fillOpacity="0.65" />
              <circle cx="350" cy="350" r="3.5" fill="#818cf8" fillOpacity="0.65" />
              <circle cx="1500" cy="290" r="4" fill="#38bdf8" fillOpacity="0.65" />
              <circle cx="1540" cy="400" r="3.5" fill="#22d3ee" fillOpacity="0.65" />
            </g>
          </svg>
          <div className="cyber-scanlines" />
        </div>
      );
  }
}

export function SceneLayer({ scene, transparent }: SceneLayerProps): React.ReactElement | null {
  const [activeTheme, setActiveTheme] = useState<SceneThemeId>(scene.theme_id);
  const [exitingTheme, setExitingTheme] = useState<SceneThemeId | null>(null);

  const mediaUrl = resolveMediaUrl(scene);
  const activeCandidate: MediaCandidate | null = mediaUrl
    ? { url: mediaUrl, kind: detectMediaKind(mediaUrl) }
    : null;

  const [loadedUrl, setLoadedUrl] = useState<string | null>(null);
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const [prevMedia, setPrevMedia] = useState<MediaCandidate | null>(null);

  const lastGoodMediaRef = useRef<MediaCandidate | null>(null);
  const themeTimerRef = useRef<number | null>(null);
  const mediaTimerRef = useRef<number | null>(null);

  // Crossfade between procedural themes
  useEffect(() => {
    if (scene.theme_id === activeTheme) return;
    setExitingTheme(activeTheme);
    setActiveTheme(scene.theme_id);

    if (themeTimerRef.current !== null) {
      window.clearTimeout(themeTimerRef.current);
    }
    themeTimerRef.current = window.setTimeout(() => {
      setExitingTheme(null);
      themeTimerRef.current = null;
    }, 700);
  }, [scene.theme_id, activeTheme]);

  // Crossfade between local media assets when mediaUrl changes
  useEffect(() => {
    const prevGood = lastGoodMediaRef.current;

    if (prevGood && prevGood.url !== mediaUrl) {
      setPrevMedia(prevGood);
      if (mediaTimerRef.current !== null) {
        window.clearTimeout(mediaTimerRef.current);
      }
      mediaTimerRef.current = window.setTimeout(() => {
        setPrevMedia(null);
        mediaTimerRef.current = null;
      }, 700);
    }

    setLoadedUrl((cur) => (cur === mediaUrl ? cur : null));
    setFailedUrl((cur) => (cur === mediaUrl ? cur : null));
    if (!mediaUrl) {
      lastGoodMediaRef.current = null;
    }
  }, [mediaUrl]);

  useEffect(() => {
    return () => {
      if (themeTimerRef.current !== null) window.clearTimeout(themeTimerRef.current);
      if (mediaTimerRef.current !== null) window.clearTimeout(mediaTimerRef.current);
    };
  }, []);

  // Strict OBS transparent overlay guarantee: render nothing at all when transparent === true
  if (transparent) {
    return null;
  }

  const isMediaFailed = Boolean(activeCandidate && failedUrl === activeCandidate.url);
  const isMediaLoaded = Boolean(activeCandidate && loadedUrl === activeCandidate.url && !isMediaFailed);

  const handleMediaReady = (candidate: MediaCandidate) => {
    setLoadedUrl(candidate.url);
    setFailedUrl((cur) => (cur === candidate.url ? null : cur));
    lastGoodMediaRef.current = candidate;
  };

  const handleMediaError = (candidate: MediaCandidate) => {
    setFailedUrl(candidate.url);
    setLoadedUrl((cur) => (cur === candidate.url ? null : cur));
    if (lastGoodMediaRef.current?.url === candidate.url) {
      lastGoodMediaRef.current = null;
    }
  };

  return (
    <div
      className="stage-scene-layer"
      data-testid="stage-scene-layer"
      data-theme={activeTheme}
      data-media-active={isMediaLoaded ? activeCandidate?.url ?? '' : ''}
      data-media-fallback={isMediaFailed ? 'true' : 'false'}
    >
      {/* Outgoing procedural theme during crossfade */}
      {exitingTheme && (
        <div className="scene-layer-slot is-exiting" key={`exit-${exitingTheme}`}>
          <ProceduralThemeCanvas themeId={exitingTheme} />
        </div>
      )}

      {/* Active procedural theme (always serves as base + instant fallback if local media fails) */}
      <div className="scene-layer-slot is-entering" key={`active-${activeTheme}`}>
        <ProceduralThemeCanvas themeId={activeTheme} />
      </div>

      {/* Outgoing local media during crossfade */}
      {prevMedia && prevMedia.url !== activeCandidate?.url && (
        <div className="scene-media-slot is-exiting" key={`prev-media-${prevMedia.url}`}>
          {prevMedia.kind === 'video' ? (
            <video
              className="scene-media-el"
              src={prevMedia.url}
              muted
              loop
              autoPlay
              playsInline
            />
          ) : (
            <img className="scene-media-el" src={prevMedia.url} alt="" />
          )}
        </div>
      )}

      {/* Active local image/video background */}
      {activeCandidate && !isMediaFailed && (
        <div
          className={`scene-media-slot ${isMediaLoaded ? 'is-loaded' : ''}`}
          key={`media-${activeCandidate.url}`}
        >
          {activeCandidate.kind === 'video' ? (
            <video
              className="scene-media-el"
              src={activeCandidate.url}
              muted
              loop
              autoPlay
              playsInline
              preload="auto"
              onLoadedData={(e) => {
                handleMediaReady(activeCandidate);
                void e.currentTarget.play().catch(() => {});
              }}
              onError={() => handleMediaError(activeCandidate)}
            />
          ) : (
            <img
              className="scene-media-el"
              src={activeCandidate.url}
              alt=""
              onLoad={() => handleMediaReady(activeCandidate)}
              onError={() => handleMediaError(activeCandidate)}
            />
          )}
        </div>
      )}
    </div>
  );
}
