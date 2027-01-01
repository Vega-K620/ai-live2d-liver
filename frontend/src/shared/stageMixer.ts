import type { BgmState, SfxPayload } from './protocol';

export const DEFAULT_BGM_FADE_MS = 600;
export const DEFAULT_DUCK_RATIO = 0.28;
const DUCK_ATTACK_MS = 160;
const DUCK_RELEASE_MS = 450;
const VOLUME_RAMP_MS = 180;
const EMERGENCY_MUTE_FADE_MS = 380;

export interface StageMixerState {
  bgmTrack: string;
  bgmUrl: string | null;
  bgmVolume: number;
  bgmPlaying: boolean;
  speaking: boolean;
  duckRatio: number;
  duckGain: number;
  effectiveBgmGain: number;
  muted: boolean;
  activeSfxCount: number;
  lastSfxName: string | null;
  unlocked: boolean;
  autoplayBlocked: boolean;
}

export interface StageMixerOptions {
  duckRatio?: number;
  fadeMs?: number;
  onAutoplayBlocked?: () => void;
  onError?: (reason: string) => void;
  createAudioContext?: () => AudioContext | null;
  fetchImpl?: typeof fetch;
}

export interface SfxTriggerInput {
  sfx_name: string;
  sfx_url?: string | null;
  volume?: number;
}

interface ActiveBgmHandle {
  trackName: string;
  trackUrl: string | null;
  fadeOutAndStop: (fadeMs: number) => void;
  stopImmediate: () => void;
}

interface ActiveSfxVoice {
  stop: () => void;
}

export function clampUnit(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(1, value));
}

export function computeDuckGain(speaking: boolean, duckRatio = DEFAULT_DUCK_RATIO): number {
  return speaking ? clampUnit(duckRatio) : 1.0;
}

export function computeEffectiveBgmGain(
  volume: number,
  speaking: boolean,
  active: boolean,
  muted = false,
  duckRatio = DEFAULT_DUCK_RATIO,
): number {
  if (!active || muted) return 0;
  const gain = clampUnit(volume) * computeDuckGain(speaking, duckRatio);
  return Math.round(gain * 10000) / 10000;
}

function rampAudioParam(
  param: AudioParam,
  targetValue: number,
  durationMs: number,
  nowSec: number,
): void {
  const durSec = Math.max(0.01, durationMs / 1000);
  try {
    param.cancelScheduledValues(nowSec);
    param.setValueAtTime(param.value, nowSec);
    param.linearRampToValueAtTime(targetValue, nowSec + durSec);
  } catch {
    param.value = targetValue;
  }
}

function resolveDefaultAudioContext(): AudioContext | null {
  if (typeof window === 'undefined') return null;
  const win = window as unknown as {
    AudioContext?: typeof AudioContext;
    webkitAudioContext?: typeof AudioContext;
  };
  const Ctx = win.AudioContext || win.webkitAudioContext;
  if (!Ctx) return null;
  return new Ctx();
}

function normalizeBgmTrackName(raw: string | undefined): string {
  const trimmed = (raw ?? 'none').trim();
  if (!trimmed || trimmed.toLowerCase() === 'none') return 'none';
  return trimmed;
}

function resolveBgmUrl(trackName: string, explicitUrl?: string | null): string | null {
  if (trackName === 'none' || trackName.startsWith('builtin:')) return null;
  if (explicitUrl && explicitUrl.trim()) return explicitUrl.trim();
  return `/static/assets/bgm/${encodeURIComponent(trackName)}`;
}

function resolveSfxUrl(sfxName: string, explicitUrl?: string | null): string | null {
  if (!sfxName || sfxName.startsWith('builtin:')) return null;
  if (explicitUrl && explicitUrl.trim()) return explicitUrl.trim();
  return `/static/assets/sfx/${encodeURIComponent(sfxName)}`;
}

function midiToHz(midi: number): number {
  return 440 * Math.pow(2, (midi - 69) / 12);
}

/**
 * Decoupled Web Audio BGM & SFX mixer for `/stage`.
 * Uses its own dedicated AudioContext so it NEVER contaminates StageAudioPlayer's
 * speech AnalyserNode lip-sync tap.
 */
export class StageAudioMixer {
  private readonly duckRatio: number;
  private readonly fadeMs: number;
  private readonly onAutoplayBlocked?: () => void;
  private readonly onError?: (reason: string) => void;
  private readonly createAudioContext: () => AudioContext | null;
  private readonly fetchImpl: typeof fetch | null;

