// 九个镜头。每镜头对应 DESIGN.md 分镜表一行；所用镜头卡在注释里写明（参数取自 video-shotcraft 的 demo 源码）。
import React from 'react';
import { AbsoluteFill, Img, staticFile, useCurrentFrame } from 'remotion';
import { C, FONT } from './theme';
import { E, clamp01, fr, lerp, seg } from './motion';
import { Caption, Icon, Pill, Shot, useLayout, useSceneFade } from './parts';
import { DETAIL, SHOTS, XF } from './timeline';
import layout from './layout.json';
import { COPY, useLang } from './copy';

const center = (W: number, H: number, w: number, h: number) => ({ left: (W - w) / 2, top: (H - h) / 2 });

// ---- 1 开场 · paper-title-card：逐词压印（scale 1.28→1 + blur 7→0）、一个强调词、强调色短下划线收束 ----------------
export const Opening: React.FC = () => {
  const f = useCurrentFrame();
  const { vertical } = useLayout();
  const lang = useLang();
  const OPEN_WORDS = COPY[lang].open;
  const d = SHOTS.opening.duration;
  const out = 1 - fr(f, d + XF - 14, 14, E.inOutQuad);   // 和下一镜叠化
  const underline = fr(f, 44, 22, E.outCubic);
  return (
    <AbsoluteFill style={{ justifyContent: 'center', alignItems: 'center', flexDirection: 'column', gap: vertical ? 64 : 56, opacity: out }}>
      <div style={{ fontFamily: FONT.serif, fontWeight: 600, fontSize: vertical ? (lang === 'en' ? 72 : 78) : 96, lineHeight: 1.25, letterSpacing: lang === 'en' ? '-0.02em' : '0.01em', color: C.ink, display: 'flex', flexWrap: 'wrap', justifyContent: 'center', columnGap: lang === 'en' ? '0.26em' : 0, maxWidth: vertical ? 1000 : 1500 }}>
        {OPEN_WORDS.map((w, i) => {
          const t = fr(f, 8 + i * (lang === 'en' ? 5 : 7), 14, E.press);
          return (
            <React.Fragment key={i}>
              <span style={{ display: 'inline-block', opacity: t, transform: `scale(${1.28 - 0.28 * t})`, filter: `blur(${(1 - t) * 7}px)`, color: w.accent ? C.accent : undefined }}>{w.t}</span>
              {w.br && <span style={{ flexBasis: '100%', height: 0 }} />}
            </React.Fragment>
          );
        })}
      </div>
      <div style={{ width: 200, height: 5, borderRadius: 3, background: C.accent, transform: `scaleX(${underline})` }} />
    </AbsoluteFill>
  );
};

// ---- 2 痛点 · element-body-moves（contact-shadow-lift）：话一句句落下，阴影随抬起变化；一张飘走 = 漏了 --------------
const SPOTS_H = [[-420, -250, -2.2], [410, -200, 1.8], [-400, 90, 1.4], [430, 140, -1.8]];
const SPOTS_V = [[-60, -620, -2], [60, -330, 1.8], [-50, -40, 1.4], [60, 250, -1.8]];
const LOST = 3;
export const Scatter: React.FC = () => {
  const f = useCurrentFrame();
  const { W, H, vertical } = useLayout();
  const fade = useSceneFade(SHOTS.scatter.duration);
  const lang = useLang();
  const MSGS = COPY[lang].msgs;
  const cw = vertical ? 820 : 700;
  return (
    <AbsoluteFill style={{ opacity: fade }}>
      {MSGS.map((m, i) => {
        const [dx, dy, rot] = (vertical ? SPOTS_V : SPOTS_H)[i];
        const t = fr(f, 4 + i * 16, 34, E.inOutSine);
        const lift = fr(f, 4 + i * 16 + 20, 30, E.inOutSine);
        const lost = i === LOST ? fr(f, 150, 56, E.inOutSine) : 0;
        return (
          <div key={i} style={{
            position: 'absolute', left: W / 2 + dx - cw / 2, top: H / 2 + dy - 80, width: cw, padding: '26px 32px', borderRadius: 18, background: C.card,
            border: `1px solid ${C.line}`, opacity: t * (1 - lost), filter: `saturate(${1 - lost})`,
            transform: `translate(${lost * 300}px, ${(1 - t) * 26 + lost * 70}px) rotate(${rot + lost * 7}deg)`,
            boxShadow: `0 ${8 + lift * 22}px ${18 + lift * 40}px -${12 + lift * 10}px rgba(20,30,60,${0.34 - lift * 0.1})`,
          }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, fontFamily: FONT.sans, fontSize: 32, color: C.ink3 }}><Icon name={m.icon} size={32} color={C.ink3} />{m.src}</div>
            <div style={{ fontFamily: FONT.serif, fontWeight: 500, fontSize: vertical ? 40 : 36, color: C.ink, marginTop: 12, lineHeight: 1.45 }}>{m.text}</div>
          </div>
        );
      })}
      <Caption text={COPY[lang].scatter[0]} accent={COPY[lang].scatter[1]} at={100} style={{ position: 'absolute', left: 0, right: 0, top: vertical ? 1560 : 920 }} size={vertical ? 62 : 58} />
    </AbsoluteFill>
  );
};

