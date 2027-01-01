import * as PIXI from 'pixi.js';
import type {
  CameraState,
  ExpressionKey,
  GazeTarget,
  LipSyncMode,
  MotionKey,
  StageSnapshot,
} from '../shared/protocol';
import type { AudioAnalyzerTap } from '../shared/audioPlayer';
import { CameraController } from './cameraController';
import { ensureCubismCoreReady } from './cubismCore';
import { ExpressionBlender, type ParameterStoreLike } from './expressionBlender';
import { ProceduralLive2DController, type ProceduralDebugState } from './proceduralEngine';
import { VowelLipSyncAnalyzer } from './vowelLipSync';

interface CubismCoreModelAdapter {
  getParameterValueById(id: string): number;
  setParameterValueById(id: string, value: number, weight?: number): void;
  addParameterValueById(id: string, value: number, weight?: number): void;
  multiplyParameterValueById(id: string, value: number, weight?: number): void;
}

interface Live2DInternalModelLike {
  coreModel: CubismCoreModelAdapter;
  eyeBlink?: unknown;
  breath?: unknown;
  focusController?: { focus: (x: number, y: number, instant?: boolean) => void };
  motionManager?: {
    expressionManager?: unknown;
  };
  updateNaturalMovements: (dt: number, now: number) => void;
}

interface Live2DDisplayModelLike extends PIXI.Container {
  internalModel: Live2DInternalModelLike;
  anchor: PIXI.ObservablePoint;
  width: number;
  height: number;
  autoInteract?: boolean;
  destroy(options?: { children?: boolean; texture?: boolean; baseTexture?: boolean }): void;
}

export interface Live2DStageEngineOptions {
  container: HTMLElement;
  cubismCoreUrl: string;
  modelJsonUrl: string;
  transparent: boolean;
  lipSyncMode: LipSyncMode;
  getAudioTap: () => AudioAnalyzerTap | null;
  onReady?: (info: { cubismCoreVersion: string; width: number; height: number }) => void;
  onError?: (error: Error) => void;
}

function createCoreParamStore(coreModel: CubismCoreModelAdapter): ParameterStoreLike {
  return {
    get: (id: string) => coreModel.getParameterValueById(id),
    set: (id: string, value: number) => coreModel.setParameterValueById(id, value),
    add: (id: string, delta: number) => coreModel.addParameterValueById(id, delta),
    multiply: (id: string, factor: number) => coreModel.multiplyParameterValueById(id, factor),
  };
}

/**
 * Orchestrates PixiJS v7 WebGL canvas, Live2D Cubism 4/6 model loading,
 * physics-preserving procedural motion injection, smooth camera presets,
 * and transparent OBS background switching.
 */
export class Live2DStageEngine {
  private readonly options: Live2DStageEngineOptions;
  private app: PIXI.Application | null = null;
  private model: Live2DDisplayModelLike | null = null;
  private resizeObserver: ResizeObserver | null = null;
  private disposed = false;

  private readonly expressionBlender = new ExpressionBlender();
  private readonly procedural: ProceduralLive2DController;
  private readonly lipSync = new VowelLipSyncAnalyzer();
  private readonly camera = new CameraController();

  private baseModelWidth = 1000;
  private baseModelHeight = 1500;
  private transparent = false;

  constructor(options: Live2DStageEngineOptions) {
    this.options = options;
    this.transparent = options.transparent;
    this.procedural = new ProceduralLive2DController(this.expressionBlender);
    this.procedural.setLipSyncMode(options.lipSyncMode);
  }