  private audioCtx: AudioContext | null = null;
  private bgmVolumeGain: GainNode | null = null;
  private bgmDuckGain: GainNode | null = null;
  private sfxMasterGain: GainNode | null = null;

  private bgmTrack = 'none';
  private bgmUrl: string | null = null;
  private bgmVolume = 0.35;
  private bgmPlaying = false;
  private speaking = false;
  private muted = false;
  private autoplayBlocked = false;
  private lastSfxName: string | null = null;
  private disposed = false;

  private bgmGeneration = 0;
  private activeBgm: ActiveBgmHandle | null = null;
  private fadingBgmHandles: Set<ActiveBgmHandle> = new Set();
  private activeSfxVoices: Set<ActiveSfxVoice> = new Set();
  private bufferCache: Map<string, AudioBuffer> = new Map();

  constructor(options: StageMixerOptions = {}) {
    this.duckRatio = clampUnit(options.duckRatio ?? DEFAULT_DUCK_RATIO);
    this.fadeMs = Math.max(50, options.fadeMs ?? DEFAULT_BGM_FADE_MS);
    this.onAutoplayBlocked = options.onAutoplayBlocked;
    this.onError = options.onError;
    this.createAudioContext = options.createAudioContext ?? resolveDefaultAudioContext;
    this.fetchImpl = options.fetchImpl ?? (typeof fetch !== 'undefined' ? fetch.bind(globalThis) : null);
  }

  public ensureContext(): AudioContext | null {
    if (this.disposed) return null;
    if (!this.audioCtx) {
      let ctx: AudioContext | null = null;
      try {
        ctx = this.createAudioContext();
      } catch (err) {
        this.reportError(`AudioContext init failed: ${err instanceof Error ? err.message : String(err)}`);
        return null;
      }
      if (!ctx) return null;

      this.audioCtx = ctx;
      this.bgmVolumeGain = ctx.createGain();
      this.bgmVolumeGain.gain.value = this.bgmVolume;

      this.bgmDuckGain = ctx.createGain();
      this.bgmDuckGain.gain.value = computeDuckGain(this.speaking, this.duckRatio);

      this.sfxMasterGain = ctx.createGain();
      this.sfxMasterGain.gain.value = 1.0;

      this.bgmVolumeGain.connect(this.bgmDuckGain);
      this.bgmDuckGain.connect(ctx.destination);
      this.sfxMasterGain.connect(ctx.destination);
    }
    return this.audioCtx;
  }

  public async unlock(): Promise<boolean> {
    if (this.disposed) return false;
    const ctx = this.ensureContext();
    if (!ctx) return false;

    if (ctx.state === 'suspended') {
      try {
        await ctx.resume();
      } catch {
        return false;
      }
    }

    const isRunning = ctx.state === 'running';
    if (isRunning) {
      this.autoplayBlocked = false;
      // Resume pending BGM if a track was requested while suspended
      if (this.bgmTrack !== 'none' && !this.muted && !this.activeBgm) {
        await this.startBgmTrack(this.bgmTrack, this.bgmUrl, this.bgmGeneration);
      }
    }
    return isRunning;
  }

  public async applyBgm(state: Partial<BgmState>): Promise<void> {
    if (this.disposed) return;

    const nextVolume = state.volume !== undefined ? clampUnit(state.volume) : this.bgmVolume;
    const hasTrackUpdate = state.track_name !== undefined;
    const nextTrack = hasTrackUpdate ? normalizeBgmTrackName(state.track_name) : this.bgmTrack;
    const nextUrl = hasTrackUpdate
      ? resolveBgmUrl(nextTrack, state.track_url)
      : state.track_url !== undefined
        ? resolveBgmUrl(nextTrack, state.track_url)
        : this.bgmUrl;

    this.bgmVolume = nextVolume;

    if (nextTrack === 'none') {
      this.bgmGeneration += 1;
      this.bgmTrack = 'none';
      this.bgmUrl = null;
      this.muted = false;
      this.fadeOutActiveBgm(this.fadeMs);
      this.bgmPlaying = false;
      return;
    }

    const sameTrackPlaying =
      !this.muted &&
      this.activeBgm !== null &&
      this.activeBgm.trackName === nextTrack &&
      this.activeBgm.trackUrl === nextUrl;

    this.bgmTrack = nextTrack;
    this.bgmUrl = nextUrl;

    if (sameTrackPlaying) {
      this.rampBgmVolume(this.bgmVolume, VOLUME_RAMP_MS);
      return;
    }

    // Explicit new BGM selection or unmute resumes playback cleanly
    this.muted = false;
    this.bgmGeneration += 1;
    const gen = this.bgmGeneration;

    this.rampBgmVolume(this.bgmVolume, VOLUME_RAMP_MS);
    await this.startBgmTrack(nextTrack, nextUrl, gen);
  }

