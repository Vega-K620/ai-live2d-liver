export type ExpressionKey =
  | 'normal'
  | 'happy'
  | 'blush'
  | 'star_eyes'
  | 'heart_eyes'
  | 'cry'
  | 'dark'
  | 'angry'
  | 'sweat';

export type MotionKey =
  | 'nod'
  | 'shake'
  | 'tilt'
  | 'lean_in'
  | 'surprised'
  | 'celebrate';

export type CameraPreset =
  | 'closeup'
  | 'bust'
  | 'full'
  | 'corner_right'
  | 'corner_left';

export type LipSyncMode = 'vowel_hybrid' | 'volume_only';

export type GazeTarget = 'auto' | 'camera' | 'whiteboard' | 'thinking' | 'danmaku';

export type SceneThemeId =
  | 'cyber_lab'
  | 'cozy_study'
  | 'starry_observatory'
  | 'neon_stage';

export type LightingMood =
  | 'calm'
  | 'warm'
  | 'energetic'
  | 'dramatic'
  | 'cozy'
  | 'neon';

export type ParticlePreset =
  | 'none'
  | 'starlight'
  | 'matrix'
  | 'bokeh'
  | 'sakura'
  | 'snow'
  | 'confetti'
  | 'hearts';

export type GiftTier = 'small' | 'medium' | 'large' | 'superchat' | 'guard';

export type TtsEngineName = 'gpt_sovits' | 'edge_tts' | 'none';

export type RuntimeState = 'stopped' | 'running' | 'paused';

export type PowerAction = 'start' | 'pause' | 'resume' | 'stop';

export type LlmSlotName = 'performer' | 'director' | 'vision' | 'safety';

export type DanmakuMode = 'sandbox' | 'bilibili';

export type DanmakuProtocol = 'sandbox' | 'web' | 'openlive';

export type DanmakuConnectionState =
  | 'disconnected'
  | 'connecting'
  | 'connected'
  | 'reconnecting'
  | 'error';

export type VisionDisplayMode = 'projection' | 'transparent';

export type VisionTargetMode = 'window' | 'monitor';

export type SandboxEventType =
  | 'danmaku'
  | 'gift'
  | 'superchat'
  | 'guard'
  | 'follow'
  | 'enter';

export type ControlTabId = 'core' | 'danmaku' | 'stage' | 'memory' | 'settings';

export type MemoryAuditFilter = 'all' | 'blocked' | 'allowed';

export type StreamEventType =
  | 'emergency'
  | 'director_command'
  | 'superchat'
  | 'guard'
  | 'gift'
  | 'danmaku'
  | 'vision_update'
  | 'follow'
  | 'enter'
  | 'dead_air'
  | 'system';

export interface SlotBudgetStatus {
  used: number;
  limit: number;
  remaining: number;
  tokens_est: number;
  exhausted: boolean;
}

export interface BudgetSnapshot {
  window_sec: number;
  slots: Record<LlmSlotName, SlotBudgetStatus>;
}

export interface DirectorActionSummary {
  action_id: string;
  tool: string;
  summary: string;
  trigger?: string;
  ok: boolean;
  ts: number;
}

export interface CameraState {
  preset: CameraPreset;
  scale: number;
  x: number;
  y: number;
  duration_ms: number;
}

export interface GazeState {
  target: GazeTarget;
  x: number;
  y: number;
}

export interface SceneState {
  theme_id: SceneThemeId;
  asset_name: string | null;
  asset_url?: string | null;
}

export interface LightingState {
  tint_hex: string;
  intensity: number;
  mood: LightingMood;
}

export interface ParticlesState {
  preset: ParticlePreset;
  density: number;
}

export interface WhiteboardState {
  visible: boolean;
  title: string;
  bullets: string[];
  footer: string;
}

export interface BgmState {
  track_name: string;
  track_url?: string | null;
  volume: number;
}

export interface SfxPayload {
  sfx_name: string;
  sfx_url?: string | null;
  volume: number;
  triggered_at_ms: number;
}

export interface GiftFxPayload {
  fx_id: string;
  user: string;
  gift_name: string;
  count: number;
  tier: GiftTier;
  message?: string;
  triggered_at_ms: number;
}

