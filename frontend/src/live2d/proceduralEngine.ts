import type { ExpressionKey, GazeTarget, LipSyncMode, MotionKey } from '../shared/protocol';
import { ExpressionBlender, type ParameterStoreLike } from './expressionBlender';
import type { VowelLipSyncFrame } from './vowelLipSync';

export interface CameraPunch {
  scaleOffset: number;
  xOffset: number;
  yOffset: number;
}

export interface ProceduralDebugState {
  expression: ExpressionKey;
  happyWeight: number;
  blinkPaused: boolean;
  eyeOpenValue: number;
  mouthOpenY: number;
  vowels: { a: number; i: number; u: number; e: number; o: number; silence: number };
  activeMotion: MotionKey | null;
  gazeTarget: GazeTarget;
  speakingWeight: number;
}

interface ActiveMotionState {
  motion: MotionKey;
  elapsedSec: number;
  durationSec: number;
  intensity: number;
}

interface PostureBias {
  angleX: number;
  angleY: number;
  angleZ: number;
  bodyX: number;
  bodyY: number;
  bodyZ: number;
}

const EMOTION_POSTURE_BIAS: Record<ExpressionKey, PostureBias> = {
  normal: { angleX: 0, angleY: 0, angleZ: 0, bodyX: 0, bodyY: 0, bodyZ: 0 },
  happy: { angleX: 1.5, angleY: 3.5, angleZ: 4.5, bodyX: 0.8, bodyY: 1.2, bodyZ: 1.5 },
  blush: { angleX: -4.0, angleY: -5.0, angleZ: 6.5, bodyX: -1.5, bodyY: -1.0, bodyZ: 2.0 },
  star_eyes: { angleX: 0, angleY: 5.0, angleZ: -3.0, bodyX: 0.5, bodyY: 2.0, bodyZ: -1.0 },
  heart_eyes: { angleX: 2.5, angleY: 2.5, angleZ: 6.0, bodyX: 1.0, bodyY: 1.0, bodyZ: 2.2 },
  cry: { angleX: -2.0, angleY: -7.0, angleZ: -4.0, bodyX: -0.8, bodyY: -2.2, bodyZ: -1.2 },
  dark: { angleX: 0, angleY: -6.5, angleZ: -1.5, bodyX: 0, bodyY: -2.5, bodyZ: -0.5 },
  angry: { angleX: 3.5, angleY: -2.5, angleZ: -5.5, bodyX: 1.5, bodyY: 0.8, bodyZ: -1.8 },
  sweat: { angleX: -5.0, angleY: -1.5, angleZ: 5.0, bodyX: -2.0, bodyY: -0.8, bodyZ: 1.6 },
};

const GAZE_TARGET_COORDS: Record<Exclude<GazeTarget, 'auto'>, { x: number; y: number }> = {
  camera: { x: 0.0, y: 0.0 },
  whiteboard: { x: 0.62, y: 0.18 },
  thinking: { x: -0.45, y: 0.55 },
  danmaku: { x: -0.58, y: -0.22 },
};

const DEFAULT_MOTION_DURATIONS: Record<MotionKey, number> = {
  nod: 0.78,
  shake: 0.88,
  tilt: 1.45,
  lean_in: 1.32,
  surprised: 0.86,
  celebrate: 1.58,
};

function clamp(v: number, min: number, max: number): number {
  return v < min ? min : v > max ? max : v;
}

function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

function expApproach(current: number, target: number, dtSec: number, speed: number): number {
  const alpha = 1 - Math.exp(-speed * Math.max(0, dtSec));
  return current + (target - current) * alpha;
}

