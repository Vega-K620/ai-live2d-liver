import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Cpu,
  Eye,
  EyeOff,
  FileWarning,
  HeartPulse,
  KeyRound,
  RefreshCw,
  Save,
  Settings,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  UserCog,
} from 'lucide-react';
import {
  DANMAKU_STATE_META,
  VISION_DISPLAY_MODE_META,
  type BlocklistPayload,
  type BlocklistUpdateResponse,
  type ConfigEditablePayload,
  type ConfigUpdateResponse,
  type DiagnosticCheckStatus,
  type EditableAutonomyConfig,
  type EditableLlmProviderConfig,
  type EditableLlmSlotConfig,
  type EditableSafetyBudgetConfig,
  type LlmSlotName,
  type PersonaEditablePayload,
  type PersonaUpdateResponse,
  type SystemHealthReport,
} from '../shared/protocol';

export interface SettingsEditorCardProps {
  onNotice: (text: string, isError?: boolean) => void;
  onConfigUpdated?: () => void;
}

type SettingsSubTabId = 'config' | 'persona' | 'blocklist' | 'diagnostics';

interface PersonaDraftState {
  name: string;
  english_name: string;
  role_title: string;
  identity: string;
  speaking_style_text: string;
  opening_greeting: string;
  closing_farewell: string;
  default_topics_text: string;
}

interface SafetyDraftState {
  enabled: boolean;
  input_anti_injection: boolean;
  llm_double_check: boolean;
  budget: EditableSafetyBudgetConfig;
}

interface ConfigDraftState {
  providers: Record<string, EditableLlmProviderConfig>;
  slots: Record<LlmSlotName, EditableLlmSlotConfig>;
  autonomy: EditableAutonomyConfig;
  safety: SafetyDraftState;
}

const SUBTABS: Array<{
  id: SettingsSubTabId;
  label: string;
  shortLabel: string;
  testId: string;
}> = [
  { id: 'config', label: '模型与参数', shortLabel: '模型参数', testId: 'settings-subtab-config' },
  { id: 'persona', label: '人设卡', shortLabel: '人设卡', testId: 'settings-subtab-persona' },
  { id: 'blocklist', label: '违禁词表', shortLabel: '违禁词表', testId: 'settings-subtab-blocklist' },
  { id: 'diagnostics', label: '系统自检', shortLabel: '系统自检', testId: 'settings-subtab-diagnostics' },
];

const LLM_SLOTS_META: Array<{
  key: LlmSlotName;
  label: string;
  hint: string;
  budgetKey: keyof EditableSafetyBudgetConfig;
  budgetLabel: string;
}> = [
  {
    key: 'performer',
    label: '前台表演环 (performer)',
    hint: '口语回复、内嵌表情与微动作',
    budgetKey: 'max_performer_calls_per_hour',
    budgetLabel: '表演环上限 (次/小时)',
  },
  {
    key: 'director',
    label: '后台导播环 (director)',
    hint: '切场景、运镜、白板、BGM 与话题决策',
    budgetKey: 'max_director_calls_per_hour',
    budgetLabel: '导播环上限 (次/小时)',
  },
  {
    key: 'vision',
    label: '屏幕视觉环 (vision)',
    hint: '多模态看屏解说（推荐视觉模型）',
    budgetKey: 'max_vision_calls_per_hour',
    budgetLabel: '视觉环上限 (次/小时)',
  },
  {
    key: 'safety',
    label: '出口合规复检 (safety)',
    hint: '低延迟轻量复检模型（建议 temperature=0）',
    budgetKey: 'max_safety_calls_per_hour',
    budgetLabel: '复检环上限 (次/小时)',
  },
];

const PROVIDER_HINT_MAP: Record<string, string> = {
  openai_compat: 'OpenAI 兼容接口（DeepSeek / Qwen / OpenAI 等）',
  gemini_native: 'Google Gemini 原生 API',
  ollama_local: '本地 Ollama OpenAI 兼容服务',
};

const SUBSYSTEM_LABEL_MAP: Record<string, string> = {
  stage_state: '舞台状态',
  llm_client: '多槽位 LLM',
  budget_limiter: '小时预算',
  safety_guard: '安全防线',
  autonomy: '自主节奏',
  tts: 'TTS 引擎',
  search: '联网搜索',
  danmaku: '弹幕配置',
  vision: '屏幕视觉',
};

const DEFAULT_SLOTS: Record<LlmSlotName, EditableLlmSlotConfig> = {
  performer: { provider: 'openai_compat', model: '', temperature: 0.8, max_tokens: 400 },
  director: { provider: 'openai_compat', model: '', temperature: 0.5, max_tokens: 800 },
  vision: { provider: 'gemini_native', model: '', temperature: 0.5, max_tokens: 400 },
  safety: { provider: 'openai_compat', model: '', temperature: 0.0, max_tokens: 120 },
};

async function extractApiError(res: Response, fallback: string): Promise<string> {
  try {
    const body = (await res.json()) as {
      detail?: string | Array<{ msg?: string; loc?: Array<string | number> }>;
      message?: string;
      error?: string;
    };
    if (typeof body?.detail === 'string' && body.detail.trim()) {
      return body.detail.trim();
    }
    if (Array.isArray(body?.detail) && body.detail.length > 0) {
      const first = body.detail[0];
      if (first?.msg) {
        const loc = Array.isArray(first.loc) ? first.loc.join('.') : '';
        return loc ? `${loc}: ${first.msg}` : first.msg;
      }
    }
    if (typeof body?.message === 'string' && body.message.trim()) {
      return body.message.trim();
    }
    if (typeof body?.error === 'string' && body.error.trim()) {
      return body.error.trim();
    }
  } catch {
    // Fallback to HTTP status message
  }
  return `${fallback} (HTTP ${res.status})`;
}

function buildConfigDraft(payload: ConfigEditablePayload): ConfigDraftState {
  const providers: Record<string, EditableLlmProviderConfig> = {};
  for (const [key, item] of Object.entries(payload.llm?.providers ?? {})) {
    providers[key] = {
      type: item.type ?? 'openai_compatible',
      base_url: item.base_url ?? '',
      api_key_configured: Boolean(item.api_key_configured),
      api_key_masked: item.api_key_masked ?? '',
    };
  }

  const slots: Record<LlmSlotName, EditableLlmSlotConfig> = {
    performer: { ...DEFAULT_SLOTS.performer, ...(payload.llm?.slots?.performer ?? {}) },
    director: { ...DEFAULT_SLOTS.director, ...(payload.llm?.slots?.director ?? {}) },
    vision: { ...DEFAULT_SLOTS.vision, ...(payload.llm?.slots?.vision ?? {}) },
    safety: { ...DEFAULT_SLOTS.safety, ...(payload.llm?.slots?.safety ?? {}) },
  };

  return {
    providers,
    slots,
    autonomy: {
      auto_start: Boolean(payload.autonomy?.auto_start),
      director_interval_sec: Number(payload.autonomy?.director_interval_sec ?? 30),
      dead_air_sec: Number(payload.autonomy?.dead_air_sec ?? 18),
      max_danmaku_batch: Number(payload.autonomy?.max_danmaku_batch ?? 5),
      stale_danmaku_sec: Number(payload.autonomy?.stale_danmaku_sec ?? 45),
    },
    safety: {
      enabled: Boolean(payload.safety?.enabled ?? true),
      input_anti_injection: Boolean(payload.safety?.input_anti_injection ?? true),
      llm_double_check: Boolean(payload.safety?.llm_double_check ?? true),
      budget: {
        max_performer_calls_per_hour: Number(
          payload.safety?.budget?.max_performer_calls_per_hour ?? 240,
        ),
        max_director_calls_per_hour: Number(
          payload.safety?.budget?.max_director_calls_per_hour ?? 120,
        ),
        max_vision_calls_per_hour: Number(
          payload.safety?.budget?.max_vision_calls_per_hour ?? 60,
        ),
        max_safety_calls_per_hour: Number(
          payload.safety?.budget?.max_safety_calls_per_hour ?? 300,
        ),
      },
    },
  };
}