export interface ReplyToRef {
  user: string;
  text: string;
}

export interface VisionStatus {
  enabled: boolean;
  visible: boolean;
  mode: VisionDisplayMode;
  target_mode: VisionTargetMode;
  target_window_keyword: string;
  target_monitor_index: number;
  target_label: string;
  poll_interval_sec: number;
  diff_threshold: number;
  min_llm_interval_sec: number;
  preview_fps: number;
  last_diff: number;
  last_observation: string;
  last_observation_at?: number | null;
  last_frame_at?: number | null;
  last_error?: string | null;
  frame_width?: number;
  frame_height?: number;
  mock_mode?: boolean;
}

export interface VisionFramePayload {
  visible: boolean;
  mode: VisionDisplayMode;
  image_b64: string;
  mime_type?: string;
  width: number;
  height: number;
  target_label?: string;
  last_diff?: number;
  last_observation?: string;
  frame_at?: number;
}

export interface VisionMonitorSource {
  index: number;
  label: string;
  width: number;
  height: number;
  left: number;
  top: number;
  is_primary: boolean;
}

export interface VisionWindowSource {
  hwnd: number;
  title: string;
  width: number;
  height: number;
  left: number;
  top: number;
  is_minimized?: boolean;
}

export interface VisionSourceListResponse {
  ok: boolean;
  monitors: VisionMonitorSource[];
  windows: VisionWindowSource[];
  active_target_mode: VisionTargetMode;
  active_target_label: string;
  capture_backend: string;
  error?: string | null;
}

export interface VisionConfigUpdateRequest {
  enabled?: boolean;
  mode?: VisionDisplayMode;
  target_mode?: VisionTargetMode;
  target_window_keyword?: string;
  target_monitor_index?: number;
  poll_interval_sec?: number;
  diff_threshold?: number;
  min_llm_interval_sec?: number;
  preview_fps?: number;
}

export interface VisionActionResponse {
  ok: boolean;
  message?: string;
  status: VisionStatus;
}

export interface VisionSnapshotRequest {
  force_llm?: boolean;
  inject_event?: boolean;
  prompt_hint?: string;
}

export interface VisionSnapshotResponse {
  ok: boolean;
  captured: boolean;
  analyzed: boolean;
  mock_mode?: boolean;
  diff?: number;
  observation?: string;
  target_label?: string;
  width?: number;
  height?: number;
  image_b64?: string | null;
  message?: string;
  error?: string | null;
  status: VisionStatus;
}

export interface StageSnapshot {
  expression: ExpressionKey;
  camera: CameraState;
  transparent: boolean;
  lip_sync_mode: LipSyncMode;
  gaze: GazeState;
  last_motion: {
    motion: MotionKey;
    intensity: number;
    duration_ms?: number;
    triggered_at_ms: number;
  } | null;
  speaking: boolean;
  active_utterance_id: string | null;
  scene: SceneState;
  lighting: LightingState;
  particles: ParticlesState;
  whiteboard: WhiteboardState;
  bgm: BgmState;
  last_sfx: SfxPayload | null;
  last_gift_fx: GiftFxPayload | null;
  vision: VisionStatus;
  updated_at_ms: number;
}

export interface DanmakuStatus {
  mode: DanmakuMode;
  protocol: DanmakuProtocol;
  status: DanmakuConnectionState;
  room_id: number;
  real_room_id?: number | null;
  received_count: number;
  last_event_at?: number | null;
  last_error?: string | null;
  connected_at?: number | null;
  reconnect_attempts?: number;
  has_sessdata?: boolean;
  has_openlive_credentials?: boolean;
  anchor_name?: string | null;
  room_title?: string | null;
}

export interface DanmakuEventsConfig {
  handle_danmaku: boolean;
  handle_gift: boolean;
  handle_superchat: boolean;
  handle_guard: boolean;
  handle_follow: boolean;
  handle_enter: boolean;
  enter_welcome_cooldown_sec: number;
}

export interface DanmakuStatusResponse extends DanmakuStatus {
  events_config?: DanmakuEventsConfig;
}

