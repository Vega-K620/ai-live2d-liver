import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  DEFAULT_DUCK_RATIO,
  StageAudioMixer,
  computeDuckGain,
  computeEffectiveBgmGain,
} from './stageMixer';

interface FakeAudioParam {
  value: number;
  ramps: Array<{ target: number; endTime: number }>;
  cancelScheduledValues: (time: number) => void;
  setValueAtTime: (val: number, time: number) => void;
  linearRampToValueAtTime: (val: number, time: number) => void;
  exponentialRampToValueAtTime: (val: number, time: number) => void;
}

function createFakeAudioParam(initial = 1): FakeAudioParam {
  const param: FakeAudioParam = {
    value: initial,
    ramps: [],
    cancelScheduledValues: () => {},
    setValueAtTime: (val) => {
      param.value = val;
    },
    linearRampToValueAtTime: (val, endTime) => {
      param.value = val;
      param.ramps.push({ target: val, endTime });
    },
    exponentialRampToValueAtTime: (val, endTime) => {
      param.value = val;
      param.ramps.push({ target: val, endTime });
    },
  };
  return param;
}

interface FakeGainNode {
  gain: FakeAudioParam;
  disconnected: boolean;
  connect: ReturnType<typeof vi.fn>;
  disconnect: ReturnType<typeof vi.fn>;
}

interface FakeOscillatorNode {
  type: OscillatorType;
  frequency: FakeAudioParam;
  detune: FakeAudioParam;
  onended: (() => void) | null;
  started: boolean;
  stopped: boolean;
  connect: ReturnType<typeof vi.fn>;
  disconnect: ReturnType<typeof vi.fn>;
  start: ReturnType<typeof vi.fn>;
  stop: ReturnType<typeof vi.fn>;
}

interface FakeBufferSourceNode {
  buffer: AudioBuffer | null;
  loop: boolean;
  onended: (() => void) | null;
  started: boolean;
  stopped: boolean;
  connect: ReturnType<typeof vi.fn>;
  disconnect: ReturnType<typeof vi.fn>;
  start: ReturnType<typeof vi.fn>;
  stop: ReturnType<typeof vi.fn>;
}

function createMockAudioContext(initialState: AudioContextState = 'running') {
  const gains: FakeGainNode[] = [];
  const oscillators: FakeOscillatorNode[] = [];
  const bufferSources: FakeBufferSourceNode[] = [];
  let state: AudioContextState = initialState;
  let closed = false;

  const raw = {
    get state(): AudioContextState {
      return state;
    },
    currentTime: 0,
    destination: {},
    resume: vi.fn(async () => {
      state = 'running';
    }),
    close: vi.fn(async () => {
      closed = true;
      state = 'closed';
    }),
    createGain: vi.fn(() => {
      const node: FakeGainNode = {
        gain: createFakeAudioParam(1),
        disconnected: false,
        connect: vi.fn(),
        disconnect: vi.fn(() => {
          node.disconnected = true;
        }),
      };
      gains.push(node);
      return node;
    }),
    createBiquadFilter: vi.fn(() => ({
      type: 'lowpass' as BiquadFilterType,
      frequency: createFakeAudioParam(1000),
      Q: createFakeAudioParam(1),
      connect: vi.fn(),
      disconnect: vi.fn(),
    })),
    createOscillator: vi.fn(() => {
      const osc: FakeOscillatorNode = {
        type: 'sine' as OscillatorType,
        frequency: createFakeAudioParam(440),
        detune: createFakeAudioParam(0),
        onended: null,
        started: false,
        stopped: false,
        connect: vi.fn(),
        disconnect: vi.fn(),
        start: vi.fn(() => {
          osc.started = true;
        }),
        stop: vi.fn(() => {
          osc.stopped = true;
        }),
      };
      oscillators.push(osc);
      return osc;
    }),
    createBufferSource: vi.fn(() => {
      const src: FakeBufferSourceNode = {
        buffer: null,
        loop: false,
        onended: null,
        started: false,
        stopped: false,
        connect: vi.fn(),
        disconnect: vi.fn(),
        start: vi.fn(() => {
          src.started = true;
        }),
        stop: vi.fn(() => {
          src.stopped = true;
        }),
      };
      bufferSources.push(src);
      return src;
    }),
    decodeAudioData: vi.fn(async () => ({ duration: 2.5 } as unknown as AudioBuffer)),
  };

  return {
    ctx: raw as unknown as AudioContext,
    raw,
    gains,
    oscillators,
    bufferSources,
    isClosed: () => closed,
  };
}

