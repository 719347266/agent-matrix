// 采集产品画面（video-shotcraft capture-template 的改写版）。
// 只连隔离的演示实例：scripts/demo/serve.py 起在 127.0.0.1:47991，数据全是 scripts/demo/seed.py 造的虚构内容。
// 产出：public/shots/<name>.png（2x）+ src/layout.json（元素在截图里的 CSS px 坐标）。
import puppeteer from 'puppeteer';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const BASE = process.env.DEMO_BASE || 'http://127.0.0.1:47991/';
if (!/^http:\/\/127\.0\.0\.1:47991\//.test(BASE)) throw new Error('只截隔离的演示实例');
const OUT = path.join(HERE, '../public/shots');
const LAYOUT = path.join(HERE, '../src/layout.json');
const VIEW = { width: 1600, height: 1000, deviceScaleFactor: 2 };

const settle = (page, ms = 900) => page.evaluate(async (ms) => { await document.fonts.ready; await new Promise(r => setTimeout(r, ms)); }, ms);
const box = (page, sel) => page.evaluate((sel) => {
  const el = document.querySelector(sel); if (!el) return null;
  const r = el.getBoundingClientRect(); return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) };
}, sel);
const findText = (page, sel, text) => page.evaluate((sel, text) => {
  const el = [...document.querySelectorAll(sel)].find(e => e.textContent.includes(text)); if (!el) return null;
  const r = el.getBoundingClientRect(); return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) };
}, sel, text);

// 每个画面：怎么到达（在页面里调产品自己的函数），截哪些元素的坐标
const SHOTS = [
  { name: 'list', go: () => {}, measure: () => ({ perspectives: '.side-perspectives' }) },
  { name: 'client', go: () => { window.openClient?.('王岚'); } },
  { name: 'people', go: () => { window.pickPerspective?.('people'); } },
  { name: 'done', go: () => { window.openItem?.(12); }, measure: () => ({ draft: ['.xc-row', '王岚您好'] }) },
  { name: 'handoff', go: () => { window.openItem?.(15); }, measure: () => ({ chatBtn: ['button', '在 ChatGPT 中接着聊'], handCard: ['button', '在 ChatGPT 中接着聊', 2] }) },
  { name: 'memory', go: () => { S.memTab = 'about'; go('mem'); } },
  { name: 'memory-ways', go: () => {   // 展开「回复客户经验」：看得到一条具体的做法
    S.memTab = 'lib'; go('mem');
    setTimeout(() => document.querySelectorAll('details').forEach((d) => { if (d.querySelector('summary')?.textContent.includes('回复客户经验')) d.open = true; }), 300);
  } },
];

const browser = await puppeteer.launch({ headless: 'new', args: ['--lang=zh-CN', '--font-render-hinting=none'] });
const layout = {};
try {
  fs.mkdirSync(OUT, { recursive: true });
  for (const shot of SHOTS) {
    if (process.argv[2] && process.argv[2] !== shot.name) continue;
    const page = await browser.newPage();
    await page.setViewport(VIEW);
    await page.emulateMediaFeatures([{ name: 'prefers-color-scheme', value: 'light' }, { name: 'prefers-reduced-motion', value: 'reduce' }]);
    await page.goto(BASE, { waitUntil: 'networkidle0' });
    await settle(page, 1500);
    // 演示实例没有接 AI 引擎和后台常驻进程：按「已配好、在运行」的样子出画面（数据仍全是虚构的）
    await page.addStyleTag({ content: '.sum.bad,.health.red{display:none!important}' });
    await page.evaluate(() => {
      S.news = false; S.ob = null;   // 版本说明、引导不进画面
      if (window.D) { D.system = { ...(D.system || {}), listener: '运行中' }; D.settings = { ...(D.settings || {}), run: { state: { on: true, text: '运行中' } } }; }
      render();
    });
    await settle(page, 400);
    await page.evaluate(`(${shot.go.toString()})()`);
    await settle(page, 1800);
    await page.screenshot({ path: path.join(OUT, `${shot.name}.png`) });
    layout[shot.name] = { w: VIEW.width, h: VIEW.height };
    for (const [k, spec] of Object.entries(shot.measure ? shot.measure() : {})) {
      layout[shot.name][k] = await page.evaluate((spec) => {
        const [sel, text, up] = Array.isArray(spec) ? spec : [spec, '', 0];
        let el = [...document.querySelectorAll(sel)].find(e => !text || e.textContent.includes(text));
        for (let i = 0; el && i < (up || 0); i++) el = el.parentElement;
        if (!el) return null;
        const r = el.getBoundingClientRect(); return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) };
      }, spec);
    }
    await page.close();
    console.log('captured', shot.name);
  }
} finally {
  await browser.close();
}
const old = fs.existsSync(LAYOUT) ? JSON.parse(fs.readFileSync(LAYOUT, 'utf8')) : {};
fs.writeFileSync(LAYOUT, JSON.stringify({ ...old, ...layout }, null, 1));
export { findText };
