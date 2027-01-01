import React, { useMemo } from 'react';
import type { LightingMood, LightingState } from '../shared/protocol';
import './LightingLayer.css';

export interface LightingLayerProps {
  lighting: LightingState;
  transparent: boolean;
}

interface RgbColor {
  r: number;
  g: number;
  b: number;
}

interface MoodLightingProfile {
  defaultHex: string;
  secondaryRgb: RgbColor;
  rimOrigin: string;
  washCap: number;
  rimCap: number;
  vignetteBase: number;
  vignetteScale: number;
  animated: boolean;
}

const MOOD_PROFILES: Record<LightingMood, MoodLightingProfile> = {
  calm: {
    defaultHex: '#1e293b',
    secondaryRgb: { r: 56, g: 189, b: 248 },
    rimOrigin: '50% 8%',
    washCap: 0.2,
    rimCap: 0.3,
    vignetteBase: 0.24,
    vignetteScale: 0.28,
    animated: false,
  },
  warm: {
    defaultHex: '#f59e0b',
    secondaryRgb: { r: 253, g: 224, b: 71 },
    rimOrigin: '72% 16%',
    washCap: 0.22,
    rimCap: 0.36,
    vignetteBase: 0.18,
    vignetteScale: 0.24,
    animated: true,
  },
  energetic: {
    defaultHex: '#06b6d4',
    secondaryRgb: { r: 129, g: 140, b: 248 },
    rimOrigin: '50% 10%',
    washCap: 0.22,
    rimCap: 0.4,
    vignetteBase: 0.2,
    vignetteScale: 0.26,
    animated: true,
  },
  dramatic: {
    defaultHex: '#7c3aed',
    secondaryRgb: { r: 244, g: 114, b: 182 },
    rimOrigin: '50% 0%',
    washCap: 0.26,
    rimCap: 0.44,
    vignetteBase: 0.36,
    vignetteScale: 0.4,
    animated: false,
  },
  cozy: {
    defaultHex: '#fb7185',
    secondaryRgb: { r: 251, g: 191, b: 36 },
    rimOrigin: '28% 18%',
    washCap: 0.2,
    rimCap: 0.34,
    vignetteBase: 0.2,
    vignetteScale: 0.22,
    animated: false,
  },
  neon: {
    defaultHex: '#ec4899',
    secondaryRgb: { r: 34, g: 211, b: 238 },
    rimOrigin: '50% 12%',
    washCap: 0.24,
    rimCap: 0.46,
    vignetteBase: 0.26,
    vignetteScale: 0.32,
    animated: true,
  },
};

function parseHexToRgb(hex: string, fallbackHex: string): RgbColor {
  const tryParse = (raw: string): RgbColor | null => {
    const clean = raw.trim().replace(/^#/, '');
    if (clean.length === 3 && /^[0-9a-fA-F]{3}$/.test(clean)) {
      return {
        r: parseInt(clean[0] + clean[0], 16),
        g: parseInt(clean[1] + clean[1], 16),
        b: parseInt(clean[2] + clean[2], 16),
      };
    }
    if (clean.length === 6 && /^[0-9a-fA-F]{6}$/.test(clean)) {
      return {
        r: parseInt(clean.slice(0, 2), 16),
        g: parseInt(clean.slice(2, 4), 16),
        b: parseInt(clean.slice(4, 6), 16),
      };
    }
    return null;
  };

  return tryParse(hex) ?? tryParse(fallbackHex) ?? { r: 30, g: 41, b: 59 };
}

export function LightingLayer({ lighting, transparent }: LightingLayerProps): React.ReactElement | null {
  const profile = MOOD_PROFILES[lighting.mood] ?? MOOD_PROFILES.calm;
  const clampedIntensity = Number.isFinite(lighting.intensity)
    ? Math.max(0, Math.min(1, lighting.intensity))
    : 0.35;

  const computed = useMemo(() => {
    const primary = parseHexToRgb(lighting.tint_hex, profile.defaultHex);
    const sec = profile.secondaryRgb;

    const washAlpha = +(clampedIntensity * profile.washCap).toFixed(3);
    const rimPrimaryAlpha = +(clampedIntensity * profile.rimCap).toFixed(3);
    const rimSecondaryAlpha = +(clampedIntensity * profile.rimCap * 0.65).toFixed(3);
    const vignetteAlpha = +(
      Math.min(0.76, profile.vignetteBase + clampedIntensity * profile.vignetteScale)
    ).toFixed(3);

    const washBg = `linear-gradient(180deg, rgba(${primary.r}, ${primary.g}, ${primary.b}, ${washAlpha}) 0%, rgba(${sec.r}, ${sec.g}, ${sec.b}, ${(washAlpha * 0.45).toFixed(3)}) 55%, rgba(${primary.r}, ${primary.g}, ${primary.b}, ${(washAlpha * 0.85).toFixed(3)}) 100%)`;

    const rimBg =
      lighting.mood === 'neon'
        ? `radial-gradient(ellipse 52% 46% at 14% 24%, rgba(${primary.r}, ${primary.g}, ${primary.b}, ${rimPrimaryAlpha}), transparent 66%), radial-gradient(ellipse 52% 46% at 86% 24%, rgba(${sec.r}, ${sec.g}, ${sec.b}, ${rimPrimaryAlpha}), transparent 66%), radial-gradient(ellipse 68% 36% at 50% 4%, rgba(${primary.r}, ${primary.g}, ${primary.b}, ${rimSecondaryAlpha}), transparent 64%)`
        : lighting.mood === 'dramatic'
          ? `radial-gradient(ellipse 46% 52% at 50% 0%, rgba(${primary.r}, ${primary.g}, ${primary.b}, ${rimPrimaryAlpha}), transparent 68%), radial-gradient(ellipse 44% 38% at 50% 100%, rgba(${sec.r}, ${sec.g}, ${sec.b}, ${rimSecondaryAlpha}), transparent 70%)`
          : `radial-gradient(ellipse 66% 48% at ${profile.rimOrigin}, rgba(${primary.r}, ${primary.g}, ${primary.b}, ${rimPrimaryAlpha}), transparent 68%), radial-gradient(ellipse 46% 42% at 82% 84%, rgba(${sec.r}, ${sec.g}, ${sec.b}, ${rimSecondaryAlpha}), transparent 70%)`;

    const vignetteBg = `radial-gradient(ellipse 76% 74% at 50% 48%, transparent 48%, rgba(4, 7, 16, ${(vignetteAlpha * 0.55).toFixed(3)}) 78%, rgba(2, 4, 12, ${vignetteAlpha}) 100%)`;

    return { washBg, rimBg, vignetteBg };
  }, [clampedIntensity, lighting.mood, lighting.tint_hex, profile]);

  // Preserve 100% pure alpha in OBS transparent mode
  if (transparent) {
    return null;
  }

  return (
    <div
      className={`stage-lighting-layer mood-${lighting.mood} ${profile.animated ? 'is-animated' : ''}`}
      data-testid="stage-lighting-layer"
      data-mood={lighting.mood}
      data-tint={lighting.tint_hex}
      data-intensity={clampedIntensity.toFixed(3)}
      aria-hidden="true"
    >
      <div className="lighting-tint-wash" style={{ background: computed.washBg }} />
      <div className="lighting-rim-light" style={{ background: computed.rimBg }} />
      <div className="lighting-vignette" style={{ background: computed.vignetteBg }} />
    </div>
  );
}
