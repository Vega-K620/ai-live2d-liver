import React, { useRef, useState } from 'react';
import { AlertTriangle, Radio, Send, Sparkles, VolumeX } from 'lucide-react';
import type {
  ExpressionKey,
  TtsEngineName,
  TtsInterruptResponse,
  TtsSpeakRequest,
  TtsSpeakResponse,
} from '../shared/protocol';

export interface TtsControlCardProps {
  activeExpression: ExpressionKey;
  isSpeaking: boolean;
  ttsEngine: TtsEngineName;
  ttsFallbackActive: boolean;
  ttsQueueSize: number;
  ttsLastError: string | null;
  onWsInterrupt: () => void;
  onNotice: (text: string, isError?: boolean) => void;
}

interface InlineTagChip {
  tag: string;
  label: string;
  kind: 'expression' | 'motion';
}

const INLINE_TAG_CHIPS: InlineTagChip[] = [
  { tag: '[normal]', label: '默认', kind: 'expression' },
  { tag: '[happy]', label: '开心', kind: 'expression' },
  { tag: '[star_eyes]', label: '星星眼', kind: 'expression' },
  { tag: '[blush]', label: '脸红', kind: 'expression' },
  { tag: '[sweat]', label: '汗颜', kind: 'expression' },
  { tag: '[angry]', label: '生气', kind: 'expression' },
  { tag: '[nod]', label: '点头', kind: 'motion' },
  { tag: '[lean_in]', label: '凑近', kind: 'motion' },
  { tag: '[celebrate]', label: '欢呼', kind: 'motion' },
  { tag: '[tilt]', label: '歪头', kind: 'motion' },
];

const TTS_DEMO_SCRIPTS: Array<{ id: string; label: string; text: string }> = [
  {
    id: 'kv_cache',
    label: '论文速递 · KV Cache',
    text: '[star_eyes][lean_in] 哇，新论文把 KV Cache 压缩了一大半！[happy][nod] 就像把厚字典换成了速查卡。',
  },
  {
    id: 'attention',
    label: '极客科普 · 注意力',
    text: '[normal][tilt] 很多人问注意力机制到底在算什么？[star_eyes][lean_in] 其实就像给满桌资料的重点词贴荧光便签！[happy][celebrate] 长文推理一眼就能抓住主线！',
  },
  {
    id: 'danmaku',
    label: '互动吐槽 · 舞台灯光',
    text: '[blush][tilt] 欸，大家都在夸今天的新舞台灯光好看吗？[sweat][nod] 其实刚才调粒子密度差点把显卡跑冒烟啦！[happy][celebrate] 感谢各位赛博极客的支持！',
  },
];

export function formatTtsEngineLabel(engine: TtsEngineName, fallbackActive: boolean): {
  label: string;
  tone: 'primary' | 'fallback' | 'offline';
} {
  if (fallbackActive || engine === 'edge_tts') {
    return { label: 'Edge-TTS 兜底中', tone: 'fallback' };
  }
  if (engine === 'none') {
    return { label: 'TTS 未启用', tone: 'offline' };
  }
  return { label: 'GPT-SoVITS 主引擎', tone: 'primary' };
}