// ---- 3 收 · bezier-source-converge-merge：九路已接入的来源沿贝塞尔汇进超级清单（几何、错峰、三段缩小、擦除照卡片 demo）；
//      外圈淡淡列出「即将支持」的，不连线、不汇入，不画成已经接好的样子 ------------------------------------------------------
const XC = 332, YC = 140;
const SRC_ICONS = ['meeting', 'group', 'chat', 'briefcase', 'bell', 'mail', 'hash', 'send', 'ticket'];   // 会议 飞书 微信 企业微信 钉钉 邮箱 Slack Telegram Jira（通用线性图标，不用第三方标志）
const SRCS = SRC_ICONS.map((icon, i) => ({ y: 4 + i * 34, icon }));
const NODE = 30;   // 来源节点直径（视框单位）
// 直线段从节点左缘起，不从画外穿过左侧标签；f0 按这段长度重新标定（卡片已知坑：改直线段要同步改 f0）
const X0 = 74 - NODE / 2, LINE = 74 - X0;
const cubic = (y0: number, u: number) => {
  const v = 1 - u;
  return { x: v * v * v * 74 + 3 * v * v * u * 186 + 3 * v * u * u * 214 + u * u * u * XC, y: v * v * v * y0 + 3 * v * v * u * y0 + 3 * v * u * u * YC + u * u * u * YC };
};
const geom = (y0: number) => {
  const N = 800, cum = [0];
  let px = 74, py = y0, acc = 0;
  for (let k = 1; k <= N; k++) { const p = cubic(y0, k / N); acc += Math.hypot(p.x - px, p.y - py); cum.push(acc); px = p.x; py = p.y; }
  const len = LINE + acc;
  const at = (s: number) => {
    const sc = Math.max(0, Math.min(len, s));
    if (sc <= LINE) return { x: X0 + sc, y: y0 };
    const target = sc - LINE;
    let lo = 0, hi = N;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (cum[mid] < target) lo = mid + 1; else hi = mid; }
    const i = Math.max(1, lo), s0 = cum[i - 1], s1 = cum[i];
    return cubic(y0, (i - 1 + (s1 > s0 ? (target - s0) / (s1 - s0) : 0)) / N);
  };
  return { len, at, f0: LINE / len };
};
const GEOMS = SRCS.map((s) => geom(s.y));
const CONVERGE = 200; // 卡片 168f，放慢到 200f（平静节奏）
const LIST_V = { x: 0, y: 0, w: 760, h: 1000 };

const SoonPill: React.FC<{ name: string; op: number; size: number }> = ({ name, op, size }) => (
  <div style={{ opacity: op, fontFamily: FONT.sans, fontSize: size, fontWeight: 400, color: C.ink3, whiteSpace: 'nowrap', padding: '6px 18px', borderRadius: 999,
    border: `1px dashed ${C.line}`, background: 'rgba(255,255,255,0.45)' }}>{name}</div>
);