/**
 * Layered Procedural Live2D Motion State Machine for `model_gemini` (which has
 * no `.motion3.json` clips). Executes strictly BEFORE `physics.evaluate()` so
 * all 18 `gemini.physics3.json` chains react organically to head/body/eye motion.
 *
 * Layer order (ARCHITECTURE.md §1.3):
 *   1. Idle (natural breathing, happy-safe blink, gaze wander, subtle sway)
 *   2. Emotion posture bias
 *   3. Speaking sway + semantic micro-motions (nod/shake/tilt/lean_in/surprised/celebrate)
 *   4. 8-expression smooth blend (.exp3.json Overwrite/Add/Multiply)
 *   5. Five-vowel lip-sync with `happy` ParamMouthOpenY (+0.35 Add) safe clamping
 */
export class ProceduralLive2DController {
  public readonly expressions: ExpressionBlender;

  private elapsedSec = 0;

  // Natural blink state
  private blinkPhase: 'idle' | 'closing' | 'opening' = 'idle';
  private blinkTimerSec = 0;
  private nextBlinkInSec = 3.2;
  private blinkEyeOpen = 1.0;
  private pendingDoubleBlink = false;

  // Gaze state
  private gazeMode: GazeTarget = 'auto';
  private autoGazeActual: Exclude<GazeTarget, 'auto'> = 'camera';
  private nextGazeSwitchSec = 2.8;
  private gazeX = 0;
  private gazeY = 0;
  private customGazeX = 0;
  private customGazeY = 0;

  // Smooth posture bias state
  private posture: PostureBias = { ...EMOTION_POSTURE_BIAS.normal };

  // Speaking sway & semantic micro-motion
  private speakingWeight = 0;
  private activeMotion: ActiveMotionState | null = null;
  private cameraPunch: CameraPunch = { scaleOffset: 0, xOffset: 0, yOffset: 0 };

  // Lip-sync mode
  private lipSyncMode: LipSyncMode = 'vowel_hybrid';

  // Deterministic PRNG option for unit tests
  private readonly rand: () => number;

  // Latest debug snapshot
  private lastDebug: ProceduralDebugState = {
    expression: 'normal',
    happyWeight: 0,
    blinkPaused: false,
    eyeOpenValue: 1,
    mouthOpenY: 0,
    vowels: { a: 0, i: 0, u: 0, e: 0, o: 0, silence: 1 },
    activeMotion: null,
    gazeTarget: 'auto',
    speakingWeight: 0,
  };

  constructor(expressions?: ExpressionBlender, rng: () => number = Math.random) {
    this.expressions = expressions ?? new ExpressionBlender();
    this.rand = rng;
    this.nextBlinkInSec = 2.5 + this.rand() * 2.5;
  }

  public setExpression(expr: ExpressionKey): void {
    this.expressions.setExpression(expr);
  }

  public setLipSyncMode(mode: LipSyncMode): void {
    this.lipSyncMode = mode;
  }

  public getLipSyncMode(): LipSyncMode {
    return this.lipSyncMode;
  }

  public setGazeTarget(target: GazeTarget, customX?: number, customY?: number): void {
    this.gazeMode = target;
    if (typeof customX === 'number') this.customGazeX = clamp(customX, -1, 1);
    if (typeof customY === 'number') this.customGazeY = clamp(customY, -1, 1);
  }

  public triggerMotion(motion: MotionKey, intensity = 1.0, durationMs?: number): void {
    const defaultDur = DEFAULT_MOTION_DURATIONS[motion] ?? 0.9;
    const durationSec = durationMs ? clamp(durationMs / 1000, 0.25, 5.0) : defaultDur;
    this.activeMotion = {
      motion,
      elapsedSec: 0,
      durationSec,
      intensity: clamp(intensity, 0.2, 2.0),
    };
  }

  public getCameraPunch(): CameraPunch {
    return { ...this.cameraPunch };
  }

  public getDebugState(): ProceduralDebugState {
    return {
      ...this.lastDebug,
      vowels: { ...this.lastDebug.vowels },
    };
  }