export interface DanmakuConnectRequest {
  mode?: DanmakuMode;
  protocol?: DanmakuProtocol;
  room_id?: number;
  sessdata?: string;
  access_key_id?: string;
  access_key_secret?: string;
  app_id?: number;
  id_code?: string;
}

export interface DanmakuDisconnectRequest {
  switch_to_sandbox?: boolean;
  reason?: string;
}

export interface DanmakuActionResponse {
  ok: boolean;
  message?: string;
  status: DanmakuStatus;
}

export interface ControlTelemetry {
  stage_clients: number;
  control_clients: number;
  expression: ExpressionKey;
  camera: CameraState;
  transparent: boolean;
  lip_sync_mode: LipSyncMode;
  speaking: boolean;
  active_utterance_id: string | null;
  tts_engine: TtsEngineName;
  tts_fallback_active: boolean;
  tts_queue_size: number;
  tts_last_error?: string | null;
  runtime_state: RuntimeState;
  budget?: BudgetSnapshot;
  safety_blocked_count?: number;
  memory_viewer_count?: number;
  last_director_action?: DirectorActionSummary | null;
  event_queue_size?: number;
  brain_mock_mode?: boolean;
  brain_last_error?: string | null;
  danmaku?: DanmakuStatus;
  vision?: VisionStatus;
  phase: string;
}

export interface BrainPowerRequest {
  action: PowerAction;
}

export interface BrainPowerResponse {
  ok: boolean;
  runtime_state: RuntimeState;
  message?: string;
}

export interface BrainDirectorRequest {
  command: string;
  priority?: number | 'low' | 'normal' | 'high' | 'urgent';
  run_immediately?: boolean;
}

export interface BrainDirectorResponse {
  accepted: boolean;
  event_id?: string;
  actions?: DirectorActionSummary[];
  note?: string | null;
  message?: string;
}

export interface SandboxEmitRequest {
  event_type: StreamEventType;
  user_id?: string;
  username?: string;
  content?: string;
  value_score?: number;
  gift_name?: string;
  gift_count?: number;
  gift_tier?: GiftTier;
  raw?: Record<string, unknown>;
}

export interface SandboxEmitResponse {
  accepted: boolean;
  blocked?: boolean;
  reason?: string | null;
  event_id?: string;
  queue_size?: number;
  message?: string;
}

export interface SandboxBatchItem extends SandboxEmitRequest {
  delay_ms?: number;
}

export interface SandboxBatchRequest {
  events: SandboxBatchItem[];
  default_delay_ms?: number;
  stop_on_block?: boolean;
}

export interface SandboxBatchItemResult extends SandboxEmitResponse {
  index: number;
  event_type: StreamEventType;
  username: string;
}

export interface SandboxBatchResponse {
  ok: boolean;
  total: number;
  accepted_count: number;
  blocked_count: number;
  throttled_count: number;
  queue_size: number;
  results: SandboxBatchItemResult[];
}

export interface BrainLlmSlotMeta {
  provider: string;
  model: string;
  configured: boolean;
}

export interface BrainStatusResponse {
  runtime_state: RuntimeState;
  mock_mode: boolean;
  event_queue_size: number;
  director_note_count: number;
  safety_blocked_count: number;
  memory_viewer_count: number;
  budget: BudgetSnapshot;
  last_director_action: DirectorActionSummary | null;
  last_error: string | null;
  active_session_id?: number | null;
  llm_slots?: Record<LlmSlotName, BrainLlmSlotMeta>;
}

export interface MemoryViewerRecord {
  uid: string;
  username: string;
  platform: string;
  traits: Record<string, unknown>;
  notes: string;
  interaction_count: number;
  last_seen_at: string;
}

export interface MemoryInteractionRecord {
  id: number;
  session_id: number | null;
  event_type: string;
  user: string;
  content: string;
  ai_reply: string;
  blocked: boolean;
  created_at: string;
}

export interface MemorySessionRecord {
  id: number;
  started_at: string;
  ended_at: string | null;
  title: string;
  summary: string;
  highlights: string[];
}

