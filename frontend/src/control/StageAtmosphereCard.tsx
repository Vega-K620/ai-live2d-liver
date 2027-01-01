import React, { useEffect, useState } from 'react';
import { Image, Layers, Palette, RefreshCw, Sparkles, Sun, X } from 'lucide-react';
import {
  LIGHTING_MOOD_LIST,
  PARTICLE_PRESET_LIST,
  SCENE_THEME_LIST,
  type AssetsManifest,
  type LightingMood,
  type LightingState,
  type ParticlePreset,
  type ParticlesState,
  type SceneState,
  type SceneThemeId,
} from '../shared/protocol';

export interface StageAtmosphereCardProps {
  scene: SceneState;
  lighting: LightingState;
  particles: ParticlesState;
  assets: AssetsManifest | null;
  assetsLoading: boolean;
  onRefreshAssets: () => void;
  onSendCommand: (type: string, payload?: Record<string, unknown>) => void;
}

function formatBytes(bytes: number): string {
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function normalizeHexForColorInput(raw: string): string {
  const trimmed = raw.trim();
  if (/^#[0-9a-fA-F]{6}$/.test(trimmed)) return trimmed.toLowerCase();
  if (/^#[0-9a-fA-F]{3}$/.test(trimmed)) {
    const [, r, g, b] = trimmed;
    return `#${r}${r}${g}${g}${b}${b}`.toLowerCase();
  }
  return '#1e293b';
}

export function StageAtmosphereCard({
  scene,
  lighting,
  particles,
  assets,
  assetsLoading,
  onRefreshAssets,
  onSendCommand,
}: StageAtmosphereCardProps): React.ReactElement {
  const [tintHex, setTintHex] = useState<string>(() => normalizeHexForColorInput(lighting.tint_hex));
  const [lightIntensity, setLightIntensity] = useState<number>(lighting.intensity);
  const [particleDensity, setParticleDensity] = useState<number>(particles.density);

  useEffect(() => {
    setTintHex(normalizeHexForColorInput(lighting.tint_hex));
    setLightIntensity(lighting.intensity);
  }, [lighting.tint_hex, lighting.intensity]);

  useEffect(() => {
    setParticleDensity(particles.density);
  }, [particles.density]);

  const backgrounds = assets?.categories.backgrounds ?? [];

  const handleSelectTheme = (themeId: SceneThemeId) => {
    onSendCommand('stage.scene', { theme_id: themeId });
  };

  const handleSelectLocalBg = (assetName: string) => {
    onSendCommand('stage.scene', { asset_name: assetName });
  };

  const handleClearLocalBg = () => {
    onSendCommand('stage.scene', { asset_name: null });
  };

  const handleLightingMood = (mood: LightingMood, defaultHex: string, defaultIntensity: number) => {
    setTintHex(defaultHex);
    setLightIntensity(defaultIntensity);
    onSendCommand('stage.lighting', {
      mood,
      tint_hex: defaultHex,
      intensity: defaultIntensity,
    });
  };

  const handleLightingColor = (nextHex: string) => {
    setTintHex(nextHex);
    onSendCommand('stage.lighting', { tint_hex: nextHex });
  };

  const handleLightingIntensity = (pct: number) => {
    const val = Math.round(pct) / 100;
    setLightIntensity(val);
    onSendCommand('stage.lighting', { intensity: val });
  };

  const handleParticlePreset = (preset: ParticlePreset) => {
    if (preset === 'none') {
      setParticleDensity(0);
      onSendCommand('stage.particles', { preset: 'none', density: 0 });
      return;
    }
    const nextDensity = particleDensity <= 0 ? 0.6 : particleDensity;
    setParticleDensity(nextDensity);
    onSendCommand('stage.particles', { preset, density: nextDensity });
  };

  const handleParticleDensity = (pct: number) => {
    const val = Math.round(pct) / 100;
    setParticleDensity(val);
    onSendCommand('stage.particles', { density: val });
  };

  return (
    <>
      {/* Scene Theme & Local Background Panel */}
      <section className="ctrl-card">
        <div className="ctrl-card-head">
          <h2 className="ctrl-card-title">
            <Layers size={16} />
            <span>舞台场景主题与本地背景</span>
          </h2>
          <div className="ctrl-inline-badges">
            <span className="ctrl-card-meta">
              {scene.asset_name ? `本地：${scene.asset_name}` : `主题：${scene.theme_id}`}
            </span>
            <button
              type="button"
              className="ctrl-btn inline compact"
              disabled={assetsLoading}
              onClick={onRefreshAssets}
            >
              <RefreshCw size={13} className={assetsLoading ? 'ctrl-spin' : undefined} />
              <span>刷新素材</span>
            </button>
          </div>
        </div>

        <div className="ctrl-btn-grid-2">
          {SCENE_THEME_LIST.map((theme) => {
            const isActive = scene.theme_id === theme.theme_id && !scene.asset_name;
            const isBaseTheme = scene.theme_id === theme.theme_id && Boolean(scene.asset_name);
            return (
              <button
                key={theme.theme_id}
                type="button"
                className={`ctrl-btn ${isActive ? 'active' : ''}`}
                onClick={() => handleSelectTheme(theme.theme_id)}
              >
                <span className="ctrl-swatch-row">
                  <span className="ctrl-swatch-dot" style={{ backgroundColor: theme.accent }} />
                  <span className="ctrl-truncate">{theme.label}</span>
                  {isBaseTheme && <span className="ctrl-tag-pill">底图</span>}
                </span>
                <span className="ctrl-btn-sub">{theme.subtitle}</span>
              </button>
            );
          })}
        </div>

        <div className="ctrl-divider-head">
          <span className="ctrl-sublabel-icon">
            <Image size={14} />
            <span>本地背景素材（assets/backgrounds/ · {backgrounds.length} 个）</span>
          </span>
          <button
            type="button"
            className="ctrl-btn inline compact"
            onClick={handleClearLocalBg}
          >
            <X size={13} />
            <span>清除本地背景</span>
          </button>
        </div>

        {backgrounds.length === 0 ? (
          <div className="ctrl-empty-hint">
            当前 <code>assets/backgrounds/</code> 目录暂无图片或视频文件（支持
            PNG / JPG / WebP / GIF / MP4 / WebM）。放入素材后点击右上角「刷新素材」即可即时切换。
          </div>
        ) : (
          <div className="ctrl-btn-grid-2">
            {backgrounds.map((item) => {
              const isSelected = scene.asset_name === item.name;
              return (
                <button
                  key={item.name}
                  type="button"
                  className={`ctrl-btn ${isSelected ? 'active' : ''}`}
                  title={item.name}
                  onClick={() => handleSelectLocalBg(item.name)}
                >
                  <span className="ctrl-truncate">{item.name}</span>
                  <span className="ctrl-btn-sub">
                    {item.ext.replace('.', '').toUpperCase()} · {formatBytes(item.size_bytes)}
                  </span>
                </button>
              );
            })}
          </div>
        )}
      </section>

      {/* Lighting & Particle Effects Panel */}
      <section className="ctrl-card">
        <div className="ctrl-card-head">
          <h2 className="ctrl-card-title">
            <Sun size={16} />
            <span>氛围灯光与粒子特效</span>
          </h2>
          <span className="ctrl-card-meta">
            {lighting.mood} · {particles.preset}
          </span>
        </div>

        {/* Lighting mood presets */}
        <div className="ctrl-subblock">
          <span className="ctrl-sublabel">灯光氛围预设</span>
          <div className="ctrl-btn-grid-3">
            {LIGHTING_MOOD_LIST.map((item) => (
              <button
                key={item.mood}
                type="button"
                className={`ctrl-btn ${lighting.mood === item.mood ? 'active' : ''}`}
                onClick={() => handleLightingMood(item.mood, item.defaultHex, item.defaultIntensity)}
              >
                <span className="ctrl-swatch-row">
                  <span className="ctrl-swatch-dot" style={{ backgroundColor: item.defaultHex }} />
                  <span className="ctrl-truncate">{item.label}</span>
                </span>
                <span className="ctrl-btn-sub">{item.mood}</span>
              </button>
            ))}
          </div>
        </div>

        {/* Color picker & intensity slider */}
        <div className="ctrl-color-control">
          <label className="ctrl-color-picker-wrap">
            <Palette size={14} className="ctrl-icon-shrink" />
            <span>主光染色</span>
            <input
              type="color"
              className="ctrl-color-input"
              value={tintHex}
              onChange={(e) => handleLightingColor(e.target.value)}
            />
            <span className="ctrl-hex-badge">{tintHex.toUpperCase()}</span>
          </label>

          <div className="ctrl-slider-row">
            <span>光照强度</span>
            <input
              type="range"
              min={0}
              max={100}
              step={1}
              value={Math.round(lightIntensity * 100)}
              onChange={(e) => handleLightingIntensity(parseInt(e.target.value, 10))}
            />
            <span className="ctrl-slider-val">{Math.round(lightIntensity * 100)}%</span>
          </div>
        </div>

        {/* Particle preset grid */}
        <div className="ctrl-subblock">
          <span className="ctrl-sublabel-icon">
            <Sparkles size={14} />
            <span>舞台粒子特效（8 种预设）</span>
          </span>
          <div className="ctrl-btn-grid-4">
            {PARTICLE_PRESET_LIST.map((item) => (
              <button
                key={item.preset}
                type="button"
                className={`ctrl-btn ${particles.preset === item.preset ? 'active' : ''}`}
                onClick={() => handleParticlePreset(item.preset)}
              >
                <span className="ctrl-truncate">{item.label}</span>
                <span className="ctrl-btn-sub">{item.hint}</span>
              </button>
            ))}
          </div>
        </div>

        <div className="ctrl-slider-row">
          <span>粒子密度</span>
          <input
            type="range"
            min={0}
            max={100}
            step={1}
            value={Math.round(particleDensity * 100)}
            onChange={(e) => handleParticleDensity(parseInt(e.target.value, 10))}
          />
          <span className="ctrl-slider-val">{Math.round(particleDensity * 100)}%</span>
        </div>
      </section>
    </>
  );
}
