import React, { useEffect, useRef } from 'react';
import type { ParticlePreset, ParticlesState } from '../shared/protocol';

export interface ParticleBurstTrigger {
  id: string;
  preset: ParticlePreset;
  count?: number;
}

export interface ParticleLayerProps {
  particles: ParticlesState;
  burst?: ParticleBurstTrigger | null;
}

interface SimParticle {
  kind: Exclude<ParticlePreset, 'none'>;
  x: number;
  y: number;
  vx: number;
  vy: number;
  size: number;
  alpha: number;
  color: string;
  rotation: number;
  vRot: number;
  phase: number;
  swayAmp: number;
  swayFreq: number;
  aspect: number;
  trailLen: number;
  life: number;
  maxLife: number; // <= 0 means persistent looping particle
}

const MATRIX_GLYPHS = '01アイウエオカキクケコサシスセソタチツテトλΔ∑πΩ';
const CONFETTI_COLORS = ['#38bdf8', '#f472b6', '#fbbf24', '#34d399', '#a78bfa', '#fb7185', '#f8fafc'];
const BOKEH_COLORS = ['rgba(56, 189, 248,', 'rgba(167, 139, 250,', 'rgba(251, 191, 36,', 'rgba(244, 114, 182,'];
const HEART_COLORS = ['#fb7185', '#f472b6', '#f43f5e', '#fda4af', '#ec4899'];
const STAR_COLORS = ['#f8fafc', '#bae6fd', '#ddd6fe', '#fef08a'];
const SAKURA_COLORS = ['#fbcfe8', '#f9a8d4', '#fce7f3', '#fda4af'];

function rand(min: number, max: number): number {
  return min + Math.random() * (max - min);
}

function pick<T>(arr: readonly T[]): T {
  return arr[Math.floor(Math.random() * arr.length)];
}

function targetPersistentCount(preset: ParticlePreset, density: number): number {
  const clamped = Number.isFinite(density) ? Math.max(0, Math.min(1, density)) : 0;
  if (preset === 'none' || clamped <= 0) return 0;

  switch (preset) {
    case 'starlight':
      return Math.round(16 + clamped * 94);
    case 'matrix':
      return Math.round(10 + clamped * 44);
    case 'bokeh':
      return Math.round(7 + clamped * 26);
    case 'sakura':
      return Math.round(12 + clamped * 52);
    case 'snow':
      return Math.round(18 + clamped * 92);
    case 'confetti':
      return Math.round(18 + clamped * 76);
    case 'hearts':
      return Math.round(10 + clamped * 44);
    default:
      return 0;
  }
}

