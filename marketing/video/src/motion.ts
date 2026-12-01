// 动效原语：复制自 video-shotcraft demos/_fixtures/Motion.tsx（缓动表、分段进度、插值），纯函数、确定性。
export const E = {
  linear: (t: number) => t,
  outQuad: (t: number) => t * (2 - t),
  inOutQuad: (t: number) => (t < 0.5 ? 2 * t * t : -1 + (4 - 2 * t) * t),
  outCubic: (t: number) => 1 - Math.pow(1 - t, 3),
  inOutCubic: (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2),
  inOutSine: (t: number) => -(Math.cos(Math.PI * t) - 1) / 2,
  outBack: (t: number, s = 1.70158) => 1 + (s + 1) * Math.pow(t - 1, 3) + s * Math.pow(t - 1, 2),
  // paper-title-card 的压印缓动 bezier(0.2,0.75,0.3,1) 的近似
  press: (t: number) => 1 - Math.pow(1 - t, 3.2),
};

export const lerp = (t: number, a: number, b: number) => a + (b - a) * t;
export const clamp01 = (v: number) => (v < 0 ? 0 : v > 1 ? 1 : v);

// 帧区间进度：frame 在 [f0, f0+len] 内归一化后过 ease
export const fr = (frame: number, f0: number, len: number, ease: (x: number) => number = E.inOutSine) =>
  ease(clamp01((frame - f0) / len));

// 归一化进度区间（镜头卡参数按 t∈[0,1] 标定时用）
export const seg = (t: number, t0: number, t1: number, ease: (x: number) => number = E.linear) =>
  ease(clamp01((t - t0) / (t1 - t0)));
