import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  AppWindow,
  Camera,
  Eye,
  Layers,
  Monitor,
  RefreshCw,
  Save,
  ScanEye,
  Sparkles,
  Target,
  X,
} from 'lucide-react';
import {
  DEFAULT_VISION_STATUS,
  VISION_DISPLAY_MODE_META,
  VISION_TARGET_MODE_META,
  type ControlTelemetry,
  type VisionActionResponse,
  type VisionConfigUpdateRequest,
  type VisionDisplayMode,
  type VisionMonitorSource,
  type VisionSnapshotResponse,
  type VisionSourceListResponse,
  type VisionStatus,
  type VisionTargetMode,
  type VisionWindowSource,
} from '../shared/protocol';

export interface VisionControlCardProps {
  telemetry: ControlTelemetry | null;
  visionSnapshot?: VisionStatus | null;
  onSendCommand: (type: string, payload?: Record<string, unknown>) => void;
  onNotice: (text: string, isError?: boolean) => void;
  onStatusChange?: (status: VisionStatus) => void;
}

interface SnapshotPreviewState {
  image_b64: string;
  width: number;
  height: number;
  target_label: string;
  diff: number;
  analyzed: boolean;
  mock_mode: boolean;
  captured_at: number;
}

const DISPLAY_MODES: VisionDisplayMode[] = ['projection', 'transparent'];
const TARGET_MODES: VisionTargetMode[] = ['window', 'monitor'];
const DIFF_METER_MAX = 0.5;

function isDisplayMode(value: unknown): value is VisionDisplayMode {
  return value === 'projection' || value === 'transparent';
}

function isTargetMode(value: unknown): value is VisionTargetMode {
  return value === 'window' || value === 'monitor';
}

function clampNumber(value: unknown, min: number, max: number, fallback: number): number {
  const num = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(num)) return fallback;
  return Math.min(max, Math.max(min, num));
}

function normalizeVisionStatus(
  raw: Partial<VisionStatus> | null | undefined,
  fallback: VisionStatus = DEFAULT_VISION_STATUS,
): VisionStatus {
  if (!raw || typeof raw !== 'object') {
    return fallback;
  }
  return {
    enabled: typeof raw.enabled === 'boolean' ? raw.enabled : fallback.enabled,
    visible: typeof raw.visible === 'boolean' ? raw.visible : fallback.visible,
    mode: isDisplayMode(raw.mode) ? raw.mode : fallback.mode,
    target_mode: isTargetMode(raw.target_mode) ? raw.target_mode : fallback.target_mode,
    target_window_keyword:
      typeof raw.target_window_keyword === 'string'
        ? raw.target_window_keyword
        : fallback.target_window_keyword,
    target_monitor_index: Math.max(
      1,
      Math.round(
        clampNumber(raw.target_monitor_index, 1, 16, fallback.target_monitor_index || 1),
      ),
    ),
    target_label:
      typeof raw.target_label === 'string' ? raw.target_label : fallback.target_label,
    poll_interval_sec: clampNumber(
      raw.poll_interval_sec,
      0.2,
      60,
      fallback.poll_interval_sec,
    ),
    diff_threshold: clampNumber(raw.diff_threshold, 0.01, 0.5, fallback.diff_threshold),
    min_llm_interval_sec: clampNumber(
      raw.min_llm_interval_sec,
      3,
      120,
      fallback.min_llm_interval_sec,
    ),
    preview_fps: clampNumber(raw.preview_fps, 0.5, 10, fallback.preview_fps),
    last_diff: clampNumber(raw.last_diff, 0, 1, fallback.last_diff),
    last_observation:
      typeof raw.last_observation === 'string'
        ? raw.last_observation
        : fallback.last_observation,
    last_observation_at:
      raw.last_observation_at !== undefined
        ? raw.last_observation_at
        : fallback.last_observation_at,
    last_frame_at:
      raw.last_frame_at !== undefined ? raw.last_frame_at : fallback.last_frame_at,
    last_error: raw.last_error !== undefined ? raw.last_error : fallback.last_error,
    frame_width:
      typeof raw.frame_width === 'number' && Number.isFinite(raw.frame_width)
        ? Math.max(0, Math.round(raw.frame_width))
        : fallback.frame_width ?? 0,
    frame_height:
      typeof raw.frame_height === 'number' && Number.isFinite(raw.frame_height)
        ? Math.max(0, Math.round(raw.frame_height))
        : fallback.frame_height ?? 0,
    mock_mode:
      typeof raw.mock_mode === 'boolean' ? raw.mock_mode : Boolean(fallback.mock_mode),
  };
}

function formatClockTime(ts: number | null | undefined, emptyText: string): string {
  if (!ts || !Number.isFinite(ts) || ts <= 0) return emptyText;
  const ms = ts > 1e12 ? ts : ts * 1000;
  return new Date(ms).toTimeString().slice(0, 8);
}

function truncateText(text: string, maxLen: number): string {
  const cleaned = text.replace(/\s+/g, ' ').trim();
  if (cleaned.length <= maxLen) return cleaned;
  return `${cleaned.slice(0, Math.max(1, maxLen - 1))}…`;
}

