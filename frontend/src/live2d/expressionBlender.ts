import { EXPRESSION_META_LIST, type ExpressionKey } from '../shared/protocol';

export interface ExpressionParameterDef {
  Id: string;
  Value: number;
  Blend: 'Add' | 'Multiply' | 'Overwrite';
}

export interface ExpressionJsonDef {
  Type?: string;
  FadeInTime?: number;
  FadeOutTime?: number;
  Parameters: ExpressionParameterDef[];
}

export interface ParameterStoreLike {
  get(id: string): number;
  set(id: string, value: number): void;
  add(id: string, delta: number): void;
  multiply(id: string, factor: number): void;
}

function smoothstep(x: number): number {
  const t = x < 0 ? 0 : x > 1 ? 1 : x;
  return t * t * (3 - 2 * t);
}

/**
 * Loads and crossfades all 8 model_gemini `.exp3.json` expressions with exact
 * Cubism FadeInTime/FadeOutTime semantics and `Overwrite` / `Add` / `Multiply`
 * blend modes. Exposes `getHappyWeight()` so procedural blinking & mouth clamp
 * cooperate seamlessly with `happy.exp3.json`.
 */
export class ExpressionBlender {
  private readonly defs = new Map<ExpressionKey, ExpressionJsonDef>();
  private readonly weights = new Map<ExpressionKey, number>();
  private activeExpression: ExpressionKey = 'normal';

  constructor(initialDefs?: Partial<Record<ExpressionKey, ExpressionJsonDef>>) {
    for (const meta of EXPRESSION_META_LIST) {
      if (meta.key !== 'normal') {
        this.weights.set(meta.key, 0);
      }
    }
    if (initialDefs) {
      for (const [key, def] of Object.entries(initialDefs)) {
        if (def) {
          this.defs.set(key as ExpressionKey, def);
        }
      }
    }
  }

  public async loadFromModelBase(modelJsonUrl: string): Promise<void> {
    const baseDir = modelJsonUrl.slice(0, modelJsonUrl.lastIndexOf('/') + 1);
    const fetches = EXPRESSION_META_LIST.filter((m) => m.file !== null).map(async (meta) => {
      const url = `${baseDir}${meta.file}`;
      const res = await fetch(url);
      if (!res.ok) {
        throw new Error(`Failed to fetch expression ${url}: HTTP ${res.status}`);
      }
      const parsed = (await res.json()) as ExpressionJsonDef;
      this.defs.set(meta.key, parsed);
    });
    await Promise.all(fetches);
  }

  public setExpression(next: ExpressionKey): void {
    this.activeExpression = next;
  }

  public getActiveExpression(): ExpressionKey {
    return this.activeExpression;
  }

  public getWeight(key: ExpressionKey): number {
    if (key === 'normal') {
      let maxOther = 0;
      for (const w of this.weights.values()) {
        if (w > maxOther) maxOther = w;
      }
      return Math.max(0, 1 - maxOther);
    }
    return smoothstep(this.weights.get(key) ?? 0);
  }

  public getHappyWeight(): number {
    return this.getWeight('happy');
  }

  public shouldPauseAutoBlink(): boolean {
    return this.activeExpression === 'happy' || this.getHappyWeight() > 0.04;
  }

  public step(dtSec: number): void {
    const dt = Math.max(0, Math.min(0.1, dtSec));
    for (const [key, rawWeight] of this.weights.entries()) {
      const def = this.defs.get(key);
      const fadeIn = Math.max(0.05, def?.FadeInTime ?? 0.25);
      const fadeOut = Math.max(0.05, def?.FadeOutTime ?? 0.25);

      if (key === this.activeExpression) {
        const next = Math.min(1, rawWeight + dt / fadeIn);
        this.weights.set(key, next);
      } else if (rawWeight > 0) {
        const next = Math.max(0, rawWeight - dt / fadeOut);
        this.weights.set(key, next);
      }
    }
  }

  public applyToStore(store: ParameterStoreLike): void {
    for (const [key, rawWeight] of this.weights.entries()) {
      if (rawWeight <= 0.0001) continue;
      const def = this.defs.get(key);
      if (!def) continue;

      const w = smoothstep(rawWeight);
      for (const param of def.Parameters) {
        if (param.Blend === 'Overwrite') {
          const cur = store.get(param.Id);
          store.set(param.Id, cur * (1 - w) + param.Value * w);
        } else if (param.Blend === 'Add') {
          store.add(param.Id, param.Value * w);
        } else if (param.Blend === 'Multiply') {
          store.multiply(param.Id, 1 + (param.Value - 1) * w);
        }
      }
    }
  }
}