  public applyFrame(
    store: ParameterStoreLike,
    dtSecRaw: number,
    lipSync: VowelLipSyncFrame,
  ): void {
    const dt = clamp(dtSecRaw, 0, 0.08);
    this.elapsedSec += dt;

    // Advance expression weights first so we know exact happyWeight for blink suppression
    this.expressions.step(dt);
    const activeExpr = this.expressions.getActiveExpression();
    const happyWeight = this.expressions.getHappyWeight();
    const blinkPaused = this.expressions.shouldPauseAutoBlink();

    // =========================================================================
    // Layer 1: Idle (breathing, happy-safe natural blink, gaze wander, micro sway)
    // =========================================================================
    const breathPhase = (this.elapsedSec * Math.PI * 2) / 3.8;
    const breathValue = 0.5 + 0.5 * Math.sin(breathPhase);
    store.set('ParamBreath', breathValue);

    let angleX = Math.sin(this.elapsedSec * 0.62) * 2.4 + Math.sin(this.elapsedSec * 1.15) * 0.9;
    let angleY = Math.cos(this.elapsedSec * 0.48) * 1.6 + Math.sin(breathPhase) * 0.8;
    let angleZ = Math.sin(this.elapsedSec * 0.37 + 0.8) * 2.1;
    let bodyX = Math.sin(this.elapsedSec * 0.42 + 0.4) * 1.2;
    let bodyY = Math.sin(breathPhase) * 1.25;
    let bodyZ = Math.sin(this.elapsedSec * 0.31 + 1.1) * 1.1;

    // Natural blink — paused and reset cleanly whenever `happy` is active/blending
    this.updateBlink(dt, blinkPaused);
    store.set('ParamEyeLOpen', this.blinkEyeOpen);
    store.set('ParamEyeROpen', this.blinkEyeOpen);

    // Gaze wander + subtle eye-led head follow
    this.updateGaze(dt);
    store.set('ParamEyeBallX', this.gazeX);
    store.set('ParamEyeBallY', this.gazeY);
    angleX += this.gazeX * 5.2;
    angleY += this.gazeY * 3.8;

    // =========================================================================
    // Layer 2: Emotion Posture Bias
    // =========================================================================
    const targetBias = EMOTION_POSTURE_BIAS[activeExpr] ?? EMOTION_POSTURE_BIAS.normal;
    this.posture.angleX = expApproach(this.posture.angleX, targetBias.angleX, dt, 5.5);
    this.posture.angleY = expApproach(this.posture.angleY, targetBias.angleY, dt, 5.5);
    this.posture.angleZ = expApproach(this.posture.angleZ, targetBias.angleZ, dt, 5.5);
    this.posture.bodyX = expApproach(this.posture.bodyX, targetBias.bodyX, dt, 4.5);
    this.posture.bodyY = expApproach(this.posture.bodyY, targetBias.bodyY, dt, 4.5);
    this.posture.bodyZ = expApproach(this.posture.bodyZ, targetBias.bodyZ, dt, 4.5);

    angleX += this.posture.angleX;
    angleY += this.posture.angleY;
    angleZ += this.posture.angleZ;
    bodyX += this.posture.bodyX;
    bodyY += this.posture.bodyY;
    bodyZ += this.posture.bodyZ;

    // =========================================================================
    // Layer 3: Speaking Sway + Semantic Micro-Motions
    // =========================================================================
    const speechTarget = lipSync.mouthOpenY > 0.04 ? clamp(lipSync.mouthOpenY * 1.35, 0, 1) : 0;
    this.speakingWeight = expApproach(this.speakingWeight, speechTarget, dt, speechTarget > this.speakingWeight ? 10 : 5);

    if (this.speakingWeight > 0.005) {
      const w = this.speakingWeight;
      const t = this.elapsedSec;
      angleX += Math.sin(t * 2.6) * 5.2 * w;
      angleY += (Math.sin(t * 4.9) * 3.4 + lipSync.mouthOpenY * 2.4) * w;
      angleZ += Math.sin(t * 2.1 + 0.6) * 4.6 * w;
      bodyX += Math.sin(t * 1.9) * 2.4 * w;
      bodyY += Math.sin(t * 3.8) * 1.4 * w;
      bodyZ += Math.sin(t * 2.1 + 0.4) * 2.8 * w;
    }

    const motionDelta = this.stepSemanticMotion(dt, blinkPaused, store);
    angleX += motionDelta.angleX;
    angleY += motionDelta.angleY;
    angleZ += motionDelta.angleZ;
    bodyX += motionDelta.bodyX;
    bodyY += motionDelta.bodyY;
    bodyZ += motionDelta.bodyZ;

    // Commit head/body parameters (bounded to model_gemini parameter ranges)
    store.set('ParamAngleX', clamp(angleX, -30, 30));
    store.set('ParamAngleY', clamp(angleY, -30, 30));
    store.set('ParamAngleZ', clamp(angleZ, -30, 30));
    store.set('ParamBodyAngleX', clamp(bodyX, -10, 10));
    store.set('ParamBodyAngleY', clamp(bodyY, -10, 10));
    store.set('ParamBodyAngleZ', clamp(bodyZ, -10, 10));

    // =========================================================================
    // Layer 4: 8-Expression Smooth Blend (.exp3.json)
    // =========================================================================
    this.expressions.applyToStore(store);

    // =========================================================================
    // Layer 5: Five-Vowel Hybrid Lip-Sync + Safe `happy` Mouth Clamping
    // =========================================================================
    const speechOpen = clamp(lipSync.mouthOpenY, 0, 1);
    const exprMouthBaseline = store.get('ParamMouthOpenY'); // 0 normally, up to 0.35 when `happy`

    let finalMouthOpenY: number;
    if (happyWeight > 0.01) {
      // `happy.exp3.json` already adds +0.35 to ParamMouthOpenY.
      // Preserve smiling baseline when silent, and safely compress/clamp speaking
      // range so combined mouth open stays natural and never clips past 0.92.
      const happyBaseline = clamp(exprMouthBaseline, 0, 0.35);
      const modulated = happyBaseline + speechOpen * (0.90 - happyBaseline * 0.65);
      finalMouthOpenY = clamp(modulated, happyBaseline, 0.92);
    } else {
      finalMouthOpenY = clamp(Math.max(exprMouthBaseline, speechOpen), 0, 1);
    }

    store.set('ParamMouthOpenY', finalMouthOpenY);

    if (this.lipSyncMode === 'vowel_hybrid') {
      store.set('ParamA', clamp(lipSync.a, 0, 1));
      store.set('ParamI', clamp(lipSync.i, 0, 1));
      store.set('ParamU', clamp(lipSync.u, 0, 1));
      store.set('ParamE', clamp(lipSync.e, 0, 1));
      store.set('ParamO', clamp(lipSync.o, 0, 1));
      store.set('ParamSilence', clamp(lipSync.silence, 0, 1));
    } else {
      store.set('ParamA', clamp(speechOpen * 0.5, 0, 1));
      store.set('ParamI', 0);
      store.set('ParamU', 0);
      store.set('ParamE', 0);
      store.set('ParamO', 0);
      store.set('ParamSilence', clamp(1 - speechOpen, 0, 1));
    }

    this.lastDebug = {
      expression: activeExpr,
      happyWeight,
      blinkPaused,
      eyeOpenValue: store.get('ParamEyeLOpen'),
      mouthOpenY: finalMouthOpenY,
      vowels: {
        a: store.get('ParamA'),
        i: store.get('ParamI'),
        u: store.get('ParamU'),
        e: store.get('ParamE'),
        o: store.get('ParamO'),
        silence: store.get('ParamSilence'),
      },
      activeMotion: this.activeMotion?.motion ?? null,
      gazeTarget: this.gazeMode,
      speakingWeight: this.speakingWeight,
    };
  }