export const Collect: React.FC = () => {
  const f = useCurrentFrame();
  const { W, H, vertical } = useLayout();
  const lang = useLang();
  const c = COPY[lang];
  const t = clamp01(f / CONVERGE);
  const k = vertical ? 2.2 : 2.3;
  const conv = seg(t, 0.42, 0.76, E.inOutCubic);
  const erase = seg(t, 0.78, 0.9, E.outQuad);
  const pk = (seg(t, 0.1, 0.74) * 2) % 1;
  const pan = seg(t, 0.76, 0.93, E.inOutSine);
  const bp = seg(t, 0.16, 0.26, E.outCubic);
  const badge = lerp(bp, 0.7, 1) * (1 + seg(t, 0.7, 0.78, E.outBack) * 0.12 - seg(t, 0.78, 0.86, E.outQuad) * 0.12);
  const ripple = seg(t, 0.72, 0.86, E.outCubic);
  const gw = 440 * k, gh = 280 * k;
  const LABEL = vertical ? 32 : 34;
  const labelW = lang === 'en' ? (vertical ? 196 : 206) : (vertical ? 132 : 140);   // 最宽的来源标签：Feishu / Lark、企业微信
  const labelRight = X0 * k - 22;   // 标签右缘（组内坐标）
  const SOON_W = 300, SOON_GAP = 64;   // 横版：外圈「即将支持」一列，在来源标签左边
  const soonRight = labelRight - labelW - SOON_GAP;
  const contentLeft = vertical ? labelRight - labelW : soonRight - SOON_W;
  const gx0 = W / 2 - (contentLeft + (XC + 23) * k) / 2;   // 整组图形居中
  const gx = lerp(pan, gx0, W / 2 - XC * k), gy = vertical ? 400 : (H - gh) / 2 - 90;   // 平移结束时徽标落在画面中线
  // 外圈：比主体晚一点、淡一点出现，主体开始汇聚前就退场，不抢视线
  const soonIn = (i: number) => seg(t, 0.04 + i * 0.004, 0.14 + i * 0.004, E.inOutSine);
  const soonOut = 1 - seg(t, 0.47, 0.57, E.inOutQuad);   // 整列完整停留约 2 秒（0.17–0.47）
  const SOON_OP = 0.72;
  // 第二段：清单窗从汇聚点长出
  const win = fr(f, 178, 46, E.inOutSine);
  const drift = lerp(fr(f, 224, 136, E.inOutSine), 1, 1.04);   // 落定后极缓推近，画面不死
  const ww = vertical ? 960 : 1150;
  const region = vertical ? LIST_V : undefined;
  const wh = vertical ? ww * LIST_V.h / LIST_V.w : ww * 1000 / 1600;
  const wpos = { left: (W - ww) / 2, top: vertical ? 170 : 70 };
  const groupOut = 1 - fr(f, 172, 24, E.inOutQuad);
  return (
    <AbsoluteFill>
      <div style={{ position: 'absolute', left: gx, top: gy, width: gw, height: gh, opacity: groupOut }}>
        <svg width={gw} height={gh} viewBox="0 0 440 280" style={{ position: 'absolute', overflow: 'visible' }}>
          {SRCS.map((s, i) => {
            const { len } = GEOMS[i];
            const draw = seg(t, 0.04 + i * 0.02, 0.21 + i * 0.02, E.outQuad);
            const off = erase > 0 ? -erase * len : len * (1 - draw);
            return <path key={i} d={`M ${X0},${s.y} L 74,${s.y} C 186,${s.y} 214,${YC} ${XC},${YC}`} fill="none" stroke={C.ink3} strokeWidth={0.6}
              strokeLinecap="round" strokeDasharray={len} strokeDashoffset={off} opacity={draw * (1 - clamp01((erase - 0.85) / 0.15))} />;
          })}
        </svg>
        {SRCS.map((s, i) => {
          const { len, at, f0 } = GEOMS[i];
          const p = at(len * (f0 + (1 - f0) * conv));
          const size = (conv < 0.75 ? lerp(conv / 0.75, NODE, 12) : lerp((conv - 0.75) / 0.25, 12, 0)) * k;
          const appear = seg(t, i * 0.018, 0.08 + i * 0.018, E.outCubic);   // 第一个节点从第 0 帧出场，接住上一镜的淡出
          const ph = (pk + i * 0.11) % 1;
          const drawn = seg(t, 0.04 + i * 0.02, 0.21 + i * 0.02, E.outQuad);   // 包只走已经画出来的路
          const pkOp = seg(t, 0.1, 0.16) * (1 - seg(t, 0.7, 0.76)) * (1 - Math.abs(ph - 0.5) * 0.6) * drawn * (ph <= drawn ? 1 : 0);
          const q = at(len * (f0 + (1 - f0) * ph));
          const labelOp = appear * (1 - seg(t, 0.4, 0.5));
          return (
            <React.Fragment key={i}>
              {pkOp > 0.01 && <div style={{ position: 'absolute', left: q.x * k - 6, top: q.y * k - 6, width: 12, height: 12, borderRadius: 6, background: C.accent, opacity: pkOp }} />}
              <div style={{ position: 'absolute', left: p.x * k - size / 2, top: p.y * k - size / 2, width: Math.max(0.1, size), height: Math.max(0.1, size), borderRadius: '50%',
                background: 'linear-gradient(180deg,#fff,#F2F4F8)', border: `1px solid ${C.line}`, boxShadow: '0 8px 20px -10px rgba(20,30,60,0.35)', display: 'flex', alignItems: 'center', justifyContent: 'center',
                opacity: appear * (conv > 0.92 ? clamp01((1 - conv) / 0.08) : 1), transform: `scale(${lerp(appear, 0.9, 1)})` }}>
                <Icon name={s.icon} size={Math.max(0.1, size * 0.48)} color={C.ink2} stroke={1.5} />
              </div>
              <div style={{ position: 'absolute', left: labelRight - labelW, width: labelW, top: s.y * k - LABEL * 0.68, textAlign: 'right', fontFamily: FONT.sans, fontSize: LABEL, color: C.ink2,
                whiteSpace: 'nowrap', opacity: labelOp }}>{c.sources[i]}</div>
            </React.Fragment>
          );
        })}
        {!vertical && (
          <div style={{ position: 'absolute', left: soonRight - SOON_W, width: SOON_W, top: YC * k, transform: 'translateY(-50%)', display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 10 }}>
            <div style={{ fontFamily: FONT.sans, fontSize: 30, fontWeight: 500, letterSpacing: lang === 'en' ? '0.04em' : '0.16em', color: C.ink3, opacity: soonIn(0) * soonOut * SOON_OP, marginBottom: 2 }}>{c.soonTitle}</div>
            {c.soon.map((name, i) => <SoonPill key={name} name={name} size={30} op={soonIn(i) * soonOut * SOON_OP} />)}
          </div>
        )}
        <div style={{ position: 'absolute', left: XC * k - 46 * k / 2, top: YC * k - 46 * k / 2, width: 46 * k, height: 46 * k, borderRadius: '50%', border: `1.5px solid ${C.accent}`,
          transform: `scale(${lerp(ripple, 1, 2.1)})`, opacity: ripple > 0 && ripple < 1 ? (1 - ripple) * 0.55 : 0 }} />
        <div style={{ position: 'absolute', left: XC * k - 46 * k / 2, top: YC * k - 46 * k / 2, width: 46 * k, height: 46 * k, borderRadius: '50%', background: 'linear-gradient(180deg,#fff,#F2F4F8)',
          border: `1px solid ${C.line}`, boxShadow: '0 16px 36px -14px rgba(20,30,60,0.35)', display: 'flex', alignItems: 'center', justifyContent: 'center', opacity: bp, transform: `scale(${badge})` }}>
          <Img src={staticFile('icon.png')} style={{ width: 30 * k, height: 30 * k, borderRadius: 7 * k }} />
        </div>
      </div>
      {vertical && (
        <div style={{ position: 'absolute', left: 70, right: 70, top: gy + gh + 90, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 18, opacity: groupOut }}>
          <div style={{ fontFamily: FONT.sans, fontSize: 32, fontWeight: 500, letterSpacing: lang === 'en' ? '0.04em' : '0.16em', color: C.ink3, opacity: soonIn(0) * soonOut * SOON_OP }}>{c.soonTitle}</div>
          <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: 12 }}>
            {c.soon.map((name, i) => <SoonPill key={name} name={name} size={30} op={soonIn(i) * soonOut * SOON_OP} />)}
          </div>
        </div>
      )}
      <div style={{ position: 'absolute', ...wpos, opacity: win, transform: `translateY(${(1 - win) * 40}px) scale(${lerp(win, 0.94, 1) * drift})`, transformOrigin: '50% 30%' }}>
        <Shot src="shots/list.png" region={region} width={ww} />
      </div>
      <Caption text={c.collect[0]} accent={c.collect[1]} at={40} out={SHOTS.collect.duration - 12} size={vertical ? 62 : 58}
        style={{ position: 'absolute', left: 30, right: 30, top: vertical ? wpos.top + wh + 80 : 890 }} />
    </AbsoluteFill>
  );
};

