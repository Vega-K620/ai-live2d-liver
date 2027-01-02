import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  KeyRound,
  Plug,
  Radio,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  ShieldOff,
  Tv,
  Unplug,
} from 'lucide-react';
import {
  DANMAKU_PROTOCOL_META,
  DANMAKU_STATE_META,
  type ControlTelemetry,
  type DanmakuActionResponse,
  type DanmakuConnectRequest,
  type DanmakuDisconnectRequest,
  type DanmakuProtocol,
  type DanmakuStatus,
  type DanmakuStatusResponse,
} from '../shared/protocol';

export interface DanmakuControlCardProps {
  telemetry: ControlTelemetry | null;
  onSendCommand: (type: string, payload?: Record<string, unknown>) => void;
  onNotice: (text: string, isError?: boolean) => void;
  onStatusChange?: (status: DanmakuStatus) => void;
}

const DEFAULT_DANMAKU_STATUS: DanmakuStatus = {
  mode: 'sandbox',
  protocol: 'sandbox',
  status: 'disconnected',
  room_id: 0,
  real_room_id: null,
  received_count: 0,
  last_event_at: null,
  last_error: null,
  connected_at: null,
  reconnect_attempts: 0,
  has_sessdata: false,
  has_openlive_credentials: false,
  anchor_name: null,
  room_title: null,
};

const PROTOCOL_OPTIONS: Array<{
  protocol: DanmakuProtocol;
  buttonLabel: string;
}> = [
  { protocol: 'sandbox', buttonLabel: '本地沙盒' },
  { protocol: 'web', buttonLabel: 'B站 Web 直连' },
  { protocol: 'openlive', buttonLabel: 'B站 OpenLive' },
];

function formatEventTime(ts: number | null | undefined): string {
  if (!ts || !Number.isFinite(ts) || ts <= 0) return '暂无收包';
  const ms = ts > 1e12 ? ts : ts * 1000;
  return new Date(ms).toTimeString().slice(0, 8);
}

function isProtocolValid(value: unknown): value is DanmakuProtocol {
  return value === 'sandbox' || value === 'web' || value === 'openlive';
}

function parsePositiveInt(raw: string): number | null {
  const cleaned = raw.trim();
  if (!cleaned) return null;
  if (!/^\d+$/.test(cleaned)) return null;
  const num = Number.parseInt(cleaned, 10);
  return Number.isSafeInteger(num) && num > 0 ? num : null;
}

