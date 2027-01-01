import React, { useEffect, useRef, useState } from 'react';
import { EyeOff, FileText, Gift, Send, Sparkles, Trash2, Zap } from 'lucide-react';
import {
  GIFT_TIER_LIST,
  type GiftFxPayload,
  type GiftTier,
  type WhiteboardState,
} from '../shared/protocol';

export interface WhiteboardControlCardProps {
  whiteboard: WhiteboardState;
  onSendCommand: (type: string, payload?: Record<string, unknown>) => void;
  onNotice: (text: string, isError?: boolean) => void;
}

export interface GiftFxControlCardProps {
  lastGiftFx: GiftFxPayload | null;
  onSendCommand: (type: string, payload?: Record<string, unknown>) => void;
  onNotice: (text: string, isError?: boolean) => void;
}

const WHITEBOARD_SAMPLES: Array<{ title: string; bullets: string[]; footer: string }> = [
  {
    title: 'KV Cache 显存压缩核心原理',
    bullets: [
      '解码阶段缓存历史 Key / Value，避免重复计算前序注意力',
      'GQA 分组共享 KV 头，显存占用直降 4x ~ 8x',
      '结合 INT8 / FP8 量化与窗口淘汰，轻松支持超长上下文',
    ],
    footer: '小星极客实验室 · LLM 推理优化笔记',
  },
  {
    title: 'FlashAttention 为什么更快更省显存？',
    bullets: [
      '分块 Tiling 将 Q/K/V 载入高速 SRAM，大幅减少 HBM 读写',
      '在线 Softmax 归一化，不再把 N×N 注意力矩阵写回显存',
      '长序列显存复杂度由 O(N²) 降至 O(N)',
    ],
    footer: '小星极客实验室 · GPU 算子速查卡',
  },
  {
    title: 'Live2D 五元音口型实时驱动',
    bullets: [
      'AnalyserNode 频谱共振峰实时估计 A / I / U / E / O 权重',
      'ParamMouthOpenY 与五元音通道平滑混合，告别机械张合',
      'happy 闭眼表情自动安全限幅，确保不穿模不抽搐',
    ],
    footer: 'AI Live2D Liver · 实时舞台架构',
  },
];

const QUICK_GIFT_PRESETS: Array<{
  id: string;
  label: string;
  gift_name: string;
  count: number;
  tier: GiftTier;
  message: string;
}> = [
  {
    id: 'latiao',
    label: '辣条 x10',
    gift_name: '辣条',
    count: 10,
    tier: 'small',
    message: '',
  },
  {
    id: 'tv_ship',
    label: '小电视飞船 x1',
    gift_name: '小电视飞船',
    count: 1,
    tier: 'large',
    message: '硬核科普太顶啦！',
  },
  {
    id: 'superchat',
    label: '醒目留言 SC',
    gift_name: 'SuperChat',
    count: 1,
    tier: 'superchat',
    message: '讲得太通透了，求继续拆解推理显存优化！',
  },
  {
    id: 'guard',
    label: '大航海舰长',
    gift_name: '大航海舰长',
    count: 1,
    tier: 'guard',
    message: '正式登舰！一起探索 AI 宇宙！',
  },
];