// ---- 4 理 · draw-svg-trace：蓝色细线圈出「按项目 / 按联系人」，画面切到按联系人 -------------------------------------------
export const Organize: React.FC = () => {
  const f = useCurrentFrame();
  const { W, vertical } = useLayout();
  const lang = useLang();
  const d = SHOTS.organize.duration;
  const ww = vertical ? 960 : 1150;
  const region = vertical ? LIST_V : { x: 0, y: 0, w: 1600, h: 1000 };
  const kx = ww / region.w;
  const wh = region.h * kx;
  const top = vertical ? 170 : 70;
  const out = 1 - fr(f, d, XF, E.inOutQuad);
  const swap = fr(f, 100, 5, E.inOutQuad);   // 换视角：5f 短叠化，不出现两页重影
  const b = layout.list.perspectives as { x: number; y: number; w: number; h: number };
  const pad = 7;
  const rx = 12;
  const rw = b.w + pad * 2, rh = b.h + pad * 2;
  const per = 2 * (rw + rh - 4 * rx) + 2 * Math.PI * rx;
  const draw = fr(f, 18, 40, E.inOutCubic);
  const flash = fr(f, 58, 2) * (1 - fr(f, 60, 6));
  const traceOut = 1 - fr(f, 150, 20, E.inOutQuad);
  const drift = lerp(fr(f, 0, d - 16, E.inOutSine), 1.04, 1.08);   // 接着上一镜的推近
  return (
    <AbsoluteFill style={{ opacity: out }}>
      <div style={{ position: 'absolute', left: (W - ww) / 2, top, transform: `scale(${drift})`, transformOrigin: '50% 30%' }}>
        <Shot src="shots/list.png" region={region} width={ww}>
          <Img src={staticFile('shots/people.png')} style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', opacity: swap }} />
          <svg width={1600 * kx} height={1000 * kx} viewBox="0 0 1600 1000" style={{ position: 'absolute', inset: 0, overflow: 'visible', opacity: traceOut }}>
            <rect x={b.x - pad} y={b.y - pad} width={rw} height={rh} rx={rx} fill="none" stroke={flash > 0.5 ? C.ink : C.accent} strokeWidth={(3 + flash * 1.6) / Math.min(1, kx) * 0.9}
              strokeDasharray={per} strokeDashoffset={per * (1 - draw)} strokeLinecap="round" />
          </svg>
        </Shot>
      </div>
      <Caption text={COPY[lang].organize[0]} accent={COPY[lang].organize[1]} at={14} size={vertical ? 62 : 58} style={{ position: 'absolute', left: 0, right: 0, top: vertical ? top + wh + 110 : 890 }} />
    </AbsoluteFill>
  );
};

