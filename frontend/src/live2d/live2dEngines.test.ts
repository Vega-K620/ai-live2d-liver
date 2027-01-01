import { describe, expect, it } from 'vitest';
import { ExpressionBlender, type ExpressionJsonDef, type ParameterStoreLike } from './expressionBlender';
import { ProceduralLive2DController } from './proceduralEngine';
import { VowelLipSyncAnalyzer } from './vowelLipSync';

function makeMockStore(initial: Record<string, number> = {}): {
  map: Map<string, number>;
  store: ParameterStoreLike;
  reset: () => void;
} {
  const defaults: Record<string, number> = {
    ParamAngleX: 0,
    ParamAngleY: 0,
    ParamAngleZ: 0,
    ParamBodyAngleX: 0,
    ParamBodyAngleY: 0,
    ParamBodyAngleZ: 0,
    ParamBreath: 0,
    ParamEyeLOpen: 1,
    ParamEyeROpen: 1,
    ParamEyeLSmile: 0,
    ParamEyeRSmile: 0,
    ParamEyeBallX: 0,
    ParamEyeBallY: 0,
    ParamMouthForm: 0.7872,
    ParamMouthOpenY: 0,
    ParamCheek: 0,
    ParamExpBlush: 0,
    ParamExpStarEyes: 0,
    ParamBrowLY: 0,
    ParamBrowRY: 0,
    ParamA: 0,
    ParamI: 0,
    ParamU: 0,
    ParamE: 0,
    ParamO: 0,
    ParamSilence: 1,
    ...initial,
  };
  const map = new Map<string, number>(Object.entries(defaults));

  const reset = () => {
    for (const [k, v] of Object.entries(defaults)) {
      map.set(k, v);
    }
  };

  const store: ParameterStoreLike = {
    get: (id) => map.get(id) ?? 0,
    set: (id, value) => {
      map.set(id, value);
    },
    add: (id, delta) => {
      map.set(id, (map.get(id) ?? 0) + delta);
    },
    multiply: (id, factor) => {
      map.set(id, (map.get(id) ?? 0) * factor);
    },
  };

  return { map, store, reset };
}

const HAPPY_EXP_DEF: ExpressionJsonDef = {
  FadeInTime: 0.25,
  FadeOutTime: 0.25,
  Parameters: [
    { Id: 'ParamEyeLOpen', Value: 0.0, Blend: 'Overwrite' },
    { Id: 'ParamEyeROpen', Value: 0.0, Blend: 'Overwrite' },
    { Id: 'ParamEyeLSmile', Value: 1.0, Blend: 'Overwrite' },
    { Id: 'ParamEyeRSmile', Value: 1.0, Blend: 'Overwrite' },
    { Id: 'ParamMouthOpenY', Value: 0.35, Blend: 'Add' },
    { Id: 'ParamExpBlush', Value: 0.55, Blend: 'Add' },
  ],
};

const STAR_EXP_DEF: ExpressionJsonDef = {
  FadeInTime: 0.25,
  FadeOutTime: 0.25,
  Parameters: [{ Id: 'ParamExpStarEyes', Value: 1.0, Blend: 'Add' }],
};

function makeSyntheticVowelBuffers(
  peaksHz: Array<{ hz: number; amp: number }>,
  rmsAmp = 0.2,
  sampleRate = 44100,
  fftSize = 1024,
): { timeDomain: Uint8Array; freqData: Uint8Array } {
  const timeDomain = new Uint8Array(fftSize);
  for (let i = 0; i < fftSize; i++) {
    const val = Math.sin((i / fftSize) * Math.PI * 12) * rmsAmp * Math.SQRT2;
    timeDomain[i] = Math.round(128 + val * 127);
  }

  const freqData = new Uint8Array(fftSize / 2);
  const binHz = sampleRate / fftSize;
  for (let b = 0; b < freqData.length; b++) {
    const f = b * binHz;
    let total = 0;
    for (const p of peaksHz) {
      const dist = (f - p.hz) / 140;
      total += p.amp * Math.exp(-0.5 * dist * dist);
    }
    freqData[b] = Math.min(255, Math.round(total * 255));
  }
  return { timeDomain, freqData };
}

describe('VowelLipSyncAnalyzer', () => {
  it('separates A, I, and U spectral signatures and decays cleanly to silence', () => {
    const analyzer = new VowelLipSyncAnalyzer();

    // Feed vowel A (~760 Hz + 1220 Hz)
    const bufA = makeSyntheticVowelBuffers([
      { hz: 760, amp: 0.95 },
      { hz: 1220, amp: 0.85 },
    ]);
    let frame = analyzer.getCurrent();
    for (let f = 0; f < 25; f++) {
      frame = analyzer.updateFromSamples(bufA.timeDomain, bufA.freqData, 44100, 1024, 0.016, 'vowel_hybrid');
    }
    expect(frame.mouthOpenY).toBeGreaterThan(0.5);
    expect(frame.a).toBeGreaterThan(frame.i);
    expect(frame.a).toBeGreaterThan(frame.u);
    expect(frame.silence).toBeLessThan(0.3);

    // Feed vowel I (~310 Hz + 2800 Hz)
    const bufI = makeSyntheticVowelBuffers([
      { hz: 310, amp: 0.55 },
      { hz: 2800, amp: 0.98 },
    ]);
    for (let f = 0; f < 30; f++) {
      frame = analyzer.updateFromSamples(bufI.timeDomain, bufI.freqData, 44100, 1024, 0.016, 'vowel_hybrid');
    }
    expect(frame.i).toBeGreaterThan(frame.a);
    expect(frame.i).toBeGreaterThan(frame.u);

    // Feed vowel U (~320 Hz concentrated low)
    const bufU = makeSyntheticVowelBuffers([{ hz: 320, amp: 0.98 }]);
    for (let f = 0; f < 30; f++) {
      frame = analyzer.updateFromSamples(bufU.timeDomain, bufU.freqData, 44100, 1024, 0.016, 'vowel_hybrid');
    }
    expect(frame.u).toBeGreaterThan(frame.i);
    expect(frame.u).toBeGreaterThan(frame.e);

    // Return to silence
    for (let f = 0; f < 40; f++) {
      frame = analyzer.updateSilent(0.02);
    }
    expect(frame.mouthOpenY).toBeLessThan(0.02);
    expect(frame.silence).toBeGreaterThan(0.95);
  });
});

