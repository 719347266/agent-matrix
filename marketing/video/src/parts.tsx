// 共用件：版式、截图窗、字幕（blur-slide）、药丸、线性图标
import React from 'react';
import { Img, staticFile, useCurrentFrame, useVideoConfig } from 'remotion';
import { C, FONT, softShadow } from './theme';
import { E, fr, lerp } from './motion';
import { PAGE, XF } from './timeline';

export const useLayout = () => {
  const { width, height } = useVideoConfig();
  const vertical = height > width;
  return { W: width, H: height, vertical };
};

type Region = { x: number; y: number; w: number; h: number };

// 产品截图窗：从 2x 整页截图里裁一块，白卡 + 发丝线 + 暖色软阴影
export const Shot: React.FC<{ src: string; region?: Region; width: number; radius?: number; style?: React.CSSProperties; children?: React.ReactNode }> = ({
  src, region = { x: 0, y: 0, w: PAGE.w, h: PAGE.h }, width, radius = 18, style, children,
}) => {
  const k = width / region.w;
  return (
    <div style={{ position: 'relative', width, height: region.h * k, borderRadius: radius, overflow: 'hidden', background: C.card, boxShadow: softShadow, ...style }}>
      <Img src={staticFile(src)} style={{ position: 'absolute', left: -region.x * k, top: -region.y * k, width: PAGE.w * k, height: PAGE.h * k }} />
      {children && <div style={{ position: 'absolute', left: -region.x * k, top: -region.y * k, width: PAGE.w * k, height: PAGE.h * k }}>{children}</div>}
    </div>
  );
};

// blur-slide 字幕：逐小节（中文按标点、英文按词）y 0.38em→0 + blur→0 + opacity，同一条 ease-out；出场 10f 淡出。
// accent 是句中一段文字（中英都按字符位置标色，跨词也行）
export const Caption: React.FC<{ text: string; at: number; out?: number; size?: number; color?: string; serif?: boolean; style?: React.CSSProperties; accent?: string }> = ({
  text, at, out, size = 52, color = C.ink, serif = true, style, accent,
}) => {
  const frame = useCurrentFrame();
  const { vertical } = useLayout();
  const latin = !/[\u4e00-\u9fff]/.test(text);
  const parts = latin ? text.split(/(?<= )/) : text.split(/(?<=[，。、；：？！])/);
  const a0 = accent ? text.indexOf(accent) : -1;
  const a1 = a0 >= 0 ? a0 + accent!.length : -1;
  const gone = out === undefined ? 1 : 1 - fr(frame, out, 10, E.inOutQuad);
  let pos = 0;
  return (
    <div style={{ fontFamily: FONT.serif, fontWeight: serif ? 600 : 400, fontSize: size, lineHeight: latin ? 1.3 : 1.45, color, letterSpacing: latin ? '-0.012em' : '0.01em', textAlign: 'center', textWrapStyle: 'balance', opacity: gone, ...(vertical ? { paddingLeft: 40, paddingRight: 40 } : {}), ...style }}>
      {parts.map((p, i) => {
        const start = pos;
        pos += p.length;
        const t = fr(frame, at + i * (latin ? 3 : 6), 16, E.outCubic);
        const s = Math.max(0, a0 - start), e = Math.min(p.length, a1 - start);
        const body = a0 >= 0 && e > s ? [p.slice(0, s), <span key="a" style={{ color: C.accent }}>{p.slice(s, e)}</span>, p.slice(e)] : p;
        return (
          <span key={i} style={{ display: 'inline-block', whiteSpace: 'pre', opacity: t, transform: `translateY(${(1 - t) * 0.38}em)`, filter: `blur(${(1 - t) * 6}px)` }}>{body}</span>
        );
      })}
    </div>
  );
};

export const Pill: React.FC<{ children: React.ReactNode; style?: React.CSSProperties; dot?: boolean }> = ({ children, style, dot }) => (
  <div style={{ display: 'inline-flex', alignItems: 'center', gap: 12, padding: '14px 26px', borderRadius: 999, background: C.card, border: `1px solid ${C.line}`,
    boxShadow: '0 10px 30px -16px rgba(20,30,60,0.3)', fontFamily: FONT.sans, fontWeight: 500, fontSize: 30, color: C.ink, whiteSpace: 'nowrap', ...style }}>
    {dot && <span style={{ width: 10, height: 10, borderRadius: 5, background: C.accent }} />}
    {children}
  </div>
);

// 线性图标（24 视框，描边），不用任何第三方标志
export const ICONS: Record<string, React.ReactNode> = {
  meeting: (<><rect x="3" y="6.5" width="12.5" height="11" rx="2.4" /><path d="M15.5 10.5 21 7.5v9l-5.5-3" /></>),
  group: (<><path d="M4 6.5h11a2 2 0 0 1 2 2v5.5a2 2 0 0 1-2 2H9l-3.5 3v-3H4a2 2 0 0 1-2-2V8.5a2 2 0 0 1 2-2Z" /><path d="M19 9.5h1a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-1v2.5L16 18.5h-3" /></>),
  chat: (<><path d="M12 4c4.97 0 9 3.13 9 7s-4.03 7-9 7c-1.1 0-2.15-.15-3.12-.43L4 19.5l1.4-3.6C3.9 14.6 3 12.9 3 11c0-3.87 4.03-7 9-7Z" /><path d="M8.5 11h.01M12 11h.01M15.5 11h.01" /></>),
  mail: (<><rect x="3" y="5.5" width="18" height="13" rx="2.4" /><path d="m3.5 7 8.5 6 8.5-6" /></>),
  check: <path d="m5 12.5 4.2 4.2L19 7" />,
  briefcase: (<><rect x="3" y="7.5" width="18" height="12" rx="2.4" /><path d="M9 7.5V6a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v1.5M3 12.5h18" /></>),
  bell: (<><path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 2h-15Z" /><path d="M10 20.5a2 2 0 0 0 4 0" /></>),
  hash: <path d="M9.5 4 8 20M16 4l-1.5 16M4.5 9h15M4 15h15" />,
  send: (<><path d="M21 3.5 3 10.5l7 2.5 2.5 7Z" /><path d="m10 13 5-5" /></>),
  ticket: (<><rect x="4" y="4" width="16" height="16" rx="3" /><path d="m8.5 12.2 2.4 2.4 4.6-5" /></>),
};

export const Icon: React.FC<{ name: string; size?: number; color?: string; stroke?: number }> = ({ name, size = 28, color = C.ink2, stroke = 1.6 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke={color} strokeWidth={stroke} strokeLinecap="round" strokeLinejoin="round">{ICONS[name]}</svg>
);

// 场景整体淡入淡出（转场：同一底色上内容交棒，不做花哨切换）
export const useSceneFade = (duration: number, inLen = 14, outLen = XF) => {
  const frame = useCurrentFrame();
  return Math.min(fr(frame, 0, inLen, E.inOutQuad), 1 - fr(frame, duration + XF - outLen, outLen, E.inOutQuad));
};

export const mix = (t: number, a: number, b: number) => lerp(t, a, b);