  public async mount(): Promise<void> {
    try {
      const coreVerNum = await ensureCubismCoreReady(this.options.cubismCoreUrl);
      if (this.disposed) return;

      // Dynamic import AFTER window.Live2DCubismCore is loaded, initialized, and shimmed
      const { Live2DModel } = await import('pixi-live2d-display-lipsyncpatch/cubism4');
      if (this.disposed) return;

      Live2DModel.registerTicker(PIXI.Ticker);

      const width = Math.max(320, this.options.container.clientWidth || window.innerWidth);
      const height = Math.max(240, this.options.container.clientHeight || window.innerHeight);

      const app = new PIXI.Application({
        width,
        height,
        backgroundAlpha: 0,
        antialias: true,
        autoDensity: true,
        resolution: Math.min(window.devicePixelRatio || 1, 2),
        powerPreference: 'high-performance',
        preserveDrawingBuffer: false,
      });

      if (this.disposed) {
        app.destroy(true);
        return;
      }

      this.app = app;
      const view = app.view as HTMLCanvasElement;
      view.style.width = '100%';
      view.style.height = '100%';
      view.style.display = 'block';
      view.style.background = 'transparent';
      this.options.container.innerHTML = '';
      this.options.container.appendChild(view);

      // Load expression JSON definitions alongside Live2D model
      await this.expressionBlender.loadFromModelBase(this.options.modelJsonUrl);
      if (this.disposed) return;

      const loadedModel = (await Live2DModel.from(this.options.modelJsonUrl, {
        autoInteract: false,
        autoUpdate: true,
      })) as unknown as Live2DDisplayModelLike;

      if (this.disposed) {
        loadedModel.destroy();
        return;
      }

      this.model = loadedModel;
      this.baseModelWidth = loadedModel.width || 3328;
      this.baseModelHeight = loadedModel.height || 4992;
      loadedModel.anchor.set(0.5, 0.5);

      // Hook right BEFORE physics.evaluate() inside Cubism4InternalModel.update()
      const internal = loadedModel.internalModel;
      internal.eyeBlink = undefined;
      internal.breath = undefined;
      if (internal.motionManager) {
        internal.motionManager.expressionManager = undefined;
      }
      if (internal.focusController) {
        internal.focusController.focus(0, 0, true);
      }

      const paramStore = createCoreParamStore(internal.coreModel);
      internal.updateNaturalMovements = (dtMs: number) => {
        const dtSec = Math.max(0, Math.min(0.08, dtMs / 1000));
        const tap = this.options.getAudioTap();
        let lipFrame;
        if (tap && tap.isPlaying) {
          tap.analyser.getByteTimeDomainData(tap.timeDomain);
          tap.analyser.getByteFrequencyData(tap.freqData);
          lipFrame = this.lipSync.updateFromSamples(
            tap.timeDomain,
            tap.freqData,
            tap.sampleRate,
            tap.fftSize,
            dtSec,
            this.procedural.getLipSyncMode(),
          );
        } else {
          lipFrame = this.lipSync.updateSilent(dtSec);
        }
        this.procedural.applyFrame(paramStore, dtSec, lipFrame);
      };

      app.stage.addChild(loadedModel);

      // Apply camera transform every Pixi tick
      app.ticker.add(() => {
        if (!this.app || !this.model) return;
        const dtSec = Math.min(0.08, this.app.ticker.deltaMS / 1000);
        this.applyModelLayout(dtSec);
      });

      this.applyModelLayout(0.016);
      this.applyTransparentClass(this.transparent);

      this.resizeObserver = new ResizeObserver(() => {
        this.handleResize();
      });
      this.resizeObserver.observe(this.options.container);
      window.addEventListener('resize', this.handleResize);

      const coreVersionStr = `0x${coreVerNum.toString(16)}`;
      this.options.onReady?.({
        cubismCoreVersion: coreVersionStr,
        width: this.baseModelWidth,
        height: this.baseModelHeight,
      });
    } catch (err) {
      const error = err instanceof Error ? err : new Error(String(err));
      this.options.onError?.(error);
    }
  }

  public applySnapshot(snapshot: StageSnapshot, immediateCamera = false): void {
    this.setExpression(snapshot.expression);
    this.setCamera(snapshot.camera, immediateCamera);
    this.setTransparent(snapshot.transparent);
    this.setLipSyncMode(snapshot.lip_sync_mode);
    if (snapshot.gaze) {
      this.setGaze(snapshot.gaze.target, snapshot.gaze.x, snapshot.gaze.y);
    }
  }

  public setExpression(expr: ExpressionKey): void {
    this.procedural.setExpression(expr);
  }

  public triggerMotion(motion: MotionKey, intensity = 1.0, durationMs?: number): void {
    this.procedural.triggerMotion(motion, intensity, durationMs);
  }

  public setCamera(camera: Partial<CameraState>, immediate = false): void {
    this.camera.applyCameraState(camera, immediate);
  }

  public setTransparent(enabled: boolean): void {
    this.transparent = enabled;
    this.applyTransparentClass(enabled);
  }

  public setLipSyncMode(mode: LipSyncMode): void {
    this.procedural.setLipSyncMode(mode);
  }

  public setGaze(target: GazeTarget, x?: number, y?: number): void {
    this.procedural.setGazeTarget(target, x, y);
  }

  public getDebugState(): ProceduralDebugState {
    return this.procedural.getDebugState();
  }

  public dispose(): void {
    this.disposed = true;
    window.removeEventListener('resize', this.handleResize);
    if (this.resizeObserver) {
      this.resizeObserver.disconnect();
      this.resizeObserver = null;
    }
    this.applyTransparentClass(false);
    if (this.model) {
      this.model.destroy({ children: true, texture: true, baseTexture: true });
      this.model = null;
    }
    if (this.app) {
      this.app.destroy(true, { children: true });
      this.app = null;
    }
  }

  private handleResize = (): void => {
    if (!this.app) return;
    const width = Math.max(320, this.options.container.clientWidth || window.innerWidth);
    const height = Math.max(240, this.options.container.clientHeight || window.innerHeight);
    this.app.renderer.resize(width, height);
    this.applyModelLayout(0);
  };

  private applyModelLayout(dtSec: number): void {
    if (!this.app || !this.model) return;
    const viewW = this.app.screen.width;
    const viewH = this.app.screen.height;

    const punch = this.procedural.getCameraPunch();
    const cam = this.camera.step(dtSec, punch);

    // Base framing: bust scale 1.0 makes model fill ~1.35x viewport height centered on upper body
    const fitByHeight = (viewH * 1.32) / this.baseModelHeight;
    const fitByWidth = (viewW * 1.05) / this.baseModelWidth;
    const baseFit = Math.min(fitByHeight, fitByWidth * 1.35);

    const finalScale = Math.max(0.05, baseFit * cam.scale);
    this.model.scale.set(finalScale, finalScale);

    // Normalized x/y offsets: +x moves right, +y frames higher on character (moves model down)
    const centerX = viewW * (0.5 + cam.x);
    const centerY = viewH * (0.64 + cam.y * 0.55);
    this.model.position.set(centerX, centerY);
  }

  private applyTransparentClass(enabled: boolean): void {
    document.documentElement.classList.toggle('stage-transparent', enabled);
    document.body.classList.toggle('stage-transparent', enabled);
  }
}