export interface MemoryRecentQuery {
  viewer_limit?: number;
  interaction_limit?: number;
  include_blocked?: boolean;
}

export interface MemoryRecentResponse {
  viewer_count: number;
  viewers: MemoryViewerRecord[];
  interactions: MemoryInteractionRecord[];
  sessions?: MemorySessionRecord[];
  blocked_count?: number;
}

export interface ControlLogEntry {
  ts: number;
  source: string;
  level: string;
  message: string;
  meta?: Record<string, unknown>;
}

export interface SpeechEnqueuePayload {
  utterance_id: string;
  text?: string;
  expression?: ExpressionKey | null;
  motion?: MotionKey | null;
  audio_url: string;
  duration_ms?: number;
  reply_to?: ReplyToRef | null;
  engine?: TtsEngineName;
  fallback_active?: boolean;
}

export interface TtsSpeakRequest {
  text: string;
  default_expression?: ExpressionKey;
  default_motion?: MotionKey | null;
  interrupt_current?: boolean;
  reply_to?: ReplyToRef | null;
}

export interface TtsSegmentSummary {
  utterance_id: string;
  index: number;
  text: string;
  expression: ExpressionKey;
  motion: MotionKey | null;
}

export interface TtsSpeakResponse {
  batch_id: string;
  accepted: boolean;
  segment_count: number;
  segments: TtsSegmentSummary[];
  queue_size: number;
  tts_engine: TtsEngineName;
  tts_fallback_active: boolean;
}

export interface TtsInterruptResponse {
  interrupted: boolean;
  cancelled_count: number;
  queue_size: number;
}

export interface TtsStatusResponse {
  primary_engine: TtsEngineName;
  fallback_engine: TtsEngineName;
  active_engine: TtsEngineName;
  fallback_active: boolean;
  queue_size: number;
  in_flight_count: number;
  cached_audio_count: number;
  last_error: string | null;
}

export interface AssetItem {
  name: string;
  stem: string;
  ext: string;
  size_bytes: number;
  url: string;
}

export interface AssetsManifest {
  base_url: string;
  categories: {
    backgrounds: AssetItem[];
    bgm: AssetItem[];
    sfx: AssetItem[];
    voices: AssetItem[];
  };
  counts: {
    backgrounds: number;
    bgm: number;
    sfx: number;
    voices: number;
  };
}

export interface WsEnvelope<T = Record<string, unknown>> {
  type: string;
  ts: number;
  payload: T;
}

export interface ExpressionMeta {
  key: ExpressionKey;
  label: string;
  file: string | null;
  pause_blink: boolean;
  mouth_open_add: number;
}

export interface ModelManifest {
  cubism_core_url: string;
  cubism_core_exists: boolean;
  model_json_url: string;
  model_json_exists: boolean;
  lip_sync_mode: LipSyncMode;
  default_transparent: boolean;
  expressions: ExpressionMeta[];
  motions: MotionKey[];
  cameras: Array<{ preset: CameraPreset; scale: number; x: number; y: number }>;
  has_physics: boolean;
  has_motions: boolean;
  texture_count: number;
  vowel_params: string[];
  parameter_count: number;
}

export interface ConfigSummary {
  config_source: string;
  using_example_fallback: boolean;
  persona_source: string;
  server: { host: string; port: number };
  live2d: {
    cubism_core_path: string;
    model_json_path: string;
    lip_sync_mode: LipSyncMode;
    default_transparent: boolean;
  };
  persona: {
    id: string;
    name: string;
    english_name: string;
    role_title: string;
    available_expressions: Record<string, string>;
    opening_greeting: string;
  };
}