export function WhiteboardControlCard({
  whiteboard,
  onSendCommand,
  onNotice,
}: WhiteboardControlCardProps): React.ReactElement {
  const [title, setTitle] = useState<string>('');
  const [bulletsText, setBulletsText] = useState<string>('');
  const [footer, setFooter] = useState<string>('');
  const sampleIdxRef = useRef<number>(0);
  const syncedOnceRef = useRef<boolean>(false);

  useEffect(() => {
    if (syncedOnceRef.current) return;
    if (whiteboard.title || whiteboard.bullets.length > 0 || whiteboard.footer) {
      syncedOnceRef.current = true;
      setTitle(whiteboard.title);
      setBulletsText(whiteboard.bullets.join('\n'));
      setFooter(whiteboard.footer);
    }
  }, [whiteboard.title, whiteboard.bullets, whiteboard.footer]);

  const parsedBullets = bulletsText
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0)
    .slice(0, 6);

  const handleFillSample = () => {
    const sample = WHITEBOARD_SAMPLES[sampleIdxRef.current % WHITEBOARD_SAMPLES.length];
    sampleIdxRef.current += 1;
    syncedOnceRef.current = true;
    setTitle(sample.title);
    setBulletsText(sample.bullets.join('\n'));
    setFooter(sample.footer);
  };

  const handlePushWhiteboard = () => {
    const cleanTitle = title.trim();
    const cleanFooter = footer.trim();
    if (!cleanTitle && parsedBullets.length === 0) {
      onNotice('请先填写白板标题或至少一条要点（或点击「填充科普示例」）。', true);
      return;
    }
    onSendCommand('stage.whiteboard', {
      visible: true,
      title: cleanTitle,
      bullets: parsedBullets,
      footer: cleanFooter,
    });
    onNotice('已推送科普白板到舞台。');
  };

  const handleHideWhiteboard = () => {
    onSendCommand('stage.whiteboard', { visible: false });
    onNotice('已收起舞台科普白板。');
  };

  const handleClearWhiteboard = () => {
    setTitle('');
    setBulletsText('');
    setFooter('');
    onSendCommand('stage.whiteboard', { clear: true });
    onNotice('已清空科普白板内容。');
  };

  return (
    <section className="ctrl-card">
      <div className="ctrl-card-head">
        <h2 className="ctrl-card-title">
          <FileText size={16} />
          <span>科普白板卡片</span>
        </h2>
        <span className={`ctrl-mini-badge ${whiteboard.visible ? 'primary' : 'neutral'}`}>
          <span className={`ctrl-dot ${whiteboard.visible ? 'online' : ''}`} />
          <span>{whiteboard.visible ? '舞台展示中' : '已收起'}</span>
        </span>
      </div>

      {whiteboard.visible && whiteboard.title && (
        <div className="ctrl-live-strip">
          当前展示：{whiteboard.title}（{whiteboard.bullets.length} 条要点）
        </div>
      )}

      <div className="ctrl-field">
        <label className="ctrl-field-label" htmlFor="wb-title">
          白板标题
        </label>
        <input
          id="wb-title"
          type="text"
          className="ctrl-input"
          maxLength={120}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="例如：KV Cache 显存压缩核心原理"
        />
      </div>

      <div className="ctrl-field">
        <div className="ctrl-field-label-row">
          <label className="ctrl-field-label" htmlFor="wb-bullets">
            科普要点（每行一条，建议 2~4 条）
          </label>
          <span className="ctrl-card-meta">已填 {parsedBullets.length}/6 条</span>
        </div>
        <textarea
          id="wb-bullets"
          className="ctrl-textarea"
          rows={4}
          value={bulletsText}
          onChange={(e) => setBulletsText(e.target.value)}
          placeholder={'第一条核心原理解释\n第二条关键数据或类比\n第三条应用场景总结'}
        />
      </div>

      <div className="ctrl-field">
        <label className="ctrl-field-label" htmlFor="wb-footer">
          角标 / 来源（可选）
        </label>
        <input
          id="wb-footer"
          type="text"
          className="ctrl-input"
          maxLength={120}
          value={footer}
          onChange={(e) => setFooter(e.target.value)}
          placeholder="例如：小星极客实验室 · 科普速查卡"
        />
      </div>

      <div className="ctrl-btn-wrap">
        <button type="button" className="ctrl-btn inline" onClick={handleFillSample}>
          <Sparkles size={14} className="ctrl-icon-shrink" />
          <span>填充科普示例</span>
        </button>

        <button type="button" className="ctrl-btn inline primary" onClick={handlePushWhiteboard}>
          <Send size={14} className="ctrl-icon-shrink" />
          <span>推送到舞台</span>
        </button>

        <button type="button" className="ctrl-btn inline" onClick={handleHideWhiteboard}>
          <EyeOff size={14} className="ctrl-icon-shrink" />
          <span>收起白板</span>
        </button>

        <button type="button" className="ctrl-btn inline danger" onClick={handleClearWhiteboard}>
          <Trash2 size={14} className="ctrl-icon-shrink" />
          <span>清空</span>
        </button>
      </div>
    </section>
  );
}