export function DanmakuControlCard({
  telemetry,
  onSendCommand,
  onNotice,
  onStatusChange,
}: DanmakuControlCardProps): React.ReactElement {
  const [liveStatus, setLiveStatus] = useState<DanmakuStatus>(
    telemetry?.danmaku ?? DEFAULT_DANMAKU_STATUS,
  );
  const [selectedProtocol, setSelectedProtocol] = useState<DanmakuProtocol>(
    telemetry?.danmaku?.protocol ?? 'sandbox',
  );
  const [roomIdInput, setRoomIdInput] = useState<string>(
    telemetry?.danmaku?.room_id && telemetry.danmaku.room_id > 0
      ? String(telemetry.danmaku.room_id)
      : '',
  );
  const [showSessdata, setShowSessdata] = useState<boolean>(false);
  const [sessdataInput, setSessdataInput] = useState<string>('');

  const [appIdInput, setAppIdInput] = useState<string>('');
  const [idCodeInput, setIdCodeInput] = useState<string>('');
  const [accessKeyIdInput, setAccessKeyIdInput] = useState<string>('');
  const [accessKeySecretInput, setAccessKeySecretInput] = useState<string>('');

  const [busyAction, setBusyAction] = useState<'connect' | 'disconnect' | 'sandbox' | null>(null);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [localError, setLocalError] = useState<string | null>(null);

  const userTouchedProtocolRef = useRef<boolean>(false);
  const userTouchedRoomRef = useRef<boolean>(false);

  const syncFromStatus = useCallback(
    (next: DanmakuStatus) => {
      setLiveStatus(next);
      onStatusChange?.(next);
      if (next.status === 'connected' && !next.last_error) {
        setLocalError(null);
      }
      if (!userTouchedProtocolRef.current && isProtocolValid(next.protocol)) {
        setSelectedProtocol(next.protocol);
      }
      if (!userTouchedRoomRef.current && next.room_id > 0) {
        setRoomIdInput(String(next.room_id));
      }
    },
    [onStatusChange],
  );

  const fetchStatus = useCallback(
    async (notify = false) => {
      setRefreshing(true);
      try {
        const res = await fetch('/api/danmaku/status');
        if (!res.ok) return;
        const data = (await res.json()) as DanmakuStatusResponse;
        if (data && typeof data === 'object' && isProtocolValid(data.protocol)) {
          syncFromStatus(data);
          setLocalError(null);
          if (notify) {
            onNotice('已刷新弹幕连接状态。');
          }
        }
      } catch {
        // Gracefully tolerate absent/mocked backend endpoint on mount
      } finally {
        setRefreshing(false);
      }
    },
    [onNotice, syncFromStatus],
  );

  useEffect(() => {
    void fetchStatus(false);
  }, [fetchStatus]);

  useEffect(() => {
    if (telemetry?.danmaku) {
      syncFromStatus(telemetry.danmaku);
    }
  }, [telemetry?.danmaku, syncFromStatus]);

  const effectiveStatus = liveStatus;
  const stateMeta = DANMAKU_STATE_META[effectiveStatus.status] ?? DANMAKU_STATE_META.disconnected;
  const protocolMeta =
    DANMAKU_PROTOCOL_META[effectiveStatus.protocol] ?? DANMAKU_PROTOCOL_META.sandbox;

  const handleSelectProtocol = (protocol: DanmakuProtocol) => {
    userTouchedProtocolRef.current = true;
    setSelectedProtocol(protocol);
    setLocalError(null);
  };

  const handleConnect = async (event?: React.FormEvent<HTMLFormElement>) => {
    event?.preventDefault();
    setLocalError(null);

    const payload: DanmakuConnectRequest =
      selectedProtocol === 'sandbox'
        ? { mode: 'sandbox', protocol: 'sandbox' }
        : { mode: 'bilibili', protocol: selectedProtocol };

    if (selectedProtocol === 'web') {
      const parsedRoom = parsePositiveInt(roomIdInput);
      const fallbackRoom =
        !roomIdInput.trim() && effectiveStatus.room_id > 0 ? effectiveStatus.room_id : null;
      const finalRoomId = parsedRoom ?? fallbackRoom;
      if (!finalRoomId) {
        const msg = '请输入有效的 B 站直播间房间号（正整数）。';
        setLocalError(msg);
        onNotice(msg, true);
        return;
      }
      payload.room_id = finalRoomId;
      const trimmedSessdata = sessdataInput.trim();
      if (trimmedSessdata) {
        payload.sessdata = trimmedSessdata;
      }
    } else if (selectedProtocol === 'openlive') {
      if (appIdInput.trim()) {
        const parsedAppId = parsePositiveInt(appIdInput);
        if (!parsedAppId) {
          const msg = 'OpenLive App ID 须为正整数，或留空以复用 config/config.yaml。';
          setLocalError(msg);
          onNotice(msg, true);
          return;
        }
        payload.app_id = parsedAppId;
      }
      if (idCodeInput.trim()) payload.id_code = idCodeInput.trim();
      if (accessKeyIdInput.trim()) payload.access_key_id = accessKeyIdInput.trim();
      if (accessKeySecretInput.trim()) payload.access_key_secret = accessKeySecretInput.trim();
    }

    setBusyAction('connect');
    try {
      const res = await fetch('/api/danmaku/connect', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });

      if (res.status === 404 || res.status === 405 || res.status === 501) {
        throw new Error('REST_UNAVAILABLE');
      }

      const data = (await res.json().catch(() => null)) as
        | (Partial<DanmakuActionResponse> & { detail?: string })
        | null;

      if (data?.status && isProtocolValid(data.status.protocol)) {
        setLiveStatus(data.status);
        onStatusChange?.(data.status);
      }

      if (!res.ok || data?.ok === false) {
        const errMsg =
          data?.message ||
          data?.detail ||
          data?.status?.last_error ||
          `弹幕连接请求失败 (HTTP ${res.status})`;
        setLocalError(errMsg);
        onNotice(errMsg, true);
        return;
      }

      // Never keep raw credentials lingering in DOM state after successful apply
      setSessdataInput('');
      setIdCodeInput('');
      setAccessKeyIdInput('');
      setAccessKeySecretInput('');
      setLocalError(null);

      const okLabel = DANMAKU_PROTOCOL_META[selectedProtocol].label;
      onNotice(data?.message || `已应用弹幕模式：${okLabel}`);
    } catch {
      onSendCommand('danmaku.connect', payload as unknown as Record<string, unknown>);
      setSessdataInput('');
      setIdCodeInput('');
      setAccessKeyIdInput('');
      setAccessKeySecretInput('');
      onNotice(
        `弹幕 REST 接口未响应，已通过 WebSocket 下发「${DANMAKU_PROTOCOL_META[selectedProtocol].label}」连接指令。`,
      );
    } finally {
      setBusyAction(null);
    }
  };

  const handleDisconnect = async (switchToSandbox: boolean) => {
    setLocalError(null);
    const reqBody: DanmakuDisconnectRequest = {
      switch_to_sandbox: switchToSandbox,
      reason: switchToSandbox ? 'control_switch_sandbox' : 'control_disconnect',
    };
    setBusyAction(switchToSandbox ? 'sandbox' : 'disconnect');

    try {
      const res = await fetch('/api/danmaku/disconnect', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(reqBody),
      });

      if (res.status === 404 || res.status === 405 || res.status === 501) {
        throw new Error('REST_UNAVAILABLE');
      }

      const data = (await res.json().catch(() => null)) as
        | (Partial<DanmakuActionResponse> & { detail?: string })
        | null;

      if (data?.status && isProtocolValid(data.status.protocol)) {
        setLiveStatus(data.status);
        onStatusChange?.(data.status);
      }

      if (!res.ok || data?.ok === false) {
        const errMsg = data?.message || data?.detail || `操作失败 (HTTP ${res.status})`;
        setLocalError(errMsg);
        onNotice(errMsg, true);
        return;
      }

      if (switchToSandbox) {
        userTouchedProtocolRef.current = true;
        setSelectedProtocol('sandbox');
      }
      onNotice(data?.message || (switchToSandbox ? '已安全切回本地模拟沙盒。' : '已断开弹幕连接。'));
    } catch {
      onSendCommand('danmaku.disconnect', reqBody as unknown as Record<string, unknown>);
      if (switchToSandbox) {
        userTouchedProtocolRef.current = true;
        setSelectedProtocol('sandbox');
      }
      onNotice(
        switchToSandbox
          ? '已通过 WebSocket 下发「切回本地沙盒」指令。'
          : '已通过 WebSocket 下发「断开弹幕连接」指令。',
      );
    } finally {
      setBusyAction(null);
    }
  };

  const displayRoomText =
    effectiveStatus.room_id > 0
      ? effectiveStatus.real_room_id && effectiveStatus.real_room_id !== effectiveStatus.room_id
        ? `${effectiveStatus.room_id} → ${effectiveStatus.real_room_id}`
        : String(effectiveStatus.room_id)
      : effectiveStatus.protocol === 'sandbox'
        ? '本地沙盒（无房间）'
        : '未绑定';

  const anchorSummary = [effectiveStatus.anchor_name, effectiveStatus.room_title]
    .filter((item): item is string => Boolean(item && item.trim()))
    .join(' · ');

  const errorBannerText = localError || effectiveStatus.last_error || null;
  const showErrorBanner = Boolean(errorBannerText) || effectiveStatus.status === 'error';

  return (
    <section className="ctrl-card ctrl-danmaku-card">
      <div className="ctrl-card-head">
        <h2 className="ctrl-card-title">
          <Radio size={16} />
          <span>B站弹幕与直播源接入</span>
        </h2>
        <div className="ctrl-inline-badges">
          <span className="ctrl-mini-badge info">
            <Tv size={11} className="ctrl-icon-shrink" />
            <span>{protocolMeta.label}</span>
          </span>
          <span className={`ctrl-mini-badge danmaku-${stateMeta.tone}`}>
            <span className={`ctrl-dot ${stateMeta.tone}`} />
            <span>{stateMeta.label}</span>
          </span>
          <button
            type="button"
            className="ctrl-btn inline compact"
            disabled={refreshing}
            onClick={() => void fetchStatus(true)}
            title="刷新弹幕接入状态"
          >
            <RefreshCw size={12} className={`ctrl-icon-shrink ${refreshing ? 'ctrl-spin' : ''}`} />
            <span>刷新</span>
          </button>
        </div>
      </div>

      {/* Warning / Error Banner */}
      {showErrorBanner && (
        <div className="ctrl-error-box" role="alert">
          <AlertTriangle size={14} className="ctrl-icon-shrink" />
          <span>{errorBannerText || '弹幕连接处于异常状态，请检查房间号、凭证或网络连接。'}</span>
        </div>
      )}

      {/* Live Stats & Credential Indicators */}
      <div className="ctrl-danmaku-stats">
        <div className="ctrl-kv">
          <div className="ctrl-kv-k">房间号 / 真实房号</div>
          <div className="ctrl-kv-v">{displayRoomText}</div>
        </div>
        <div className="ctrl-kv">
          <div className="ctrl-kv-k">累计收包 / 重连</div>
          <div className="ctrl-kv-v">
            {effectiveStatus.received_count} 条 · 重连 {effectiveStatus.reconnect_attempts ?? 0} 次
          </div>
        </div>
        <div className="ctrl-kv">
          <div className="ctrl-kv-k">最近收包时间</div>
          <div className="ctrl-kv-v">{formatEventTime(effectiveStatus.last_event_at)}</div>
        </div>
        {anchorSummary && (
          <div className="ctrl-kv">
            <div className="ctrl-kv-k">主播 / 直播间标题</div>
            <div className="ctrl-kv-v">{anchorSummary}</div>
          </div>
        )}
      </div>

      <div className="ctrl-stat-chip-row">
        <span className={`ctrl-stat-chip ${effectiveStatus.has_sessdata ? 'accent' : ''}`}>
          {effectiveStatus.has_sessdata ? (
            <ShieldCheck size={13} className="ctrl-icon-shrink" />
          ) : (
            <ShieldOff size={13} className="ctrl-icon-shrink" />
          )}
          <span>SESSDATA {effectiveStatus.has_sessdata ? '已配置' : '未配置'}</span>
        </span>
        <span
          className={`ctrl-stat-chip ${effectiveStatus.has_openlive_credentials ? 'accent' : ''}`}
        >
          {effectiveStatus.has_openlive_credentials ? (
            <ShieldCheck size={13} className="ctrl-icon-shrink" />
          ) : (
            <ShieldOff size={13} className="ctrl-icon-shrink" />
          )}
          <span>OpenLive 凭证{effectiveStatus.has_openlive_credentials ? '已配置' : '未配置'}</span>
        </span>
      </div>

      {/* Mode / Protocol Selector */}
      <div className="ctrl-subblock">
        <span className="ctrl-sublabel">接入模式 / 协议选择</span>
        <div className="ctrl-btn-grid-3 ctrl-danmaku-proto-grid">
          {PROTOCOL_OPTIONS.map((opt) => {
            const meta = DANMAKU_PROTOCOL_META[opt.protocol];
            return (
              <button
                key={opt.protocol}
                type="button"
                className={`ctrl-btn ${selectedProtocol === opt.protocol ? 'active' : ''}`}
                onClick={() => handleSelectProtocol(opt.protocol)}
              >
                <span className="ctrl-truncate">{opt.buttonLabel}</span>
                <span className="ctrl-btn-sub">{meta.hint}</span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Dynamic Protocol Configuration Form */}
      <form className="ctrl-danmaku-form" onSubmit={(e) => void handleConnect(e)}>
        {selectedProtocol === 'sandbox' && (
          <div className="ctrl-empty-hint compact">
            本地模拟沙盒模式：断开外部 B 站连接，使用下方「沙盒演练工作室」离线发送弹幕、礼物、SC、上舰、关注与进房事件。
          </div>
        )}

        {selectedProtocol === 'web' && (
          <div className="ctrl-subblock">
            <div className="ctrl-field">
              <div className="ctrl-field-label-row">
                <label className="ctrl-field-label" htmlFor="danmaku-web-room-id">
                  B站直播间房间号 (room_id)
                </label>
                <span className="ctrl-card-meta">支持短号自动解析真实房号</span>
              </div>
              <input
                id="danmaku-web-room-id"
                type="text"
                inputMode="numeric"
                className="ctrl-input"
                value={roomIdInput}
                onChange={(e) => {
                  userTouchedRoomRef.current = true;
                  setRoomIdInput(e.target.value.replace(/[^\d]/g, ''));
                }}
                placeholder="例如：22637261"
                autoComplete="off"
              />
            </div>

            <div className="ctrl-collapsible-box">
              <button
                type="button"
                className="ctrl-collapsible-trigger"
                aria-expanded={showSessdata}
                onClick={() => setShowSessdata((prev) => !prev)}
              >
                <span className="ctrl-sublabel-icon">
                  <KeyRound size={13} className="ctrl-icon-shrink" />
                  <span>可选 SESSDATA Cookie（解除观众昵称打码）</span>
                </span>
                {showSessdata ? (
                  <ChevronUp size={14} className="ctrl-icon-shrink" />
                ) : (
                  <ChevronDown size={14} className="ctrl-icon-shrink" />
                )}
              </button>

              {showSessdata && (
                <div className="ctrl-collapsible-body">
                  <input
                    id="danmaku-web-sessdata"
                    type="password"
                    className="ctrl-input"
                    value={sessdataInput}
                    onChange={(e) => setSessdataInput(e.target.value)}
                    placeholder="粘贴 SESSDATA（留空则匿名连接或沿用内存配置）"
                    autoComplete="off"
                    spellCheck={false}
                    aria-label="可选 SESSDATA"
                  />
                  <span className="ctrl-card-meta">
                    可选，仅驻留内存用于解除用户名打码，绝不落盘或回传前端
                  </span>
                </div>
              )}
            </div>
          </div>
        )}

        {selectedProtocol === 'openlive' && (
          <div className="ctrl-subblock">
            <div className="ctrl-form-grid-2">
              <div className="ctrl-field">
                <label className="ctrl-field-label" htmlFor="danmaku-ol-app-id">
                  项目 App ID (app_id)
                </label>
                <input
                  id="danmaku-ol-app-id"
                  type="text"
                  inputMode="numeric"
                  className="ctrl-input"
                  value={appIdInput}
                  onChange={(e) => setAppIdInput(e.target.value.replace(/[^\d]/g, ''))}
                  placeholder="留空复用配置"
                  autoComplete="off"
                />
              </div>

              <div className="ctrl-field">
                <label className="ctrl-field-label" htmlFor="danmaku-ol-id-code">
                  主播身份码 (id_code)
                </label>
                <input
                  id="danmaku-ol-id-code"
                  type="password"
                  className="ctrl-input"
                  value={idCodeInput}
                  onChange={(e) => setIdCodeInput(e.target.value)}
                  placeholder="留空复用配置"
                  autoComplete="off"
                  spellCheck={false}
                />
              </div>

              <div className="ctrl-field">
                <label className="ctrl-field-label" htmlFor="danmaku-ol-ak">
                  Access Key ID
                </label>
                <input
                  id="danmaku-ol-ak"
                  type="password"
                  className="ctrl-input"
                  value={accessKeyIdInput}
                  onChange={(e) => setAccessKeyIdInput(e.target.value)}
                  placeholder="留空复用配置"
                  autoComplete="off"
                  spellCheck={false}
                />
              </div>

              <div className="ctrl-field">
                <label className="ctrl-field-label" htmlFor="danmaku-ol-sk">
                  Access Key Secret
                </label>
                <input
                  id="danmaku-ol-sk"
                  type="password"
                  className="ctrl-input"
                  value={accessKeySecretInput}
                  onChange={(e) => setAccessKeySecretInput(e.target.value)}
                  placeholder="留空复用配置"
                  autoComplete="off"
                  spellCheck={false}
                />
              </div>
            </div>
            <span className="ctrl-card-meta">
              留空自动复用 config/config.yaml；缺失凭证时返回友好提示
            </span>
          </div>
        )}

        {/* Action Buttons */}
        <div className="ctrl-btn-wrap ctrl-danmaku-actions">
          <button
            type="submit"
            className="ctrl-btn inline primary"
            disabled={busyAction !== null}
          >
            <Plug size={14} className="ctrl-icon-shrink" />
            <span>{busyAction === 'connect' ? '连接应用中…' : '连接 / 应用模式'}</span>
          </button>

          <button
            type="button"
            className="ctrl-btn inline danger"
            disabled={busyAction !== null}
            onClick={() => void handleDisconnect(false)}
          >
            <Unplug size={14} className="ctrl-icon-shrink" />
            <span>{busyAction === 'disconnect' ? '断开中…' : '断开连接'}</span>
          </button>

          <button
            type="button"
            className="ctrl-btn inline"
            disabled={busyAction !== null}
            onClick={() => void handleDisconnect(true)}
          >
            <RotateCcw size={14} className="ctrl-icon-shrink" />
            <span>{busyAction === 'sandbox' ? '切换中…' : '切回沙盒'}</span>
          </button>
        </div>
      </form>
    </section>
  );
}