  public setBgmVolume(volume: number): void {
    this.bgmVolume = clampUnit(volume);
    if (!this.muted) {
      this.rampBgmVolume(this.bgmVolume, VOLUME_RAMP_MS);
    }
  }

  public setSpeaking(speaking: boolean): void {
    const next = Boolean(speaking);
    if (this.speaking === next) return;
    this.speaking = next;

    if (this.audioCtx && this.bgmDuckGain) {
      const target = computeDuckGain(this.speaking, this.duckRatio);
      const rampMs = this.speaking ? DUCK_ATTACK_MS : DUCK_RELEASE_MS;
      rampAudioParam(this.bgmDuckGain.gain, target, rampMs, this.audioCtx.currentTime);
    }
  }

  public async playSfx(payload: SfxPayload | SfxTriggerInput): Promise<void> {
    if (this.disposed) return;
    const sfxName = (payload.sfx_name ?? '').trim();
    if (!sfxName) return;

    const volume = clampUnit(payload.volume ?? 0.8);
    this.lastSfxName = sfxName;

    const ctx = this.ensureContext();
    if (!ctx || !this.sfxMasterGain) return;

    const ready = await this.tryResumeContext(ctx);
    if (!ready || this.disposed) return;

    if (sfxName.startsWith('builtin:')) {
      this.playBuiltinSfx(ctx, sfxName, volume);
      return;
    }

    const url = resolveSfxUrl(sfxName, payload.sfx_url);
    if (!url) return;

    const buffer = await this.loadAudioBuffer(ctx, url);
    if (!buffer || this.disposed) return;

    const shotGain = ctx.createGain();
    shotGain.gain.value = volume;
    shotGain.connect(this.sfxMasterGain);

    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(shotGain);

    let cleaned = false;
    const cleanup = () => {
      if (cleaned) return;
      cleaned = true;
      this.activeSfxVoices.delete(voice);
      try {
        source.onended = null;
        source.disconnect();
      } catch {
        // Ignore already disconnected
      }
      try {
        shotGain.disconnect();
      } catch {
        // Ignore already disconnected
      }
    };

    const voice: ActiveSfxVoice = {
      stop: () => {
        try {
          source.stop();
        } catch {
          // Already stopped
        }
        cleanup();
      },
    };

    this.activeSfxVoices.add(voice);
    source.onended = cleanup;
    source.start(0);
  }

  public handleInterrupt(reason = 'speech.interrupt'): void {
    // 1. Immediately stop all active SFX one-shots
    for (const voice of Array.from(this.activeSfxVoices)) {
      voice.stop();
    }
    this.activeSfxVoices.clear();

    // 2. Reset speaking ducking state back to normal BGM level
    this.setSpeaking(false);

    // 3. Emergency mute smoothly fades out & mutes BGM as well
    if (reason === 'control.emergency_mute') {
      this.bgmGeneration += 1;
      this.muted = true;
      this.bgmPlaying = false;
      this.fadeOutActiveBgm(EMERGENCY_MUTE_FADE_MS);
    }
  }

  public getState(): StageMixerState {
    const active = this.bgmTrack !== 'none';
    const duckGain = computeDuckGain(this.speaking, this.duckRatio);
    return {
      bgmTrack: this.bgmTrack,
      bgmUrl: this.bgmUrl,
      bgmVolume: this.bgmVolume,
      bgmPlaying: this.bgmPlaying,
      speaking: this.speaking,
      duckRatio: this.duckRatio,
      duckGain,
      effectiveBgmGain: computeEffectiveBgmGain(
        this.bgmVolume,
        this.speaking,
        active,
        this.muted,
        this.duckRatio,
      ),
      muted: this.muted,
      activeSfxCount: this.activeSfxVoices.size,
      lastSfxName: this.lastSfxName,
      unlocked: this.audioCtx !== null && this.audioCtx.state === 'running',
      autoplayBlocked: this.autoplayBlocked,
    };
  }

