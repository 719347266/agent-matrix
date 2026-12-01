import React from 'react';
import { AbsoluteFill, Audio, Composition, Img, Sequence, staticFile, useVideoConfig } from 'remotion';
import { C, FONT, paperBg } from './theme';
import { FPS, SHOTS, TOTAL, XF } from './timeline';
import { Background, Brand, Collect, Handoff, Local, Memory, Opening, Organize, Scatter } from './scenes';
import { Shot } from './parts';
import { COPY, Lang, LangContext } from './copy';

const ORDER: [keyof typeof SHOTS, React.FC][] = [
  ['opening', Opening], ['scatter', Scatter], ['collect', Collect], ['organize', Organize], ['background', Background],
  ['handoff', Handoff], ['memory', Memory], ['local', Local], ['brand', Brand],
];

// 这些镜头在下一镜开头多留 XF 帧淡出（收集和理共用同一个窗口，直接接续；结尾到片尾）
const OVERLAP = new Set<keyof typeof SHOTS>(['opening', 'scatter', 'organize', 'background', 'handoff', 'memory', 'local']);

type Props = { bgm: boolean; lang: Lang };

export const Promo: React.FC<Props> = ({ bgm, lang }) => {
  const { width, height } = useVideoConfig();
  return (
    <LangContext.Provider value={lang}>
      <AbsoluteFill style={paperBg(width, height)}>
        {ORDER.map(([key, Scene]) => (
          <Sequence key={key} from={SHOTS[key].from} durationInFrames={SHOTS[key].duration + (OVERLAP.has(key) ? XF : 0)} name={key}>
            <Scene />
          </Sequence>
        ))}
        {bgm && <Audio src={staticFile('music.wav')} volume={0.9} />}
      </AbsoluteFill>
    </LangContext.Provider>
  );
};

const COVER_V_H = 796;   // 竖版封面里的清单截到「确认官网首屏文案」这一行下面的分隔线

// 封面：小清 + 字标 + 口号 + 网址，旁边是一张产品画面（虚构演示数据）
export const Cover: React.FC<{ lang: Lang }> = ({ lang }) => {
  const { width, height } = useVideoConfig();
  const vertical = height > width;
  const c = COPY[lang];
  const en = lang === 'en';
  return (
    <AbsoluteFill style={{ ...paperBg(width, height), fontFamily: FONT.serif }}>
      <div style={{ position: 'absolute', left: vertical ? 60 : 150, right: vertical ? 60 : undefined, top: vertical ? 170 : 250, textAlign: vertical ? 'center' : 'left', maxWidth: vertical ? undefined : 720 }}>
        <Img src={staticFile('xiaoqing/hello.svg')} style={{ width: 150, height: 150, marginLeft: vertical ? 0 : -16 }} />
        <div style={{ fontSize: en ? 112 : 118, fontWeight: 700, color: C.ink, letterSpacing: en ? '-0.02em' : '0.05em', marginTop: 10 }}>{c.wordmark}</div>
        <div style={{ fontFamily: FONT.sans, fontSize: 30, fontWeight: 500, letterSpacing: '0.32em', color: C.ink2, marginTop: 8 }}>{c.kicker}</div>
        <div style={{ fontSize: en ? 46 : 50, fontWeight: 600, color: C.ink, marginTop: 54, lineHeight: en ? 1.3 : 1.5, letterSpacing: en ? '-0.012em' : 0 }}>
          {c.coverSlogan[0]}<br /><span style={{ color: C.accent }}>{c.coverSlogan[1]}</span>
        </div>
        <div style={{ width: 120, height: 5, borderRadius: 3, background: C.accent, margin: vertical ? '40px auto 0' : '40px 0 0' }} />
        <div style={{ fontFamily: FONT.sans, fontSize: 32, color: C.ink2, marginTop: 30 }}>hyperlist.top</div>
      </div>
      <div style={{ position: 'absolute', left: vertical ? 90 : 860, top: vertical ? 1130 : 230, transform: vertical ? undefined : 'rotate(-1.5deg)' }}>
        <Shot src="shots/list.png" width={vertical ? 900 : 980} region={vertical ? { x: 0, y: 0, w: 1000, h: COVER_V_H } : undefined} />
      </div>
    </AbsoluteFill>
  );
};

export const Root: React.FC = () => (
  <>
    {(['zh', 'en'] as Lang[]).map((lang) => {
      const sfx = lang === 'en' ? 'EN' : '';
      return (
        <React.Fragment key={lang}>
          <Composition id={`Promo${sfx}`} component={Promo} durationInFrames={TOTAL} fps={FPS} width={1920} height={1080} defaultProps={{ bgm: true, lang }} />
          <Composition id={`PromoVertical${sfx}`} component={Promo} durationInFrames={TOTAL} fps={FPS} width={1080} height={1920} defaultProps={{ bgm: true, lang }} />
          <Composition id={`Cover${sfx}`} component={Cover} durationInFrames={1} fps={FPS} width={1920} height={1080} defaultProps={{ lang }} />
          <Composition id={`CoverVertical${sfx}`} component={Cover} durationInFrames={1} fps={FPS} width={1080} height={1920} defaultProps={{ lang }} />
        </React.Fragment>
      );
    })}
  </>
);