function buildPersonaDraft(payload: PersonaEditablePayload): PersonaDraftState {
  return {
    name: payload.name ?? '',
    english_name: payload.english_name ?? '',
    role_title: payload.role_title ?? '',
    identity: payload.identity ?? '',
    speaking_style_text: Array.isArray(payload.speaking_style)
      ? payload.speaking_style.join('\n')
      : '',
    opening_greeting: payload.opening_greeting ?? '',
    closing_farewell: payload.closing_farewell ?? '',
    default_topics_text: Array.isArray(payload.default_topics)
      ? payload.default_topics.join('\n')
      : '',
  };
}

function splitNonEmptyLines(text: string): string[] {
  return text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0);
}

function countDraftBlocklistRules(text: string): {
  total: number;
  literal: number;
  regex: number;
} {
  let literal = 0;
  let regex = 0;
  for (const raw of text.split(/\r?\n/)) {
    const trimmed = raw.trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    if (trimmed.slice(0, 6).toLowerCase() === 'regex:') {
      regex += 1;
    } else {
      literal += 1;
    }
  }
  return { total: literal + regex, literal, regex };
}

function formatUptime(sec: number): string {
  const total = Math.max(0, Math.floor(Number.isFinite(sec) ? sec : 0));
  const hours = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hours > 0) {
    return `${hours}h ${String(mins).padStart(2, '0')}m ${String(secs).padStart(2, '0')}s`;
  }
  if (mins > 0) {
    return `${mins}m ${String(secs).padStart(2, '0')}s`;
  }
  return `${secs}s`;
}

function formatBytes(bytes: number): string {
  const val = Number.isFinite(bytes) && bytes > 0 ? bytes : 0;
  if (val < 1024) return `${val} B`;
  if (val < 1024 * 1024) return `${(val / 1024).toFixed(1)} KB`;
  return `${(val / (1024 * 1024)).toFixed(2)} MB`;
}

function formatTimestampMs(tsMs: number): string {
  if (!tsMs || !Number.isFinite(tsMs)) return '—';
  const d = new Date(tsMs);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toTimeString().slice(0, 8);
}

function formatSubsystems(names: string[]): string {
  if (!Array.isArray(names) || names.length === 0) return '核心配置';
  return names.map((n) => SUBSYSTEM_LABEL_MAP[n] ?? n).join(' · ');
}

function getDiagStatusMeta(status: DiagnosticCheckStatus): {
  label: string;
  bannerLabel: string;
  tone: 'ok' | 'warn' | 'error';
} {
  if (status === 'error') {
    return { label: '异常', bannerLabel: '发现异常', tone: 'error' };
  }
  if (status === 'warn') {
    return { label: '警告', bannerLabel: '存在警告', tone: 'warn' };
  }
  return { label: '正常', bannerLabel: '健康', tone: 'ok' };
}

function renderSubTabIcon(id: SettingsSubTabId): React.ReactElement {
  switch (id) {
    case 'persona':
      return <UserCog size={14} className="ctrl-icon-shrink" />;
    case 'blocklist':
      return <ShieldAlert size={14} className="ctrl-icon-shrink" />;
    case 'diagnostics':
      return <HeartPulse size={14} className="ctrl-icon-shrink" />;
    default:
      return <SlidersHorizontal size={14} className="ctrl-icon-shrink" />;
  }
}