  public dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.bgmGeneration += 1;

    for (const voice of Array.from(this.activeSfxVoices)) {
      voice.stop();
    }
    this.activeSfxVoices.clear();

    if (this.activeBgm) {
      this.activeBgm.stopImmediate();
      this.activeBgm = null;
    }
    for (const handle of Array.from(this.fadingBgmHandles)) {
      handle.stopImmediate();
    }
    this.fadingBgmHandles.clear();
    this.bufferCache.clear();

    this.bgmPlaying = false;
    this.speaking = false;

    if (this.audioCtx) {
      try {
        void this.audioCtx.close();
      } catch {
        // Ignore close failures in test stubs
      }
      this.audioCtx = null;
      this.bgmVolumeGain = null;
      this.bgmDuckGain = null;
      this.sfxMasterGain = null;
    }
  }

  private rampBgmVolume(volume: number, durationMs: number): void {
    if (!this.audioCtx || !this.bgmVolumeGain) return;
    rampAudioParam(this.bgmVolumeGain.gain, volume, durationMs, this.audioCtx.currentTime);
  }

  private async tryResumeContext(ctx: AudioContext): Promise<boolean> {
    if (ctx.state === 'suspended') {
      try {
        await ctx.resume();
      } catch {
        // Handled by state check below
      }
    }
    if (ctx.state !== 'running') {
      this.autoplayBlocked = true;
      this.onAutoplayBlocked?.();
      return false;
    }
    this.autoplayBlocked = false;
    return true;
  }

  private fadeOutActiveBgm(fadeMs: number): void {
    if (!this.activeBgm) return;
    const outgoing = this.activeBgm;
    this.activeBgm = null;
    this.fadingBgmHandles.add(outgoing);
    outgoing.fadeOutAndStop(fadeMs);
  }

  private async startBgmTrack(
    trackName: string,
    trackUrl: string | null,
    generation: number,
  ): Promise<void> {
    const ctx = this.ensureContext();
    if (!ctx || !this.bgmVolumeGain) {
      // No AudioContext available in environment (e.g. headless Node unit tests without mock)
      return;
    }

    const ready = await this.tryResumeContext(ctx);
    if (!ready || this.disposed || generation !== this.bgmGeneration) {
      return;
    }

    if (trackName.startsWith('builtin:')) {
      const handle = this.createBuiltinBgmHandle(ctx, trackName);
      if (this.disposed || generation !== this.bgmGeneration) {
        handle.stopImmediate();
        return;
      }
      this.fadeOutActiveBgm(this.fadeMs);
      this.activeBgm = handle;
      this.bgmPlaying = true;
      return;
    }

    if (!trackUrl) return;
    const buffer = await this.loadAudioBuffer(ctx, trackUrl);
    if (this.disposed || generation !== this.bgmGeneration) {
      return;
    }
    if (!buffer) {
      this.fadeOutActiveBgm(this.fadeMs);
      this.bgmPlaying = false;
      return;
    }

    const handle = this.createUrlBgmHandle(ctx, trackName, trackUrl, buffer);
    this.fadeOutActiveBgm(this.fadeMs);
    this.activeBgm = handle;
    this.bgmPlaying = true;
  }

  private createUrlBgmHandle(
    ctx: AudioContext,
    trackName: string,
    trackUrl: string,
    buffer: AudioBuffer,
  ): ActiveBgmHandle {
    const trackGain = ctx.createGain();
    trackGain.gain.value = 0.0001;
    trackGain.connect(this.bgmVolumeGain!);

    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.loop = true;
    source.connect(trackGain);
    source.start(0);

    rampAudioParam(trackGain.gain, 1.0, this.fadeMs, ctx.currentTime);

    let stopTimer: ReturnType<typeof setTimeout> | null = null;
    let stopped = false;

    const handle: ActiveBgmHandle = {
      trackName,
      trackUrl,
      stopImmediate: () => {
        if (stopped) return;
        stopped = true;
        if (stopTimer !== null) {
          clearTimeout(stopTimer);
          stopTimer = null;
        }
        this.fadingBgmHandles.delete(handle);
        try {
          source.stop();
        } catch {
          // Already stopped
        }
        try {
          source.disconnect();
          trackGain.disconnect();
        } catch {
          // Already disconnected
        }
      },
      fadeOutAndStop: (fadeMs: number) => {
        if (stopped) return;
        rampAudioParam(trackGain.gain, 0.0, fadeMs, ctx.currentTime);
        if (stopTimer !== null) clearTimeout(stopTimer);
        stopTimer = setTimeout(() => {
          handle.stopImmediate();
        }, fadeMs + 40);
      },
    };

    return handle;
  }

  private createBuiltinBgmHandle(ctx: AudioContext, trackName: string): ActiveBgmHandle {
    const trackGain = ctx.createGain();
    trackGain.gain.value = 0.0001;
    trackGain.connect(this.bgmVolumeGain!);

    const filter = ctx.createBiquadFilter();
    filter.type = 'lowpass';
    filter.frequency.value =
      trackName === 'builtin:starlight_pad'
        ? 1450
        : trackName === 'builtin:neon_pulse'
          ? 1250
          : 880;
    filter.Q.value = 0.8;
    filter.connect(trackGain);

    rampAudioParam(trackGain.gain, 1.0, this.fadeMs, ctx.currentTime);

    const activeOscs: Set<OscillatorNode> = new Set();
    let stepIndex = 0;
    let stopped = false;
    let fadeTimer: ReturnType<typeof setTimeout> | null = null;

    const scheduleVoice = (
      freqHz: number,
      type: OscillatorType,
      peakGain: number,
      attackSec: number,
      durationSec: number,
      startOffsetSec = 0,
      detuneCents = 0,
    ) => {
      if (stopped) return;
      const startTime = ctx.currentTime + startOffsetSec;
      const endTime = startTime + durationSec;

      const osc = ctx.createOscillator();
      osc.type = type;
      osc.frequency.setValueAtTime(freqHz, startTime);
      if (detuneCents !== 0 && osc.detune) {
        osc.detune.setValueAtTime(detuneCents, startTime);
      }

      const env = ctx.createGain();
      env.gain.setValueAtTime(0.0001, startTime);
      env.gain.linearRampToValueAtTime(peakGain, startTime + Math.min(attackSec, durationSec * 0.45));
      env.gain.exponentialRampToValueAtTime(0.0001, Math.max(startTime + attackSec + 0.02, endTime));

      osc.connect(env);
      env.connect(filter);

      activeOscs.add(osc);
      osc.onended = () => {
        activeOscs.delete(osc);
        try {
          osc.disconnect();
          env.disconnect();
        } catch {
          // Ignore
        }
      };

      osc.start(startTime);
      osc.stop(endTime + 0.03);
    };

    const tickLofiLab = () => {
      // Warm Fmaj7 -> Em7 -> Dm7 -> Cmaj7 progression
      const chords: number[][] = [
        [53, 60, 64, 69],
        [52, 59, 62, 67],
        [50, 57, 60, 65],
        [48, 55, 59, 64],
      ];
      const chord = chords[stepIndex % chords.length];
      chord.forEach((midi, idx) => {
        const isBass = idx === 0;
        scheduleVoice(
          midiToHz(midi),
          isBass ? 'sine' : 'triangle',
          isBass ? 0.14 : 0.065,
          0.18,
          2.35,
          idx * 0.035,
          idx % 2 === 0 ? -4 : 4,
        );
      });
      // Soft secondary pulse halfway through bar
      scheduleVoice(midiToHz(chord[0]), 'sine', 0.09, 0.08, 0.9, 1.1);
      scheduleVoice(midiToHz(chord[3] + 12), 'sine', 0.03, 0.06, 0.75, 1.15);
      stepIndex += 1;
    };

    const tickStarlightPad = () => {
      // Airy Cmaj9 -> Am9 -> Fmaj9 -> G6 slow cosmos pad
      const chords: number[][] = [
        [48, 55, 59, 62, 67],
        [45, 52, 55, 59, 64],
        [41, 48, 52, 55, 60],
        [43, 50, 55, 59, 64],
      ];
      const sparkles = [76, 79, 83, 86, 88];
      const chord = chords[stepIndex % chords.length];
      chord.forEach((midi, idx) => {
        scheduleVoice(
          midiToHz(midi),
          idx < 2 ? 'sine' : 'triangle',
          idx === 0 ? 0.12 : 0.05,
          1.1,
          3.9,
          0,
          idx % 2 === 0 ? -6 : 6,
        );
      });
      const sparkleMidi = sparkles[stepIndex % sparkles.length];
      scheduleVoice(midiToHz(sparkleMidi), 'sine', 0.03, 0.08, 1.4, 0.8);
      scheduleVoice(midiToHz(sparkles[(stepIndex + 2) % sparkles.length]), 'sine', 0.025, 0.08, 1.2, 2.1);
      stepIndex += 1;
    };

    const tickNeonPulse = () => {
      // Synthwave groove Am -> F -> C -> G arpeggio + sub pulse
      const patterns: Array<{ bass: number; arp: number[] }> = [
        { bass: 45, arp: [57, 60, 64, 69, 64, 60, 67, 64] },
        { bass: 41, arp: [53, 57, 60, 65, 60, 57, 64, 60] },
        { bass: 48, arp: [60, 64, 67, 72, 67, 64, 71, 67] },
        { bass: 43, arp: [55, 59, 62, 67, 62, 59, 64, 62] },
      ];
      const bar = Math.floor(stepIndex / 8) % patterns.length;
      const subStep = stepIndex % 8;
      const pattern = patterns[bar];

      if (subStep % 2 === 0) {
        scheduleVoice(midiToHz(pattern.bass), 'triangle', 0.13, 0.02, 0.48, 0);
      }
      scheduleVoice(
        midiToHz(pattern.arp[subStep]),
        'sawtooth',
        0.048,
        0.015,
        0.24,
        0,
        subStep % 2 === 0 ? 5 : -5,
      );
      if (subStep === 0) {
        scheduleVoice(midiToHz(pattern.arp[2]), 'sine', 0.055, 0.2, 1.9, 0);
      }
      stepIndex += 1;
    };

    const isStarlight = trackName === 'builtin:starlight_pad';
    const isNeon = trackName === 'builtin:neon_pulse';
    const tickFn = isStarlight ? tickStarlightPad : isNeon ? tickNeonPulse : tickLofiLab;
    const intervalMs = isStarlight ? 3400 : isNeon ? 275 : 2200;

    // Schedule first phrase immediately so audio starts right away
    tickFn();
    const intervalId = setInterval(() => {
      if (!stopped) tickFn();
    }, intervalMs);

    const handle: ActiveBgmHandle = {
      trackName,
      trackUrl: null,
      stopImmediate: () => {
        if (stopped) return;
        stopped = true;
        clearInterval(intervalId);
        if (fadeTimer !== null) {
          clearTimeout(fadeTimer);
          fadeTimer = null;
        }
        this.fadingBgmHandles.delete(handle);
        for (const osc of Array.from(activeOscs)) {
          try {
            osc.onended = null;
            osc.stop();
            osc.disconnect();
          } catch {
            // Already stopped
          }
        }
        activeOscs.clear();
        try {
          filter.disconnect();
          trackGain.disconnect();
        } catch {
          // Already disconnected
        }
      },
      fadeOutAndStop: (fadeMs: number) => {
        if (stopped) return;
        clearInterval(intervalId);
        rampAudioParam(trackGain.gain, 0.0, fadeMs, ctx.currentTime);
        if (fadeTimer !== null) clearTimeout(fadeTimer);
        fadeTimer = setTimeout(() => {
          handle.stopImmediate();
        }, fadeMs + 40);
      },
    };

    return handle;
  }

  private playBuiltinSfx(ctx: AudioContext, sfxName: string, volume: number): void {
    const shotGain = ctx.createGain();
    shotGain.gain.value = volume;
    shotGain.connect(this.sfxMasterGain!);

    const now = ctx.currentTime;
    const oscs: OscillatorNode[] = [];

    const spawnTone = (
      startFreq: number,
      endFreq: number,
      type: OscillatorType,
      peak: number,
      offsetSec: number,
      durSec: number,
    ) => {
      const t0 = now + offsetSec;
      const t1 = t0 + durSec;
      const osc = ctx.createOscillator();
      osc.type = type;
      osc.frequency.setValueAtTime(startFreq, t0);
      if (endFreq !== startFreq) {
        osc.frequency.exponentialRampToValueAtTime(Math.max(40, endFreq), t1);
      }

      const env = ctx.createGain();
      env.gain.setValueAtTime(0.0001, t0);
      env.gain.linearRampToValueAtTime(peak, t0 + Math.min(0.015, durSec * 0.25));
      env.gain.exponentialRampToValueAtTime(0.0001, t1);

      osc.connect(env);
      env.connect(shotGain);
      osc.start(t0);
      osc.stop(t1 + 0.02);
      oscs.push(osc);
    };

    let totalDurationMs = 600;

    switch (sfxName) {
      case 'builtin:sparkle': {
        const notes = [1318.5, 1661.2, 1975.5, 2637.0, 3322.4];
        notes.forEach((hz, idx) => {
          spawnTone(hz, hz * 1.01, 'sine', 0.18, idx * 0.065, 0.34);
          spawnTone(hz * 0.5, hz * 0.5, 'triangle', 0.07, idx * 0.065, 0.28);
        });
        totalDurationMs = 760;
        break;
      }
      case 'builtin:fanfare': {
        spawnTone(523.25, 523.25, 'triangle', 0.22, 0.0, 0.2);
        spawnTone(659.25, 659.25, 'triangle', 0.22, 0.11, 0.2);
        spawnTone(783.99, 783.99, 'triangle', 0.24, 0.22, 0.24);
        // Full triumph chord
        spawnTone(523.25, 523.25, 'sine', 0.16, 0.34, 0.72);
        spawnTone(659.25, 659.25, 'triangle', 0.15, 0.34, 0.72);
        spawnTone(783.99, 783.99, 'triangle', 0.15, 0.34, 0.72);
        spawnTone(1046.5, 1046.5, 'sine', 0.22, 0.34, 0.78);
        totalDurationMs = 1180;
        break;
      }
      case 'builtin:pop': {
        spawnTone(290, 680, 'sine', 0.28, 0.0, 0.11);
        spawnTone(987.77, 1174.66, 'sine', 0.15, 0.06, 0.16);
        totalDurationMs = 280;
        break;
      }
      case 'builtin:alert': {
        spawnTone(880, 880, 'sine', 0.2, 0.0, 0.14);
        spawnTone(1318.5, 1318.5, 'sine', 0.22, 0.16, 0.24);
        spawnTone(659.25, 659.25, 'triangle', 0.09, 0.16, 0.22);
        totalDurationMs = 480;
        break;
      }
      case 'builtin:chime':
      default: {
        spawnTone(1046.5, 1046.5, 'sine', 0.24, 0.0, 0.36);
        spawnTone(1567.98, 1567.98, 'sine', 0.22, 0.09, 0.48);
        spawnTone(2093.0, 2093.0, 'triangle', 0.08, 0.09, 0.32);
        totalDurationMs = 640;
        break;
      }
    }

    let cleaned = false;
    let cleanupTimer: ReturnType<typeof setTimeout> | null = null;

    const cleanup = () => {
      if (cleaned) return;
      cleaned = true;
      if (cleanupTimer !== null) {
        clearTimeout(cleanupTimer);
        cleanupTimer = null;
      }
      this.activeSfxVoices.delete(voice);
      for (const osc of oscs) {
        try {
          osc.disconnect();
        } catch {
          // Ignore
        }
      }
      try {
        shotGain.disconnect();
      } catch {
        // Ignore
      }
    };

    const voice: ActiveSfxVoice = {
      stop: () => {
        for (const osc of oscs) {
          try {
            osc.stop();
          } catch {
            // Already stopped
          }
        }
        cleanup();
      },
    };

    this.activeSfxVoices.add(voice);
    cleanupTimer = setTimeout(cleanup, totalDurationMs);
  }

  private async loadAudioBuffer(ctx: AudioContext, url: string): Promise<AudioBuffer | null> {
    const cached = this.bufferCache.get(url);
    if (cached) return cached;

    if (!this.fetchImpl) {
      this.reportError(`Fetch API unavailable for ${url}`);
      return null;
    }

    try {
      const response = await this.fetchImpl(url);
      if (!response.ok) {
        throw new Error(`HTTP ${response.status} loading ${url}`);
      }
      const arrayBuffer = await response.arrayBuffer();
      const decoded = await ctx.decodeAudioData(arrayBuffer);
      this.bufferCache.set(url, decoded);
      return decoded;
    } catch (err) {
      this.reportError(
        `Failed to load audio ${url}: ${err instanceof Error ? err.message : String(err)}`,
      );
      return null;
    }
  }

  private reportError(reason: string): void {
    if (this.onError) {
      this.onError(reason);
    } else {
      console.warn('[StageAudioMixer]', reason);
    }
  }
}