export const EXPRESSION_META_LIST: ExpressionMeta[] = [
  { key: 'normal', label: '默认自然', file: null, pause_blink: false, mouth_open_add: 0 },
  { key: 'happy', label: '眯眼开心笑', file: 'happy.exp3.json', pause_blink: true, mouth_open_add: 0.35 },
  { key: 'blush', label: '害羞脸红', file: 'blush.exp3.json', pause_blink: false, mouth_open_add: 0 },
  { key: 'star_eyes', label: '星星眼', file: 'star_eyes.exp3.json', pause_blink: false, mouth_open_add: 0 },
  { key: 'heart_eyes', label: '爱心眼', file: 'heart_eyes.exp3.json', pause_blink: false, mouth_open_add: 0 },
  { key: 'cry', label: '委屈泪眼', file: 'cry.exp3.json', pause_blink: false, mouth_open_add: 0 },
  { key: 'dark', label: '黑脸无语', file: 'dark.exp3.json', pause_blink: false, mouth_open_add: 0 },
  { key: 'angry', label: '生气鼓嘴', file: 'angry.exp3.json', pause_blink: false, mouth_open_add: 0 },
  { key: 'sweat', label: '汗颜流汗', file: 'sweat.exp3.json', pause_blink: false, mouth_open_add: 0 },
];

export const MOTION_META_LIST: Array<{ key: MotionKey; label: string; hint: string }> = [
  { key: 'nod', label: '点头', hint: '肯定回应' },
  { key: 'shake', label: '摇头', hint: '否定吐槽' },
  { key: 'tilt', label: '歪头', hint: '思考疑惑' },
  { key: 'lean_in', label: '凑近', hint: '兴奋前倾' },
  { key: 'surprised', label: '轻惊', hint: '惊讶后仰' },
  { key: 'celebrate', label: '欢呼', hint: '开心摇摆' },
];

export const CAMERA_META_LIST: Array<{ preset: CameraPreset; label: string }> = [
  { preset: 'closeup', label: '特写' },
  { preset: 'bust', label: '半身' },
  { preset: 'full', label: '全身' },
  { preset: 'corner_right', label: '右下角' },
  { preset: 'corner_left', label: '左下角' },
];

export const GAZE_META_LIST: Array<{ target: GazeTarget; label: string }> = [
  { target: 'auto', label: '自动游移' },
  { target: 'camera', label: '看镜头' },
  { target: 'whiteboard', label: '看白板' },
  { target: 'thinking', label: '思考抬眼' },
  { target: 'danmaku', label: '看弹幕区' },
];

export const SCENE_THEME_LIST: Array<{
  theme_id: SceneThemeId;
  label: string;
  subtitle: string;
  accent: string;
}> = [
  { theme_id: 'cyber_lab', label: '极客实验室', subtitle: '全息网格 · 科技青蓝', accent: '#38bdf8' },
  { theme_id: 'cozy_study', label: '暖光书房', subtitle: '琥珀台灯 · 温馨木调', accent: '#f59e0b' },
  { theme_id: 'starry_observatory', label: '星空观测台', subtitle: '极光星云 · 深空星海', accent: '#a78bfa' },
  { theme_id: 'neon_stage', label: '霓虹电音台', subtitle: '赛博脉冲 · 品红电青', accent: '#f472b6' },
];

export const LIGHTING_MOOD_LIST: Array<{
  mood: LightingMood;
  label: string;
  defaultHex: string;
  defaultIntensity: number;
}> = [
  { mood: 'calm', label: '静谧蓝', defaultHex: '#1e293b', defaultIntensity: 0.35 },
  { mood: 'warm', label: '暖阳金', defaultHex: '#f59e0b', defaultIntensity: 0.42 },
  { mood: 'energetic', label: '活力青', defaultHex: '#06b6d4', defaultIntensity: 0.48 },
  { mood: 'dramatic', label: '聚光紫', defaultHex: '#7c3aed', defaultIntensity: 0.58 },
  { mood: 'cozy', label: '柔光桃', defaultHex: '#fb7185', defaultIntensity: 0.38 },
  { mood: 'neon', label: '赛博粉', defaultHex: '#ec4899', defaultIntensity: 0.55 },
];

export const PARTICLE_PRESET_LIST: Array<{
  preset: ParticlePreset;
  label: string;
  hint: string;
}> = [
  { preset: 'none', label: '关闭', hint: '无粒子' },
  { preset: 'starlight', label: '星光', hint: '柔和闪烁' },
  { preset: 'matrix', label: '代码雨', hint: '极客矩阵' },
  { preset: 'bokeh', label: '光斑', hint: '虚化浮光' },
  { preset: 'sakura', label: '樱花', hint: '微风飘落' },
  { preset: 'snow', label: '初雪', hint: '轻盈雪花' },
  { preset: 'confetti', label: '彩带', hint: '庆典礼花' },
  { preset: 'hearts', label: '爱心', hint: '心动漂浮' },
];