function formatMonitorOption(monitor: VisionMonitorSource): string {
  const rawLabel = (monitor.label || '').trim();
  let labelText = rawLabel;
  if (monitor.is_primary) {
    if (!labelText || /^(monitor|display|#)?\s*\d+$/i.test(labelText)) {
      labelText = '主显示器';
    } else if (!labelText.includes('主')) {
      labelText = `${labelText} (主屏)`;
    }
  } else if (!labelText) {
    labelText = `显示器 ${monitor.index}`;
  }
  const prefixed = labelText.startsWith(`#${monitor.index}`)
    ? labelText
    : `#${monitor.index} ${labelText}`;
  const dims =
    monitor.width > 0 && monitor.height > 0 ? ` · ${monitor.width}×${monitor.height}` : '';
  return truncateText(`${prefixed}${dims}`, 46);
}

function formatWindowOption(win: VisionWindowSource): string {
  const title = truncateText(win.title || `窗口 #${win.hwnd}`, 34);
  const dims = win.width > 0 && win.height > 0 ? ` (${win.width}×${win.height})` : '';
  const minTag = win.is_minimized ? ' [最小化]' : '';
  return `${title}${dims}${minTag}`;
}

function toImageDataUri(imageB64: string): string {
  const trimmed = imageB64.trim();
  if (trimmed.startsWith('data:')) return trimmed;
  return `data:image/jpeg;base64,${trimmed}`;
}

export function VisionControlCard({
  telemetry,
  visionSnapshot,
  onSendCommand,
  onNotice,
  onStatusChange,
}: VisionControlCardProps): React.ReactElement {
  const initialStatus = normalizeVisionStatus(
    visionSnapshot ?? telemetry?.vision,
    DEFAULT_VISION_STATUS,
  );

  const [liveStatus, setLiveStatus] = useState<VisionStatus>(initialStatus);
  const [monitors, setMonitors] = useState<VisionMonitorSource[]>([]);
  const [windows, setWindows] = useState<VisionWindowSource[]>([]);
  const [captureBackend, setCaptureBackend] = useState<string>('');
  const [sourcesError, setSourcesError] = useState<string | null>(null);

  // Target source draft (protected from telemetry clobbering while edited)
  const [draftTargetMode, setDraftTargetMode] = useState<VisionTargetMode>(
    initialStatus.target_mode,
  );
  const [draftMonitorIndex, setDraftMonitorIndex] = useState<number>(
    initialStatus.target_monitor_index,
  );
  const [draftWindowKeyword, setDraftWindowKeyword] = useState<string>(
    initialStatus.target_window_keyword,
  );
  const [targetDirty, setTargetDirty] = useState<boolean>(false);

  // Slider parameters draft (protected from telemetry clobbering while dragging/unsaved)
  const [draftDiffThreshold, setDraftDiffThreshold] = useState<number>(
    initialStatus.diff_threshold,
  );
  const [draftMinLlmInterval, setDraftMinLlmInterval] = useState<number>(
    initialStatus.min_llm_interval_sec,
  );
  const [draftPreviewFps, setDraftPreviewFps] = useState<number>(
    initialStatus.preview_fps,
  );
  const [paramsDirty, setParamsDirty] = useState<boolean>(false);

  const [refreshingSources, setRefreshingSources] = useState<boolean>(false);
  const [busyAction, setBusyAction] = useState<
    'toggle' | 'mode' | 'target' | 'params' | 'snapshot' | null
  >(null);
  const [localError, setLocalError] = useState<string | null>(null);
  const [snapshotPreview, setSnapshotPreview] = useState<SnapshotPreviewState | null>(null);
  const [showPreview, setShowPreview] = useState<boolean>(true);

  const liveStatusRef = useRef<VisionStatus>(initialStatus);
  const draftMonitorIndexRef = useRef<number>(initialStatus.target_monitor_index);
  const targetDirtyRef = useRef<boolean>(false);
  const paramsDirtyRef = useRef<boolean>(false);
  const draggingSliderRef = useRef<boolean>(false);

  useEffect(() => {
    draftMonitorIndexRef.current = draftMonitorIndex;
  }, [draftMonitorIndex]);

  const applyServerStatus = useCallback(
    (
      raw: Partial<VisionStatus> | null | undefined,
      options?: {
        notifyParent?: boolean;
        forceSyncTarget?: boolean;
        forceSyncParams?: boolean;
      },
    ) => {
      if (!raw || typeof raw !== 'object') return;
      const resolved = normalizeVisionStatus(raw, liveStatusRef.current);
      liveStatusRef.current = resolved;
      setLiveStatus(resolved);

      if (options?.notifyParent) {
        onStatusChange?.(resolved);
      }

      if (options?.forceSyncTarget || !targetDirtyRef.current) {
        setDraftTargetMode(resolved.target_mode);
        setDraftMonitorIndex(resolved.target_monitor_index);
        draftMonitorIndexRef.current = resolved.target_monitor_index;
        setDraftWindowKeyword(resolved.target_window_keyword);
        if (options?.forceSyncTarget) {
          targetDirtyRef.current = false;
          setTargetDirty(false);
        }
      }

      if (options?.forceSyncParams || (!paramsDirtyRef.current && !draggingSliderRef.current)) {
        setDraftDiffThreshold(resolved.diff_threshold);
        setDraftMinLlmInterval(resolved.min_llm_interval_sec);
        setDraftPreviewFps(resolved.preview_fps);
        if (options?.forceSyncParams) {
          paramsDirtyRef.current = false;
          setParamsDirty(false);
        }
      }
    },
    [onStatusChange],
  );

  const fetchStatus = useCallback(async () => {
    try {
      const res = await fetch('/api/vision/status');
      if (!res.ok) return;
      const data = (await res.json()) as VisionStatus;
      if (data && typeof data === 'object') {
        applyServerStatus(data, { notifyParent: true });
      }
    } catch {
      // Gracefully tolerate unavailable backend endpoint during startup
    }
  }, [applyServerStatus]);

  const fetchSources = useCallback(
    async (notify = false) => {
      setRefreshingSources(true);
      try {
        const res = await fetch('/api/vision/sources');
        if (!res.ok) {
          if (notify) {
            onNotice(`刷新捕获源列表失败 (HTTP ${res.status})`, true);
          }
          return;
        }
        const data = (await res.json()) as VisionSourceListResponse;
        if (data && typeof data === 'object') {
          const nextMonitors = Array.isArray(data.monitors) ? data.monitors : [];
          const nextWindows = Array.isArray(data.windows) ? data.windows : [];
          setMonitors(nextMonitors);
          setWindows(nextWindows);
          setCaptureBackend(typeof data.capture_backend === 'string' ? data.capture_backend : '');
          setSourcesError(data.error || null);

          if (
            !targetDirtyRef.current &&
            nextMonitors.length > 0 &&
            !nextMonitors.some((m) => m.index === draftMonitorIndexRef.current)
          ) {
            const primary = nextMonitors.find((m) => m.is_primary) ?? nextMonitors[0];
            if (primary) {
              setDraftMonitorIndex(primary.index);
              draftMonitorIndexRef.current = primary.index;
            }
          }

          if (notify) {
            onNotice(
              `已刷新捕获源：${nextMonitors.length} 个显示器 · ${nextWindows.length} 个可见窗口`,
            );
          }
        }
      } catch {
        if (notify) {
          onNotice('刷新捕获源失败：视觉后端接口暂未响应。', true);
        }
      } finally {
        setRefreshingSources(false);
      }
    },
    [onNotice],
  );

  useEffect(() => {
    void fetchStatus();
    void fetchSources(false);
  }, [fetchStatus, fetchSources]);

  useEffect(() => {
    if (telemetry?.vision) {
      applyServerStatus(telemetry.vision, { notifyParent: false });
    }
  }, [telemetry?.vision, applyServerStatus]);

  useEffect(() => {
    if (visionSnapshot) {
      applyServerStatus(visionSnapshot, { notifyParent: false });
    }
  }, [visionSnapshot, applyServerStatus]);

  const configureVision = useCallback(
    async (
      payload: VisionConfigUpdateRequest,
      options: {
        action: 'toggle' | 'mode' | 'target' | 'params';
        successMessage: string;
        fallbackMessage: string;
        syncTarget?: boolean;
        syncParams?: boolean;
      },
    ) => {
      setLocalError(null);
      setBusyAction(options.action);
      try {
        const res = await fetch('/api/vision/configure', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });

        if (res.status === 404 || res.status === 405 || res.status === 501) {
          throw new Error('REST_UNAVAILABLE');
        }

        const data = (await res.json().catch(() => null)) as
          | (Partial<VisionActionResponse> & { detail?: string })
          | null;

        if (data?.status) {
          applyServerStatus(data.status, {
            notifyParent: true,
            forceSyncTarget: options.syncTarget,
            forceSyncParams: options.syncParams,
          });
        }

        if (!res.ok || data?.ok === false) {
          const errMsg =
            data?.message ||
            data?.detail ||
            data?.status?.last_error ||
            `视觉配置请求失败 (HTTP ${res.status})`;
          setLocalError(errMsg);
          onNotice(errMsg, true);
          return false;
        }

        if (options.syncTarget) {
          targetDirtyRef.current = false;
          setTargetDirty(false);
        }
        if (options.syncParams) {
          paramsDirtyRef.current = false;
          setParamsDirty(false);
        }

        setLocalError(null);
        onNotice(data?.message || options.successMessage);
        return true;
      } catch {
        onSendCommand('control.vision', payload as Record<string, unknown>);
        if (options.syncTarget) {
          targetDirtyRef.current = false;
          setTargetDirty(false);
        }
        if (options.syncParams) {
          paramsDirtyRef.current = false;
          setParamsDirty(false);
        }
        onNotice(options.fallbackMessage);
        return true;
      } finally {
        setBusyAction(null);
      }
    },
    [applyServerStatus, onNotice, onSendCommand],
  );

  const handleToggleEnabled = () => {
    const nextEnabled = !liveStatus.enabled;
    void configureVision(
      { enabled: nextEnabled },
      {
        action: 'toggle',
        successMessage: nextEnabled
          ? `已开启屏幕视觉感知（${VISION_DISPLAY_MODE_META[liveStatus.mode].shortLabel}）。`
          : '已关闭屏幕视觉感知。',
        fallbackMessage: `视觉 REST 接口未响应，已通过 WebSocket 下发「${nextEnabled ? '开启' : '关闭'}屏幕视觉」指令。`,
      },
    );
  };

  const handleSelectDisplayMode = (mode: VisionDisplayMode) => {
    const meta = VISION_DISPLAY_MODE_META[mode];
    void configureVision(
      { mode },
      {
        action: 'mode',
        successMessage: `已切换展示模式：${meta.label}`,
        fallbackMessage: `视觉 REST 接口未响应，已通过 WebSocket 切换为「${meta.label}」。`,
      },
    );
  };

  const handleSelectTargetMode = (targetMode: VisionTargetMode) => {
    setDraftTargetMode(targetMode);
    targetDirtyRef.current = true;
    setTargetDirty(true);
    setLocalError(null);
  };

  const handleMonitorSelectChange = (event: React.ChangeEvent<HTMLSelectElement>) => {
    const parsed = Number.parseInt(event.target.value, 10);
    if (!Number.isFinite(parsed) || parsed < 1) return;
    setDraftTargetMode('monitor');
    setDraftMonitorIndex(parsed);
    targetDirtyRef.current = true;
    setTargetDirty(true);
    void configureVision(
      {
        target_mode: 'monitor',
        target_monitor_index: parsed,
      },
      {
        action: 'target',
        successMessage: `已切换捕获显示器：#${parsed}`,
        fallbackMessage: `已通过 WebSocket 下发显示器 #${parsed} 捕获配置。`,
        syncTarget: true,
      },
    );
  };

  const handleWindowSelectChange = (event: React.ChangeEvent<HTMLSelectElement>) => {
    const selectedTitle = event.target.value;
    if (!selectedTitle) return;
    setDraftTargetMode('window');
    setDraftWindowKeyword(selectedTitle);
    targetDirtyRef.current = true;
    setTargetDirty(true);
    void configureVision(
      {
        target_mode: 'window',
        target_window_keyword: selectedTitle,
      },
      {
        action: 'target',
        successMessage: `已选择捕获窗口：${truncateText(selectedTitle, 28)}`,
        fallbackMessage: `已通过 WebSocket 下发窗口捕获目标：${truncateText(selectedTitle, 28)}`,
        syncTarget: true,
      },
    );
  };

  const handleApplyTarget = (event?: React.FormEvent<HTMLFormElement>) => {
    event?.preventDefault();
    const payload: VisionConfigUpdateRequest =
      draftTargetMode === 'monitor'
        ? {
            target_mode: 'monitor',
            target_monitor_index: draftMonitorIndex,
          }
        : {
            target_mode: 'window',
            target_window_keyword: draftWindowKeyword.trim(),
          };

    const label =
      draftTargetMode === 'monitor'
        ? `显示器 #${draftMonitorIndex}`
        : draftWindowKeyword.trim()
          ? `窗口关键词「${truncateText(draftWindowKeyword.trim(), 24)}」`
          : '自动匹配当前可见窗口';

    void configureVision(payload, {
      action: 'target',
      successMessage: `已应用捕获目标：${label}`,
      fallbackMessage: `视觉 REST 接口未响应，已通过 WebSocket 下发捕获目标（${label}）。`,
      syncTarget: true,
    });
  };

  const handleSaveParams = () => {
    const payload: VisionConfigUpdateRequest = {
      diff_threshold: Number(draftDiffThreshold.toFixed(2)),
      min_llm_interval_sec: Math.round(draftMinLlmInterval),
      preview_fps: Number(draftPreviewFps.toFixed(1)),
    };
    void configureVision(payload, {
      action: 'params',
      successMessage: `已保存视觉参数（阈值 ${Math.round(draftDiffThreshold * 100)}% · 冷却 ${Math.round(draftMinLlmInterval)}s · 预览 ${draftPreviewFps.toFixed(1)} fps）。`,
      fallbackMessage: '视觉 REST 接口未响应，已通过 WebSocket 下发视觉参数配置。',
      syncParams: true,
    });
  };

  const handleResetParams = () => {
    paramsDirtyRef.current = false;
    draggingSliderRef.current = false;
    setParamsDirty(false);
    setDraftDiffThreshold(liveStatus.diff_threshold);
    setDraftMinLlmInterval(liveStatus.min_llm_interval_sec);
    setDraftPreviewFps(liveStatus.preview_fps);
  };

  const handleSnapshot = async () => {
    setLocalError(null);
    setBusyAction('snapshot');
    try {
      const res = await fetch('/api/vision/snapshot', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ force_llm: true, inject_event: true }),
      });

      if (res.status === 404 || res.status === 405 || res.status === 501) {
        const msg = '屏幕抓拍接口暂不可用，请确认后端 Vision 模块已启用。';
        setLocalError(msg);
        onNotice(msg, true);
        return;
      }

      const data = (await res.json().catch(() => null)) as
        | (Partial<VisionSnapshotResponse> & { detail?: string })
        | null;

      if (data?.status) {
        const mergedStatus: Partial<VisionStatus> = {
          ...data.status,
          last_observation:
            data.status.last_observation || data.observation || liveStatus.last_observation,
          last_diff:
            typeof data.diff === 'number' ? data.diff : data.status.last_diff,
          target_label:
            data.status.target_label || data.target_label || liveStatus.target_label,
          frame_width:
            typeof data.width === 'number' && data.width > 0
              ? data.width
              : data.status.frame_width,
          frame_height:
            typeof data.height === 'number' && data.height > 0
              ? data.height
              : data.status.frame_height,
          mock_mode:
            typeof data.mock_mode === 'boolean' ? data.mock_mode : data.status.mock_mode,
        };
        applyServerStatus(mergedStatus, { notifyParent: true });
      } else if (data?.observation) {
        applyServerStatus(
          {
            last_observation: data.observation,
            last_observation_at: Date.now() / 1000,
            last_diff: typeof data.diff === 'number' ? data.diff : liveStatus.last_diff,
            target_label: data.target_label || liveStatus.target_label,
            frame_width: data.width ?? liveStatus.frame_width,
            frame_height: data.height ?? liveStatus.frame_height,
            mock_mode: data.mock_mode ?? liveStatus.mock_mode,
          },
          { notifyParent: true },
        );
      }

      if (!res.ok || data?.ok === false) {
        const errMsg =
          data?.error ||
          data?.message ||
          data?.detail ||
          data?.status?.last_error ||
          `立即抓拍解读失败 (HTTP ${res.status})`;
        setLocalError(errMsg);
        onNotice(errMsg, true);
        return;
      }

      if (data?.image_b64 && data.image_b64.trim()) {
        setSnapshotPreview({
          image_b64: data.image_b64,
          width: data.width ?? data.status?.frame_width ?? 0,
          height: data.height ?? data.status?.frame_height ?? 0,
          target_label:
            data.target_label || data.status?.target_label || liveStatus.target_label || '屏幕快照',
          diff:
            typeof data.diff === 'number'
              ? data.diff
              : data.status?.last_diff ?? liveStatus.last_diff,
          analyzed: Boolean(data.analyzed),
          mock_mode: Boolean(data.mock_mode ?? data.status?.mock_mode),
          captured_at: Date.now(),
        });
        setShowPreview(true);
      }

      setLocalError(null);
      onNotice(
        data?.message ||
          (data?.analyzed
            ? '抓拍完成，AI 已更新视觉观察并注入直播事件流。'
            : '抓拍完成，画面帧已刷新。'),
      );
    } catch {
      const msg = '抓拍解读请求失败：无法连接后端 /api/vision/snapshot 接口。';
      setLocalError(msg);
      onNotice(msg, true);
    } finally {
      setBusyAction(null);
    }
  };

  const handleRefreshAll = () => {
    void fetchStatus();
    void fetchSources(true);
  };

  const displayModeMeta =
    VISION_DISPLAY_MODE_META[liveStatus.mode] ?? VISION_DISPLAY_MODE_META.projection;

  const monitorOptions: VisionMonitorSource[] =
    monitors.length > 0
      ? monitors.some((m) => m.index === draftMonitorIndex)
        ? monitors
        : [
            ...monitors,
            {
              index: draftMonitorIndex,
              label: `显示器 ${draftMonitorIndex}`,
              width: 0,
              height: 0,
              left: 0,
              top: 0,
              is_primary: draftMonitorIndex === 1,
            },
          ]
      : [
          {
            index: draftMonitorIndex,
            label: draftMonitorIndex === 1 ? '主显示器' : `显示器 ${draftMonitorIndex}`,
            width: 0,
            height: 0,
            left: 0,
            top: 0,
            is_primary: draftMonitorIndex === 1,
          },
        ];

  const matchedWindowValue = windows.some((w) => w.title === draftWindowKeyword)
    ? draftWindowKeyword
    : '';

  const liveDiff = clampNumber(liveStatus.last_diff, 0, 1, 0);
  const liveThreshold = clampNumber(liveStatus.diff_threshold, 0.01, 0.5, 0.08);
  const diffFillPct = Math.min(100, Math.max(0, (liveDiff / DIFF_METER_MAX) * 100));
  const thresholdMarkerPct = Math.min(98, Math.max(2, (liveThreshold / DIFF_METER_MAX) * 100));
  const diffTriggered = liveDiff >= liveThreshold && liveDiff > 0;

  const frameResolutionText =
    liveStatus.frame_width && liveStatus.frame_height
      ? `${liveStatus.frame_width}×${liveStatus.frame_height}`
      : '暂无帧';

  const errorBannerText = localError || liveStatus.last_error || null;

  return (
    <section className="ctrl-card ctrl-vision-card">
      {/* 1. Card Header */}
      <div className="ctrl-card-head">
        <h2 className="ctrl-card-title">
          <ScanEye size={16} />
          <span>屏幕视觉感知与投影大屏</span>
        </h2>
        <div className="ctrl-inline-badges">
          <span
            className={`ctrl-mini-badge ${liveStatus.enabled ? 'vision-on' : 'vision-off'}`}
          >
            <span className={`ctrl-dot ${liveStatus.enabled ? 'online' : 'offline'}`} />
            <span>{liveStatus.enabled ? '已开启' : '已关闭'}</span>
          </span>
          <span
            className={`ctrl-mini-badge ${
              liveStatus.mode === 'projection' ? 'vision-projection' : 'vision-transparent'
            }`}
          >
            <Layers size={11} className="ctrl-icon-shrink" />
            <span>{displayModeMeta.shortLabel}</span>
          </span>
          {liveStatus.mock_mode && (
            <span className="ctrl-mini-badge vision-mock">
              <span>Mock 视觉</span>
            </span>
          )}
          <button
            type="button"
            className="ctrl-btn inline compact"
            disabled={refreshingSources}
            onClick={handleRefreshAll}
            title="刷新视觉状态与屏幕/窗口捕获源"
          >
            <RefreshCw
              size={12}
              className={`ctrl-icon-shrink ${refreshingSources ? 'ctrl-spin' : ''}`}
            />
            <span>刷新源</span>
          </button>
        </div>
      </div>

      {/* Error Alert Banner */}
      {errorBannerText && (
        <div className="ctrl-error-box" role="alert">
          <AlertTriangle size={14} className="ctrl-icon-shrink" />
          <span>{errorBannerText}</span>
        </div>
      )}

      {/* 2. Master Toggle Row */}
      <div className="ctrl-toggle-row ctrl-vision-master-toggle">
        <div className="ctrl-toggle-label">
          <span className="ctrl-toggle-title">开启屏幕视觉感知</span>
          <span className="ctrl-toggle-desc">
            投影大屏模式会自动将 Live2D 缩移至角落机位；纯透明模式会隐藏大屏与底色以叠入 OBS
          </span>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={liveStatus.enabled}
          aria-label="开启屏幕视觉感知"
          disabled={busyAction === 'toggle'}
          className={`ctrl-switch ${liveStatus.enabled ? 'on' : ''}`}
          onClick={handleToggleEnabled}
        >
          <span className="ctrl-switch-thumb" />
        </button>
      </div>

      {/* 3. Dual Display Mode Switcher */}
      <div className="ctrl-subblock">
        <div className="ctrl-field-label-row">
          <span className="ctrl-sublabel">舞台双展示模式</span>
          <span className="ctrl-card-meta">点击即刻生效</span>
        </div>
        <div className="ctrl-vision-mode-grid">
          {DISPLAY_MODES.map((mode) => {
            const meta = VISION_DISPLAY_MODE_META[mode];
            const isActive = liveStatus.mode === mode;
            return (
              <button
                key={mode}
                type="button"
                disabled={busyAction === 'mode'}
                className={`ctrl-btn ctrl-vision-mode-btn ${isActive ? 'active' : ''}`}
                onClick={() => handleSelectDisplayMode(mode)}
              >
                <span className="ctrl-vision-mode-head">
                  {mode === 'projection' ? (
                    <Monitor size={14} className="ctrl-icon-shrink" />
                  ) : (
                    <Layers size={14} className="ctrl-icon-shrink" />
                  )}
                  <span className="ctrl-vision-mode-title">{meta.label}</span>
                </span>
                <span className="ctrl-vision-mode-hint">{meta.hint}</span>
              </button>
            );
          })}
        </div>
      </div>

      {/* 4. Capture Source Selector (Window / Monitor) */}
      <form className="ctrl-vision-section" onSubmit={handleApplyTarget}>
        <div className="ctrl-field-label-row">
          <span className="ctrl-sublabel-icon">
            <Target size={13} className="ctrl-icon-shrink" />
            <span>捕获目标源选择</span>
          </span>
          {captureBackend && (
            <span className="ctrl-card-meta">采集引擎: {captureBackend}</span>
          )}
        </div>

        <div className="ctrl-vision-target-grid">
          {TARGET_MODES.map((tMode) => {
            const meta = VISION_TARGET_MODE_META[tMode];
            const isSelected = draftTargetMode === tMode;
            return (
              <button
                key={tMode}
                type="button"
                className={`ctrl-btn ctrl-vision-target-btn ${isSelected ? 'active' : ''}`}
                onClick={() => handleSelectTargetMode(tMode)}
              >
                <span className="ctrl-vision-mode-head">
                  {tMode === 'window' ? (
                    <AppWindow size={14} className="ctrl-icon-shrink" />
                  ) : (
                    <Monitor size={14} className="ctrl-icon-shrink" />
                  )}
                  <span className="ctrl-truncate">{meta.label}</span>
                </span>
                <span className="ctrl-btn-sub">{meta.hint}</span>
              </button>
            );
          })}
        </div>

        {draftTargetMode === 'monitor' ? (
          <div className="ctrl-field">
            <div className="ctrl-field-label-row">
              <label className="ctrl-field-label" htmlFor="vision-monitor-select">
                选择显示器 ({monitors.length} 个已检测)
              </label>
              <span className="ctrl-card-meta">选择后即时应用</span>
            </div>
            <select
              id="vision-monitor-select"
              className="ctrl-select"
              value={String(draftMonitorIndex)}
              onChange={handleMonitorSelectChange}
            >
              {monitorOptions.map((m) => (
                <option key={m.index} value={String(m.index)}>
                  {formatMonitorOption(m)}
                </option>
              ))}
            </select>
          </div>
        ) : (
          <div className="ctrl-subblock">
            <div className="ctrl-field">
              <div className="ctrl-field-label-row">
                <label className="ctrl-field-label" htmlFor="vision-window-select">
                  可见窗口快捷选择 ({windows.length} 个)
                </label>
                <span className="ctrl-card-meta">选中即填充关键词并应用</span>
              </div>
              <select
                id="vision-window-select"
                className="ctrl-select"
                value={matchedWindowValue}
                onChange={handleWindowSelectChange}
              >
                <option value="">
                  {windows.length > 0
                    ? `-- 从 ${windows.length} 个可见窗口中快速选择 --`
                    : '-- 暂未枚举到可见桌面窗口 --'}
                </option>
                {windows.map((w, idx) => (
                  <option key={`${w.hwnd}-${idx}`} value={w.title}>
                    {formatWindowOption(w)}
                  </option>
                ))}
              </select>
            </div>

            {windows.length === 0 && (
              <div className="ctrl-empty-hint compact">
                未枚举到可用桌面窗口
                {sourcesError ? `（${sourcesError}）` : ''}
                。仍可在下方手动输入窗口标题关键词，或切至「整个显示器」模式进行全屏捕获。
              </div>
            )}

            <div className="ctrl-field">
              <div className="ctrl-field-label-row">
                <label className="ctrl-field-label" htmlFor="vision-window-keyword">
                  窗口标题关键词 (target_window_keyword)
                </label>
                <span className="ctrl-card-meta">留空则按后台默认回退</span>
              </div>
              <input
                id="vision-window-keyword"
                type="text"
                className="ctrl-input"
                value={draftWindowKeyword}
                onChange={(e) => {
                  targetDirtyRef.current = true;
                  setTargetDirty(true);
                  setDraftWindowKeyword(e.target.value);
                }}
                placeholder="例如：VS Code / Chrome / 浏览器 / 游戏窗口名"
                autoComplete="off"
              />
            </div>
          </div>
        )}

        <div className="ctrl-btn-wrap">
          <button
            type="submit"
            disabled={busyAction === 'target'}
            className={`ctrl-btn inline ${targetDirty ? 'primary' : ''}`}
          >
            <Target size={14} className="ctrl-icon-shrink" />
            <span>
              {busyAction === 'target'
                ? '应用中…'
                : targetDirty
                  ? '应用捕获目标 *'
                  : '应用捕获目标'}
            </span>
          </button>

          <button
            type="button"
            className="ctrl-btn inline"
            disabled={refreshingSources}
            onClick={() => void fetchSources(true)}
          >
            <RefreshCw
              size={14}
              className={`ctrl-icon-shrink ${refreshingSources ? 'ctrl-spin' : ''}`}
            />
            <span>刷新源列表</span>
          </button>
        </div>
      </form>

      {/* 5. Frame-Diff & Throttling Sliders */}
      <div className="ctrl-vision-slider-group">
        <div className="ctrl-field-label-row">
          <span className="ctrl-sublabel">帧差门控与流控参数</span>
          <span className="ctrl-card-meta">
            {paramsDirty ? '有未保存调整，点击下方保存生效' : '已与后端同步'}
          </span>
        </div>

        <div className="ctrl-vision-slider-item">
          <div className="ctrl-vision-slider-head">
            <label htmlFor="vision-diff-threshold" className="ctrl-vision-slider-label">
              帧差变化阈值 (diff_threshold)
            </label>
            <span className="ctrl-vision-slider-val">
              {Math.round(draftDiffThreshold * 100)}% ({draftDiffThreshold.toFixed(2)})
            </span>
          </div>
          <input
            id="vision-diff-threshold"
            type="range"
            className="ctrl-vision-range"
            min={0.01}
            max={0.5}
            step={0.01}
            value={draftDiffThreshold}
            onPointerDown={() => {
              draggingSliderRef.current = true;
            }}
            onPointerUp={() => {
              draggingSliderRef.current = false;
            }}
            onPointerCancel={() => {
              draggingSliderRef.current = false;
            }}
            onBlur={() => {
              draggingSliderRef.current = false;
            }}
            onChange={(e) => {
              paramsDirtyRef.current = true;
              setParamsDirty(true);
              setDraftDiffThreshold(Number.parseFloat(e.target.value));
            }}
          />
        </div>

        <div className="ctrl-vision-slider-item">
          <div className="ctrl-vision-slider-head">
            <label htmlFor="vision-min-llm-interval" className="ctrl-vision-slider-label">
              视觉解读冷却 (min_llm_interval_sec)
            </label>
            <span className="ctrl-vision-slider-val">{Math.round(draftMinLlmInterval)} 秒</span>
          </div>
          <input
            id="vision-min-llm-interval"
            type="range"
            className="ctrl-vision-range"
            min={3}
            max={120}
            step={1}
            value={draftMinLlmInterval}
            onPointerDown={() => {
              draggingSliderRef.current = true;
            }}
            onPointerUp={() => {
              draggingSliderRef.current = false;
            }}
            onPointerCancel={() => {
              draggingSliderRef.current = false;
            }}
            onBlur={() => {
              draggingSliderRef.current = false;
            }}
            onChange={(e) => {
              paramsDirtyRef.current = true;
              setParamsDirty(true);
              setDraftMinLlmInterval(Number.parseInt(e.target.value, 10));
            }}
          />
        </div>

        <div className="ctrl-vision-slider-item">
          <div className="ctrl-vision-slider-head">
            <label htmlFor="vision-preview-fps" className="ctrl-vision-slider-label">
              投影大屏预览帧率 (preview_fps)
            </label>
            <span className="ctrl-vision-slider-val">{draftPreviewFps.toFixed(1)} fps</span>
          </div>
          <input
            id="vision-preview-fps"
            type="range"
            className="ctrl-vision-range"
            min={0.5}
            max={10}
            step={0.5}
            value={draftPreviewFps}
            onPointerDown={() => {
              draggingSliderRef.current = true;
            }}
            onPointerUp={() => {
              draggingSliderRef.current = false;
            }}
            onPointerCancel={() => {
              draggingSliderRef.current = false;
            }}
            onBlur={() => {
              draggingSliderRef.current = false;
            }}
            onChange={(e) => {
              paramsDirtyRef.current = true;
              setParamsDirty(true);
              setDraftPreviewFps(Number.parseFloat(e.target.value));
            }}
          />
        </div>

        <div className="ctrl-btn-wrap">
          <button
            type="button"
            disabled={busyAction === 'params'}
            className={`ctrl-btn inline ${paramsDirty ? 'primary' : ''}`}
            onClick={handleSaveParams}
          >
            <Save size={14} className="ctrl-icon-shrink" />
            <span>{busyAction === 'params' ? '保存中…' : '保存视觉参数'}</span>
          </button>

          {paramsDirty && (
            <button
              type="button"
              className="ctrl-btn inline compact"
              onClick={handleResetParams}
            >
              <span>还原当前值</span>
            </button>
          )}
        </div>
      </div>

      {/* 6. Live Vision Telemetry & AI Observation Box */}
      <div className="ctrl-vision-telemetry">
        <div className="ctrl-vision-meter-box">
          <div className="ctrl-vision-meter-head">
            <span className="ctrl-sublabel-icon">
              <Eye size={13} className="ctrl-icon-shrink" />
              <span>实时画面帧差 (last_diff)</span>
            </span>
            <div className="ctrl-vision-meter-values">
              <span className={`ctrl-vision-diff-num ${diffTriggered ? 'triggered' : ''}`}>
                {(liveDiff * 100).toFixed(1)}%
              </span>
              <span className="ctrl-card-meta">
                / 阈值 {Math.round(liveThreshold * 100)}%
              </span>
            </div>
          </div>

          <div
            className="ctrl-vision-meter-track"
            role="progressbar"
            aria-label="当前画面帧差比例"
            aria-valuemin={0}
            aria-valuemax={50}
            aria-valuenow={Number((liveDiff * 100).toFixed(1))}
          >
            <div
              className={`ctrl-vision-meter-fill ${
                liveDiff >= 0.35 ? 'high' : diffTriggered ? 'triggered' : ''
              }`}
              style={{ width: `${diffFillPct}%` }}
            />
            <div
              className="ctrl-vision-meter-threshold"
              style={{ left: `${thresholdMarkerPct}%` }}
              title={`触发阈值：${Math.round(liveThreshold * 100)}%`}
            />
          </div>
          <div className="ctrl-vision-meter-scale">
            <span>0%</span>
            <span>阈值线 {Math.round(liveThreshold * 100)}%</span>
            <span>50%+</span>
          </div>
        </div>

        <div className="ctrl-vision-stats">
          <div className="ctrl-kv ctrl-vision-stat-wide">
            <div className="ctrl-kv-k">当前活跃捕获源</div>
            <div className="ctrl-kv-v">{liveStatus.target_label || '未捕获'}</div>
          </div>
          <div className="ctrl-kv">
            <div className="ctrl-kv-k">画面分辨率</div>
            <div className="ctrl-kv-v">{frameResolutionText}</div>
          </div>
          <div className="ctrl-kv">
            <div className="ctrl-kv-k">最近采样帧时间</div>
            <div className="ctrl-kv-v">
              {formatClockTime(liveStatus.last_frame_at, '暂无帧')}
            </div>
          </div>
        </div>

        <div className="ctrl-vision-obs-box">
          <div className="ctrl-vision-obs-head">
            <span className="ctrl-sublabel-icon">
              <Sparkles size={13} className="ctrl-icon-shrink" />
              <span>最近一次 AI 视觉观察摘要</span>
            </span>
            <span className="ctrl-card-meta">
              {formatClockTime(liveStatus.last_observation_at, '待触发')}
            </span>
          </div>

          {liveStatus.last_observation.trim() ? (
            <p className="ctrl-vision-obs-text">{liveStatus.last_observation}</p>
          ) : (
            <div className="ctrl-empty-hint compact">
              尚未生成视觉观察摘要。开启屏幕视觉或在下方点击「立即抓拍解读」即可触发一次多模态看屏分析。
            </div>
          )}
        </div>
      </div>

      {/* 7. Instant Snapshot & LLM Analyze Action */}
      <div className="ctrl-vision-snapshot-bar">
        <button
          type="button"
          className="ctrl-btn inline primary ctrl-vision-snapshot-btn"
          disabled={busyAction === 'snapshot'}
          onClick={() => void handleSnapshot()}
        >
          {busyAction === 'snapshot' ? (
            <RefreshCw size={15} className="ctrl-icon-shrink ctrl-spin" />
          ) : (
            <Camera size={15} className="ctrl-icon-shrink" />
          )}
          <span>{busyAction === 'snapshot' ? '正在抓拍解读…' : '立即抓拍解读'}</span>
        </button>
        <span className="ctrl-card-meta">
          强制抓取当前源并触发视觉模型解读，结果将注入自主大脑事件流
        </span>
      </div>

      {snapshotPreview && showPreview && (
        <div className="ctrl-vision-preview">
          <div className="ctrl-vision-preview-head">
            <span className="ctrl-card-meta">
              抓拍缩略图 · {snapshotPreview.target_label}
              {snapshotPreview.width > 0 && snapshotPreview.height > 0
                ? ` (${snapshotPreview.width}×${snapshotPreview.height})`
                : ''}
              {' · 帧差 '}
              {(snapshotPreview.diff * 100).toFixed(1)}% ·{' '}
              {formatClockTime(snapshotPreview.captured_at, '--:--:--')}
            </span>
            <button
              type="button"
              className="ctrl-icon-btn"
              onClick={() => setShowPreview(false)}
              title="收起抓拍缩略图"
              aria-label="收起抓拍缩略图"
            >
              <X size={13} />
            </button>
          </div>
          <img
            src={toImageDataUri(snapshotPreview.image_b64)}
            alt={`抓拍画面预览：${snapshotPreview.target_label}`}
            className="ctrl-vision-preview-img"
          />
        </div>
      )}
    </section>
  );
}