// ---- 5 做① · doc-park-left-pill-deal：交付停到一边，「做完的几类事」像发牌一样落下 ------------------------------------
const T0 = [0.26, 0.48, 0.7];
const DONE = { x: DETAIL.x, y: 9, w: DETAIL.w, h: 825 };   // 详情栏上半：标题、「AI 已完成，待你验收」、交付正文
export const Background: React.FC = () => {
  const f = useCurrentFrame();
  const { W, vertical } = useLayout();
  const lang = useLang();
  const DEALT = COPY[lang].dealt;
  const d = SHOTS.background.duration;
  const t = f / d;
  const fade = useSceneFade(d);
  const park = seg(t, 0.06, 0.24, E.inOutCubic);
  const ww = vertical ? 880 : 760;
  const x0 = (W - ww) / 2;
  const left = vertical ? x0 : lerp(park, x0, 200);
  const top = vertical ? lerp(park, 130, 100) : 70;
  const scale = lerp(park, 1, 0.92);
  const COL = 1120;   // 右栏左缘：药丸和字幕对齐
  return (
    <AbsoluteFill style={{ opacity: fade }}>
      <div style={{ position: 'absolute', left, top, transform: `scale(${scale})`, transformOrigin: vertical ? '50% 0%' : '0% 50%' }}>
        <Shot src="shots/done.png" region={DONE} width={ww} />
      </div>
      <div style={{ position: 'absolute', left: vertical ? 0 : COL, right: vertical ? 0 : undefined, top: vertical ? 1170 : 250, display: 'flex', flexDirection: 'column', alignItems: vertical ? 'center' : 'flex-start', gap: vertical ? 26 : 34 }}>
        {DEALT.map((p, i) => {
          const at = T0[i];
          const op = seg(t, at, at + 0.035, E.outQuad);
          const mv = seg(t, at, at + 0.062, (x) => E.outBack(x, 1.2));
          return (
            <div key={i} style={{ opacity: op, transform: `translateY(${(1 - mv) * 28}px) scale(${lerp(mv, 0.94, 1)})` }}>
              <Pill style={{ fontSize: vertical ? 42 : 40, padding: '20px 34px', gap: 16 }}><Icon name="check" size={36} color={C.accent} stroke={2.2} />{p}</Pill>
            </div>
          );
        })}
      </div>
      <Caption text={COPY[lang].background[0]} accent={COPY[lang].background[1]} at={70} size={vertical ? 60 : 58}
        style={{ position: 'absolute', left: vertical ? 60 : COL, right: vertical ? 60 : 80, top: vertical ? 1600 : 700, textAlign: vertical ? 'center' : 'left' }} />
    </AbsoluteFill>
  );
};