export function GiftFxControlCard({
  lastGiftFx,
  onSendCommand,
  onNotice,
}: GiftFxControlCardProps): React.ReactElement {
  const [user, setUser] = useState<string>('赛博极客2077');
  const [giftName, setGiftName] = useState<string>('小电视飞船');
  const [countInput, setCountInput] = useState<string>('1');
  const [tier, setTier] = useState<GiftTier>('large');
  const [message, setMessage] = useState<string>('');

  const handleSelectTier = (nextTier: GiftTier, defaultGift: string) => {
    const isCurrentDefault = GIFT_TIER_LIST.some((t) => t.defaultGift === giftName.trim());
    setTier(nextTier);
    if (!giftName.trim() || isCurrentDefault) {
      setGiftName(defaultGift);
    }
  };

  const triggerGift = (payload: {
    user: string;
    gift_name: string;
    count: number;
    tier: GiftTier;
    message: string;
  }) => {
    onSendCommand('stage.gift_fx', payload);
    onNotice(`已触发礼物特效：${payload.user} 送出 ${payload.gift_name} ×${payload.count}`);
  };

  const handleSubmitGift = () => {
    const cleanUser = user.trim();
    const cleanGift = giftName.trim();
    if (!cleanUser) {
      onNotice('请填写送礼用户名。', true);
      return;
    }
    if (!cleanGift) {
      onNotice('请填写礼物名称。', true);
      return;
    }
    const parsedCount = parseInt(countInput, 10);
    const safeCount = Math.max(1, Math.min(99999, Number.isFinite(parsedCount) ? parsedCount : 1));
    setCountInput(String(safeCount));
    triggerGift({
      user: cleanUser,
      gift_name: cleanGift,
      count: safeCount,
      tier,
      message: message.trim(),
    });
  };

  return (
    <section className="ctrl-card">
      <div className="ctrl-card-head">
        <h2 className="ctrl-card-title">
          <Gift size={16} />
          <span>礼物答谢特效模拟器</span>
        </h2>
        <span className="ctrl-card-meta">
          {lastGiftFx
            ? `最近：${lastGiftFx.gift_name} ×${lastGiftFx.count}`
            : '支持 5 档动画横幅'}
        </span>
      </div>

      {/* 4 quick-trigger buttons */}
      <div className="ctrl-subblock">
        <span className="ctrl-sublabel">一键模拟触发</span>
        <div className="ctrl-btn-grid-2">
          {QUICK_GIFT_PRESETS.map((preset) => (
            <button
              key={preset.id}
              type="button"
              className="ctrl-btn inline"
              onClick={() =>
                triggerGift({
                  user: user.trim() || '赛博极客2077',
                  gift_name: preset.gift_name,
                  count: preset.count,
                  tier: preset.tier,
                  message: preset.message,
                })
              }
            >
              <Zap size={14} className="ctrl-icon-shrink" />
              <span className="ctrl-truncate">{preset.label}</span>
            </button>
          ))}
        </div>
      </div>

      {/* Tier selector */}
      <div className="ctrl-subblock">
        <span className="ctrl-sublabel">特效档位</span>
        <div className="ctrl-btn-wrap">
          {GIFT_TIER_LIST.map((item) => (
            <button
              key={item.tier}
              type="button"
              className={`ctrl-btn inline compact ${tier === item.tier ? 'active' : ''}`}
              onClick={() => handleSelectTier(item.tier, item.defaultGift)}
            >
              <span>{item.label}</span>
            </button>
          ))}
        </div>
      </div>

      {/* Custom form fields */}
      <div className="ctrl-form-grid-2">
        <div className="ctrl-field">
          <label className="ctrl-field-label" htmlFor="gift-user">
            用户名
          </label>
          <input
            id="gift-user"
            type="text"
            className="ctrl-input"
            maxLength={64}
            value={user}
            onChange={(e) => setUser(e.target.value)}
            placeholder="赛博极客2077"
          />
        </div>

        <div className="ctrl-field">
          <label className="ctrl-field-label" htmlFor="gift-name">
            礼物名称
          </label>
          <input
            id="gift-name"
            type="text"
            className="ctrl-input"
            maxLength={64}
            value={giftName}
            onChange={(e) => setGiftName(e.target.value)}
            placeholder="小电视飞船"
          />
        </div>
      </div>

      <div className="ctrl-form-grid-count">
        <div className="ctrl-field">
          <label className="ctrl-field-label" htmlFor="gift-count">
            数量
          </label>
          <input
            id="gift-count"
            type="number"
            className="ctrl-input"
            min={1}
            max={99999}
            value={countInput}
            onChange={(e) => setCountInput(e.target.value)}
            onBlur={() => {
              const parsed = parseInt(countInput, 10);
              const clamped = Math.max(1, Math.min(99999, Number.isFinite(parsed) ? parsed : 1));
              setCountInput(String(clamped));
            }}
          />
        </div>

        <div className="ctrl-field">
          <label className="ctrl-field-label" htmlFor="gift-msg">
            SC 留言 / 附加祝福（可选）
          </label>
          <input
            id="gift-msg"
            type="text"
            className="ctrl-input"
            maxLength={160}
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            placeholder="例如：主播讲得太清晰啦！"
          />
        </div>
      </div>

      <div className="ctrl-btn-wrap">
        <button type="button" className="ctrl-btn inline primary" onClick={handleSubmitGift}>
          <Gift size={15} className="ctrl-icon-shrink" />
          <span>发送礼物特效</span>
        </button>
      </div>
    </section>
  );
}