  private updateBlink(dtSec: number, paused: boolean): void {
    if (paused) {
      // Keep baseline eye open at 1.0 while paused so `happy.exp3.json`
      // (`ParamEyeLOpen/ROpen = 0.0 Overwrite`) crossfades monotonically
      // with zero blink flicker.
      this.blinkPhase = 'idle';
      this.blinkTimerSec = 0;
      this.blinkEyeOpen = 1.0;
      this.pendingDoubleBlink = false;
      this.nextBlinkInSec = Math.max(this.nextBlinkInSec, 1.4);
      return;
    }

    const closeDur = 0.068;
    const openDur = 0.125;

    if (this.blinkPhase === 'idle') {
      this.nextBlinkInSec -= dtSec;
      this.blinkEyeOpen = 1.0;
      if (this.nextBlinkInSec <= 0) {
        this.blinkPhase = 'closing';
        this.blinkTimerSec = 0;
      }
      return;
    }

    if (this.blinkPhase === 'closing') {
      this.blinkTimerSec += dtSec;
      const p = clamp(this.blinkTimerSec / closeDur, 0, 1);
      this.blinkEyeOpen = 1 - p * p;
      if (p >= 1) {
        this.blinkPhase = 'opening';
        this.blinkTimerSec = 0;
      }
      return;
    }

    // opening
    this.blinkTimerSec += dtSec;
    const p = clamp(this.blinkTimerSec / openDur, 0, 1);
    this.blinkEyeOpen = 1 - Math.pow(1 - p, 2);
    if (p >= 1) {
      this.blinkEyeOpen = 1.0;
      this.blinkPhase = 'idle';
      this.blinkTimerSec = 0;
      if (this.pendingDoubleBlink) {
        this.pendingDoubleBlink = false;
        this.nextBlinkInSec = 0.14;
      } else {
        this.pendingDoubleBlink = this.rand() < 0.16;
        this.nextBlinkInSec = 2.5 + this.rand() * 3.5;
      }
    }
  }

