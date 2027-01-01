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
  scene: { theme_id: string; asset_name: string | null };
  lighting: { tint_hex: string; intensity: number; mood: string };
  particles: { preset: string; density: number };
  whiteboard: { visible: boolean; title: string; bullets: string[]; footer: string };
  bgm: { track_name: string; volume: number };
  vision: { visible: boolean; mode: string };
  updated_at_ms: number;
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
  phase: string;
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