// ---- 6 做② · 推近交接卡 + marker-underline 点出「在 ChatGPT 中接着聊」 ------------------------------------------------
const HAND = { x: DETAIL.x, y: 18, w: DETAIL.w, h: 448 };   // 标题、进度、交接卡、方向选项；不含下面的对话（推近时不会拦腰截字）
export const Handoff: React.FC = () => {
  const f = useCurrentFrame();
  const { W, vertical } = useLayout();
  const lang = useLang();
  const d = SHOTS.handoff.duration;
  const fade = useSceneFade(d);
  const ww = vertical ? 960 : 860;
  const k = ww / HAND.w;
  const push = fr(f, 24, 110, E.inOutSine);
  const s = lerp(push, 1, 1.04);
  const btn = layout.handoff.chatBtn as { x: number; y: number; w: number; h: number };
  const ul = fr(f, 140, 10, E.outCubic);   // marker-underline：一笔 10f 画完
  const ux0 = btn.x - 2, ux1 = btn.x + btn.w + 4, uy = btn.y + btn.h + 6;
  const ulen = (ux1 - ux0) * 1.05;
  const left = vertical ? (W - ww) / 2 : 120;
  const top = vertical ? 300 : 190;
  const COL = 1040;
  const wh = HAND.h * k;
  return (
    <AbsoluteFill style={{ opacity: fade }}>
      <div style={{ position: 'absolute', left, top, width: ww, height: wh, borderRadius: 18, overflow: 'hidden', boxShadow: '0 40px 90px -40px rgba(20,30,60,0.28), 0 0 0 1px rgba(20,30,60,0.06)',
        transform: `scale(${s})`, transformOrigin: `${(1248 - HAND.x) * k}px 0px` }}>   {/* 整张卡片朝按钮推近：窗口里的内容不被裁 */}
        <div>
          <Shot src="shots/handoff.png" region={HAND} width={ww} radius={0} style={{ boxShadow: 'none' }}>
            <svg width={1600 * k} height={1000 * k} viewBox="0 0 1600 1000" style={{ position: 'absolute', left: 0, top: 0, overflow: 'visible' }}>
              {[0, 1].map((j) => (
                <path key={j} d={`M ${ux0} ${uy + 2 + j * 1.2} Q ${(ux0 + ux1) / 2} ${uy - 2.5 + j * 1.4} ${ux1} ${uy + j * 0.8}`} fill="none" stroke={C.accent}
                  strokeWidth={j ? 2.2 : 4} strokeOpacity={j ? 0.55 : 0.92} strokeLinecap="round" strokeDasharray={ulen} strokeDashoffset={ulen * (1 - ul)} />
              ))}
            </svg>
          </Shot>
        </div>
      </div>
      <div style={{ position: 'absolute', left: vertical ? 0 : COL, right: vertical ? 0 : undefined, top: vertical ? top + wh + 70 : 250, display: 'flex',
        flexDirection: vertical ? 'row' : 'column', justifyContent: 'center', alignItems: vertical ? 'center' : 'flex-start', gap: vertical ? 22 : 30 }}>
        {['ChatGPT', 'Claude', 'Cindy'].map((name, i) => {
          const t = fr(f, 176 + i * 12, 26, E.inOutSine);
          return (
            <div key={name} style={{ opacity: t, transform: `translateY(${(1 - t) * 20}px)` }}>
              <Pill style={{ fontSize: vertical ? 38 : 40, padding: vertical ? '16px 28px' : '20px 34px' }}><Icon name="chat" size={vertical ? 32 : 34} color={C.ink3} />{name}</Pill>
            </div>
          );
        })}
      </div>
      <Caption text={COPY[lang].handoff1} at={50} out={204} size={vertical ? 60 : 58}
        style={{ position: 'absolute', left: vertical ? 60 : COL, right: vertical ? 60 : 70, top: vertical ? top + wh + 220 : 690, textAlign: vertical ? 'center' : 'left' }} />
      <Caption text={COPY[lang].handoff2[0]} accent={COPY[lang].handoff2[1]} at={214} size={vertical ? 60 : 58}
        style={{ position: 'absolute', left: vertical ? 60 : COL, right: vertical ? 60 : 70, top: vertical ? top + wh + 220 : 690, textAlign: vertical ? 'center' : 'left' }} />
    </AbsoluteFill>
  );
};