function createPersistentParticle(
  preset: Exclude<ParticlePreset, 'none'>,
  width: number,
  height: number,
  randomY: boolean,
): SimParticle {
  const base: SimParticle = {
    kind: preset,
    x: rand(0, width),
    y: randomY ? rand(0, height) : -24,
    vx: 0,
    vy: 0,
    size: 8,
    alpha: 0.7,
    color: '#ffffff',
    rotation: rand(0, Math.PI * 2),
    vRot: rand(-1.5, 1.5),
    phase: rand(0, Math.PI * 2),
    swayAmp: rand(12, 32),
    swayFreq: rand(0.8, 2.0),
    aspect: rand(0.45, 0.85),
    trailLen: 10,
    life: 0,
    maxLife: 0,
  };

  switch (preset) {
    case 'starlight':
      return {
        ...base,
        y: randomY ? rand(0, height) : height + 16,
        vx: rand(-10, 14),
        vy: rand(-22, -7),
        size: rand(2.2, 6.5),
        alpha: rand(0.45, 0.95),
        color: pick(STAR_COLORS),
        vRot: rand(-0.6, 0.6),
        swayAmp: rand(4, 14),
        swayFreq: rand(1.2, 3.2),
      };

    case 'matrix':
      return {
        ...base,
        x: Math.floor(rand(0, Math.max(1, width / 22))) * 22 + 10,
        y: randomY ? rand(-height * 0.4, height) : rand(-180, -20),
        vx: 0,
        vy: rand(110, 250),
        size: rand(13, 17),
        alpha: rand(0.4, 0.78),
        color: Math.random() > 0.25 ? '#22d3ee' : '#34d399',
        trailLen: Math.floor(rand(6, 14)),
      };

    case 'bokeh':
      return {
        ...base,
        y: randomY ? rand(0, height) : height + 80,
        vx: rand(-12, 12),
        vy: rand(-18, -6),
        size: rand(24, 72),
        alpha: rand(0.12, 0.34),
        color: pick(BOKEH_COLORS),
        swayAmp: rand(10, 24),
        swayFreq: rand(0.3, 0.8),
      };

    case 'sakura':
      return {
        ...base,
        y: randomY ? rand(0, height) : rand(-40, -10),
        vx: rand(14, 42),
        vy: rand(34, 78),
        size: rand(8, 16),
        alpha: rand(0.65, 0.92),
        color: pick(SAKURA_COLORS),
        vRot: rand(-2.2, 2.2),
        swayAmp: rand(18, 42),
        swayFreq: rand(1.1, 2.4),
      };

    case 'snow':
      return {
        ...base,
        y: randomY ? rand(0, height) : rand(-30, -6),
        vx: rand(-10, 14),
        vy: rand(26, 78),
        size: rand(2.4, 7.2),
        alpha: rand(0.48, 0.92),
        color: '#f0f9ff',
        vRot: rand(-0.9, 0.9),
        swayAmp: rand(10, 28),
        swayFreq: rand(0.7, 1.8),
      };

    case 'confetti':
      return {
        ...base,
        y: randomY ? rand(0, height) : rand(-35, -8),
        vx: rand(-24, 24),
        vy: rand(75, 165),
        size: rand(8, 14),
        alpha: rand(0.78, 0.98),
        color: pick(CONFETTI_COLORS),
        vRot: rand(-5.5, 5.5),
        swayAmp: rand(14, 34),
        swayFreq: rand(1.8, 3.6),
      };

    case 'hearts':
      return {
        ...base,
        y: randomY ? rand(0, height) : height + rand(12, 48),
        vx: rand(-14, 14),
        vy: rand(-68, -32),
        size: rand(9, 18),
        alpha: rand(0.6, 0.94),
        color: pick(HEART_COLORS),
        vRot: rand(-0.7, 0.7),
        swayAmp: rand(16, 36),
        swayFreq: rand(1.2, 2.6),
      };
  }
}

function createBurstParticles(
  preset: Exclude<ParticlePreset, 'none'>,
  width: number,
  height: number,
  count: number,
): SimParticle[] {
  const result: SimParticle[] = [];
  const originX = width * 0.76;
  const originY = height * 0.22;

  for (let i = 0; i < count; i++) {
    const angle = rand(-Math.PI * 0.95, Math.PI * 0.35);
    const speed = rand(140, 460);
    const p = createPersistentParticle(preset, width, height, false);
    p.x = originX + rand(-140, 90);
    p.y = originY + rand(-40, 60);
    p.vx = Math.cos(angle) * speed;
    p.vy = Math.sin(angle) * speed - (preset === 'hearts' ? 70 : 120);
    p.life = 0;
    p.maxLife = rand(2.2, 3.9);
    if (preset === 'confetti') {
      p.size = rand(9, 15);
      p.vRot = rand(-8, 8);
    } else if (preset === 'starlight') {
      p.size = rand(4.5, 9.5);
    } else if (preset === 'hearts') {
      p.size = rand(11, 20);
    }
    result.push(p);
  }
  return result;
}

function drawFourPointStar(ctx: CanvasRenderingContext2D, r: number): void {
  ctx.beginPath();
  for (let i = 0; i < 8; i++) {
    const radius = i % 2 === 0 ? r : r * 0.34;
    const angle = (i * Math.PI) / 4;
    const px = Math.cos(angle) * radius;
    const py = Math.sin(angle) * radius;
    if (i === 0) ctx.moveTo(px, py);
    else ctx.lineTo(px, py);
  }
  ctx.closePath();
  ctx.fill();
}

function drawHeart(ctx: CanvasRenderingContext2D, size: number): void {
  const s = size * 0.55;
  ctx.beginPath();
  ctx.moveTo(0, s * 0.45);
  ctx.bezierCurveTo(-s * 1.15, -s * 0.35, -s * 0.65, -s * 1.25, 0, -s * 0.55);
  ctx.bezierCurveTo(s * 0.65, -s * 1.25, s * 1.15, -s * 0.35, 0, s * 0.45);
  ctx.closePath();
  ctx.fill();
}