  private updateGaze(dtSec: number): void {
    let targetX = this.customGazeX;
    let targetY = this.customGazeY;

    if (this.gazeMode === 'auto') {
      this.nextGazeSwitchSec -= dtSec;
      if (this.nextGazeSwitchSec <= 0) {
        const roll = this.rand();
        if (roll < 0.56) {
          this.autoGazeActual = 'camera';
          this.nextGazeSwitchSec = 2.8 + this.rand() * 2.8;
        } else if (roll < 0.74) {
          this.autoGazeActual = 'whiteboard';
          this.nextGazeSwitchSec = 1.8 + this.rand() * 1.8;
        } else if (roll < 0.88) {
          this.autoGazeActual = 'thinking';
          this.nextGazeSwitchSec = 1.6 + this.rand() * 1.5;
        } else {
          this.autoGazeActual = 'danmaku';
          this.nextGazeSwitchSec = 1.8 + this.rand() * 1.8;
        }
      }
      const preset = GAZE_TARGET_COORDS[this.autoGazeActual];
      const microX = Math.sin(this.elapsedSec * 1.3) * 0.06;
      const microY = Math.cos(this.elapsedSec * 1.1) * 0.04;
      targetX = clamp(preset.x + microX, -1, 1);
      targetY = clamp(preset.y + microY, -1, 1);
    } else {
      const preset = GAZE_TARGET_COORDS[this.gazeMode];
      targetX = clamp(preset.x + this.customGazeX * 0.25, -1, 1);
      targetY = clamp(preset.y + this.customGazeY * 0.25, -1, 1);
    }

    this.gazeX = expApproach(this.gazeX, targetX, dtSec, 6.5);
    this.gazeY = expApproach(this.gazeY, targetY, dtSec, 6.5);
  }

