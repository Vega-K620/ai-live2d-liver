import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  Clock,
  Database,
  Filter,
  MessageSquare,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  UserCheck,
  Users,
} from 'lucide-react';
import type {
  ControlTelemetry,
  MemoryAuditFilter,
  MemoryInteractionRecord,
  MemoryRecentResponse,
  MemoryViewerRecord,
} from '../shared/protocol';

export interface MemoryAuditCardProps {
  telemetry: ControlTelemetry | null;
  onNotice: (text: string, isError?: boolean) => void;
  refreshToken?: number;
}

type InnerViewMode = 'both' | 'interactions' | 'viewers';

const PLATFORM_LABEL_MAP: Record<string, { label: string; tone: string }> = {
  sandbox: { label: '本地沙盒', tone: 'sandbox' },
  bilibili_web: { label: 'B站 Web', tone: 'bilibili' },
  bilibili_openlive: { label: 'B站 OpenLive', tone: 'openlive' },
  bilibili: { label: 'B站', tone: 'bilibili' },
};

const EVENT_TYPE_LABEL_MAP: Record<string, string> = {
  danmaku: '弹幕',
  gift: '礼物',
  superchat: 'SC',
  guard: '上舰',
  follow: '关注',
  enter: '进房',
  director_command: '导播',
  dead_air: '暖场',
  vision_update: '看屏',
  emergency: '急停',
  system: '系统',
};

function formatDateTime(raw: string | null | undefined): string {
  if (!raw) return '—';
  const normalized = raw.includes('T') ? raw : raw.replace(' ', 'T');
  const parsed = new Date(normalized);
  if (Number.isNaN(parsed.getTime())) {
    return raw.slice(0, 19);
  }
  const mm = String(parsed.getMonth() + 1).padStart(2, '0');
  const dd = String(parsed.getDate()).padStart(2, '0');
  const hh = String(parsed.getHours()).padStart(2, '0');
  const mi = String(parsed.getMinutes()).padStart(2, '0');
  const ss = String(parsed.getSeconds()).padStart(2, '0');
  return `${mm}-${dd} ${hh}:${mi}:${ss}`;
}

function extractTraitPills(traits: Record<string, unknown> | null | undefined): string[] {
  if (!traits || typeof traits !== 'object') return [];
  const pills: string[] = [];
  for (const [key, val] of Object.entries(traits)) {
    if (val === null || val === undefined || val === false || val === '') continue;
    if (Array.isArray(val)) {
      for (const item of val) {
        if (typeof item === 'string' || typeof item === 'number') {
          const text = String(item).trim();
          if (text) pills.push(text);
        }
      }
    } else if (typeof val === 'boolean') {
      pills.push(key);
    } else if (typeof val === 'string' || typeof val === 'number') {
      const text = String(val).trim();
      if (text) {
        pills.push(key === 'tags' || key === 'tag' ? text : `${key}: ${text}`);
      }
    }
  }
  return pills.slice(0, 8);
}