export function TtsControlCard({
  activeExpression,
  isSpeaking,
  ttsEngine,
  ttsFallbackActive,
  ttsQueueSize,
  ttsLastError,
  onWsInterrupt,
  onNotice,
}: TtsControlCardProps): React.ReactElement {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const [text, setText] = useState<string>(TTS_DEMO_SCRIPTS[0].text);
  const [interruptCurrent, setInterruptCurrent] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [interrupting, setInterrupting] = useState<boolean>(false);
  const [lastResponse, setLastResponse] = useState<TtsSpeakResponse | null>(null);

  const engineInfo = formatTtsEngineLabel(ttsEngine, ttsFallbackActive);

  const handleInsertTag = (tag: string) => {
    const el = textareaRef.current;
    if (!el) {
      setText((prev) => `${prev}${tag}`);
      return;
    }
    const start = el.selectionStart ?? text.length;
    const end = el.selectionEnd ?? text.length;
    const nextValue = `${text.slice(0, start)}${tag}${text.slice(end)}`;
    setText(nextValue);

    const nextCaret = start + tag.length;
    window.requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(nextCaret, nextCaret);
    });
  };

  const handleSpeak = async () => {
    const trimmed = text.trim();
    if (!trimmed) {
      onNotice('请先输入待合成播报的台词内容。', true);
      return;
    }

    setSubmitting(true);
    try {
      const reqBody: TtsSpeakRequest = {
        text: trimmed,
        default_expression: activeExpression,
        interrupt_current: interruptCurrent,
      };
      const res = await fetch('/api/tts/speak', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(reqBody),
      });
      if (!res.ok) {
        const errPayload = (await res.json().catch(() => ({}))) as { detail?: string };
        throw new Error(errPayload.detail || `TTS 合成请求失败 (HTTP ${res.status})`);
      }
      const data = (await res.json()) as TtsSpeakResponse;
      setLastResponse(data);

      if (!data.accepted || data.segment_count === 0) {
        onNotice('未解析到可播报的正文片段，请检查标签与正文。', true);
      } else {
        const respEngine = formatTtsEngineLabel(data.tts_engine, data.tts_fallback_active);
        onNotice(
          `已分句推送 ${data.segment_count} 段语音（${respEngine.label} · 队列 ${data.queue_size}）。`,
        );
      }
    } catch (err) {
      onNotice(err instanceof Error ? err.message : String(err), true);
    } finally {
      setSubmitting(false);
    }
  };

  const handleInterruptTts = async () => {
    setInterrupting(true);
    try {
      const res = await fetch('/api/tts/interrupt', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const data = (await res.json()) as TtsInterruptResponse;
      onNotice(
        `已急停并清空 TTS 队列（取消 ${data.cancelled_count} 项，队列 ${data.queue_size}）。`,
      );
    } catch {
      onWsInterrupt();
      onNotice('TTS 急停接口未响应，已通过 WebSocket 发送急停静音指令。', true);
    } finally {
      setInterrupting(false);
    }
  };

  return (
    <section className="ctrl-card">
      <div className="ctrl-card-head">
        <h2 className="ctrl-card-title">
          <Radio size={16} />
          <span>带标签文本 TTS 分句合成与播报</span>
        </h2>
        <div className="ctrl-inline-badges">
          <span className={`ctrl-mini-badge ${engineInfo.tone}`}>
            <span
              className={`ctrl-dot ${
                engineInfo.tone === 'primary'
                  ? 'online'
                  : engineInfo.tone === 'fallback'
                    ? 'warn'
                    : 'offline'
              }`}
            />
            <span>{engineInfo.label}</span>
          </span>
          <span className="ctrl-mini-badge neutral">
            队列 {ttsQueueSize} · {isSpeaking ? '播报中' : '空闲'}
          </span>
        </div>
      </div>

      {ttsLastError && (
        <div className="ctrl-warn-box" role="status">
          <AlertTriangle size={14} className="ctrl-icon-shrink" />
          <span>最近引擎降级/错误：{ttsLastError}</span>
        </div>
      )}

      {/* Quick preset demo scripts */}
      <div className="ctrl-subblock">
        <span className="ctrl-sublabel">快捷示例台词</span>
        <div className="ctrl-btn-wrap">
          {TTS_DEMO_SCRIPTS.map((script) => (
            <button
              key={script.id}
              type="button"
              className="ctrl-chip preset"
              onClick={() => setText(script.text)}
            >
              <Sparkles size={12} className="ctrl-icon-shrink" />
              <span>{script.label}</span>
            </button>
          ))}
        </div>
      </div>

      {/* Inline tag insertion chips */}
      <div className="ctrl-subblock">
        <span className="ctrl-sublabel">一键插入表情 / 动作标签（插入到光标处）</span>
        <div className="ctrl-chip-wrap">
          {INLINE_TAG_CHIPS.map((chip) => (
            <button
              key={chip.tag}
              type="button"
              className={`ctrl-chip tag-${chip.kind}`}
              title={`插入 ${chip.tag}（${chip.label}）`}
              onClick={() => handleInsertTag(chip.tag)}
            >
              <span className="ctrl-chip-code">{chip.tag}</span>
              <span className="ctrl-chip-hint">{chip.label}</span>
            </button>
          ))}
        </div>
      </div>

      {/* Tagged speech textarea */}
      <textarea
        ref={textareaRef}
        className="ctrl-textarea"
        rows={4}
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="输入带 [expression][motion] 标签的中文/英文科普台词，例如：[star_eyes][lean_in] 哇，新论文把 KV Cache 压缩了一大半！"
      />

      {/* Action row */}
      <div className="ctrl-action-bar">
        <label className="ctrl-checkbox-label">
          <input
            type="checkbox"
            checked={interruptCurrent}
            onChange={(e) => setInterruptCurrent(e.target.checked)}
          />
          <span>打断当前播放</span>
        </label>

        <div className="ctrl-btn-wrap">
          <button
            type="button"
            className="ctrl-btn inline primary"
            disabled={submitting}
            onClick={() => void handleSpeak()}
          >
            <Send size={15} className="ctrl-icon-shrink" />
            <span>{submitting ? '分句推送中…' : '分句合成并播报'}</span>
          </button>

          <button
            type="button"
            className="ctrl-btn inline danger"
            disabled={interrupting}
            onClick={() => void handleInterruptTts()}
          >
            <VolumeX size={15} className="ctrl-icon-shrink" />
            <span>{interrupting ? '正在急停…' : '急停清空 TTS 队列'}</span>
          </button>
        </div>
      </div>

      {/* Segment breakdown */}
      {lastResponse && (
        <div className="ctrl-segment-panel">
          <div className="ctrl-segment-head">
            <span>
              分句结果 · 共 {lastResponse.segment_count} 段（批次 {lastResponse.batch_id}）
            </span>
            <span className="ctrl-card-meta">
              {formatTtsEngineLabel(lastResponse.tts_engine, lastResponse.tts_fallback_active).label} ·
              队列 {lastResponse.queue_size}
            </span>
          </div>

          {lastResponse.segments.length === 0 ? (
            <div className="ctrl-empty-hint">本次输入未解析出可播报片段。</div>
          ) : (
            <div className="ctrl-segment-list">
              {lastResponse.segments.map((seg) => (
                <div key={`${seg.utterance_id}-${seg.index}`} className="ctrl-segment-item">
                  <div className="ctrl-segment-tags">
                    <span className="ctrl-seg-idx">#{seg.index}</span>
                    <span className="ctrl-seg-tag expr">[{seg.expression}]</span>
                    {seg.motion && <span className="ctrl-seg-tag motion">[{seg.motion}]</span>}
                  </div>
                  <div className="ctrl-segment-text">{seg.text}</div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
