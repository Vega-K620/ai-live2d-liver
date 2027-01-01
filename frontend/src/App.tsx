import React, { Suspense } from 'react';
import { Link, Navigate, Route, Routes } from 'react-router-dom';
import { ControlPage } from './control/ControlPage';

const StagePage = React.lazy(() =>
  import('./stage/StagePage').then((m) => ({ default: m.StagePage })),
);

function HomePortal(): React.ReactElement {
  return (
    <main
      style={{
        minHeight: '100vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: '24px',
        background:
          'radial-gradient(circle at 20% 20%, rgba(56,189,248,0.16), transparent 45%), radial-gradient(circle at 80% 80%, rgba(129,140,248,0.16), transparent 45%), #070b14',
      }}
    >
      <div
        style={{
          width: '100%',
          maxWidth: '580px',
          background: 'rgba(15, 23, 42, 0.85)',
          border: '1px solid rgba(148, 163, 184, 0.2)',
          borderRadius: '20px',
          padding: '32px',
          backdropFilter: 'blur(16px)',
          boxShadow: '0 24px 64px rgba(0, 0, 0, 0.45)',
        }}
      >
        <div
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: '8px',
            fontSize: '12px',
            fontWeight: 600,
            color: '#38bdf8',
            background: 'rgba(56, 189, 248, 0.12)',
            border: '1px solid rgba(56, 189, 248, 0.3)',
            padding: '4px 12px',
            borderRadius: '999px',
            marginBottom: '16px',
          }}
        >
          Phase 1 · Stage MVP
        </div>
        <h1 style={{ margin: '0 0 8px', fontSize: '28px', letterSpacing: '-0.02em' }}>
          AI Live2D Liver
        </h1>
        <p style={{ margin: '0 0 24px', color: '#94a3b8', lineHeight: 1.6, fontSize: '14px' }}>
          双页面分离架构：打开 <strong>/stage</strong> 作为 OBS 全屏浏览器源舞台，打开{' '}
          <strong>/control</strong>（支持手机局域网访问）调试表情、程序化微动作、运镜与五元音口型。
        </p>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: '14px' }}>
          <Link
            to="/stage"
            style={{
              display: 'block',
              textDecoration: 'none',
              color: '#f1f5f9',
              background: 'linear-gradient(135deg, rgba(56,189,248,0.22), rgba(129,140,248,0.2))',
              border: '1px solid rgba(56,189,248,0.45)',
              borderRadius: '14px',
              padding: '18px',
            }}
          >
            <div style={{ fontSize: '16px', fontWeight: 700, marginBottom: '6px' }}>进入 OBS 舞台 /stage</div>
            <div style={{ fontSize: '12px', color: '#cbd5e1', lineHeight: 1.5 }}>
              全屏 Live2D 渲染、物理系统、程序化动作、透明背景与五元音口型
            </div>
          </Link>
          <Link
            to="/control"
            style={{
              display: 'block',
              textDecoration: 'none',
              color: '#f1f5f9',
              background: 'rgba(30, 41, 59, 0.72)',
              border: '1px solid rgba(148,163,184,0.25)',
              borderRadius: '14px',
              padding: '18px',
            }}
          >
            <div style={{ fontSize: '16px', fontWeight: 700, marginBottom: '6px' }}>打开调试指挥台 /control</div>
            <div style={{ fontSize: '12px', color: '#94a3b8', lineHeight: 1.5 }}>
              手机自适应遥控：8 表情、6 动作、5 运镜、透明开关与口型音频测试
            </div>
          </Link>
        </div>
      </div>
    </main>
  );
}

export default function App(): React.ReactElement {
  return (
    <Routes>
      <Route path="/" element={<HomePortal />} />
      <Route
        path="/stage"
        element={
          <Suspense
            fallback={
              <div
                style={{
                  width: '100vw',
                  height: '100vh',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  color: '#94a3b8',
                  fontSize: '14px',
                }}
              >
                正在初始化 Live2D 舞台引擎…
              </div>
            }
          >
            <StagePage />
          </Suspense>
        }
      />
      <Route path="/control" element={<ControlPage />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