export const BUILTIN_BGM_LIST: Array<{
  track_name: string;
  label: string;
  hint: string;
}> = [
  { track_name: 'none', label: '停止 BGM', hint: '静音淡出' },
  { track_name: 'builtin:lofi_lab', label: '内置 · 实验室 Lo-Fi', hint: '柔和脉冲合成垫音' },
  { track_name: 'builtin:starlight_pad', label: '内置 · 星海氛围垫', hint: '空灵宽广和弦' },
  { track_name: 'builtin:neon_pulse', label: '内置 · 霓虹节拍', hint: '轻快电音律动' },
];

export const BUILTIN_SFX_LIST: Array<{
  sfx_name: string;
  label: string;
}> = [
  { sfx_name: 'builtin:chime', label: '清脆提示音' },
  { sfx_name: 'builtin:sparkle', label: '星光闪耀' },
  { sfx_name: 'builtin:fanfare', label: '高光庆典' },
  { sfx_name: 'builtin:pop', label: '气泡叮咚' },
  { sfx_name: 'builtin:alert', label: '科技雷达' },
];

export const GIFT_TIER_LIST: Array<{
  tier: GiftTier;
  label: string;
  defaultGift: string;
}> = [
  { tier: 'small', label: '小礼物', defaultGift: '辣条' },
  { tier: 'medium', label: '中礼物', defaultGift: '电池' },
  { tier: 'large', label: '大额礼物', defaultGift: '小电视飞船' },
  { tier: 'superchat', label: '醒目留言 SC', defaultGift: 'SuperChat' },
  { tier: 'guard', label: '上舰长', defaultGift: '大航海舰长' },
];

export const LLM_SLOT_META_LIST: Array<{
  slot: LlmSlotName;
  label: string;
  hint: string;
}> = [
  { slot: 'performer', label: '前台表演', hint: '流式口语台词' },
  { slot: 'director', label: '后台导播', hint: '舞台工具决策' },
  { slot: 'vision', label: '屏幕视觉', hint: '多模态看屏' },
  { slot: 'safety', label: '出口复检', hint: '强合规轻模型' },
];

export const RUNTIME_STATE_META: Record<
  RuntimeState,
  { label: string; tone: 'online' | 'warn' | 'offline' }
> = {
  running: { label: '自主开播中', tone: 'online' },
  paused: { label: '已暂停', tone: 'warn' },
  stopped: { label: '已停止', tone: 'offline' },
};

export const DANMAKU_STATE_META: Record<
  DanmakuConnectionState,
  { label: string; tone: 'online' | 'warn' | 'offline' }
> = {
  connected: { label: '已连接', tone: 'online' },
  connecting: { label: '连接中', tone: 'warn' },
  reconnecting: { label: '断线重连中', tone: 'warn' },
  disconnected: { label: '未连接', tone: 'offline' },
  error: { label: '连接异常', tone: 'offline' },
};

export const DANMAKU_PROTOCOL_META: Record<
  DanmakuProtocol,
  { label: string; hint: string }
> = {
  sandbox: { label: '本地模拟沙盒', hint: '离线安全演练与压测' },
  web: { label: 'B站 Web 直连', hint: '房间号 + 可选 SESSDATA' },
  openlive: { label: 'B站 OpenLive', hint: '官方开放平台身份码' },
};

export const SANDBOX_EVENT_META_LIST: Array<{
  event_type: SandboxEventType;
  label: string;
  hint: string;
}> = [
  { event_type: 'danmaku', label: '弹幕', hint: '普通弹幕问答' },
  { event_type: 'gift', label: '礼物', hint: '支持连击合并与特效' },
  { event_type: 'superchat', label: '醒目留言 SC', hint: '高优付费留言' },
  { event_type: 'guard', label: '大航海/上舰', hint: '舰长/提督/总督' },
  { event_type: 'follow', label: '关注', hint: '新关注冷却播报' },
  { event_type: 'enter', label: '进房', hint: '进房欢迎冷却' },
];

