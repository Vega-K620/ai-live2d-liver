import React, { useEffect, useRef, useState } from 'react';
import { Crown, Gift, Heart, Sparkles, Star } from 'lucide-react';
import type { GiftFxPayload, GiftTier, ParticlePreset } from '../shared/protocol';
import type { ParticleBurstTrigger } from './ParticleLayer';
import './GiftFxBanner.css';

export interface GiftFxBannerProps {
  incomingGift: GiftFxPayload | null;
  onTriggerBurst?: (burst: ParticleBurstTrigger) => void;
  onActiveGiftChange?: (active: GiftFxPayload | null) => void;
}

interface TierConfig {
  badge: string;
  durationMs: number;
  burstPreset: Exclude<ParticlePreset, 'none'>;
  burstCount: number;
}

const TIER_CONFIG: Record<GiftTier, TierConfig> = {
  small: {
    badge: '感谢投喂',
    durationMs: 4600,
    burstPreset: 'hearts',
    burstCount: 24,
  },
  medium: {
    badge: '人气打赏',
    durationMs: 5000,
    burstPreset: 'starlight',
    burstCount: 38,
  },
  large: {
    badge: '高能大礼',
    durationMs: 5600,
    burstPreset: 'confetti',
    burstCount: 58,
  },
  superchat: {
    badge: 'SUPERCHAT',
    durationMs: 6000,
    burstPreset: 'starlight',
    burstCount: 48,
  },
  guard: {
    badge: '大航海登舰',
    durationMs: 6000,
    burstPreset: 'confetti',
    burstCount: 68,
  },
};

function renderTierIcon(tier: GiftTier): React.ReactElement {
  switch (tier) {
    case 'small':
      return <Heart size={20} />;
    case 'medium':
      return <Gift size={20} />;
    case 'large':
      return <Sparkles size={20} />;
    case 'superchat':
      return <Star size={20} />;
    case 'guard':
      return <Crown size={20} />;
  }
}

export function GiftFxBanner({
  incomingGift,
  onTriggerBurst,
  onActiveGiftChange,
}: GiftFxBannerProps): React.ReactElement | null {
  const [activeGift, setActiveGift] = useState<GiftFxPayload | null>(null);
  const [isExiting, setIsExiting] = useState<boolean>(false);

  const queueRef = useRef<GiftFxPayload[]>([]);
  const seenIdsRef = useRef<string[]>([]);
  const activeGiftRef = useRef<GiftFxPayload | null>(null);
  const lastBurstFxIdRef = useRef<string | null>(null);

  const onTriggerBurstRef = useRef(onTriggerBurst);
  onTriggerBurstRef.current = onTriggerBurst;
  const onActiveGiftChangeRef = useRef(onActiveGiftChange);
  onActiveGiftChangeRef.current = onActiveGiftChange;

  // Enqueue newly received stage.gift_fx payloads (deduplicated by fx_id)
  useEffect(() => {
    if (!incomingGift || !incomingGift.fx_id) return;
    if (seenIdsRef.current.includes(incomingGift.fx_id)) return;

    seenIdsRef.current.push(incomingGift.fx_id);
    if (seenIdsRef.current.length > 100) {
      seenIdsRef.current.shift();
    }

    if (!activeGiftRef.current) {
      activeGiftRef.current = incomingGift;
      setIsExiting(false);
      setActiveGift(incomingGift);
    } else {
      queueRef.current.push(incomingGift);
      if (queueRef.current.length > 20) {
        queueRef.current.shift();
      }
    }
  }, [incomingGift]);

  // Manage active gift display lifecycle, burst linkage, and queue progression
  useEffect(() => {
    activeGiftRef.current = activeGift;
    onActiveGiftChangeRef.current?.(activeGift);

    if (!activeGift) return;

    const cfg = TIER_CONFIG[activeGift.tier] ?? TIER_CONFIG.small;

    if (lastBurstFxIdRef.current !== activeGift.fx_id) {
      lastBurstFxIdRef.current = activeGift.fx_id;
      onTriggerBurstRef.current?.({
        id: activeGift.fx_id,
        preset: cfg.burstPreset,
        count: cfg.burstCount,
      });
    }

    const exitLeadMs = 380;
    const exitDelay = Math.max(800, cfg.durationMs - exitLeadMs);

    const exitTimer = window.setTimeout(() => {
      setIsExiting(true);
    }, exitDelay);

    const dismissTimer = window.setTimeout(() => {
      const next = queueRef.current.shift() ?? null;
      activeGiftRef.current = next;
      setIsExiting(false);
      setActiveGift(next);
    }, cfg.durationMs);

    return () => {
      window.clearTimeout(exitTimer);
      window.clearTimeout(dismissTimer);
    };
  }, [activeGift]);

  if (!activeGift) {
    return null;
  }

  const cfg = TIER_CONFIG[activeGift.tier] ?? TIER_CONFIG.small;
  const trimmedMessage = activeGift.message?.trim() ?? '';

  return (
    <div
      key={activeGift.fx_id}
      className={`stage-gift-banner tier-${activeGift.tier} ${isExiting ? 'is-exiting' : 'is-entering'}`}
      data-testid="stage-gift-banner"
      data-tier={activeGift.tier}
      data-fx-id={activeGift.fx_id}
      role="status"
      aria-live="polite"
    >
      <div className="gift-shimmer-sweep" />
      <div className="gift-banner-inner">
        <div className="gift-icon-orb">{renderTierIcon(activeGift.tier)}</div>

        <div className="gift-content">
          <div className="gift-top-line">
            <span className="gift-tier-pill">{cfg.badge}</span>
            <span className="gift-count-pill">× {activeGift.count}</span>
          </div>

          <div className="gift-headline">
            <span className="gift-user">{activeGift.user}</span>
            <span className="gift-verb">送出</span>
            <span className="gift-name">{activeGift.gift_name}</span>
          </div>

          {trimmedMessage && <div className="gift-message">{trimmedMessage}</div>}
        </div>
      </div>

      <div className="gift-progress-track">
        <div
          className="gift-progress-fill"
          style={{ animationDuration: `${cfg.durationMs}ms` }}
        />
      </div>
    </div>
  );
}