function drawSakuraPetal(ctx: CanvasRenderingContext2D, size: number): void {
  const w = size * 0.58;
  const h = size;
  ctx.beginPath();
  ctx.moveTo(0, h * 0.5);
  ctx.bezierCurveTo(-w, h * 0.15, -w * 0.9, -h * 0.45, -w * 0.18, -h * 0.5);
  ctx.lineTo(0, -h * 0.32);
  ctx.lineTo(w * 0.18, -h * 0.5);
  ctx.bezierCurveTo(w * 0.9, -h * 0.45, w, h * 0.15, 0, h * 0.5);
  ctx.closePath();
  ctx.fill();
}

function renderParticle(ctx: CanvasRenderingContext2D, p: SimParticle, elapsed: number): void {
  const fadeFactor =
    p.maxLife > 0 ? Math.max(0, Math.min(1, 1 - Math.pow(p.life / p.maxLife, 1.8))) : 1;
  const baseAlpha = p.alpha * fadeFactor;
  if (baseAlpha <= 0.01) return;

  switch (p.kind) {
    case 'starlight': {
      const twinkle = 0.5 + 0.5 * Math.sin(elapsed * p.swayFreq * 2.2 + p.phase);
      ctx.save();
      ctx.translate(p.x, p.y);
      ctx.rotate(p.rotation);
      ctx.globalAlpha = baseAlpha * (0.45 + twinkle * 0.55);
      ctx.fillStyle = p.color;
      ctx.shadowColor = p.color;
      ctx.shadowBlur = p.size * 2.2;
      drawFourPointStar(ctx, p.size * (0.8 + twinkle * 0.35));
      ctx.restore();
      break;
    }

    case 'matrix': {
      ctx.save();
      ctx.font = `600 ${Math.round(p.size)}px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`;
      ctx.textAlign = 'center';
      const stepY = p.size * 1.15;
      for (let t = 0; t < p.trailLen; t++) {
        const ty = p.y - t * stepY;
        const trailAlpha = baseAlpha * (1 - t / p.trailLen) * (t === 0 ? 1 : 0.72);
        if (trailAlpha <= 0.02) continue;
        ctx.globalAlpha = trailAlpha;
        ctx.fillStyle = t === 0 ? '#e0f2fe' : p.color;
        const charIdx = (Math.floor(elapsed * 8 + p.phase * 5) + t) % MATRIX_GLYPHS.length;
        ctx.fillText(MATRIX_GLYPHS[charIdx], p.x, ty);
      }
      ctx.restore();
      break;
    }

    case 'bokeh': {
      ctx.save();
      const grad = ctx.createRadialGradient(p.x, p.y, p.size * 0.1, p.x, p.y, p.size);
      grad.addColorStop(0, `${p.color} ${(baseAlpha * 0.95).toFixed(3)})`);
      grad.addColorStop(0.62, `${p.color} ${(baseAlpha * 0.45).toFixed(3)})`);
      grad.addColorStop(1, `${p.color} 0)`);
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(p.x, p.y, p.size, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
      break;
    }

    case 'sakura': {
      ctx.save();
      ctx.translate(p.x, p.y);
      ctx.rotate(p.rotation);
      const flutter = 0.55 + 0.45 * Math.cos(elapsed * p.swayFreq * 2.1 + p.phase);
      ctx.scale(flutter, 1);
      ctx.globalAlpha = baseAlpha;
      ctx.fillStyle = p.color;
      drawSakuraPetal(ctx, p.size);
      ctx.restore();
      break;
    }

    case 'snow': {
      ctx.save();
      ctx.translate(p.x, p.y);
      ctx.globalAlpha = baseAlpha;
      ctx.fillStyle = p.color;
      ctx.shadowColor = '#bae6fd';
      ctx.shadowBlur = p.size * 1.4;
      ctx.beginPath();
      ctx.arc(0, 0, p.size * 0.52, 0, Math.PI * 2);
      ctx.fill();
      if (p.size > 5.2) {
        ctx.rotate(p.rotation);
        ctx.strokeStyle = 'rgba(240, 249, 255, 0.72)';
        ctx.lineWidth = 1;
        for (let k = 0; k < 3; k++) {
          ctx.rotate(Math.PI / 3);
          ctx.beginPath();
          ctx.moveTo(-p.size * 0.85, 0);
          ctx.lineTo(p.size * 0.85, 0);
          ctx.stroke();
        }
      }
      ctx.restore();
      break;
    }

    case 'confetti': {
      ctx.save();
      ctx.translate(p.x, p.y);
      ctx.rotate(p.rotation);
      const tumble = Math.cos(elapsed * 5.2 + p.phase);
      ctx.scale(1, Math.max(0.22, Math.abs(tumble)));
      ctx.globalAlpha = baseAlpha;
      ctx.fillStyle = p.color;
      ctx.fillRect(-p.size * 0.5, -p.size * p.aspect * 0.5, p.size, p.size * p.aspect);
      ctx.restore();
      break;
    }

    case 'hearts': {
      ctx.save();
      ctx.translate(p.x, p.y);
      ctx.rotate(Math.sin(elapsed * p.swayFreq + p.phase) * 0.24);
      ctx.globalAlpha = baseAlpha;
      ctx.fillStyle = p.color;
      ctx.shadowColor = p.color;
      ctx.shadowBlur = 10;
      drawHeart(ctx, p.size);
      ctx.restore();
      break;
    }
  }
}

export function ParticleLayer({ particles, burst }: ParticleLayerProps): React.ReactElement {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const persistentRef = useRef<SimParticle[]>([]);
  const burstRef = useRef<SimParticle[]>([]);
  const presetRef = useRef<ParticlePreset>(particles.preset);
  const rafIdRef = useRef<number | null>(null);
  const lastTimeRef = useRef<number>(0);
  const elapsedRef = useRef<number>(0);
  const sizeRef = useRef<{ width: number; height: number; dpr: number }>({
    width: typeof window !== 'undefined' ? window.innerWidth : 1280,
    height: typeof window !== 'undefined' ? window.innerHeight : 720,
    dpr: 1,
  });
  const lastBurstIdRef = useRef<string | null>(null);

  const ensureLoopRef = useRef<() => void>(() => {});

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      const width = Math.max(1, Math.round(rect.width || window.innerWidth));
      const height = Math.max(1, Math.round(rect.height || window.innerHeight));
      const dpr = Math.min(window.devicePixelRatio || 1, 2);

      sizeRef.current = { width, height, dpr };
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    resize();

    let resizeObserver: ResizeObserver | null = null;
    if (typeof ResizeObserver !== 'undefined') {
      resizeObserver = new ResizeObserver(resize);
      resizeObserver.observe(canvas);
    } else {
      window.addEventListener('resize', resize);
    }

    const stopLoopAndClear = () => {
      if (rafIdRef.current !== null) {
        window.cancelAnimationFrame(rafIdRef.current);
        rafIdRef.current = null;
      }
      const { width, height } = sizeRef.current;
      ctx.clearRect(0, 0, width, height);
    };

    const tick = (now: number) => {
      const dt = lastTimeRef.current > 0 ? Math.min(0.05, Math.max(0.001, (now - lastTimeRef.current) / 1000)) : 0.016;
      lastTimeRef.current = now;
      elapsedRef.current += dt;

      const { width, height } = sizeRef.current;
      const persistent = persistentRef.current;
      const bursts = burstRef.current;

      // Zero idle CPU when nothing is active
      if (persistent.length === 0 && bursts.length === 0) {
        stopLoopAndClear();
        return;
      }

      ctx.clearRect(0, 0, width, height);

      // Update & draw persistent particles
      for (let i = 0; i < persistent.length; i++) {
        const p = persistent[i];
        const swayX =
          p.kind === 'matrix'
            ? 0
            : Math.sin(elapsedRef.current * p.swayFreq + p.phase) * p.swayAmp * dt;

        p.x += p.vx * dt + swayX;
        p.y += p.vy * dt;
        p.rotation += p.vRot * dt;

        const margin = p.kind === 'bokeh' ? p.size + 40 : p.kind === 'matrix' ? p.trailLen * p.size * 1.2 + 40 : 48;
        if (p.vy > 0 && p.y - margin > height) {
          persistent[i] = createPersistentParticle(p.kind, width, height, false);
        } else if (p.vy < 0 && p.y + margin < 0) {
          persistent[i] = createPersistentParticle(p.kind, width, height, false);
        } else if (p.x < -margin) {
          p.x = width + margin * 0.5;
        } else if (p.x > width + margin) {
          p.x = -margin * 0.5;
        }

        renderParticle(ctx, persistent[i], elapsedRef.current);
      }

      // Update & draw transient burst particles
      for (let i = bursts.length - 1; i >= 0; i--) {
        const b = bursts[i];
        b.life += dt;
        if (b.life >= b.maxLife) {
          bursts.splice(i, 1);
          continue;
        }
        // Apply air drag & gentle gravity/buoyancy depending on preset
        const drag = Math.pow(0.92, dt * 60);
        b.vx *= drag;
        if (b.kind === 'hearts') {
          b.vy = b.vy * drag - 38 * dt;
        } else if (b.kind === 'starlight') {
          b.vy = b.vy * drag + 45 * dt;
        } else {
          b.vy = b.vy * drag + 220 * dt;
        }
        b.x += b.vx * dt + Math.sin(elapsedRef.current * 4 + b.phase) * 18 * dt;
        b.y += b.vy * dt;
        b.rotation += b.vRot * dt;

        renderParticle(ctx, b, elapsedRef.current);
      }

      if (persistent.length === 0 && bursts.length === 0) {
        stopLoopAndClear();
        return;
      }

      rafIdRef.current = window.requestAnimationFrame(tick);
    };

    const ensureLoop = () => {
      const hasWork = persistentRef.current.length > 0 || burstRef.current.length > 0;
      if (!hasWork) {
        stopLoopAndClear();
        return;
      }
      if (rafIdRef.current === null) {
        lastTimeRef.current = 0;
        rafIdRef.current = window.requestAnimationFrame(tick);
      }
    };

    ensureLoopRef.current = ensureLoop;
    ensureLoop();

    return () => {
      if (rafIdRef.current !== null) {
        window.cancelAnimationFrame(rafIdRef.current);
        rafIdRef.current = null;
      }
      if (resizeObserver) {
        resizeObserver.disconnect();
      } else {
        window.removeEventListener('resize', resize);
      }
    };
  }, []);

  // Reconcile persistent particles on preset or density change
  useEffect(() => {
    const prevPreset = presetRef.current;
    presetRef.current = particles.preset;

    const { width, height } = sizeRef.current;
    const count = targetPersistentCount(particles.preset, particles.density);

    if (particles.preset === 'none' || count === 0) {
      persistentRef.current = [];
      ensureLoopRef.current();
      return;
    }

    if (prevPreset !== particles.preset || persistentRef.current.length === 0) {
      const next: SimParticle[] = [];
      for (let i = 0; i < count; i++) {
        next.push(createPersistentParticle(particles.preset, width, height, true));
      }
      persistentRef.current = next;
    } else if (persistentRef.current.length < count) {
      const toAdd = count - persistentRef.current.length;
      for (let i = 0; i < toAdd; i++) {
        persistentRef.current.push(createPersistentParticle(particles.preset, width, height, true));
      }
    } else if (persistentRef.current.length > count) {
      persistentRef.current.length = count;
    }

    ensureLoopRef.current();
  }, [particles.preset, particles.density]);

  // Spawn transient burst particles without mutating persistent particle state
  useEffect(() => {
    if (!burst || burst.preset === 'none') return;
    if (burst.id === lastBurstIdRef.current) return;
    lastBurstIdRef.current = burst.id;

    const { width, height } = sizeRef.current;
    const burstCount = Math.max(8, Math.min(100, burst.count ?? 42));
    const spawned = createBurstParticles(burst.preset, width, height, burstCount);
    burstRef.current.push(...spawned);

    // Cap total simultaneous burst particles for smooth 60fps under gift storms
    if (burstRef.current.length > 260) {
      burstRef.current.splice(0, burstRef.current.length - 260);
    }

    ensureLoopRef.current();
  }, [burst]);

  return (
    <canvas
      ref={canvasRef}
      className="stage-particle-canvas"
      data-testid="stage-particle-layer"
      data-preset={particles.preset}
      data-density={Number.isFinite(particles.density) ? particles.density.toFixed(2) : '0.00'}
      aria-hidden="true"
    />
  );
}
