import type { LipSyncMode } from '../shared/protocol';

export interface VowelLipSyncFrame {
  mouthOpenY: number;
  a: number;
  i: number;
  u: number;
  e: number;
  o: number;
  silence: number;
  rms: number;
}

function clamp(v: number, min: number, max: number): number {
  return v < min ? min : v > max ? max : v;
}

function smoothExp(current: number, target: number, dtSec: number, attackRate: number, releaseRate: number): number {
  const rate = target > current ? attackRate : releaseRate;
  const alpha = 1 - Math.exp(-rate * Math.max(0, dtSec));
  return current + (target - current) * alpha;
}

function bandEnergy(
  freqData: Uint8Array,
  sampleRate: number,
  fftSize: number,
  lowHz: number,
  highHz: number,
): number {
  const binHz = sampleRate / fftSize;
  const startBin = Math.max(1, Math.floor(lowHz / binHz));
  const endBin = Math.min(freqData.length - 1, Math.ceil(highHz / binHz));
  if (endBin < startBin) return 0;

  let sum = 0;
  let count = 0;
  for (let b = startBin; b <= endBin; b++) {
    const mag = freqData[b] / 255;
    sum += mag * mag;
    count++;
  }
  return count > 0 ? Math.sqrt(sum / count) : 0;
}

export function computeRmsFromTimeDomain(timeDomain: Uint8Array): number {
  if (timeDomain.length === 0) return 0;
  let sumSq = 0;
  for (let i = 0; i < timeDomain.length; i++) {
    const centered = (timeDomain[i] - 128) / 128;
    sumSq += centered * centered;
  }
  return Math.sqrt(sumSq / timeDomain.length);
}

/**
 * Real-time five-vowel formant-approximation lip-sync analyzer.
 * Maps RMS + F1/F2/F3 frequency-band ratios into smooth ParamMouthOpenY +
 * ParamA / ParamI / ParamU / ParamE / ParamO + ParamSilence weights.
 */
export class VowelLipSyncAnalyzer {
  private state: VowelLipSyncFrame = {
    mouthOpenY: 0,
    a: 0,
    i: 0,
    u: 0,
    e: 0,
    o: 0,
    silence: 1,
    rms: 0,
  };

  public reset(): void {
    this.state = {
      mouthOpenY: 0,
      a: 0,
      i: 0,
      u: 0,
      e: 0,
      o: 0,
      silence: 1,
      rms: 0,
    };
  }

  public getCurrent(): VowelLipSyncFrame {
    return { ...this.state };
  }

  public updateSilent(dtSec: number): VowelLipSyncFrame {
    this.state.mouthOpenY = smoothExp(this.state.mouthOpenY, 0, dtSec, 22, 13);
    this.state.a = smoothExp(this.state.a, 0, dtSec, 20, 13);
    this.state.i = smoothExp(this.state.i, 0, dtSec, 20, 13);
    this.state.u = smoothExp(this.state.u, 0, dtSec, 20, 13);
    this.state.e = smoothExp(this.state.e, 0, dtSec, 20, 13);
    this.state.o = smoothExp(this.state.o, 0, dtSec, 20, 13);
    this.state.silence = clamp(1 - this.state.mouthOpenY * 1.4, 0, 1);
    this.state.rms = smoothExp(this.state.rms, 0, dtSec, 20, 16);
    return { ...this.state };
  }

  public updateFromSamples(
    timeDomain: Uint8Array,
    freqData: Uint8Array,
    sampleRate: number,
    fftSize: number,
    dtSec: number,
    mode: LipSyncMode = 'vowel_hybrid',
  ): VowelLipSyncFrame {
    const rms = computeRmsFromTimeDomain(timeDomain);
    const noiseFloor = 0.015;
    const ceiling = 0.24;
    const gated = clamp((rms - noiseFloor) / (ceiling - noiseFloor), 0, 1);
    const targetOpen = gated > 0 ? Math.pow(gated, 0.72) : 0;

    let targetA = 0;
    let targetI = 0;
    let targetU = 0;
    let targetE = 0;
    let targetO = 0;

    if (mode === 'vowel_hybrid' && targetOpen > 0.025) {
      const eLow = bandEnergy(freqData, sampleRate, fftSize, 180, 440);
      const eMidLow = bandEnergy(freqData, sampleRate, fftSize, 440, 860);
      const eMid = bandEnergy(freqData, sampleRate, fftSize, 860, 1520);
      const eHighMid = bandEnergy(freqData, sampleRate, fftSize, 1520, 2250);
      const eHigh = bandEnergy(freqData, sampleRate, fftSize, 2250, 3800);

      const total = eLow + eMidLow + eMid + eHighMid + eHigh + 1e-5;
      const rLow = eLow / total;
      const rMidLow = eMidLow / total;
      const rMid = eMid / total;
      const rHighMid = eHighMid / total;
      const rHigh = eHigh / total;

      // Approximate Japanese/Chinese 5-vowel F1/F2 spectral signatures
      const sA = Math.max(0, (rMidLow * 0.65 + rMid * 0.68) * (1 - rHigh * 0.55) * (1 - rLow * 0.35));
      const sI = Math.max(0, (rHigh * 0.95 + rHighMid * 0.35 + rLow * 0.28) * (1 - rMid * 0.6));
      const sU = Math.max(0, (rLow * 0.98 + rMidLow * 0.2) * (1 - (rHighMid + rHigh) * 0.8));
      const sE = Math.max(0, (rHighMid * 0.85 + rMidLow * 0.42) * (1 - rLow * 0.35));
      const sO = Math.max(0, (rMidLow * 0.62 + rMid * 0.38 + rLow * 0.36) * (1 - (rHighMid + rHigh) * 0.72));

      // Sharpen winning vowel slightly while keeping soft co-articulation blend
      const pA = Math.pow(sA, 1.75);
      const pI = Math.pow(sI, 1.75);
      const pU = Math.pow(sU, 1.75);
      const pE = Math.pow(sE, 1.75);
      const pO = Math.pow(sO, 1.75);
      const pSum = pA + pI + pU + pE + pO + 1e-6;

      const shapeGain = clamp(targetOpen * 1.15, 0, 1);
      targetA = (pA / pSum) * shapeGain;
      targetI = (pI / pSum) * shapeGain;
      targetU = (pU / pSum) * shapeGain;
      targetE = (pE / pSum) * shapeGain;
      targetO = (pO / pSum) * shapeGain;
    }

    this.state.rms = smoothExp(this.state.rms, rms, dtSec, 28, 16);
    this.state.mouthOpenY = smoothExp(this.state.mouthOpenY, targetOpen, dtSec, 26, 15);
    this.state.a = smoothExp(this.state.a, targetA, dtSec, 22, 13);
    this.state.i = smoothExp(this.state.i, targetI, dtSec, 22, 13);
    this.state.u = smoothExp(this.state.u, targetU, dtSec, 22, 13);
    this.state.e = smoothExp(this.state.e, targetE, dtSec, 22, 13);
    this.state.o = smoothExp(this.state.o, targetO, dtSec, 22, 13);
    this.state.silence = clamp(1 - this.state.mouthOpenY * 1.4, 0, 1);

    return { ...this.state };
  }
}