  private stepSemanticMotion(
    dtSec: number,
    blinkPaused: boolean,
    store: ParameterStoreLike,
  ): PostureBias {
    const out: PostureBias = { angleX: 0, angleY: 0, angleZ: 0, bodyX: 0, bodyY: 0, bodyZ: 0 };
    let targetScalePunch = 0;
    let targetXPunch = 0;
    let targetYPunch = 0;

    if (this.activeMotion) {
      this.activeMotion.elapsedSec += dtSec;
      const { motion, elapsedSec, durationSec, intensity } = this.activeMotion;
      const u = clamp(elapsedSec / durationSec, 0, 1);
      const env = Math.sin(Math.PI * u); // smooth 0 -> 1 -> 0 envelope

      switch (motion) {
        case 'nod': {
          const wave = Math.sin(u * Math.PI * 3.0) * env;
          out.angleY = -16.5 * wave * intensity;
          out.bodyY = -4.2 * wave * intensity;
          out.angleZ = 2.0 * Math.sin(u * Math.PI * 2) * env * intensity;
          break;
        }
        case 'shake': {
          const wave = Math.sin(u * Math.PI * 3.5) * env;
          out.angleX = 21.0 * wave * intensity;
          out.angleZ = -5.5 * wave * intensity;
          out.bodyX = 4.0 * wave * intensity;
          break;
        }
        case 'tilt': {
          // Ease in, hold playfully, ease out
          const holdEnv = u < 0.22 ? u / 0.22 : u > 0.78 ? (1 - u) / 0.22 : 1;
          const eased = holdEnv * holdEnv * (3 - 2 * holdEnv);
          out.angleZ = 19.0 * eased * intensity;
          out.angleX = -6.0 * eased * intensity;
          out.angleY = 3.5 * eased * intensity;
          out.bodyZ = 4.8 * eased * intensity;
          break;
        }
        case 'lean_in': {
          const holdEnv = u < 0.25 ? u / 0.25 : u > 0.72 ? (1 - u) / 0.28 : 1;
          const eased = holdEnv * holdEnv * (3 - 2 * holdEnv);
          out.angleY = 7.5 * eased * intensity;
          out.bodyY = 5.5 * eased * intensity;
          out.angleZ = 4.0 * eased * intensity;
          targetScalePunch = 0.12 * eased * intensity;
          targetYPunch = 0.035 * eased * intensity;
          break;
        }
        case 'surprised': {
          const sharp = Math.sin(Math.pow(u, 0.55) * Math.PI);
          out.angleY = 12.0 * sharp * intensity;
          out.bodyY = -5.0 * sharp * intensity;
          out.angleZ = -6.0 * sharp * intensity;
          targetScalePunch = -0.055 * sharp * intensity;
          targetYPunch = -0.015 * sharp * intensity;
          store.add('ParamBrowLY', 0.45 * sharp * intensity);
          store.add('ParamBrowRY', 0.45 * sharp * intensity);
          if (!blinkPaused) {
            store.set('ParamEyeLOpen', 1.0);
            store.set('ParamEyeROpen', 1.0);
          }
          break;
        }
        case 'celebrate': {
          const sway = Math.sin(u * Math.PI * 4.0) * env;
          const bounce = Math.abs(Math.sin(u * Math.PI * 4.0)) * env;
          out.angleZ = 15.0 * sway * intensity;
          out.bodyZ = 6.5 * sway * intensity;
          out.bodyX = 4.2 * sway * intensity;
          out.angleY = 7.5 * bounce * intensity;
          out.bodyY = 4.5 * bounce * intensity;
          targetYPunch = -0.018 * bounce * intensity;
          break;
        }
      }

      if (u >= 1) {
        this.activeMotion = null;
      }
    }

    this.cameraPunch.scaleOffset = lerp(this.cameraPunch.scaleOffset, targetScalePunch, 1 - Math.exp(-14 * dtSec));
    this.cameraPunch.xOffset = lerp(this.cameraPunch.xOffset, targetXPunch, 1 - Math.exp(-14 * dtSec));
    this.cameraPunch.yOffset = lerp(this.cameraPunch.yOffset, targetYPunch, 1 - Math.exp(-14 * dtSec));

    return out;
  }
}