describe('ProceduralLive2DController', () => {
  it('pauses auto-blink when happy expression is active and prevents eye flicker', () => {
    const blender = new ExpressionBlender({ happy: HAPPY_EXP_DEF, star_eyes: STAR_EXP_DEF });
    const ctrl = new ProceduralLive2DController(blender, () => 0.2);
    const { map, store, reset } = makeMockStore();
    const silentLip = { mouthOpenY: 0, a: 0, i: 0, u: 0, e: 0, o: 0, silence: 1, rms: 0 };

    // Activate happy and step through full 0.25s fade-in + 8 seconds of runtime
    ctrl.setExpression('happy');
    for (let i = 0; i < 20; i++) {
      reset();
      ctrl.applyFrame(store, 0.016, silentLip);
    }
    expect(ctrl.getDebugState().blinkPaused).toBe(true);

    // Over 8 seconds (well past normal 2.5s-6.0s blink interval), eyes MUST stay at 0.0
    for (let i = 0; i < 500; i++) {
      reset();
      ctrl.applyFrame(store, 0.016, silentLip);
      expect(map.get('ParamEyeLOpen')).toBeLessThanOrEqual(0.001);
      expect(map.get('ParamEyeROpen')).toBeLessThanOrEqual(0.001);
    }

    // Switching back to normal restores eye open and resumes natural blinking
    ctrl.setExpression('normal');
    for (let i = 0; i < 25; i++) {
      reset();
      ctrl.applyFrame(store, 0.016, silentLip);
    }
    expect(ctrl.getDebugState().blinkPaused).toBe(false);
    expect(map.get('ParamEyeLOpen')).toBeGreaterThan(0.95);
  });

  it('safely clamps ParamMouthOpenY under happy (+0.35 Add) when speaking loudly', () => {
    const blender = new ExpressionBlender({ happy: HAPPY_EXP_DEF });
    const ctrl = new ProceduralLive2DController(blender, () => 0.5);
    const { map, store, reset } = makeMockStore();
    const silentLip = { mouthOpenY: 0, a: 0, i: 0, u: 0, e: 0, o: 0, silence: 1, rms: 0 };
    const loudLip = { mouthOpenY: 1.0, a: 0.9, i: 0, u: 0, e: 0, o: 0.1, silence: 0, rms: 0.3 };

    ctrl.setExpression('happy');
    for (let i = 0; i < 25; i++) {
      reset();
      ctrl.applyFrame(store, 0.016, silentLip);
    }
    // Silent happy smile preserves 0.35 baseline
    expect(map.get('ParamMouthOpenY')).toBeCloseTo(0.35, 2);

    // Speaking loudly under happy stays safely clamped <= 0.92 (never overflows > 1.0)
    reset();
    ctrl.applyFrame(store, 0.016, loudLip);
    const speakingMouth = map.get('ParamMouthOpenY') ?? 0;
    expect(speakingMouth).toBeGreaterThan(0.75);
    expect(speakingMouth).toBeLessThanOrEqual(0.92);
  });

  it('triggers semantic motions including lean_in camera punch and settles cleanly', () => {
    const blender = new ExpressionBlender({ happy: HAPPY_EXP_DEF });
    const ctrl = new ProceduralLive2DController(blender, () => 0.5);
    const { map, store, reset } = makeMockStore();
    const silentLip = { mouthOpenY: 0, a: 0, i: 0, u: 0, e: 0, o: 0, silence: 1, rms: 0 };

    ctrl.triggerMotion('lean_in', 1.0);
    let maxPunch = 0;
    for (let i = 0; i < 50; i++) {
      reset();
      ctrl.applyFrame(store, 0.016, silentLip);
      maxPunch = Math.max(maxPunch, ctrl.getCameraPunch().scaleOffset);
    }
    expect(maxPunch).toBeGreaterThan(0.08);

    ctrl.triggerMotion('shake', 1.0);
    let maxYawAbs = 0;
    for (let i = 0; i < 40; i++) {
      reset();
      ctrl.applyFrame(store, 0.016, silentLip);
      maxYawAbs = Math.max(maxYawAbs, Math.abs(map.get('ParamAngleX') ?? 0));
    }
    expect(maxYawAbs).toBeGreaterThan(12);
  });
});