export function MemoryAuditCard({
  telemetry,
  onNotice,
  refreshToken = 0,
}: MemoryAuditCardProps): React.ReactElement {
  const [data, setData] = useState<MemoryRecentResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [auditFilter, setAuditFilter] = useState<MemoryAuditFilter>('all');
  const [viewMode, setViewMode] = useState<InnerViewMode>('both');

  const fetchMemory = useCallback(
    async (showToast = false) => {
      setLoading(true);
      try {
        const res = await fetch(
          '/api/memory/recent?viewer_limit=30&interaction_limit=50&include_blocked=true',
        );
        if (!res.ok) {
          throw new Error(`记忆审计接口返回 HTTP ${res.status}`);
        }
        const json = (await res.json()) as MemoryRecentResponse;
        setData({
          viewer_count: Number(json.viewer_count ?? 0),
          viewers: Array.isArray(json.viewers) ? json.viewers : [],
          interactions: Array.isArray(json.interactions) ? json.interactions : [],
          sessions: Array.isArray(json.sessions) ? json.sessions : undefined,
          blocked_count: typeof json.blocked_count === 'number' ? json.blocked_count : undefined,
        });
        setLoadError(null);
        if (showToast) {
          onNotice(
            `已刷新 SQLite 记忆：常客 ${json.viewer_count ?? 0} 人 · 互动 ${json.interactions?.length ?? 0} 条`,
          );
        }
      } catch (err) {
        const msg = err instanceof Error ? err.message : '无法加载 SQLite 记忆与审计数据';
        setLoadError(msg);
        if (showToast) {
          onNotice(msg, true);
        }
      } finally {
        setLoading(false);
      }
    },
    [onNotice],
  );

  useEffect(() => {
    void fetchMemory(false);
  }, [fetchMemory, refreshToken]);

  const viewers: MemoryViewerRecord[] = data?.viewers ?? [];
  const interactions: MemoryInteractionRecord[] = data?.interactions ?? [];

  const blockedInList = useMemo(
    () => interactions.filter((item) => Boolean(item.blocked)).length,
    [interactions],
  );
  const allowedInList = interactions.length - blockedInList;

  const filteredInteractions = useMemo(() => {
    if (auditFilter === 'blocked') {
      return interactions.filter((item) => Boolean(item.blocked));
    }
    if (auditFilter === 'allowed') {
      return interactions.filter((item) => !item.blocked);
    }
    return interactions;
  }, [interactions, auditFilter]);

  const totalViewerCount = data?.viewer_count ?? telemetry?.memory_viewer_count ?? viewers.length;
  const totalBlockedCount = Math.max(
    data?.blocked_count ?? blockedInList,
    telemetry?.safety_blocked_count ?? 0,
  );

  return (
    <section className="ctrl-card ctrl-memory-card">
      <div className="ctrl-card-head">
        <h2 className="ctrl-card-title">
          <Database size={16} />
          <span>SQLite 常客记忆与风控审计</span>
        </h2>
        <button
          type="button"
          className="ctrl-btn inline compact"
          disabled={loading}
          onClick={() => void fetchMemory(true)}
        >
          <RefreshCw size={13} className={`ctrl-icon-shrink ${loading ? 'ctrl-spin' : ''}`} />
          <span>{loading ? '刷新中…' : '刷新记忆与审计'}</span>
        </button>
      </div>

      {/* KPI Summary Chips */}
      <div className="ctrl-stat-chip-row">
        <span className="ctrl-stat-chip accent">
          <Users size={13} className="ctrl-icon-shrink" />
          <span>常客观众数: {totalViewerCount}</span>
        </span>
        <span className="ctrl-stat-chip">
          <MessageSquare size={13} className="ctrl-icon-shrink" />
          <span>近期互动条数: {interactions.length}</span>
        </span>
        <span className={`ctrl-stat-chip ${totalBlockedCount > 0 ? 'warn' : ''}`}>
          <ShieldAlert size={13} className="ctrl-icon-shrink" />
          <span>风控拦截条数: {totalBlockedCount}</span>
        </span>
      </div>

      {/* Inner View Mode Toggle */}
      <div className="ctrl-action-bar">
        <div className="ctrl-chip-wrap" role="group" aria-label="记忆视图切换">
          <button
            type="button"
            className={`ctrl-chip ${viewMode === 'both' ? 'active-chip' : ''}`}
            onClick={() => setViewMode('both')}
          >
            <span>双栏总览</span>
          </button>
          <button
            type="button"
            className={`ctrl-chip ${viewMode === 'interactions' ? 'active-chip' : ''}`}
            onClick={() => setViewMode('interactions')}
          >
            <ShieldCheck size={12} className="ctrl-icon-shrink" />
            <span>互动与风控审计 ({interactions.length})</span>
          </button>
          <button
            type="button"
            className={`ctrl-chip ${viewMode === 'viewers' ? 'active-chip' : ''}`}
            onClick={() => setViewMode('viewers')}
          >
            <UserCheck size={12} className="ctrl-icon-shrink" />
            <span>常客观众画像 ({viewers.length})</span>
          </button>
        </div>
      </div>

      {loadError && (
        <div className="ctrl-warn-box compact" role="alert">
          <AlertTriangle size={14} className="ctrl-icon-shrink" />
          <span>{loadError}</span>
        </div>
      )}

      <div className={`ctrl-memory-split mode-${viewMode}`}>
        {/* Viewers Section */}
        {(viewMode === 'both' || viewMode === 'viewers') && (
          <div className="ctrl-memory-pane">
            <div className="ctrl-divider-head">
              <span className="ctrl-sublabel-icon">
                <Users size={13} className="ctrl-icon-shrink" />
                <span>常客观众画像</span>
              </span>
              <span className="ctrl-card-meta">展示最近 {viewers.length} 位</span>
            </div>

            {viewers.length === 0 ? (
              <div className="ctrl-empty-hint compact">
                尚无常客观众记录。在沙盒发送互动事件或接入 B 站弹幕后将自动沉淀画像。
              </div>
            ) : (
              <div className="ctrl-memory-list">
                {viewers.map((viewer) => {
                  const plat = PLATFORM_LABEL_MAP[viewer.platform] ?? {
                    label: viewer.platform || 'unknown',
                    tone: 'sandbox',
                  };
                  const traitPills = extractTraitPills(viewer.traits);
                  return (
                    <article
                      key={`${viewer.platform}-${viewer.uid}`}
                      className="ctrl-viewer-card"
                    >
                      <div className="ctrl-viewer-head">
                        <span className="ctrl-viewer-name">{viewer.username || viewer.uid}</span>
                        <div className="ctrl-inline-badges">
                          <span className={`ctrl-platform-badge plat-${plat.tone}`}>
                            {plat.label}
                          </span>
                          <span className="ctrl-mini-badge info">
                            互动 {viewer.interaction_count} 次
                          </span>
                        </div>
                      </div>

                      <div className="ctrl-viewer-meta">
                        <Clock size={11} className="ctrl-icon-shrink" />
                        <span>最近活跃：{formatDateTime(viewer.last_seen_at)}</span>
                      </div>

                      {traitPills.length > 0 && (
                        <div className="ctrl-chip-wrap">
                          {traitPills.map((trait, idx) => (
                            <span key={`${viewer.uid}-t-${idx}`} className="ctrl-trait-pill">
                              <Sparkles size={10} className="ctrl-icon-shrink" />
                              <span>{trait}</span>
                            </span>
                          ))}
                        </div>
                      )}

                      {viewer.notes && (
                        <p className="ctrl-viewer-notes">{viewer.notes}</p>
                      )}
                    </article>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {/* Interactions & Safety Audit Section */}
        {(viewMode === 'both' || viewMode === 'interactions') && (
          <div className="ctrl-memory-pane">
            <div className="ctrl-divider-head">
              <span className="ctrl-sublabel-icon">
                <Filter size={13} className="ctrl-icon-shrink" />
                <span>互动与风控审计</span>
              </span>
              <div className="ctrl-chip-wrap" role="group" aria-label="互动审计筛选">
                <button
                  type="button"
                  className={`ctrl-chip ${auditFilter === 'all' ? 'active-chip' : ''}`}
                  onClick={() => setAuditFilter('all')}
                >
                  全部 ({interactions.length})
                </button>
                <button
                  type="button"
                  className={`ctrl-chip ${
                    auditFilter === 'blocked' ? 'active-danger-chip' : ''
                  }`}
                  onClick={() => setAuditFilter('blocked')}
                >
                  仅风控拦截 ({blockedInList})
                </button>
                <button
                  type="button"
                  className={`ctrl-chip ${auditFilter === 'allowed' ? 'active-chip' : ''}`}
                  onClick={() => setAuditFilter('allowed')}
                >
                  仅正常互动 ({allowedInList})
                </button>
              </div>
            </div>

            {filteredInteractions.length === 0 ? (
              <div className="ctrl-empty-hint compact">
                {auditFilter === 'blocked'
                  ? '暂无风控拦截记录，可在沙盒中运行「红队提示词注入测试」验证拦截留痕。'
                  : '暂无匹配的互动审计记录。'}
              </div>
            ) : (
              <div className="ctrl-memory-list">
                {filteredInteractions.map((item) => (
                  <article
                    key={item.id}
                    className={`ctrl-audit-item ${item.blocked ? 'blocked' : ''}`}
                  >
                    <div className="ctrl-audit-head">
                      <span className="ctrl-log-time">{formatDateTime(item.created_at)}</span>
                      <span className={`ctrl-event-badge type-${item.event_type}`}>
                        {EVENT_TYPE_LABEL_MAP[item.event_type] ?? item.event_type}
                      </span>
                      <span className="ctrl-audit-user">{item.user || '匿名观众'}</span>
                      {item.blocked && (
                        <span className="ctrl-blocked-tag">
                          <ShieldAlert size={11} className="ctrl-icon-shrink" />
                          <span>风控拦截</span>
                        </span>
                      )}
                    </div>

                    <div className="ctrl-audit-content">{item.content || '—'}</div>

                    {item.ai_reply && (
                      <div className="ctrl-audit-reply">
                        <span className="ctrl-audit-reply-label">AI 回复：</span>
                        <span>{item.ai_reply}</span>
                      </div>
                    )}
                  </article>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
