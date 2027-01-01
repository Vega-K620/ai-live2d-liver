import React, { useEffect, useState } from 'react';
import { Music, RefreshCw, Volume2, VolumeX, Zap } from 'lucide-react';
import {
  BUILTIN_BGM_LIST,
  BUILTIN_SFX_LIST,
  type AssetsManifest,
  type BgmState,
  type SfxPayload,
} from '../shared/protocol';

export interface AudioMixerCardProps {
  bgm: BgmState;
  lastSfx: SfxPayload | null;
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

export function AudioMixerCard({
  bgm,
  lastSfx,
  assets,
  assetsLoading,
  onRefreshAssets,
  onSendCommand,
}: AudioMixerCardProps): React.ReactElement {
  const [bgmVolume, setBgmVolume] = useState<number>(bgm.volume);
  const [sfxVolume, setSfxVolume] = useState<number>(0.8);

  useEffect(() => {
    setBgmVolume(bgm.volume);
  }, [bgm.volume]);

  const playableBuiltinBgm = BUILTIN_BGM_LIST.filter((item) => item.track_name !== 'none');
  const localBgmList = assets?.categories.bgm ?? [];
  const localSfxList = assets?.categories.sfx ?? [];

  const handleSelectBgm = (trackName: string) => {
    onSendCommand('stage.bgm', { track_name: trackName, volume: bgmVolume });
  };

  const handleStopBgm = () => {
    onSendCommand('stage.bgm', { track_name: 'none' });
  };

  const handleBgmVolumeChange = (pct: number) => {
    const val = Math.round(pct) / 100;
    setBgmVolume(val);
    onSendCommand('stage.bgm', { volume: val });
  };

  const handleTriggerSfx = (sfxName: string) => {
    onSendCommand('stage.sfx', { sfx_name: sfxName, volume: sfxVolume });
  };

  const isBgmStopped = !bgm.track_name || bgm.track_name === 'none';

  return (
    <section className="ctrl-card">
      <div className="ctrl-card-head">
        <h2 className="ctrl-card-title">
          <Music size={16} />
          <span>BGM 与 SFX 独立混音台</span>
        </h2>
        <div className="ctrl-inline-badges">
          <span className="ctrl-card-meta">
            {isBgmStopped ? 'BGM 已静音' : `播放：${bgm.track_name}`}
          </span>
          <button
            type="button"
            className="ctrl-btn inline compact"
            disabled={assetsLoading}
            onClick={onRefreshAssets}
          >
            <RefreshCw size={13} className={assetsLoading ? 'ctrl-spin' : undefined} />
            <span>刷新</span>
          </button>
        </div>
      </div>

      {/* BGM track selector */}
      <div className="ctrl-subblock">
        <div className="ctrl-divider-head">
          <span className="ctrl-sublabel">背景音乐轨道（说话时舞台自动 Ducking 避让）</span>
          <button
            type="button"
            className={`ctrl-btn inline compact ${isBgmStopped ? 'active' : 'danger'}`}
            onClick={handleStopBgm}
          >
            <VolumeX size={13} className="ctrl-icon-shrink" />
            <span>停止 BGM</span>
          </button>
        </div>

        <div className="ctrl-btn-grid-2">
          {playableBuiltinBgm.map((track) => (
            <button
              key={track.track_name}
              type="button"
              className={`ctrl-btn ${bgm.track_name === track.track_name ? 'active' : ''}`}
              onClick={() => handleSelectBgm(track.track_name)}
            >
              <span className="ctrl-truncate">{track.label}</span>
              <span className="ctrl-btn-sub">{track.hint}</span>
            </button>
          ))}

          {localBgmList.map((item) => (
            <button
              key={item.name}
              type="button"
              className={`ctrl-btn ${bgm.track_name === item.name ? 'active' : ''}`}
              title={item.name}
              onClick={() => handleSelectBgm(item.name)}
            >
              <span className="ctrl-truncate">本地 · {item.stem}</span>
              <span className="ctrl-btn-sub">
                {item.ext.replace('.', '').toUpperCase()} · {formatBytes(item.size_bytes)}
              </span>
            </button>
          ))}
        </div>

        {localBgmList.length === 0 && (
          <div className="ctrl-empty-hint compact">
            将本地音频放入 <code>assets/bgm/</code> 后刷新即可在此点播。
          </div>
        )}
      </div>

      <div className="ctrl-slider-row">
        <span>BGM 音量</span>
        <input
          type="range"
          min={0}
          max={100}
          step={1}
          value={Math.round(bgmVolume * 100)}
          onChange={(e) => handleBgmVolumeChange(parseInt(e.target.value, 10))}
        />
        <span className="ctrl-slider-val">{Math.round(bgmVolume * 100)}%</span>
      </div>

      {/* SFX triggers */}
      <div className="ctrl-subblock">
        <div className="ctrl-divider-head">
          <span className="ctrl-sublabel-icon">
            <Volume2 size={14} />
            <span>即时音效 SFX（多音轨叠加）</span>
          </span>
          <span className="ctrl-card-meta">
            {lastSfx ? `最近：${lastSfx.sfx_name}` : '点击即播'}
          </span>
        </div>

        <div className="ctrl-btn-wrap">
          {BUILTIN_SFX_LIST.map((sfx) => (
            <button
              key={sfx.sfx_name}
              type="button"
              className="ctrl-btn inline compact"
              onClick={() => handleTriggerSfx(sfx.sfx_name)}
            >
              <Zap size={13} className="ctrl-icon-shrink" />
              <span>{sfx.label}</span>
            </button>
          ))}

          {localSfxList.map((item) => (
            <button
              key={item.name}
              type="button"
              className="ctrl-btn inline compact"
              title={item.name}
              onClick={() => handleTriggerSfx(item.name)}
            >
              <Zap size={13} className="ctrl-icon-shrink" />
              <span className="ctrl-truncate">{item.stem}</span>
            </button>
          ))}
        </div>

        {localSfxList.length === 0 && (
          <div className="ctrl-empty-hint compact">
            将本地音效放入 <code>assets/sfx/</code> 后刷新即可触发。
          </div>
        )}
      </div>

      <div className="ctrl-slider-row">
        <span>SFX 音量</span>
        <input
          type="range"
          min={0}
          max={100}
          step={1}
          value={Math.round(sfxVolume * 100)}
          onChange={(e) => setSfxVolume(parseInt(e.target.value, 10) / 100)}
        />
        <span className="ctrl-slider-val">{Math.round(sfxVolume * 100)}%</span>
      </div>
    </section>
  );
}