describe('StageAudioMixer pure gain & ducking math', () => {
  it('computes speaking duck gain and effective BGM gain accurately', () => {
    expect(computeDuckGain(false)).toBe(1.0);
    expect(computeDuckGain(true)).toBeCloseTo(DEFAULT_DUCK_RATIO, 4);

    expect(computeEffectiveBgmGain(0.5, false, true, false)).toBeCloseTo(0.5, 4);
    expect(computeEffectiveBgmGain(0.5, true, true, false)).toBeCloseTo(0.14, 4);
    expect(computeEffectiveBgmGain(0.5, false, false, false)).toBe(0);
    expect(computeEffectiveBgmGain(0.5, false, true, true)).toBe(0);
  });
});

describe('StageAudioMixer state transitions and Web Audio control', () => {
  const disposables: StageAudioMixer[] = [];

  afterEach(() => {
    while (disposables.length > 0) {
      disposables.pop()?.dispose();
    }
    vi.useRealTimers();
  });

  it('safely tracks BGM ducking & emergency mute even without hardware AudioContext', async () => {
    const mixer = new StageAudioMixer({ createAudioContext: () => null });
    disposables.push(mixer);

    await mixer.applyBgm({ track_name: 'builtin:lofi_lab', track_url: null, volume: 0.5 });
    expect(mixer.getState().bgmTrack).toBe('builtin:lofi_lab');
    expect(mixer.getState().effectiveBgmGain).toBeCloseTo(0.5, 4);

    mixer.setSpeaking(true);
    expect(mixer.getState().speaking).toBe(true);
    expect(mixer.getState().duckGain).toBeCloseTo(0.28, 4);
    expect(mixer.getState().effectiveBgmGain).toBeCloseTo(0.14, 4);

    mixer.setSpeaking(false);
    expect(mixer.getState().duckGain).toBe(1.0);
    expect(mixer.getState().effectiveBgmGain).toBeCloseTo(0.5, 4);

    mixer.handleInterrupt('control.emergency_mute');
    expect(mixer.getState().muted).toBe(true);
    expect(mixer.getState().effectiveBgmGain).toBe(0);
  });

  it('plays builtin BGM, ducks GainNode during speech, restores after speech, and crossfades tracks', async () => {
    const mock = createMockAudioContext('running');
    const mixer = new StageAudioMixer({
      createAudioContext: () => mock.ctx,
      fadeMs: 600,
      duckRatio: 0.28,
    });
    disposables.push(mixer);

    await mixer.applyBgm({ track_name: 'builtin:lofi_lab', track_url: null, volume: 0.4 });
    const initial = mixer.getState();
    expect(initial.bgmPlaying).toBe(true);
    expect(initial.unlocked).toBe(true);
    expect(initial.effectiveBgmGain).toBeCloseTo(0.4, 4);
    expect(mock.oscillators.length).toBeGreaterThan(0);

    // Master gain index: 0 = bgmVolumeGain, 1 = bgmDuckGain, 2 = sfxMasterGain
    const bgmVolumeGain = mock.gains[0];
    const bgmDuckGain = mock.gains[1];
    expect(bgmVolumeGain.gain.value).toBeCloseTo(0.4, 4);
    expect(bgmDuckGain.gain.value).toBe(1.0);

    // Speaking triggers smooth duck to ~28%
    mixer.setSpeaking(true);
    expect(mixer.getState().speaking).toBe(true);
    expect(bgmDuckGain.gain.value).toBeCloseTo(0.28, 4);
    expect(mixer.getState().effectiveBgmGain).toBeCloseTo(0.112, 4);

    // Speech end smoothly restores duck gain to 1.0
    mixer.setSpeaking(false);
    expect(mixer.getState().speaking).toBe(false);
    expect(bgmDuckGain.gain.value).toBe(1.0);
    expect(mixer.getState().effectiveBgmGain).toBeCloseTo(0.4, 4);

    // Live volume update without restarting same track
    await mixer.applyBgm({ track_name: 'builtin:lofi_lab', track_url: null, volume: 0.75 });
    expect(bgmVolumeGain.gain.value).toBeCloseTo(0.75, 4);
    expect(mixer.getState().bgmPlaying).toBe(true);

    // Crossfade to another builtin track
    await mixer.applyBgm({ track_name: 'builtin:starlight_pad', track_url: null, volume: 0.6 });
    expect(mixer.getState().bgmTrack).toBe('builtin:starlight_pad');
    expect(mixer.getState().bgmPlaying).toBe(true);
    expect(bgmVolumeGain.gain.value).toBeCloseTo(0.6, 4);

    // Fade out to 'none'
    await mixer.applyBgm({ track_name: 'none', track_url: null, volume: 0.6 });
    expect(mixer.getState().bgmTrack).toBe('none');
    expect(mixer.getState().bgmPlaying).toBe(false);
    expect(mixer.getState().effectiveBgmGain).toBe(0);
  });

  it('plays local URL BGM & SFX via fetch + decodeAudioData and supports polyphonic SFX', async () => {
    const mock = createMockAudioContext('running');
    const fakeFetch = vi.fn(async () => ({
      ok: true,
      status: 200,
      arrayBuffer: async () => new ArrayBuffer(16),
    })) as unknown as typeof fetch;

    const mixer = new StageAudioMixer({
      createAudioContext: () => mock.ctx,
      fetchImpl: fakeFetch,
    });
    disposables.push(mixer);

    await mixer.applyBgm({
      track_name: 'ambient.mp3',
      track_url: '/static/assets/bgm/ambient.mp3',
      volume: 0.5,
    });
    expect(mixer.getState().bgmPlaying).toBe(true);
    expect(mock.bufferSources.length).toBe(1);
    expect(mock.bufferSources[0].loop).toBe(true);

    // Trigger two overlapping SFX (one builtin, one local URL)
    await mixer.playSfx({ sfx_name: 'builtin:fanfare', volume: 0.85 });
    await mixer.playSfx({
      sfx_name: 'pop.wav',
      sfx_url: '/static/assets/sfx/pop.wav',
      volume: 0.7,
    });
    expect(mixer.getState().activeSfxCount).toBe(2);
    expect(mixer.getState().lastSfxName).toBe('pop.wav');
  });

  it('stops active SFX & resets ducking on speech.interrupt, and mutes BGM on emergency_mute', async () => {
    const mock = createMockAudioContext('running');
    const mixer = new StageAudioMixer({ createAudioContext: () => mock.ctx });
    disposables.push(mixer);

    await mixer.applyBgm({ track_name: 'builtin:neon_pulse', track_url: null, volume: 0.5 });
    mixer.setSpeaking(true);
    await mixer.playSfx({ sfx_name: 'builtin:sparkle', volume: 0.9 });
    await mixer.playSfx({ sfx_name: 'builtin:chime', volume: 0.8 });

    expect(mixer.getState().activeSfxCount).toBe(2);
    expect(mixer.getState().speaking).toBe(true);
    expect(mixer.getState().bgmPlaying).toBe(true);

    // Regular speech interrupt stops SFX + resets ducking, keeps BGM playing
    mixer.handleInterrupt('speech.interrupt');
    expect(mixer.getState().activeSfxCount).toBe(0);
    expect(mixer.getState().speaking).toBe(false);
    expect(mixer.getState().duckGain).toBe(1.0);
    expect(mixer.getState().bgmPlaying).toBe(true);
    expect(mixer.getState().muted).toBe(false);

    // Emergency mute stops SFX, resets ducking, and fades out/mutes BGM too
    await mixer.playSfx({ sfx_name: 'builtin:alert', volume: 0.8 });
    expect(mixer.getState().activeSfxCount).toBe(1);

    mixer.handleInterrupt('control.emergency_mute');
    expect(mixer.getState().activeSfxCount).toBe(0);
    expect(mixer.getState().muted).toBe(true);
    expect(mixer.getState().bgmPlaying).toBe(false);
    expect(mixer.getState().effectiveBgmGain).toBe(0);

    // Subsequent explicit applyBgm unmutes and resumes cleanly
    await mixer.applyBgm({ track_name: 'builtin:lofi_lab', track_url: null, volume: 0.45 });
    expect(mixer.getState().muted).toBe(false);
    expect(mixer.getState().bgmPlaying).toBe(true);
    expect(mixer.getState().effectiveBgmGain).toBeCloseTo(0.45, 4);
  });

  it('handles suspended AudioContext autoplay block and recovers cleanly on unlock()', async () => {
    const mock = createMockAudioContext('suspended');
    // Keep suspended on automatic resume attempt before user gesture
    mock.raw.resume.mockImplementationOnce(async () => {
      // Simulates browser blocking autoplay until pointerdown
    });

    const onBlocked = vi.fn();
    const mixer = new StageAudioMixer({
      createAudioContext: () => mock.ctx,
      onAutoplayBlocked: onBlocked,
    });
    disposables.push(mixer);

    await mixer.applyBgm({ track_name: 'builtin:lofi_lab', track_url: null, volume: 0.5 });
    expect(onBlocked).toHaveBeenCalledTimes(1);
    expect(mixer.getState().autoplayBlocked).toBe(true);
    expect(mixer.getState().bgmPlaying).toBe(false);

    // Now user clicks -> unlock() resumes AudioContext and starts pending BGM
    const unlocked = await mixer.unlock();
    expect(unlocked).toBe(true);
    expect(mixer.getState().autoplayBlocked).toBe(false);
    expect(mixer.getState().bgmPlaying).toBe(true);

    mixer.dispose();
    expect(mock.isClosed()).toBe(true);
  });
});