export const CONTROL_TAB_LIST: Array<{
  id: ControlTabId;
  label: string;
  shortLabel: string;
}> = [
  { id: 'core', label: '核心遥控', shortLabel: '核心' },
  { id: 'danmaku', label: '沙盒与弹幕', shortLabel: '弹幕' },
  { id: 'stage', label: '舞台与语音', shortLabel: '舞台' },
  { id: 'memory', label: '记忆与日志', shortLabel: '记忆' },
  { id: 'settings', label: '热配置与体检', shortLabel: '配置' },
];

export const DEFAULT_VISION_STATUS: VisionStatus = {
  enabled: false,
  visible: false,
  mode: 'projection',
  target_mode: 'window',
  target_window_keyword: '',
  target_monitor_index: 1,
  target_label: '',
  poll_interval_sec: 2.0,
  diff_threshold: 0.08,
  min_llm_interval_sec: 15.0,
  preview_fps: 2.0,
  last_diff: 0,
  last_observation: '',
  last_observation_at: null,
  last_frame_at: null,
  last_error: null,
  frame_width: 0,
  frame_height: 0,
  mock_mode: false,
};

export const VISION_DISPLAY_MODE_META: Record<
  VisionDisplayMode,
  { label: string; shortLabel: string; hint: string }
> = {
  projection: {
    label: '舞台内置投影大屏',
    shortLabel: '投影大屏',
    hint: '在 /stage 实时渲染预览大屏，并自动将 Live2D 缩移至角落机位',
  },
  transparent: {
    label: '纯透明叠 OBS',
    shortLabel: '纯透明 OBS',
    hint: '彻底隐藏大屏与背景，纯 Alpha 透明叠加在 OBS 游戏/桌面源上方',
  },
};

export const VISION_TARGET_MODE_META: Record<
  VisionTargetMode,
  { label: string; hint: string }
> = {
  window: { label: '指定窗口', hint: '按标题关键词匹配捕获可见窗口' },
  monitor: { label: '整个显示器', hint: '按编号全屏捕获本机显示器' },
};

// ---------------------------------------------------------------------------
// Phase 6: Hot-Reload Config, Persona, Blocklist & System Diagnostics Contracts
// ---------------------------------------------------------------------------

export interface EditableLlmProviderConfig {
  type: 'openai_compatible' | 'gemini' | string;
  base_url: string;
  api_key_configured: boolean;
  api_key_masked: string;
  /** Write-only when saving; empty or masked placeholder keeps existing secret. */
  api_key?: string;
}

export interface EditableLlmSlotConfig {
  provider: string;
  model: string;
  temperature: number;
  max_tokens: number;
}

export interface EditableAutonomyConfig {
  auto_start: boolean;
  director_interval_sec: number;
  dead_air_sec: number;
  max_danmaku_batch: number;
  stale_danmaku_sec: number;
}

export interface EditableTtsConfig {
  primary: 'gpt_sovits' | 'edge_tts' | string;
  fallback: 'edge_tts' | 'gpt_sovits' | 'none' | string;
  timeout_sec: number;
  gpt_sovits_api_url: string;
  edge_tts_voice: string;
  edge_tts_rate: string;
  edge_tts_pitch: string;
}

export interface EditableDanmakuConfig {
  mode: DanmakuMode;
  bilibili_connection: 'web' | 'openlive';
  room_id: number;
  sessdata_configured: boolean;
  sessdata_masked: string;
  sessdata?: string;
  openlive_app_id: number;
  openlive_access_key_id_configured: boolean;
  openlive_access_key_id_masked: string;
  openlive_access_key_id?: string;
  openlive_access_key_secret_configured: boolean;
  openlive_access_key_secret_masked: string;
  openlive_access_key_secret?: string;
  openlive_id_code_configured: boolean;
  openlive_id_code_masked: string;
  openlive_id_code?: string;
  enter_welcome_cooldown_sec: number;
}

