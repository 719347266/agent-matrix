// 设计 tokens（见 DESIGN.md）：产品自己的蓝（app/ui/app.css 的 --brand，App 图标渐变）为主色，配中性浅底；
// 字体与产品界面一致（app.css 的 --font：系统无衬线，SF Pro + 苹方）。官网同步用这一套。
const STACK = '-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "PingFang SC", "Helvetica Neue", "Microsoft YaHei", sans-serif';

export const FONT = {
  serif: STACK, // 标题、字幕：同一字族，靠字重区分（不用衬线）
  sans: STACK,
};

export const C = {
  paper: '#F6F7F9', // 中性浅底（与蓝协调，不偏暖）
  paper2: '#EEF1F5',
  card: '#FFFFFF',
  line: '#E3E5EA',
  ink: '#16161A', // app.css --ink
  ink2: '#5C5B63', // --ink2
  ink3: '#8D8C94', // --ink3
  accent: '#1676FF', // --brand（唯一强调色）
  accentDeep: '#0B50DE', // App 图标渐变深端
  accentLight: '#3CA6FF', // App 图标渐变浅端
  accentSoft: '#E8F1FF', // --brand-soft 落在白底上的实色
};

// 动效性格：平静关怀预设（主时长 ~42f、对称 ease-in-out、不过冲），见 DESIGN.md「动效 tokens」
export const MOTION = { main: 42, hold: 30 };

// 中性浅底：中心一点提亮，右上角极淡的品牌蓝（克制，不发光）
export const paperBg = (w: number, h: number) => ({
  backgroundColor: C.paper,
  backgroundImage: `radial-gradient(${Math.round(w * 0.6)}px ${Math.round(h * 0.7)}px at 50% 42%, rgba(255,255,255,0.9), rgba(255,255,255,0) 70%), radial-gradient(${Math.round(w * 0.5)}px ${Math.round(h * 0.5)}px at 88% 8%, rgba(22,118,255,0.06), rgba(22,118,255,0) 70%)`,
});

export const softShadow = '0 40px 90px -40px rgba(20,30,60,0.22), 0 8px 24px -12px rgba(20,30,60,0.12), 0 0 0 1px rgba(20,30,60,0.06)';