export function SettingsEditorCard({
  onNotice,
  onConfigUpdated,
}: SettingsEditorCardProps): React.ReactElement {
  const [activeSubTab, setActiveSubTab] = useState<SettingsSubTabId>('config');

  // --- Sub-tab 1: Config state ---
  const [configMeta, setConfigMeta] = useState<ConfigEditablePayload | null>(null);
  const [configDraft, setConfigDraft] = useState<ConfigDraftState | null>(null);
  const [providerKeyInputs, setProviderKeyInputs] = useState<Record<string, string>>({});
  const [showKeyMap, setShowKeyMap] = useState<Record<string, boolean>>({});
  const [configLoading, setConfigLoading] = useState<boolean>(false);
  const [configSaving, setConfigSaving] = useState<boolean>(false);
  const [configError, setConfigError] = useState<string | null>(null);
  const [configSaveResult, setConfigSaveResult] = useState<ConfigUpdateResponse | null>(null);

  // --- Sub-tab 2: Persona state ---
  const [personaMeta, setPersonaMeta] = useState<PersonaEditablePayload | null>(null);
  const [personaDraft, setPersonaDraft] = useState<PersonaDraftState | null>(null);
  const [personaLoading, setPersonaLoading] = useState<boolean>(false);
  const [personaSaving, setPersonaSaving] = useState<boolean>(false);
  const [personaError, setPersonaError] = useState<string | null>(null);
  const [personaSaveResult, setPersonaSaveResult] = useState<PersonaUpdateResponse | null>(null);

  // --- Sub-tab 3: Blocklist state ---
  const [blocklistMeta, setBlocklistMeta] = useState<BlocklistPayload | null>(null);
  const [blocklistText, setBlocklistText] = useState<string>('');
  const [blocklistLoading, setBlocklistLoading] = useState<boolean>(false);
  const [blocklistSaving, setBlocklistSaving] = useState<boolean>(false);
  const [blocklistError, setBlocklistError] = useState<string | null>(null);
  const [blocklistSaveResult, setBlocklistSaveResult] = useState<BlocklistUpdateResponse | null>(
    null,
  );

  // --- Sub-tab 4: Diagnostics state ---
  const [diagnostics, setDiagnostics] = useState<SystemHealthReport | null>(null);
  const [diagLoading, setDiagLoading] = useState<boolean>(false);
  const [diagError, setDiagError] = useState<string | null>(null);

  const loadConfig = useCallback(
    async (showToast = false) => {
      setConfigLoading(true);
      setConfigError(null);
      try {
        const res = await fetch('/api/config/editable');
        if (!res.ok) {
          throw new Error(await extractApiError(res, '加载可编辑配置失败'));
        }
        const data = (await res.json()) as ConfigEditablePayload;
        setConfigMeta(data);
        setConfigDraft(buildConfigDraft(data));
        setProviderKeyInputs({});
        if (showToast) {
          onNotice('已重新读取最新配置。');
        }
      } catch (err) {
        const msg = err instanceof Error ? err.message : '加载配置失败。';
        setConfigError(msg);
        if (showToast) onNotice(msg, true);
      } finally {
        setConfigLoading(false);
      }
    },
    [onNotice],
  );

  const loadPersona = useCallback(
    async (showToast = false) => {
      setPersonaLoading(true);
      setPersonaError(null);
      try {
        const res = await fetch('/api/config/persona');
        if (!res.ok) {
          throw new Error(await extractApiError(res, '加载人设卡失败'));
        }
        const data = (await res.json()) as PersonaEditablePayload;
        setPersonaMeta(data);
        setPersonaDraft(buildPersonaDraft(data));
        if (showToast) {
          onNotice(`已重新读取人设卡「${data.name}」。`);
        }
      } catch (err) {
        const msg = err instanceof Error ? err.message : '加载人设卡失败。';
        setPersonaError(msg);
        if (showToast) onNotice(msg, true);
      } finally {
        setPersonaLoading(false);
      }
    },
    [onNotice],
  );

  const loadBlocklist = useCallback(
    async (showToast = false) => {
      setBlocklistLoading(true);
      setBlocklistError(null);
      try {
        const res = await fetch('/api/config/blocklist');
        if (!res.ok) {
          throw new Error(await extractApiError(res, '加载违禁词表失败'));
        }
        const data = (await res.json()) as BlocklistPayload;
        setBlocklistMeta(data);
        setBlocklistText(data.content ?? '');
        if (showToast) {
          onNotice(`已读取违禁词表（共 ${data.rule_count} 条规则）。`);
        }
      } catch (err) {
        const msg = err instanceof Error ? err.message : '加载违禁词表失败。';
        setBlocklistError(msg);
        if (showToast) onNotice(msg, true);
      } finally {
        setBlocklistLoading(false);
      }
    },
    [onNotice],
  );

  const runDiagnostics = useCallback(
    async (showToast = false) => {
      setDiagLoading(true);
      setDiagError(null);
      try {
        const res = await fetch('/api/system/diagnostics');
        if (!res.ok) {
          throw new Error(await extractApiError(res, '运行系统自检失败'));
        }
        const data = (await res.json()) as SystemHealthReport;
        setDiagnostics(data);
        if (showToast) {
          const meta = getDiagStatusMeta(data.status);
          onNotice(
            `系统自检完成：${meta.bannerLabel}（通过 ${data.summary.ok_count} · 警告 ${data.summary.warn_count} · 异常 ${data.summary.error_count}）`,
            data.status === 'error',
          );
        }
      } catch (err) {
        const msg = err instanceof Error ? err.message : '系统自检请求失败。';
        setDiagError(msg);
        if (showToast) onNotice(msg, true);
      } finally {
        setDiagLoading(false);
      }
    },
    [onNotice],
  );

  const loadedTabsRef = useRef<Record<SettingsSubTabId, boolean>>({
    config: false,
    persona: false,
    blocklist: false,
    diagnostics: false,
  });

  // Lazy-load each sub-tab once on first visit (manual refresh button retries anytime)
  useEffect(() => {
    if (loadedTabsRef.current[activeSubTab]) return;
    loadedTabsRef.current[activeSubTab] = true;
    if (activeSubTab === 'config') {
      void loadConfig(false);
    } else if (activeSubTab === 'persona') {
      void loadPersona(false);
    } else if (activeSubTab === 'blocklist') {
      void loadBlocklist(false);
    } else if (activeSubTab === 'diagnostics') {
      void runDiagnostics(false);
    }
  }, [activeSubTab, loadConfig, loadPersona, loadBlocklist, runDiagnostics]);

  const providerNames = useMemo(
    () => (configDraft ? Object.keys(configDraft.providers) : []),
    [configDraft],
  );

  const liveBlocklistCounts = useMemo(
    () => countDraftBlocklistRules(blocklistText),
    [blocklistText],
  );

  const blocklistDirty = blocklistMeta !== null && blocklistText !== (blocklistMeta.content ?? '');

  // --- Handlers: Config ---
  const updateProviderField = (
    providerName: string,
    field: 'type' | 'base_url',
    value: string,
  ) => {
    setConfigDraft((prev) => {
      if (!prev || !prev.providers[providerName]) return prev;
      return {
        ...prev,
        providers: {
          ...prev.providers,
          [providerName]: {
            ...prev.providers[providerName],
            [field]: value,
          },
        },
      };
    });
  };

  const updateSlotField = (
    slotName: LlmSlotName,
    field: keyof EditableLlmSlotConfig,
    value: string | number,
  ) => {
    setConfigDraft((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        slots: {
          ...prev.slots,
          [slotName]: {
            ...prev.slots[slotName],
            [field]: value,
          },
        },
      };
    });
  };

  const updateAutonomyField = <K extends keyof EditableAutonomyConfig>(
    field: K,
    value: EditableAutonomyConfig[K],
  ) => {
    setConfigDraft((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        autonomy: {
          ...prev.autonomy,
          [field]: value,
        },
      };
    });
  };

  const updateSafetyToggle = (
    field: 'enabled' | 'input_anti_injection' | 'llm_double_check',
    value: boolean,
  ) => {
    setConfigDraft((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        safety: {
          ...prev.safety,
          [field]: value,
        },
      };
    });
  };

  const updateBudgetField = (
    field: keyof EditableSafetyBudgetConfig,
    value: number,
  ) => {
    setConfigDraft((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        safety: {
          ...prev.safety,
          budget: {
            ...prev.safety.budget,
            [field]: value,
          },
        },
      };
    });
  };

  const handleSaveConfig = async (event?: React.FormEvent<HTMLFormElement>) => {
    event?.preventDefault();
    if (!configDraft) return;

    setConfigError(null);
    setConfigSaveResult(null);

    // Quick client-side numeric bounds validation
    for (const slotMeta of LLM_SLOTS_META) {
      const slot = configDraft.slots[slotMeta.key];
      if (!Number.isFinite(slot.temperature) || slot.temperature < 0 || slot.temperature > 2) {
        const msg = `${slotMeta.label} 的 Temperature 需在 0.0 ~ 2.0 之间。`;
        setConfigError(msg);
        onNotice(msg, true);
        return;
      }
      if (!Number.isFinite(slot.max_tokens) || slot.max_tokens < 16 || slot.max_tokens > 16384) {
        const msg = `${slotMeta.label} 的 Max Tokens 需在 16 ~ 16384 之间。`;
        setConfigError(msg);
        onNotice(msg, true);
        return;
      }
      const budgetVal = configDraft.safety.budget[slotMeta.budgetKey];
      if (!Number.isFinite(budgetVal) || budgetVal < 0 || budgetVal > 100000) {
        const msg = `${slotMeta.budgetLabel} 需在 0 ~ 100000 之间。`;
        setConfigError(msg);
        onNotice(msg, true);
        return;
      }
    }

    const { director_interval_sec, dead_air_sec, max_danmaku_batch, stale_danmaku_sec } =
      configDraft.autonomy;
    if (
      !Number.isFinite(director_interval_sec) ||
      director_interval_sec < 5 ||
      director_interval_sec > 600
    ) {
      const msg = '导播巡检间隔需在 5 ~ 600 秒之间。';
      setConfigError(msg);
      onNotice(msg, true);
      return;
    }
    if (!Number.isFinite(dead_air_sec) || dead_air_sec < 5 || dead_air_sec > 600) {
      const msg = '冷场暖场阈值需在 5 ~ 600 秒之间。';
      setConfigError(msg);
      onNotice(msg, true);
      return;
    }
    if (
      !Number.isFinite(max_danmaku_batch) ||
      max_danmaku_batch < 1 ||
      max_danmaku_batch > 30
    ) {
      const msg = '单轮最大弹幕聚合数需在 1 ~ 30 之间。';
      setConfigError(msg);
      onNotice(msg, true);
      return;
    }
    if (
      !Number.isFinite(stale_danmaku_sec) ||
      stale_danmaku_sec < 5 ||
      stale_danmaku_sec > 600
    ) {
      const msg = '弹幕过期丢弃阈值需在 5 ~ 600 秒之间。';
      setConfigError(msg);
      onNotice(msg, true);
      return;
    }

    const providersPayload: Record<
      string,
      { type: string; base_url: string; api_key?: string }
    > = {};
    for (const [pname, pcfg] of Object.entries(configDraft.providers)) {
      const entry: { type: string; base_url: string; api_key?: string } = {
        type: pcfg.type.trim(),
        base_url: pcfg.base_url.trim(),
      };
      const typedKey = (providerKeyInputs[pname] ?? '').trim();
      if (typedKey.length > 0) {
        entry.api_key = typedKey;
      }
      providersPayload[pname] = entry;
    }

    const slotsPayload: Record<LlmSlotName, EditableLlmSlotConfig> = {
      performer: {
        provider: configDraft.slots.performer.provider.trim(),
        model: configDraft.slots.performer.model.trim(),
        temperature: Number(configDraft.slots.performer.temperature),
        max_tokens: Math.round(Number(configDraft.slots.performer.max_tokens)),
      },
      director: {
        provider: configDraft.slots.director.provider.trim(),
        model: configDraft.slots.director.model.trim(),
        temperature: Number(configDraft.slots.director.temperature),
        max_tokens: Math.round(Number(configDraft.slots.director.max_tokens)),
      },
      vision: {
        provider: configDraft.slots.vision.provider.trim(),
        model: configDraft.slots.vision.model.trim(),
        temperature: Number(configDraft.slots.vision.temperature),
        max_tokens: Math.round(Number(configDraft.slots.vision.max_tokens)),
      },
      safety: {
        provider: configDraft.slots.safety.provider.trim(),
        model: configDraft.slots.safety.model.trim(),
        temperature: Number(configDraft.slots.safety.temperature),
        max_tokens: Math.round(Number(configDraft.slots.safety.max_tokens)),
      },
    };

    const body = {
      llm: {
        providers: providersPayload,
        slots: slotsPayload,
      },
      autonomy: {
        auto_start: Boolean(configDraft.autonomy.auto_start),
        director_interval_sec: Number(configDraft.autonomy.director_interval_sec),
        dead_air_sec: Number(configDraft.autonomy.dead_air_sec),
        max_danmaku_batch: Math.round(Number(configDraft.autonomy.max_danmaku_batch)),
        stale_danmaku_sec: Number(configDraft.autonomy.stale_danmaku_sec),
      },
      safety: {
        enabled: Boolean(configDraft.safety.enabled),
        input_anti_injection: Boolean(configDraft.safety.input_anti_injection),
        llm_double_check: Boolean(configDraft.safety.llm_double_check),
        budget: {
          max_performer_calls_per_hour: Math.round(
            Number(configDraft.safety.budget.max_performer_calls_per_hour),
          ),
          max_director_calls_per_hour: Math.round(
            Number(configDraft.safety.budget.max_director_calls_per_hour),
          ),
          max_vision_calls_per_hour: Math.round(
            Number(configDraft.safety.budget.max_vision_calls_per_hour),
          ),
          max_safety_calls_per_hour: Math.round(
            Number(configDraft.safety.budget.max_safety_calls_per_hour),
          ),
        },
      },
    };

    setConfigSaving(true);
    try {
      const res = await fetch('/api/config/editable', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (!res.ok) {
        throw new Error(await extractApiError(res, '保存配置失败'));
      }
      const data = (await res.json()) as ConfigUpdateResponse;
      setConfigMeta(data.config);
      setConfigDraft(buildConfigDraft(data.config));
      // Clear password inputs after save so plaintext keys never linger in memory/DOM
      setProviderKeyInputs({});
      setShowKeyMap({});
      setConfigSaveResult(data);
      const reloadedText = formatSubsystems(data.reloaded_subsystems ?? []);
      onNotice(
        data.message
          ? `${data.message}（热生效：${reloadedText}）`
          : `配置已保存并热生效：${reloadedText}`,
      );
      onConfigUpdated?.();
    } catch (err) {
      const msg = err instanceof Error ? err.message : '保存配置失败。';
      setConfigError(msg);
      onNotice(msg, true);
    } finally {
      setConfigSaving(false);
    }
  };

  // --- Handlers: Persona ---
  const handleSavePersona = async (event?: React.FormEvent<HTMLFormElement>) => {
    event?.preventDefault();
    if (!personaDraft) return;

    const trimmedName = personaDraft.name.trim();
    if (!trimmedName) {
      const msg = '主播名称不能为空。';
      setPersonaError(msg);
      onNotice(msg, true);
      return;
    }

    setPersonaError(null);
    setPersonaSaveResult(null);
    setPersonaSaving(true);
    try {
      const payload = {
        name: trimmedName,
        english_name: personaDraft.english_name.trim(),
        role_title: personaDraft.role_title.trim(),
        identity: personaDraft.identity.trim(),
        speaking_style: splitNonEmptyLines(personaDraft.speaking_style_text),
        opening_greeting: personaDraft.opening_greeting.trim(),
        closing_farewell: personaDraft.closing_farewell.trim(),
        default_topics: splitNonEmptyLines(personaDraft.default_topics_text),
      };
      const res = await fetch('/api/config/persona', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        throw new Error(await extractApiError(res, '保存人设卡失败'));
      }
      const data = (await res.json()) as PersonaUpdateResponse;
      setPersonaMeta(data.persona);
      setPersonaDraft(buildPersonaDraft(data.persona));
      setPersonaSaveResult(data);
      onNotice(data.message || `人设卡「${data.persona.name}」已保存并热生效。`);
      onConfigUpdated?.();
    } catch (err) {
      const msg = err instanceof Error ? err.message : '保存人设卡失败。';
      setPersonaError(msg);
      onNotice(msg, true);
    } finally {
      setPersonaSaving(false);
    }
  };

  // --- Handlers: Blocklist ---
  const handleSaveBlocklist = async (event?: React.FormEvent<HTMLFormElement>) => {
    event?.preventDefault();
    setBlocklistError(null);
    setBlocklistSaveResult(null);
    setBlocklistSaving(true);
    try {
      const res = await fetch('/api/config/blocklist', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content: blocklistText }),
      });
      if (!res.ok) {
        throw new Error(await extractApiError(res, '违禁词表校验或保存失败'));
      }
      const data = (await res.json()) as BlocklistUpdateResponse;
      setBlocklistMeta(data.blocklist);
      setBlocklistText(data.blocklist.content ?? '');
      setBlocklistSaveResult(data);
      onNotice(
        data.message ||
          `违禁词表已热生效（共 ${data.blocklist.rule_count} 条：字面 ${data.blocklist.literal_count} · 正则 ${data.blocklist.regex_count}）。`,
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : '保存违禁词表失败。';
      setBlocklistError(msg);
      onNotice(msg, true);
    } finally {
      setBlocklistSaving(false);
    }
  };

  const diagOverallMeta = diagnostics ? getDiagStatusMeta(diagnostics.status) : null;

  return (
    <section className="ctrl-card ctrl-settings-card" data-testid="settings-editor-card">
      <div className="ctrl-card-head">
        <h2 className="ctrl-card-title">
          <Settings size={16} />
          <span>在线热配置与系统自检</span>
        </h2>
        <div className="ctrl-inline-badges">
          {configMeta?.using_example_fallback && (
            <span className="ctrl-mini-badge fallback">当前回退示例模板</span>
          )}
          <span className="ctrl-mini-badge info">密钥只写不回显 · 保存自动 .bak 备份</span>
        </div>
      </div>

      {/* Segmented Sub-tabs */}
      <div className="ctrl-settings-subtabs" role="tablist" aria-label="热配置与体检子分区">
        {SUBTABS.map((tab) => {
          const isActive = activeSubTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={isActive}
              data-testid={tab.testId}
              className={`ctrl-settings-subtab-btn ${isActive ? 'active' : ''}`}
              onClick={() => setActiveSubTab(tab.id)}
            >
              {renderSubTabIcon(tab.id)}
              <span className="ctrl-settings-subtab-full">{tab.label}</span>
              <span className="ctrl-settings-subtab-short">{tab.shortLabel}</span>
            </button>
          );
        })}
      </div>

      {/* =================================================================== */}
      {/* Sub-tab 1: Config (LLM Providers, 4 Slots, Autonomy, Safety/Budget) */}
      {/* =================================================================== */}
      {activeSubTab === 'config' && (
        <form className="ctrl-settings-pane" onSubmit={(e) => void handleSaveConfig(e)}>
          <div className="ctrl-settings-pane-bar">
            <div className="ctrl-inline-badges">
              <span className="ctrl-card-meta">
                配置源：{configMeta?.config_source ?? '读取中…'}
              </span>
              {configMeta?.using_example_fallback && (
                <span className="ctrl-mini-badge fallback">
                  首次保存将自动生成 config/config.yaml
                </span>
              )}
            </div>
            <button
              type="button"
              className="ctrl-btn inline compact"
              disabled={configLoading || configSaving}
              onClick={() => void loadConfig(true)}
            >
              <RefreshCw
                size={13}
                className={`ctrl-icon-shrink ${configLoading ? 'ctrl-spin' : ''}`}
              />
              <span>{configLoading ? '读取中…' : '重新读取'}</span>
            </button>
          </div>

          {configError && (
            <div className="ctrl-error-box">
              <AlertTriangle size={15} className="ctrl-icon-shrink" />
              <span>{configError}</span>
            </div>
          )}

          {configSaveResult && (
            <div className="ctrl-settings-success-box">
              <CheckCircle2 size={15} className="ctrl-icon-shrink" />
              <div className="ctrl-settings-feedback-body">
                <strong>{configSaveResult.message || '配置已保存并热生效'}</strong>
                <span className="ctrl-card-meta">
                  已热重载：{formatSubsystems(configSaveResult.reloaded_subsystems)} · 写入{' '}
                  {configSaveResult.saved_path}
                  {configSaveResult.backup_path ? `（备份：${configSaveResult.backup_path}）` : ''}
                </span>
                {configSaveResult.warnings && configSaveResult.warnings.length > 0 && (
                  <span className="ctrl-settings-warn-inline">
                    提示：{configSaveResult.warnings.join('；')}
                  </span>
                )}
              </div>
            </div>
          )}

          {!configDraft ? (
            <div className="ctrl-empty-hint">
              {configLoading ? '正在读取 config.yaml 可编辑参数…' : '暂未加载到配置数据，请点击「重新读取」。'}
            </div>
          ) : (
            <>
              {/* LLM Providers */}
              <div className="ctrl-settings-section">
                <div className="ctrl-settings-section-head">
                  <span className="ctrl-sublabel-icon">
                    <KeyRound size={14} className="ctrl-icon-shrink" />
                    <span>LLM 供应商与密钥（Providers）</span>
                  </span>
                  <span className="ctrl-card-meta">留空保留原密钥，后端绝不回显明文</span>
                </div>

                <div className="ctrl-settings-provider-grid">
                  {providerNames.map((pname) => {
                    const provider = configDraft.providers[pname];
                    const typedKey = providerKeyInputs[pname] ?? '';
                    const isVisible = Boolean(showKeyMap[pname]);
                    const hasCustomType =
                      provider.type !== 'openai_compatible' && provider.type !== 'gemini';
                    return (
                      <div key={pname} className="ctrl-settings-subcard">
                        <div className="ctrl-settings-subcard-head">
                          <div className="ctrl-settings-subcard-title-group">
                            <span className="ctrl-settings-code-title">{pname}</span>
                            {PROVIDER_HINT_MAP[pname] && (
                              <span className="ctrl-card-meta">{PROVIDER_HINT_MAP[pname]}</span>
                            )}
                          </div>
                          <span
                            className={`ctrl-mini-badge ${
                              provider.api_key_configured ? 'primary' : 'neutral'
                            }`}
                          >
                            {provider.api_key_configured
                              ? `已配置 · ${provider.api_key_masked || '••••'}`
                              : '未配置'}
                          </span>
                        </div>

                        <div className="ctrl-form-grid-2">
                          <label className="ctrl-field">
                            <span className="ctrl-field-label">接口协议 (type)</span>
                            <select
                              className="ctrl-select"
                              value={provider.type}
                              onChange={(e) => updateProviderField(pname, 'type', e.target.value)}
                            >
                              <option value="openai_compatible">openai_compatible</option>
                              <option value="gemini">gemini</option>
                              {hasCustomType && (
                                <option value={provider.type}>{provider.type}</option>
                              )}
                            </select>
                          </label>

                          <label className="ctrl-field">
                            <span className="ctrl-field-label">Base URL</span>
                            <input
                              type="text"
                              className="ctrl-input"
                              value={provider.base_url}
                              placeholder="https://api.deepseek.com/v1（Gemini 原生可留空）"
                              onChange={(e) =>
                                updateProviderField(pname, 'base_url', e.target.value)
                              }
                            />
                          </label>
                        </div>

                        <label className="ctrl-field">
                          <div className="ctrl-field-label-row">
                            <span className="ctrl-field-label">API Key（写覆盖）</span>
                            {typedKey.trim().length > 0 && (
                              <span className="ctrl-mini-badge info">保存时将覆盖密钥</span>
                            )}
                          </div>
                          <div className="ctrl-settings-secret-row">
                            <input
                              type={isVisible ? 'text' : 'password'}
                              autoComplete="new-password"
                              className="ctrl-input"
                              value={typedKey}
                              placeholder="留空保留原密钥，输入新 Key 覆盖"
                              onChange={(e) =>
                                setProviderKeyInputs((prev) => ({
                                  ...prev,
                                  [pname]: e.target.value,
                                }))
                              }
                            />
                            <button
                              type="button"
                              className="ctrl-btn inline compact ctrl-settings-eye-btn"
                              aria-label={isVisible ? '隐藏密钥' : '显示密钥'}
                              onClick={() =>
                                setShowKeyMap((prev) => ({ ...prev, [pname]: !prev[pname] }))
                              }
                            >
                              {isVisible ? (
                                <EyeOff size={14} className="ctrl-icon-shrink" />
                              ) : (
                                <Eye size={14} className="ctrl-icon-shrink" />
                              )}
                            </button>
                          </div>
                        </label>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* 4 LLM Slots */}
              <div className="ctrl-settings-section">
                <div className="ctrl-settings-section-head">
                  <span className="ctrl-sublabel-icon">
                    <Cpu size={14} className="ctrl-icon-shrink" />
                    <span>4 个 LLM 职责槽位（Slots）</span>
                  </span>
                  <span className="ctrl-card-meta">按职责快慢分离，支持不同供应商混搭</span>
                </div>

                <div className="ctrl-settings-slot-grid">
                  {LLM_SLOTS_META.map((slotMeta) => {
                    const slot = configDraft.slots[slotMeta.key];
                    const providerMissing =
                      slot.provider && !providerNames.includes(slot.provider);
                    return (
                      <div key={slotMeta.key} className="ctrl-settings-subcard">
                        <div className="ctrl-settings-subcard-head">
                          <span className="ctrl-settings-slot-title">{slotMeta.label}</span>
                          <span className="ctrl-card-meta">{slotMeta.hint}</span>
                        </div>

                        <div className="ctrl-form-grid-2">
                          <label className="ctrl-field">
                            <span className="ctrl-field-label">供应商 (provider)</span>
                            <select
                              className="ctrl-select"
                              value={slot.provider}
                              onChange={(e) =>
                                updateSlotField(slotMeta.key, 'provider', e.target.value)
                              }
                            >
                              {providerNames.map((pname) => (
                                <option key={pname} value={pname}>
                                  {pname}
                                </option>
                              ))}
                              {providerMissing && (
                                <option value={slot.provider}>{slot.provider}</option>
                              )}
                            </select>
                          </label>

                          <label className="ctrl-field">
                            <span className="ctrl-field-label">模型名 (model)</span>
                            <input
                              type="text"
                              className="ctrl-input"
                              value={slot.model}
                              placeholder="如 deepseek-chat / gemini-2.5-flash"
                              onChange={(e) =>
                                updateSlotField(slotMeta.key, 'model', e.target.value)
                              }
                            />
                          </label>

                          <label className="ctrl-field">
                            <span className="ctrl-field-label">Temperature (0.0 ~ 2.0)</span>
                            <input
                              type="number"
                              className="ctrl-input"
                              min={0}
                              max={2}
                              step="any"
                              value={Number.isFinite(slot.temperature) ? slot.temperature : ''}
                              onChange={(e) =>
                                updateSlotField(
                                  slotMeta.key,
                                  'temperature',
                                  e.target.value === '' ? Number.NaN : parseFloat(e.target.value),
                                )
                              }
                            />
                          </label>

                          <label className="ctrl-field">
                            <span className="ctrl-field-label">Max Tokens</span>
                            <input
                              type="number"
                              className="ctrl-input"
                              min={16}
                              max={16384}
                              step={1}
                              value={Number.isFinite(slot.max_tokens) ? slot.max_tokens : ''}
                              onChange={(e) =>
                                updateSlotField(
                                  slotMeta.key,
                                  'max_tokens',
                                  e.target.value === ''
                                    ? Number.NaN
                                    : parseInt(e.target.value, 10),
                                )
                              }
                            />
                          </label>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Autonomy Rhythm */}
              <div className="ctrl-settings-section">
                <div className="ctrl-settings-section-head">
                  <span className="ctrl-sublabel-icon">
                    <Sparkles size={14} className="ctrl-icon-shrink" />
                    <span>自主开播节奏（Autonomy）</span>
                  </span>
                </div>

                <div className="ctrl-toggle-row">
                  <div className="ctrl-toggle-label">
                    <span className="ctrl-toggle-title">启动服务后自动开播 (auto_start)</span>
                    <span className="ctrl-toggle-desc">
                      开启后后端启动即自动进入自主开播态，无需手动点击「启动自主开播」
                    </span>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={configDraft.autonomy.auto_start}
                    aria-label="切换启动后自动开播"
                    className={`ctrl-switch ${configDraft.autonomy.auto_start ? 'on' : ''}`}
                    onClick={() =>
                      updateAutonomyField('auto_start', !configDraft.autonomy.auto_start)
                    }
                  >
                    <span className="ctrl-switch-thumb" />
                  </button>
                </div>

                <div className="ctrl-settings-num-grid">
                  <label className="ctrl-field">
                    <span className="ctrl-field-label">导播巡检间隔 (秒)</span>
                    <input
                      type="number"
                      className="ctrl-input"
                      min={5}
                      max={600}
                      step={1}
                      value={
                        Number.isFinite(configDraft.autonomy.director_interval_sec)
                          ? configDraft.autonomy.director_interval_sec
                          : ''
                      }
                      onChange={(e) =>
                        updateAutonomyField(
                          'director_interval_sec',
                          e.target.value === '' ? Number.NaN : parseFloat(e.target.value),
                        )
                      }
                    />
                  </label>

                  <label className="ctrl-field">
                    <span className="ctrl-field-label">冷场暖场阈值 (秒)</span>
                    <input
                      type="number"
                      className="ctrl-input"
                      min={5}
                      max={600}
                      step={1}
                      value={
                        Number.isFinite(configDraft.autonomy.dead_air_sec)
                          ? configDraft.autonomy.dead_air_sec
                          : ''
                      }
                      onChange={(e) =>
                        updateAutonomyField(
                          'dead_air_sec',
                          e.target.value === '' ? Number.NaN : parseFloat(e.target.value),
                        )
                      }
                    />
                  </label>

                  <label className="ctrl-field">
                    <span className="ctrl-field-label">单轮最大弹幕聚合数</span>
                    <input
                      type="number"
                      className="ctrl-input"
                      min={1}
                      max={30}
                      step={1}
                      value={
                        Number.isFinite(configDraft.autonomy.max_danmaku_batch)
                          ? configDraft.autonomy.max_danmaku_batch
                          : ''
                      }
                      onChange={(e) =>
                        updateAutonomyField(
                          'max_danmaku_batch',
                          e.target.value === '' ? Number.NaN : parseInt(e.target.value, 10),
                        )
                      }
                    />
                  </label>

                  <label className="ctrl-field">
                    <span className="ctrl-field-label">弹幕过期丢弃阈值 (秒)</span>
                    <input
                      type="number"
                      className="ctrl-input"
                      min={5}
                      max={600}
                      step={1}
                      value={
                        Number.isFinite(configDraft.autonomy.stale_danmaku_sec)
                          ? configDraft.autonomy.stale_danmaku_sec
                          : ''
                      }
                      onChange={(e) =>
                        updateAutonomyField(
                          'stale_danmaku_sec',
                          e.target.value === '' ? Number.NaN : parseFloat(e.target.value),
                        )
                      }
                    />
                  </label>
                </div>
              </div>

              {/* Safety & Hourly Budget */}
              <div className="ctrl-settings-section">
                <div className="ctrl-settings-section-head">
                  <span className="ctrl-sublabel-icon">
                    <ShieldCheck size={14} className="ctrl-icon-shrink" />
                    <span>风控防线与每小时调用预算（Safety &amp; Budget）</span>
                  </span>
                </div>

                <div className="ctrl-settings-switch-list">
                  <div className="ctrl-toggle-row">
                    <div className="ctrl-toggle-label">
                      <span className="ctrl-toggle-title">启用内容安全防线 (safety.enabled)</span>
                      <span className="ctrl-toggle-desc">
                        对弹幕输入与主播出口台词执行本地词表与安全拦截
                      </span>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={configDraft.safety.enabled}
                      aria-label="切换内容安全防线"
                      className={`ctrl-switch ${configDraft.safety.enabled ? 'on' : ''}`}
                      onClick={() => updateSafetyToggle('enabled', !configDraft.safety.enabled)}
                    >
                      <span className="ctrl-switch-thumb" />
                    </button>
                  </div>

                  <div className="ctrl-toggle-row">
                    <div className="ctrl-toggle-label">
                      <span className="ctrl-toggle-title">
                        输入防提示词注入 (input_anti_injection)
                      </span>
                      <span className="ctrl-toggle-desc">
                        自动过滤越狱指令、套取系统提示词与恶意刷屏诱导
                      </span>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={configDraft.safety.input_anti_injection}
                      aria-label="切换输入防提示词注入"
                      className={`ctrl-switch ${
                        configDraft.safety.input_anti_injection ? 'on' : ''
                      }`}
                      onClick={() =>
                        updateSafetyToggle(
                          'input_anti_injection',
                          !configDraft.safety.input_anti_injection,
                        )
                      }
                    >
                      <span className="ctrl-switch-thumb" />
                    </button>
                  </div>

                  <div className="ctrl-toggle-row">
                    <div className="ctrl-toggle-label">
                      <span className="ctrl-toggle-title">
                        出口 LLM 双重合规复检 (llm_double_check)
                      </span>
                      <span className="ctrl-toggle-desc">
                        开口合成 TTS 前调用 safety 槽位二次复核，强合规兜底
                      </span>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={configDraft.safety.llm_double_check}
                      aria-label="切换出口双重合规复检"
                      className={`ctrl-switch ${configDraft.safety.llm_double_check ? 'on' : ''}`}
                      onClick={() =>
                        updateSafetyToggle(
                          'llm_double_check',
                          !configDraft.safety.llm_double_check,
                        )
                      }
                    >
                      <span className="ctrl-switch-thumb" />
                    </button>
                  </div>
                </div>

                <div className="ctrl-settings-num-grid">
                  {LLM_SLOTS_META.map((slotMeta) => {
                    const budgetVal = configDraft.safety.budget[slotMeta.budgetKey];
                    return (
                      <label key={slotMeta.budgetKey} className="ctrl-field">
                        <span className="ctrl-field-label">{slotMeta.budgetLabel}</span>
                        <input
                          type="number"
                          className="ctrl-input"
                          min={0}
                          max={100000}
                          step={1}
                          value={Number.isFinite(budgetVal) ? budgetVal : ''}
                          onChange={(e) =>
                            updateBudgetField(
                              slotMeta.budgetKey,
                              e.target.value === '' ? Number.NaN : parseInt(e.target.value, 10),
                            )
                          }
                        />
                      </label>
                    );
                  })}
                </div>
              </div>

              <div className="ctrl-action-bar ctrl-settings-footer">
                <span className="ctrl-card-meta">
                  修改立即写入 config.yaml（先校验并生成 .bak）并热重载内存子系统
                </span>
                <button
                  type="submit"
                  data-testid="settings-save-config-btn"
                  className="ctrl-btn inline primary ctrl-settings-submit-btn"
                  disabled={configSaving}
                >
                  <Save size={15} className="ctrl-icon-shrink" />
                  <span>{configSaving ? '正在保存并热生效…' : '保存并热生效'}</span>
                </button>
              </div>
            </>
          )}
        </form>
      )}

      {/* =================================================================== */}
      {/* Sub-tab 2: Persona Card                                             */}
      {/* =================================================================== */}
      {activeSubTab === 'persona' && (
        <form className="ctrl-settings-pane" onSubmit={(e) => void handleSavePersona(e)}>
          <div className="ctrl-settings-pane-bar">
            <div className="ctrl-inline-badges">
              <span className="ctrl-card-meta">
                人设文件：{personaMeta?.persona_source ?? '读取中…'}
              </span>
              {personaMeta?.id && <span className="ctrl-mini-badge neutral">ID: {personaMeta.id}</span>}
            </div>
            <button
              type="button"
              className="ctrl-btn inline compact"
              disabled={personaLoading || personaSaving}
              onClick={() => void loadPersona(true)}
            >
              <RefreshCw
                size={13}
                className={`ctrl-icon-shrink ${personaLoading ? 'ctrl-spin' : ''}`}
              />
              <span>{personaLoading ? '读取中…' : '重新读取'}</span>
            </button>
          </div>

          {personaError && (
            <div className="ctrl-error-box">
              <AlertTriangle size={15} className="ctrl-icon-shrink" />
              <span>{personaError}</span>
            </div>
          )}

          {personaSaveResult && (
            <div className="ctrl-settings-success-box">
              <CheckCircle2 size={15} className="ctrl-icon-shrink" />
              <div className="ctrl-settings-feedback-body">
                <strong>{personaSaveResult.message || '人设卡已保存并热生效'}</strong>
                <span className="ctrl-card-meta">
                  写入：{personaSaveResult.saved_path}
                  {personaSaveResult.backup_path
                    ? `（备份：${personaSaveResult.backup_path}）`
                    : ''}
                </span>
              </div>
            </div>
          )}

          {!personaDraft ? (
            <div className="ctrl-empty-hint">
              {personaLoading ? '正在加载人设卡配置…' : '暂未加载到人设卡，请点击「重新读取」。'}
            </div>
          ) : (
            <>
              <div className="ctrl-settings-section">
                <div className="ctrl-form-grid-2">
                  <label className="ctrl-field">
                    <span className="ctrl-field-label">主播名称 (name) *</span>
                    <input
                      type="text"
                      className="ctrl-input"
                      maxLength={64}
                      value={personaDraft.name}
                      placeholder="例如：小星"
                      onChange={(e) =>
                        setPersonaDraft((prev) =>
                          prev ? { ...prev, name: e.target.value } : prev,
                        )
                      }
                    />
                  </label>

                  <label className="ctrl-field">
                    <span className="ctrl-field-label">英文名 (english_name)</span>
                    <input
                      type="text"
                      className="ctrl-input"
                      value={personaDraft.english_name}
                      placeholder="例如：Gemini"
                      onChange={(e) =>
                        setPersonaDraft((prev) =>
                          prev ? { ...prev, english_name: e.target.value } : prev,
                        )
                      }
                    />
                  </label>
                </div>

                <label className="ctrl-field">
                  <span className="ctrl-field-label">角色头衔 (role_title)</span>
                  <input
                    type="text"
                    className="ctrl-input"
                    value={personaDraft.role_title}
                    placeholder="例如：全自主极客科普 AI 虚拟主播"
                    onChange={(e) =>
                      setPersonaDraft((prev) =>
                        prev ? { ...prev, role_title: e.target.value } : prev,
                      )
                    }
                  />
                </label>

                <label className="ctrl-field">
                  <span className="ctrl-field-label">人设简介 (identity)</span>
                  <textarea
                    className="ctrl-textarea"
                    rows={4}
                    value={personaDraft.identity}
                    placeholder="描述主播的性格、背景设定、兴趣领域与互动风格…"
                    onChange={(e) =>
                      setPersonaDraft((prev) =>
                        prev ? { ...prev, identity: e.target.value } : prev,
                      )
                    }
                  />
                </label>

                <label className="ctrl-field">
                  <div className="ctrl-field-label-row">
                    <span className="ctrl-field-label">说话风格 / 口癖 (speaking_style)</span>
                    <span className="ctrl-card-meta">每行一条风格规范</span>
                  </div>
                  <textarea
                    className="ctrl-textarea"
                    rows={4}
                    value={personaDraft.speaking_style_text}
                    placeholder="每行输入一条说话风格或口癖要求…"
                    onChange={(e) =>
                      setPersonaDraft((prev) =>
                        prev ? { ...prev, speaking_style_text: e.target.value } : prev,
                      )
                    }
                  />
                </label>

                <div className="ctrl-form-grid-2">
                  <label className="ctrl-field">
                    <span className="ctrl-field-label">开场白 (opening_greeting)</span>
                    <textarea
                      className="ctrl-textarea"
                      rows={3}
                      value={personaDraft.opening_greeting}
                      placeholder="[happy] 大家好，欢迎来到直播间！"
                      onChange={(e) =>
                        setPersonaDraft((prev) =>
                          prev ? { ...prev, opening_greeting: e.target.value } : prev,
                        )
                      }
                    />
                  </label>

                  <label className="ctrl-field">
                    <span className="ctrl-field-label">下播告别语 (closing_farewell)</span>
                    <textarea
                      className="ctrl-textarea"
                      rows={3}
                      value={personaDraft.closing_farewell}
                      placeholder="[blush] 感谢陪伴，我们下次直播再见啦！"
                      onChange={(e) =>
                        setPersonaDraft((prev) =>
                          prev ? { ...prev, closing_farewell: e.target.value } : prev,
                        )
                      }
                    />
                  </label>
                </div>

                <label className="ctrl-field">
                  <div className="ctrl-field-label-row">
                    <span className="ctrl-field-label">默认暖场话题 (default_topics)</span>
                    <span className="ctrl-card-meta">每行一条，冷场时自动抽取</span>
                  </div>
                  <textarea
                    className="ctrl-textarea"
                    rows={4}
                    value={personaDraft.default_topics_text}
                    placeholder="每行输入一个备用暖场话题…"
                    onChange={(e) =>
                      setPersonaDraft((prev) =>
                        prev ? { ...prev, default_topics_text: e.target.value } : prev,
                      )
                    }
                  />
                </label>
              </div>

              <div className="ctrl-action-bar ctrl-settings-footer">
                <span className="ctrl-card-meta">
                  保存后立刻刷新前台表演环、后台导播环以及顶部指挥台名称/头衔
                </span>
                <button
                  type="submit"
                  data-testid="settings-save-persona-btn"
                  className="ctrl-btn inline primary ctrl-settings-submit-btn"
                  disabled={personaSaving}
                >
                  <Save size={15} className="ctrl-icon-shrink" />
                  <span>{personaSaving ? '保存人设中…' : '保存人设并热生效'}</span>
                </button>
              </div>
            </>
          )}
        </form>
      )}

      {/* =================================================================== */}
      {/* Sub-tab 3: Blocklist Editor                                         */}
      {/* =================================================================== */}
      {activeSubTab === 'blocklist' && (
        <form className="ctrl-settings-pane" onSubmit={(e) => void handleSaveBlocklist(e)}>
          <div className="ctrl-settings-pane-bar">
            <div className="ctrl-inline-badges">
              <span className="ctrl-card-meta">
                词表路径：{blocklistMeta?.file_path ?? '读取中…'}
              </span>
              {blocklistMeta?.using_example_fallback && (
                <span className="ctrl-mini-badge fallback">
                  示例模板回退（保存后写入正式词表）
                </span>
              )}
            </div>
            <button
              type="button"
              className="ctrl-btn inline compact"
              disabled={blocklistLoading || blocklistSaving}
              onClick={() => void loadBlocklist(true)}
            >
              <RefreshCw
                size={13}
                className={`ctrl-icon-shrink ${blocklistLoading ? 'ctrl-spin' : ''}`}
              />
              <span>{blocklistLoading ? '读取中…' : '重新读取'}</span>
            </button>
          </div>

          <div className="ctrl-stat-chip-row">
            <span className="ctrl-stat-chip accent">
              <span>总规则: {blocklistMeta ? blocklistMeta.rule_count : liveBlocklistCounts.total}</span>
            </span>
            <span className="ctrl-stat-chip">
              <span>字面词: {blocklistMeta ? blocklistMeta.literal_count : liveBlocklistCounts.literal}</span>
            </span>
            <span className="ctrl-stat-chip">
              <span>正则: {blocklistMeta ? blocklistMeta.regex_count : liveBlocklistCounts.regex}</span>
            </span>
            {blocklistDirty && (
              <span className="ctrl-stat-chip warn">
                <span>
                  未保存编辑：{liveBlocklistCounts.total} 条（字面 {liveBlocklistCounts.literal} · 正则{' '}
                  {liveBlocklistCounts.regex}）
                </span>
              </span>
            )}
          </div>

          <div className="ctrl-empty-hint compact">
            语法说明：<code># 注释</code> 开头的行与空行自动忽略 · 普通文本按不区分大小写子串拦截 ·{' '}
            <code>regex:表达式</code> 按 Python 正则匹配（例如{' '}
            <code>regex:(?i)jailbreak|dan\s+mode</code>）。保存前自动校验正则语法，非法正则会被拒绝且不会损坏原词表。
          </div>

          {blocklistError && (
            <div className="ctrl-error-box" role="alert">
              <FileWarning size={15} className="ctrl-icon-shrink" />
              <span>{blocklistError}</span>
            </div>
          )}

          {blocklistSaveResult && (
            <div className="ctrl-settings-success-box">
              <CheckCircle2 size={15} className="ctrl-icon-shrink" />
              <div className="ctrl-settings-feedback-body">
                <strong>{blocklistSaveResult.message || '违禁词表已 0ms 热生效'}</strong>
                <span className="ctrl-card-meta">
                  已写入 {blocklistSaveResult.saved_path} · 生效规则{' '}
                  {blocklistSaveResult.blocklist.rule_count} 条
                  {blocklistSaveResult.backup_path
                    ? `（备份：${blocklistSaveResult.backup_path}）`
                    : ''}
                </span>
              </div>
            </div>
          )}

          <label className="ctrl-field">
            <span className="ctrl-field-label">词表内容（每行一条规则）</span>
            <textarea
              data-testid="blocklist-textarea"
              className="ctrl-textarea ctrl-mono-textarea"
              rows={11}
              spellCheck={false}
              value={blocklistText}
              placeholder="# 每行一条违禁词，或使用 regex: 前缀编写正则规则"
              onChange={(e) => {
                setBlocklistText(e.target.value);
                if (blocklistError) setBlocklistError(null);
              }}
            />
          </label>

          <div className="ctrl-action-bar ctrl-settings-footer">
            <span className="ctrl-card-meta">
              保存成功后安全引擎内存规则 0ms 热刷新，无需重启后端
            </span>
            <button
              type="submit"
              data-testid="settings-save-blocklist-btn"
              className="ctrl-btn inline primary ctrl-settings-submit-btn"
              disabled={blocklistSaving}
            >
              <ShieldCheck size={15} className="ctrl-icon-shrink" />
              <span>{blocklistSaving ? '校验并生效中…' : '保存词表并 0ms 热生效'}</span>
            </button>
          </div>
        </form>
      )}

      {/* =================================================================== */}
      {/* Sub-tab 4: System Diagnostics                                       */}
      {/* =================================================================== */}
      {activeSubTab === 'diagnostics' && (
        <div className="ctrl-settings-pane">
          <div className="ctrl-settings-pane-bar">
            <span className="ctrl-card-meta">
              一键检查 Live2D 资源、密钥状态、SQLite 完整性、TTS 缓存水位与 WS/弹幕/视觉状态
            </span>
            <button
              type="button"
              data-testid="settings-run-diagnostics-btn"
              className="ctrl-btn inline primary ctrl-settings-diag-btn"
              disabled={diagLoading}
              onClick={() => void runDiagnostics(true)}
            >
              <Activity size={15} className={`ctrl-icon-shrink ${diagLoading ? 'ctrl-spin' : ''}`} />
              <span>{diagLoading ? '正在执行系统自检…' : '立即运行系统自检'}</span>
            </button>
          </div>

          {diagError && (
            <div className="ctrl-error-box">
              <AlertTriangle size={15} className="ctrl-icon-shrink" />
              <span>{diagError}</span>
            </div>
          )}

          {!diagnostics ? (
            <div className="ctrl-empty-hint">
              {diagLoading
                ? '正在执行全链路系统自检…'
                : '点击「立即运行系统自检」获取最新健康报告。'}
            </div>
          ) : (
            <div className="ctrl-diag-report" data-testid="diagnostics-report">
              {/* Overall Status Banner */}
              <div className={`ctrl-diag-banner tone-${diagOverallMeta?.tone ?? 'ok'}`}>
                <div className="ctrl-diag-banner-main">
                  {diagnostics.status === 'error' ? (
                    <AlertCircle size={18} className="ctrl-icon-shrink" />
                  ) : diagnostics.status === 'warn' ? (
                    <AlertTriangle size={18} className="ctrl-icon-shrink" />
                  ) : (
                    <CheckCircle2 size={18} className="ctrl-icon-shrink" />
                  )}
                  <div className="ctrl-diag-banner-text">
                    <div className="ctrl-diag-banner-title">
                      <span>系统自检结论：{diagOverallMeta?.bannerLabel ?? '健康'}</span>
                      <span className="ctrl-mini-badge neutral">v{diagnostics.version}</span>
                    </div>
                    <div className="ctrl-diag-banner-meta">
                      运行时长 {formatUptime(diagnostics.uptime_sec)} · 检测时间{' '}
                      {formatTimestampMs(diagnostics.generated_at_ms)}
                    </div>
                  </div>
                </div>

                <div className="ctrl-stat-chip-row">
                  <span className="ctrl-stat-chip accent">
                    通过 {diagnostics.summary.ok_count}
                  </span>
                  <span
                    className={`ctrl-stat-chip ${diagnostics.summary.warn_count > 0 ? 'warn' : ''}`}
                  >
                    警告 {diagnostics.summary.warn_count}
                  </span>
                  <span
                    className={`ctrl-stat-chip ${diagnostics.summary.error_count > 0 ? 'warn' : ''}`}
                  >
                    异常 {diagnostics.summary.error_count}
                  </span>
                </div>
              </div>

              {/* Runtime Metrics Grid */}
              <div className="ctrl-settings-section">
                <div className="ctrl-settings-section-head">
                  <span className="ctrl-sublabel">核心运行指标</span>
                </div>

                <div className="ctrl-diag-metrics-grid">
                  <div className="ctrl-kv">
                    <div className="ctrl-kv-k">WS 在线连接（舞台 / 指挥台）</div>
                    <div className="ctrl-kv-v">
                      舞台 {diagnostics.metrics.stage_clients} · 指挥台{' '}
                      {diagnostics.metrics.control_clients}
                    </div>
                  </div>

                  <div className="ctrl-kv">
                    <div className="ctrl-kv-k">TTS 缓存占用 / 队列</div>
                    <div className="ctrl-kv-v">
                      {diagnostics.metrics.tts_cache_count} /{' '}
                      {diagnostics.metrics.tts_cache_max_items} · 队列{' '}
                      {diagnostics.metrics.tts_queue_size} · 合成中{' '}
                      {diagnostics.metrics.tts_in_flight_count}
                    </div>
                  </div>

                  <div className="ctrl-kv">
                    <div className="ctrl-kv-k">大脑事件队列 / 调试音频</div>
                    <div className="ctrl-kv-v">
                      事件队列 {diagnostics.metrics.event_queue_size} · 调试音{' '}
                      {diagnostics.metrics.debug_audio_count}
                    </div>
                  </div>

                  <div className="ctrl-kv">
                    <div className="ctrl-kv-k">SQLite 大小与常客数</div>
                    <div className="ctrl-kv-v">
                      {formatBytes(diagnostics.metrics.memory_db_size_bytes)} · 常客{' '}
                      {diagnostics.metrics.memory_viewer_count} 人
                    </div>
                  </div>

                  <div className="ctrl-kv">
                    <div className="ctrl-kv-k">违禁词规则与拦截数</div>
                    <div className="ctrl-kv-v">
                      规则 {diagnostics.metrics.blocklist_rule_count} 条 · 累计拦截{' '}
                      {diagnostics.metrics.safety_blocked_count} 次
                    </div>
                  </div>

                  <div className="ctrl-kv">
                    <div className="ctrl-kv-k">弹幕连接与重连状态</div>
                    <div className="ctrl-kv-v">
                      {DANMAKU_STATE_META[diagnostics.metrics.danmaku_status]?.label ??
                        diagnostics.metrics.danmaku_status}{' '}
                      · 重连 {diagnostics.metrics.danmaku_reconnect_attempts} 次
                    </div>
                  </div>

                  <div className="ctrl-kv ctrl-diag-metric-wide">
                    <div className="ctrl-kv-k">屏幕视觉看屏模式</div>
                    <div className="ctrl-kv-v">
                      {diagnostics.metrics.vision_enabled ? '已开启' : '待机'} ·{' '}
                      {VISION_DISPLAY_MODE_META[diagnostics.metrics.vision_mode]?.label ??
                        diagnostics.metrics.vision_mode}
                    </div>
                  </div>
                </div>
              </div>

              {/* Per-check Rows */}
              <div className="ctrl-settings-section">
                <div className="ctrl-settings-section-head">
                  <span className="ctrl-sublabel">
                    分项体检明细（共 {diagnostics.checks.length} 项）
                  </span>
                </div>

                <div className="ctrl-diag-check-list">
                  {diagnostics.checks.map((item) => {
                    const meta = getDiagStatusMeta(item.status);
                    return (
                      <div key={item.id} className={`ctrl-diag-check-row tone-${meta.tone}`}>
                        <div className="ctrl-diag-check-head">
                          <div className="ctrl-diag-check-title">
                            {item.status === 'error' ? (
                              <AlertCircle size={14} className="ctrl-icon-shrink" />
                            ) : item.status === 'warn' ? (
                              <AlertTriangle size={14} className="ctrl-icon-shrink" />
                            ) : (
                              <CheckCircle2 size={14} className="ctrl-icon-shrink" />
                            )}
                            <span>{item.name}</span>
                            <span className="ctrl-diag-check-id">{item.id}</span>
                          </div>
                          <span className={`ctrl-diag-pill tone-${meta.tone}`}>{meta.label}</span>
                        </div>
                        <div className="ctrl-diag-check-summary">{item.summary}</div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Recent Subsystem Errors */}
              <div className="ctrl-settings-section">
                <div className="ctrl-settings-section-head">
                  <span className="ctrl-sublabel">
                    最近子系统异常（{diagnostics.recent_errors.length}）
                  </span>
                </div>

                {diagnostics.recent_errors.length === 0 ? (
                  <div className="ctrl-empty-hint compact">近期无子系统报错记录。</div>
                ) : (
                  <div className="ctrl-diag-error-list">
                    {diagnostics.recent_errors.map((errItem, idx) => (
                      <div key={`${errItem.subsystem}-${idx}`} className="ctrl-diag-error-row">
                        <span className="ctrl-diag-error-src">{errItem.subsystem}</span>
                        <span className="ctrl-diag-error-msg">{errItem.message}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
