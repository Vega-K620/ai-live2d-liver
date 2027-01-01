import React, { useEffect, useRef, useState } from 'react';
import { BookOpen } from 'lucide-react';
import type { WhiteboardState } from '../shared/protocol';
import './WhiteboardCard.css';

export interface WhiteboardCardProps {
  whiteboard: WhiteboardState;
}

interface SnapshotContent {
  title: string;
  bullets: string[];
  footer: string;
}

export function WhiteboardCard({ whiteboard }: WhiteboardCardProps): React.ReactElement | null {
  const [mounted, setMounted] = useState<boolean>(whiteboard.visible);
  const [visibleClass, setVisibleClass] = useState<boolean>(whiteboard.visible);
  const [content, setContent] = useState<SnapshotContent>({
    title: whiteboard.title,
    bullets: whiteboard.bullets.slice(0, 6),
    footer: whiteboard.footer,
  });
  const [revision, setRevision] = useState<number>(0);

  const exitTimerRef = useRef<number | null>(null);
  const enterRafRef = useRef<number | null>(null);
  const prevSigRef = useRef<string>('');

  useEffect(() => {
    if (exitTimerRef.current !== null) {
      window.clearTimeout(exitTimerRef.current);
      exitTimerRef.current = null;
    }
    if (enterRafRef.current !== null) {
      window.cancelAnimationFrame(enterRafRef.current);
      enterRafRef.current = null;
    }

    const nextBullets = whiteboard.bullets.filter((b) => b.trim().length > 0).slice(0, 6);
    const hasContent =
      whiteboard.title.trim().length > 0 ||
      nextBullets.length > 0 ||
      whiteboard.footer.trim().length > 0;

    if (whiteboard.visible) {
      const nextContent: SnapshotContent = {
        title: whiteboard.title.trim(),
        bullets: nextBullets,
        footer: whiteboard.footer.trim(),
      };
      const sig = JSON.stringify(nextContent);
      if (sig !== prevSigRef.current) {
        prevSigRef.current = sig;
        setContent(nextContent);
        setRevision((r) => r + 1);
      }
      setMounted(true);
      enterRafRef.current = window.requestAnimationFrame(() => {
        setVisibleClass(true);
        enterRafRef.current = null;
      });
    } else {
      // Preserve last non-empty text during slide-out if card is being cleared/hidden
      if (hasContent) {
        setContent({
          title: whiteboard.title.trim(),
          bullets: nextBullets,
          footer: whiteboard.footer.trim(),
        });
      }
      setVisibleClass(false);
      if (mounted) {
        exitTimerRef.current = window.setTimeout(() => {
          setMounted(false);
          exitTimerRef.current = null;
        }, 380);
      }
    }

    return () => {
      if (exitTimerRef.current !== null) window.clearTimeout(exitTimerRef.current);
      if (enterRafRef.current !== null) window.cancelAnimationFrame(enterRafRef.current);
    };
  }, [whiteboard.visible, whiteboard.title, whiteboard.bullets, whiteboard.footer, mounted]);

  if (!mounted) {
    return null;
  }

  return (
    <aside
      className={`stage-whiteboard-card ${visibleClass ? 'is-visible' : 'is-exiting'}`}
      data-testid="stage-whiteboard-card"
      data-visible={String(whiteboard.visible)}
      aria-live="polite"
    >
      <div className="wb-top-accent" />
      <div className="wb-header">
        <span className="wb-badge">
          <BookOpen size={13} />
          <span>科普白板</span>
        </span>
        <span className="wb-header-dot" />
      </div>

      <div className="wb-body" key={revision}>
        <h2 className="wb-title">{content.title || '今日主题要点'}</h2>

        {content.bullets.length > 0 && (
          <ul className="wb-bullets">
            {content.bullets.map((bullet, idx) => (
              <li
                key={`${idx}-${bullet.slice(0, 16)}`}
                className="wb-bullet-item"
                style={{ animationDelay: `${idx * 55}ms` }}
              >
                <span className="wb-bullet-index">{String(idx + 1).padStart(2, '0')}</span>
                <span className="wb-bullet-text">{bullet}</span>
              </li>
            ))}
          </ul>
        )}
      </div>

      {content.footer && (
        <div className="wb-footer">
          <span className="wb-footer-indicator" />
          <span>{content.footer}</span>
        </div>
      )}
    </aside>
  );
}