// ---- 7 学 · title-demote-to-label：大标题站稳后降格成栏目名，记忆页在它下面长出来 --------------------------------------
const MEM = { x: 480, y: 16, w: 840, h: 606 };   // 记忆页：三类页签 + 经验库（展开一条「回复客户经验」）；截到经验库卡片下面，不带下面的「效果」
export const Memory: React.FC = () => {
  const f = useCurrentFrame();
  const { W, H, vertical } = useLayout();
  const lang = useLang();
  const d = SHOTS.memory.duration;
  const fade = useSceneFade(d, 1);
  const dem = fr(f, 62, 26, E.inOutCubic);   // 标题落定（≈22f）后站稳 40f 再降格
  const size = vertical ? (lang === 'en' ? 84 : 96) : 108;
  const ww = vertical ? 960 : 940;
  const wh = ww * MEM.h / MEM.w;
  const winLeft = (W - ww) / 2;
  const top = vertical ? 520 : 176;
  const label = { x: winLeft, y: vertical ? top - 90 : 100 };
  const cx = W / 2, cy = vertical ? H / 2 - 100 : H / 2 - 30;
  const scale = lerp(dem, 1, 0.42);
  const grow = fr(f, 74, 34, E.inOutSine);
  return (
    <AbsoluteFill style={{ opacity: fade }}>
      <div style={{ position: 'absolute', left: lerp(dem, cx, label.x), top: lerp(dem, cy, label.y), transform: `translate(${lerp(dem, -50, 0)}%, -50%) scale(${scale})`,
        transformOrigin: '0% 50%', whiteSpace: 'nowrap', width: 'max-content' }}>   {/* 一行到底，降格时不跳行 */}
        <Caption text={COPY[lang].memoryTitle[0]} accent={COPY[lang].memoryTitle[1]} at={3} size={size} style={{ paddingLeft: 0, paddingRight: 0 }} />
      </div>
      <div style={{ position: 'absolute', left: winLeft, top, opacity: grow, clipPath: `inset(0 0 ${(1 - grow) * 100}% 0 round 18px)`, transform: `translateY(${(1 - grow) * 24}px)` }}>
        <Shot src="shots/memory-ways.png" region={MEM} width={ww} />
      </div>
      <Caption text={COPY[lang].memory[0]} accent={COPY[lang].memory[1]} at={140} size={vertical ? 60 : 58} style={{ position: 'absolute', left: 0, right: 0, top: top + wh + (vertical ? 100 : 40) }} />
    </AbsoluteFill>
  );
};

// ---- 8 本机 · 线描一台电脑（描边生长），小清住在里面；Mac / Windows -------------------------------------------------
export const Local: React.FC = () => {
  const f = useCurrentFrame();
  const { W, H, vertical } = useLayout();
  const lang = useLang();
  const d = SHOTS.local.duration;
  const fade = useSceneFade(d, 6);
  const draw = fr(f, 0, 40, E.outCubic);   // 从第 0 帧就开始描、先快后慢，接住上一镜的淡出
  const lw = vertical ? 760 : 640, lh = lw * 0.62;
  const x0 = (W - lw) / 2, y0 = vertical ? 520 : 150;
  const per = 4000;
  const xq = fr(f, 44, 30, E.inOutSine);
  const pills = (i: number) => fr(f, 108 + i * 12, 26, E.inOutSine);
  return (
    <AbsoluteFill style={{ opacity: fade }}>
      <svg width={W} height={H} style={{ position: 'absolute', inset: 0 }}>
        <rect x={x0} y={y0} width={lw} height={lh} rx={22} fill="none" stroke={C.ink} strokeWidth={3} strokeDasharray={per} strokeDashoffset={per * (1 - draw)} />
        <path d={`M ${x0 - 70} ${y0 + lh + 30} L ${x0 + lw + 70} ${y0 + lh + 30} Q ${x0 + lw + 70} ${y0 + lh + 56} ${x0 + lw + 40} ${y0 + lh + 56} L ${x0 - 40} ${y0 + lh + 56} Q ${x0 - 70} ${y0 + lh + 56} ${x0 - 70} ${y0 + lh + 30} Z`}
          fill="none" stroke={C.ink} strokeWidth={3} strokeDasharray={per} strokeDashoffset={per * (1 - fr(f, 22, 36, E.inOutCubic))} />
      </svg>
      <Img src={staticFile('xiaoqing/idle.svg')} style={{ position: 'absolute', width: 200, height: 200, left: W / 2 - 100, top: y0 + lh / 2 - 100, opacity: xq,
        transform: `translateY(${Math.sin(f / 22) * 5}px) scale(${lerp(xq, 0.92, 1)})` }} />
      <div style={{ position: 'absolute', top: y0 + lh + 110, left: 0, right: 0, display: 'flex', justifyContent: 'center', gap: 24 }}>
        {['Mac', 'Windows'].map((n, i) => (
          <div key={n} style={{ opacity: pills(i), transform: `translateY(${(1 - pills(i)) * 18}px)` }}><Pill style={{ fontSize: 34, padding: '16px 34px' }}>{n}</Pill></div>
        ))}
      </div>
      <div style={{ position: 'absolute', left: vertical ? 30 : 0, right: vertical ? 30 : 0, top: vertical ? 1330 : 812, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: vertical ? 14 : 6 }}>
        <Caption text={COPY[lang].local1[0]} accent={COPY[lang].local1[1]} at={40} size={vertical ? 60 : 58} />
        <Caption text={COPY[lang].local2} at={118} size={vertical ? 60 : 58} />
      </div>
    </AbsoluteFill>
  );
};

