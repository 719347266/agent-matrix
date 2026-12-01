// 时间表：全片唯一事实源（30fps）。字幕、音乐结构都从这里对齐；改时长只改这里。
export const FPS = 30;

export const SHOTS = {
  opening: { from: 0, duration: 180 }, // 痛点一句话：事情散在各处
  scatter: { from: 168, duration: 252 }, // 四处来的话，漏掉一件（和开场字卡的淡出叠 12f，不留空画面）
  collect: { from: 420, duration: 360 }, // 收：四路汇进超级清单
  organize: { from: 780, duration: 300 }, // 理：按项目、按人
  background: { from: 1080, duration: 330 }, // 做①：固定套路后台做完
  handoff: { from: 1410, duration: 360 }, // 做②：先做几步，交到原对话
  memory: { from: 1770, duration: 270 }, // 学：记得你的做法
  local: { from: 2040, duration: 210 }, // 本机：Mac 和 Windows
  brand: { from: 2250, duration: 270 }, // 结尾：口号 + hyperlist.top
} as const;

export const TOTAL = SHOTS.brand.from + SHOTS.brand.duration; // 2520f = 84s

// 截图在页面里的坐标（CSS px，capture.mjs 采的 1600×1000 页面）
export const PAGE = { w: 1600, h: 1000 };
export const DETAIL = { x: 906, y: 0, w: 684, h: 1000 }; // 事项详情栏（只取边框以内，窗口边上不出现双灰边）

// 镜头交界叠化：前一镜多留 XF 帧、在这段里淡出，和后一镜的淡入重叠，交界处不出现空画面
export const XF = 8;   // 前一镜在下一镜开头 8 帧内淡出：交界没有空画面，重影也不超过几帧
