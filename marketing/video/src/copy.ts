// 全片文案：中文版与英文版。英文按自然的英文写，不逐句直译；产品名用 Hyper List。
import React from 'react';

export type Lang = 'zh' | 'en';
export const LangContext = React.createContext<Lang>('zh');
export const useLang = () => React.useContext(LangContext);

type Word = { t: string; accent?: boolean; br?: boolean };
type Msg = { icon: string; src: string; text: string };

export const COPY: Record<Lang, {
  open: Word[];
  msgs: Msg[];
  scatter: [string, string];
  sources: string[];        // 已经能用的 9 个渠道（顺序和 SRCS 的图标一一对应）
  soonTitle: string;
  soon: string[];           // 即将支持：只淡淡地列出来，不连线
  collect: [string, string];
  organize: [string, string];
  dealt: [string, string, string];
  background: [string, string];
  handoff1: string;
  handoff2: [string, string];
  memoryTitle: [string, string];
  memory: [string, string];
  local1: [string, string];
  local2: string;
  wordmark: string;
  kicker: string;
  slogan: string;
  sloganAccentFrom: number;
  coverSlogan: [string, string];
}> = {
  zh: {
    open: [{ t: '每天的事，', br: true }, { t: '散', accent: true }, { t: '在会议、' }, { t: '群聊' }, { t: '和邮件里。' }],
    msgs: [
      { icon: 'meeting', src: '会议 · 青柠周会', text: '周五前，把 2.3 的验收清单给我。' },
      { icon: 'group', src: '飞书群 · 青柠产品群', text: '@林夏 会员页文案你跟一下。' },
      { icon: 'chat', src: '微信 · 王岚', text: '报价单周五前能发我吗？' },
      { icon: 'mail', src: '邮件 · 王岚', text: '门店数和结算周期，想再确认一下。' },
    ],
    scatter: ['答应过的事，一忙就漏了。', '漏'],
    sources: ['会议', '飞书', '微信', '企业微信', '钉钉', '邮箱', 'Slack', 'Telegram', 'Jira'],
    soonTitle: '即将支持',
    soon: ['Google Workspace', 'Microsoft 365', 'Notion', 'Obsidian', 'Salesforce', 'HubSpot', 'Zoho CRM', '腾讯会议', '语雀'],
    collect: ['超级清单把它们自动收进待办。', '自动收进待办'],
    organize: ['按项目、按人，一眼理清。', '理清'],
    dealt: ['回复草稿', '会议纪要', '运营周报'],
    background: ['固定套路的事，AI 在后台做完，等你验收。', '后台做完'],
    handoff1: '要你拿主意的，AI 先做几步，',
    handoff2: ['再交到你的 ChatGPT、Claude 或 Cindy 原对话里，接着聊。', '原对话'],
    memoryTitle: ['它记得你的做法。', '你的做法'],
    memory: ['你纠正过一次，下次就照着办。', '照着办'],
    local1: ['数据在你自己的电脑上，', '你自己的电脑上'],
    local2: 'Mac 和 Windows 都能用。',
    wordmark: '超级清单',
    kicker: 'HYPER LIST',
    slogan: '真正的AI待办，自动收，直接办。',
    sloganAccentFrom: 8,
    coverSlogan: ['真正的AI待办，', '自动收，直接办。'],
  },
  en: {
    open: [{ t: 'Work' }, { t: 'shows' }, { t: 'up' }, { t: 'everywhere:', accent: true, br: true }, { t: 'meetings,' }, { t: 'group' }, { t: 'chats,' }, { t: 'email.' }],
    msgs: [
      { icon: 'meeting', src: 'Meeting · Weekly sync', text: 'Send me the 2.3 test checklist by Friday.' },
      { icon: 'group', src: 'Feishu · Product team', text: '@Lin, can you take the membership page\u00a0copy?' },
      { icon: 'chat', src: 'WeChat · Wang Lan', text: 'Could I have the quote by Friday?' },
      { icon: 'mail', src: 'Email · Wang Lan', text: 'One more question about store count and\u00a0billing.' },
    ],
    scatter: ['The things you agreed\u00a0to are the first to slip.', 'slip'],
    sources: ['Meetings', 'Feishu / Lark', 'WeChat', 'WeCom', 'DingTalk', 'Email', 'Slack', 'Telegram', 'Jira'],
    soonTitle: 'Coming soon',
    soon: ['Google Workspace', 'Microsoft 365', 'Notion', 'Obsidian', 'Salesforce', 'HubSpot', 'Zoho CRM', 'Tencent Meeting', 'Yuque'],
    collect: ['Hyper List gathers them into one to-do list, on its own.', 'on its own'],
    organize: ['Sorted by project and by person, at a glance.', 'at a glance'],
    dealt: ['Reply drafts', 'Meeting notes', 'Weekly reports'],
    background: ['Routine work gets done in\u00a0the\u00a0background, ready for you to review.', 'in\u00a0the\u00a0background'],
    handoff1: 'When a call is yours to make, the AI does the first few steps,',
    handoff2: ['then hands off to your\u00a0own ChatGPT, Claude, or Cindy conversation.', 'your\u00a0own'],
    memoryTitle: ['It learns how you work.', 'how you work'],
    memory: ['Correct it once, and next\u00a0time it does it your\u00a0way.', 'your\u00a0way'],
    local1: ['Your data stays on your own computer.', 'your own computer'],
    local2: 'On Mac and Windows.',
    wordmark: 'Hyper List',
    kicker: 'AI TO-DO',
    slogan: 'The AI to-do list that finds your work and does it.',
    sloganAccentFrom: 23,
    coverSlogan: ['The AI to-do list that', 'finds your work and does it.'],
  },
};