// ---- 9 结尾 · brand-ink-open：细线十字准星 → 字标逐字压印 → 口号打字 → hold 到片尾 ------------------------------------
export const Brand: React.FC = () => {
  const f = useCurrentFrame();
  const { W, H, vertical } = useLayout();
  const lang = useLang();
  const { slogan: SLOGAN, sloganAccentFrom: CUT, wordmark, kicker } = COPY[lang];
  const fadeIn = fr(f, 0, 6, E.inOutQuad);
  const cx = W / 2, cy = H / 2 - (vertical ? 120 : 60);
  const vline = fr(f, 0, 9, E.outCubic), hline = fr(f, 8, 10, E.outCubic), cross = 1 - fr(f, 24, 10, E.inOutQuad);
  const xq = fr(f, 2, 26, E.inOutSine);
  const typed = Math.floor(clamp01((f - 52) / (SLOGAN.length * (lang === 'en' ? 0.9 : 1.8))) * SLOGAN.length);
  const url = fr(f, 96, 24, E.inOutSine);
  const markSize = vertical ? 132 : 120;
  const cursor = <span style={{ display: 'inline-block', width: 0, color: C.accent, opacity: f > 50 && Math.floor(f / 8) % 2 === 0 ? 1 : 0 }}>|</span>;
  const seg = (a: number, b: number, color: string) => {
    const t = Math.min(Math.max(typed, a), b);
    return (<>
      <span style={{ color }}>{SLOGAN.slice(a, t)}</span>
      {typed >= a && typed < b && cursor}
      <span style={{ color: 'transparent' }}>{SLOGAN.slice(t, b)}</span>
    </>);
  };
  return (
    <AbsoluteFill style={{ opacity: fadeIn }}>
      <svg width={W} height={H} style={{ position: 'absolute', inset: 0, opacity: cross }}>
        <line x1={cx} y1={cy - 220 * vline} x2={cx} y2={cy + 220 * vline} stroke={C.accent} strokeWidth={2} />
        <line x1={cx - 360 * hline} y1={cy} x2={cx + 360 * hline} y2={cy} stroke={C.accent} strokeWidth={2} />
      </svg>
      <div style={{ position: 'absolute', left: 0, right: 0, top: cy - (vertical ? 330 : 300), display: 'flex', justifyContent: 'center', opacity: xq, transform: `translateY(${(1 - xq) * 16}px)` }}>
        <Img src={staticFile('xiaoqing/hello.svg')} style={{ width: vertical ? 220 : 190, height: vertical ? 220 : 190, transform: `translateY(${Math.sin(f / 24) * 4}px)` }} />
      </div>
      <div style={{ position: 'absolute', left: 0, right: 0, top: cy - markSize * 0.62, display: 'flex', justifyContent: 'center', fontFamily: FONT.serif, fontWeight: 700, fontSize: markSize, color: C.ink, letterSpacing: lang === 'en' ? '-0.02em' : '0.06em', whiteSpace: 'pre' }}>
        {wordmark.split('').map((ch, i) => {
          const t = fr(f, 6 + i * 3, 12, E.outCubic);
          return <span key={i} style={{ display: 'inline-block', opacity: t, transform: `scale(${lerp(t, 1.6, 1)})`, transformOrigin: '50% 100%', filter: `blur(${(1 - t) * 6}px)` }}>{ch}</span>;
        })}
      </div>
      <div style={{ position: 'absolute', left: 0, right: 0, top: cy + markSize * 0.62 + 30, textAlign: 'center', fontFamily: FONT.sans, fontWeight: 500, fontSize: vertical ? 36 : 34, letterSpacing: '0.32em', color: C.ink2,
        opacity: fr(f, 30, 20, E.inOutSine) }}>{kicker}</div>
      <div style={{ position: 'absolute', left: 0, right: 0, top: cy + markSize * 0.62 + (vertical ? 140 : 124), display: 'flex', flexDirection: 'column', alignItems: 'center', gap: vertical ? 44 : 36 }}>
        <div style={{ textAlign: 'center', fontFamily: FONT.serif, fontWeight: 600, fontSize: vertical ? (lang === 'en' ? 56 : 60) : 58, lineHeight: 1.25, color: C.ink, padding: '0 60px', letterSpacing: lang === 'en' ? '-0.012em' : 0 }}>
          {/* 和官网标题一样：强调句整段用品牌蓝；没打出的字透明占位，排版从第一帧就固定 */}
          {seg(0, CUT, C.ink)}
          {vertical && lang === 'en' && <br />}
          {seg(CUT, SLOGAN.length, C.accent)}
        </div>
        <div style={{ fontFamily: FONT.sans, fontSize: vertical ? 44 : 42, color: C.ink2, letterSpacing: '0.04em', opacity: url, transform: `translateY(${(1 - url) * 10}px)` }}>hyperlist.top</div>
      </div>
    </AbsoluteFill>
  );
};
