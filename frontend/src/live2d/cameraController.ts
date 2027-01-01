import type { CameraPreset, CameraState } from '../shared/protocol';

export const CAMERA_PRESET_MAP: Record<CameraPreset, { scale: number; x: number; y: number }> = {
  closeup: { scale: 1.48, x: 0.0, y: 0.24 },
  bust: { scale: 1.0, x: 0.0, y: 0.06 },
  full: { scale: 0.68, x: 0.0, y: -0.02 },
  corner_right: { scale: 0.72, x: 0.31, y: 0.06 },
  corner_left: { scale: 0.72, x: -0.31, y: 0.06 },
};

export interface CameraTransformSample {
  scale: number;
  x: number;
  y: number;
}

function easeOutCubic(t: number): number {
  const c = t < 0 ? 0 : t > 1 ? 1 : t;
  return 1 - Math.pow(1 - c, 3);
}

/**
 * Smoothly interpolates camera scale and normalized screen offsets (x, y)
 * between presets/custom targets, plus transient motion punch offsets
 * (for `lean_in` / `surprised` / `celebrate`).
 */
export class CameraController {
  private current: CameraTransformSample = { ...CAMERA_PRESET_MAP.bust };
  private from: CameraTransformSample = { ...CAMERA_PRESET_MAP.bust };
  private target: CameraTransformSample = { ...CAMERA_PRESET_MAP.bust };
  private elapsedSec = 1;
  private durationSec = 0.6;
  private activePreset: CameraPreset = 'bust';

  public getPreset(): CameraPreset {
    return this.activePreset;
  }

  public applyCameraState(cam: Partial<CameraState>, immediate = false): void {
    const preset = cam.preset ?? this.activePreset;
    const base = CAMERA_PRESET_MAP[preset] ?? CAMERA_PRESET_MAP.bust;
    this.activePreset = preset;

    const nextTarget: CameraTransformSample = {
      scale: typeof cam.scale === 'number' ? cam.scale : base.scale,
      x: typeof cam.x === 'number' ? cam.x : base.x,
      y: typeof cam.y === 'number' ? cam.y : base.y,
    };

    if (immediate || (cam.duration_ms ?? 600) <= 0) {
      this.from = { ...nextTarget };
      this.target = { ...nextTarget };
      this.current = { ...nextTarget };
      this.durationSec = 0.001;
      this.elapsedSec = 1;
      return;
    }

    this.from = { ...this.current };
    this.target = nextTarget;
    this.durationSec = Math.max(0.08, (cam.duration_ms ?? 600) / 1000);
    this.elapsedSec = 0;
  }

  public step(
    dtSec: number,
    punch?: { scaleOffset: number; xOffset: number; yOffset: number },
  ): CameraTransformSample {
    if (this.elapsedSec < this.durationSec) {
      this.elapsedSec = Math.min(this.durationSec, this.elapsedSec + Math.max(0, dtSec));
      const t = easeOutCubic(this.elapsedSec / this.durationSec);
      this.current = {
        scale: this.from.scale + (this.target.scale - this.from.scale) * t,
        x: this.from.x + (this.target.x - this.from.x) * t,
        y: this.from.y + (this.target.y - this.from.y) * t,
      };
    }

    return {
      scale: this.current.scale + (punch?.scaleOffset ?? 0),
      x: this.current.x + (punch?.xOffset ?? 0),
      y: this.current.y + (punch?.yOffset ?? 0),
    };
  }
}