export interface EditableVisionConfig {
  enabled: boolean;
  target_mode: VisionTargetMode;
  target_window_keyword: string;
  target_monitor_index: number;
  poll_interval_sec: number;
  diff_threshold: number;
  min_llm_interval_sec: number;
  stage_display_mode: VisionDisplayMode;
  preview_fps: number;
}

export interface EditableSearchConfig {
  enabled: boolean;
  provider: 'duckduckgo' | 'tavily' | 'serper' | 'searxng' | string;
  base_url: string;
  max_results: number;
  api_key_configured: boolean;
  api_key_masked: string;
  api_key?: string;
}

export interface EditableSafetyBudgetConfig {
  max_performer_calls_per_hour: number;
  max_director_calls_per_hour: number;
  max_vision_calls_per_hour: number;
  max_safety_calls_per_hour: number;
}

export interface EditableSafetyConfig {
  enabled: boolean;
  input_anti_injection: boolean;
  llm_double_check: boolean;
  blocklist_file: string;
  fallback_lines: string[];
  budget: EditableSafetyBudgetConfig;
}

export interface EditableMemoryConfig {
  sqlite_path: string;
  short_term_turns: number;
  summarize_every_turns: number;
}

export interface ConfigEditablePayload {
  config_source: string;
  using_example_fallback: boolean;
  persona_source: string;
  live2d: {
    lip_sync_mode: LipSyncMode;
    default_transparent: boolean;
  };
  llm: {
    providers: Record<string, EditableLlmProviderConfig>;
    slots: Record<LlmSlotName, EditableLlmSlotConfig>;
  };
  autonomy: EditableAutonomyConfig;
  tts: EditableTtsConfig;
  danmaku: EditableDanmakuConfig;
  vision: EditableVisionConfig;
  search: EditableSearchConfig;
  safety: EditableSafetyConfig;
  memory: EditableMemoryConfig;
}

export interface ConfigUpdateResponse {
  ok: boolean;
  message: string;
  saved_path: string;
  backup_path?: string | null;
  reloaded_subsystems: string[];
  warnings?: string[];
  config: ConfigEditablePayload;
}

export interface PersonaEditablePayload {
  persona_source: string;
  id: string;
  name: string;
  english_name: string;
  role_title: string;
  identity: string;
  speaking_style: string[];
  available_expressions: Record<string, string>;
  default_topics: string[];
  whiteboard_guidelines: string;
  opening_greeting: string;
  closing_farewell: string;
}

export interface PersonaUpdateResponse {
  ok: boolean;
  message: string;
  saved_path: string;
  backup_path?: string | null;
  persona: PersonaEditablePayload;
}

export interface BlocklistPayload {
  file_path: string;
  source_path: string;
  using_example_fallback: boolean;
  content: string;
  rule_count: number;
  literal_count: number;
  regex_count: number;
}

export interface BlocklistUpdateResponse {
  ok: boolean;
  message: string;
  saved_path: string;
  backup_path?: string | null;
  blocklist: BlocklistPayload;
}

export type DiagnosticCheckStatus = 'ok' | 'warn' | 'error';

export interface DiagnosticCheckItem {
  id: string;
  name: string;
  status: DiagnosticCheckStatus;
  summary: string;
  details?: Record<string, unknown>;
}

export interface SystemHealthReport {
  status: DiagnosticCheckStatus;
  version: string;
  generated_at_ms: number;
  uptime_sec: number;
  checks: DiagnosticCheckItem[];
  summary: {
    ok_count: number;
    warn_count: number;
    error_count: number;
  };
  metrics: {
    stage_clients: number;
    control_clients: number;
    tts_cache_count: number;
    tts_cache_max_items: number;
    tts_queue_size: number;
    tts_in_flight_count: number;
    debug_audio_count: number;
    event_queue_size: number;
    memory_viewer_count: number;
    memory_db_size_bytes: number;
    safety_blocked_count: number;
    blocklist_rule_count: number;
    danmaku_status: DanmakuConnectionState;
    danmaku_reconnect_attempts: number;
    vision_enabled: boolean;
    vision_mode: VisionDisplayMode;
  };
  recent_errors: Array<{
    subsystem: string;
    message: string;
  }>;
}
