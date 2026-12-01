# 超级清单 / Hyper List 产品介绍视频 · 设计 spec

制作方式：[video-shotcraft](https://github.com/Vincentwei1021/video-shotcraft)（Claude Code 视频技能，Remotion），**自主自由创作**模式。
需求方给定了风格、内容、画幅和素材规则，这些是硬约束；其余由制作方按下面的判断定案。

## 1. 产品简报

- 产品：超级清单（Hyper List），桌面端「真正的 AI 待办」。形象：小清（产品里现有的蓝色小助手）。
- 口号：真正的AI待办，自动收，直接办。英文：The AI to-do list that finds your work and does it. 网址：hyperlist.top（片尾，和官网同一套蓝色和字体，片子要嵌进官网）。
- 两个语言版本：中文版 + 英文版（官网按访问者 IP 切换中英）。
- 受众：每天在会议、群聊、邮件里被派活的知识工作者（产品经理、运营、做客户的人）。
- 讲的能力（全部是产品现有的真实能力）：
  1. 痛点：事情散在会议、群聊、邮件里，容易漏。
  2. 收：自动从会议、飞书、微信、企业微信、钉钉、邮箱、Slack、Telegram、Jira 这 9 个已接入的渠道收进待办（飞书任务归飞书，Gmail / Outlook / QQ / 163 归邮箱）。即将支持：Google Workspace、Microsoft 365、Notion、Obsidian、Salesforce、HubSpot、Zoho CRM、腾讯会议、语雀。
  3. 理：按项目、按人理清（「按项目 / 按联系人」两种视角）。
  4. 做：固定套路的事 AI 在后台做完，等你验收；要你拿主意的，AI 先做几步，交到你的 ChatGPT、Claude 或 Cindy 原对话里接着聊。
  5. 学：记得你的做法（记忆页：关于人 / 关于做法 / 关于事情）。
  6. 数据在你自己的电脑上；Mac 和 Windows 都有。
  7. 结尾：口号 + hyperlist.top。

## 2. 需求到执行的决策

| 需求 | 执行 |
|---|---|
| 60–90 秒，16:9 1080p + 9:16 竖版 | 84 秒（2520f@30fps）；同一时间线两种版式（`Promo` / `PromoVertical`），竖版逐镜头重新排版而不是裁切 |
| 中英两版 | 同一时间线、同一画面，按 `lang` 切换文案（`src/copy.ts`）：`Promo` / `PromoVertical` 中文，`PromoEN` / `PromoVerticalEN` 英文。英文按英文的说法重写，不逐句直译；产品名用 Hyper List |
| 蓝色主题、无衬线字体（需求方 2026-12-01 更新，取代早先的纸色 + 陶土橙 + 衬线） | 主色取产品现有的蓝（`app/ui/app.css` 的 `--brand` 与应用图标渐变），底色是偏冷的中性浅灰，字体与产品界面同一套无衬线字体栈；仍保持克制、留白、短句、节奏平稳。片中不出现任何 Anthropic 标志或素材，「Claude」只作为「交到哪个 AI 的原对话」里的一个名字以文字出现，与 ChatGPT、Cindy 并列，不配标志 |
| 品牌、小清 | 用产品自带的小清 SVG（`hello` / `idle`）与应用图标；字标：中文版「超级清单」+ HYPER LIST，英文版「Hyper List」+ AI TO-DO |
| 产品界面没有英文版 | 英文版沿用同一组中文产品截图（虚构数据），字幕、消息卡、标签、药丸、字标和片尾全部是英文 |
| 小清的英文名 Clara | 英文版的字幕和画面文字里没有提到小清的地方；只有中文产品截图里显示「小清」（产品界面原样） |
| 渠道：只画已经能用的，即将支持的要标明 | 汇聚镜头主体是 9 个已接入渠道，全部连线汇进待办；外圈一列淡色虚线标签「即将支持 / Coming soon」（30px、浅灰、约 70% 透明度），不连线、不汇入；和主体一起出现，整列完整停留约 2 秒，主体开始汇聚时淡出。竖版放在主体下方 |
| 镜头交界不留空画面、不长时间重影 | 前一镜在下一镜开头 8 帧内淡出（`XF`，`src/timeline.ts`）；下一镜的第一批元素从第 0–3 帧就出场，接住淡出，两镜同时清晰可见的只有一两帧 |
| 竖版安全区 | 竖版字幕左右各留至少 40px，靠 `text-wrap: balance` 和不换行空格避免孤词、拆开固定搭配 |
| 成片色彩 | 渲染用 `--color-space=bt709`，再无损写入 BT.709 的原色和传输特性标记，嵌进官网后各浏览器颜色一致 |
| 文案短句、平静、具体 | 每镜一句，具体到场景（报价单、会员页文案、门店数和结算周期），不喊口号 |
| 产品画面只用虚构演示数据 | 另起隔离实例：`scripts/demo/seed.py` 造一套虚构的公司（青柠科技）、人（林夏、周屿、苏晴、陈默、客户王岚）、会议、群聊、微信、邮件和事项；`scripts/demo/serve.py` 只读这个演示目录、HOME 指向空目录（读不到本机任何 AI 会话、微信或文件夹）；`scripts/capture.mjs` 只连 127.0.0.1:47991 |
| 演示实例的「未配置 AI 引擎、后台未常驻」提示 | 截图时按「已配置、运行中」出画面（隐藏配置提示、状态写成运行中）；数据本身不改 |
| 配音 | 没找到可商用、自然的语音（中文、英文都一样）：macOS 系统语音的许可只允许个人非商业使用，在线免费语音没有明确的商用授权。按要求改为**字幕 + 轻音乐**，所有信息都在画面字幕里 |
| 音乐可商用 | `scripts/music.py` 从零合成（钢琴 + 铺底，F 大调 72 BPM），不含任何采样或第三方录音，可任意商用；渲染时读工程内的 `public/music.wav` |
| SFX | 平静片种不加音效（避免点击/提示音把节奏切碎）；全片只有音乐 |
| 交付 | 中英各：带音乐两版（横、竖）+ 无音乐横版（方便官网自配）+ 封面图（横、竖） |

## 3. 视觉 tokens

视觉语言直接取自产品：主色、文字色、字体栈都和产品界面（`src/agent_matrix/app/ui/app.css`）与应用图标一致，官网同步用这一套。产品截图与小清保持原样。

| token | 值 | 来源 / 用途 |
|---|---|---|
| accent | #1676FF | app.css `--brand`；每句一个强调词、下划线、圈注、数据包、链接色 |
| accentLight → accentDeep | #3CA6FF → #1676FF → #0B50DE | 应用图标渐变；只用于小面积（汇聚徽标、光点），不铺大面积 |
| accentSoft | #E8F1FF | 浅蓝底（选中态、轻提示） |
| paper / paper2 | #F6F7F9 / #EEF1F5 | 偏冷的中性浅灰底，中心一层白色径向光、右上角极淡的蓝晕 |
| card / line | #FFFFFF / #E3E5EA | 截图窗、消息卡、药丸；冷灰软阴影 rgba(20,30,60,…) |
| ink / ink2 / ink3 | #16161A / #5C5B63 / #8D8C94 | app.css `--ink` / `--ink2` / `--ink3`：标题、次级文字、来源标注 |
| 字体 | -apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "PingFang SC", "Helvetica Neue", "Microsoft YaHei", sans-serif | 与 app.css `--font` 同一栈（多了 SF Pro Display 给大字号）；渲染机上中文是苹方、英文是 SF Pro |
| 字重 | 标题、字幕 600；字标 700；小字 400/500 | 无衬线，不用衬线体 |
| 字号 | 标题 96–120；字幕 46–62；小字 30–44 | 竖版字幕放大一档；英文竖版开场 72，保证两行放下 |
| 换行 | 字幕 `text-wrap: balance`；英文竖版口号在强调处换行 | 避免一个词单独掉到下一行 |

### 动效 tokens（品牌两轴：能量低、调性偏严肃 → 「平静关怀」预设起步）

| 项 | 值 |
|---|---|
| 主时长 | 约 42f；字幕入场 16f，逐小节错峰 6f |
| 缓动 | 对称 ease-in-out（inOutSine / inOutCubic）；不过冲、不挤压 |
| 例外（卡片命门不降档） | 发牌药丸保留 outBack 轻过冲（s=1.2）；汇聚徽标的接收脉冲 +12% |
| 停留 | 每句落定后至少 1s 可读时间；字标落定后 hold 到片尾（≥4s） |
| 转场 | 内容在同一底色上淡入淡出交棒，镜头之间不做擦除/翻页等花哨转场；收→理两镜共用同一截图窗无缝接续 |

三个词描述成片动效：安静、清楚、有分寸——与「平静、具体」的文案调性一致。

## 4. 功能到镜头映射（video-shotcraft 镜头卡）

| 功能 | 镜头卡（变体） | 为什么 |
|---|---|---|
| 开场一句话 | `paper-title-card` | 压印字卡：一句话、低能量开场 |
| 痛点：消息散落、漏掉一件 | `element-body-moves`（contact-shadow-lift） | 消息卡落下、阴影随抬起变化；一张飘走 = 漏了 |
| 收：多来源汇进待办 | `bezier-source-converge-merge` | 卡片的语义就是「多源统一到一个入口」，几何、三段缩小、擦除照 demo；来源从 4 路加到 9 路，节点缩小、错峰收紧 |
| 理：按项目 / 按人 | `draw-svg-trace` | 蓝色细线圈出「按项目 / 按联系人」，再切到按联系人的画面 |
| 做①：后台做完 | `doc-park-left-pill-deal` | 交付停到一边，做完的几类事（回复草稿、会议纪要、运营周报）像发牌一样落下 |
| 做②：先做几步，交到原对话 | 推近 + `marker-underline-title`（下划线版） | 推近交接卡，手绘下划线点出「在 ChatGPT 中接着聊」，三个去处以文字药丸列出 |
| 学：记得你的做法 | `title-demote-to-label` | 大标题站稳后降格成栏目名，记忆页在它下面长出来 |
| 本机、Mac/Windows | `draw-svg-trace`（描边生长，非圈注） | 线描一台电脑，小清在里面 |
| 结尾 | `brand-ink-open` | 细线十字准星 → 字标逐字压印 → 口号打字 → hold |

参考实现（技能目录）：`demos/typography/paper-title-card/PaperTitleCard.tsx`、`demos/ui-entrance/bezier-source-converge-merge/BezierSourceConvergeMerge.tsx`、`demos/ui-entrance/doc-park-left-pill-deal/DocParkLeftPillDeal.tsx`、`demos/ui-entrance/draw-svg-trace/DrawSvgTrace.tsx`、`demos/typography/title-demote-to-label/TitleDemoteToLabel.tsx`、`demos/typography/marker-underline-title/MarkerUnderlineTitle.tsx`、`demos/typography/brand-ink-open/BrandInkOpen.tsx`、`demos/typography/blur-slide/BlurSlide.tsx`（字幕入场）。

## 5. 分镜（时间表唯一事实源：`src/timeline.ts`）

| # | 时间 | 镜头 | 关键动效 | 字幕 |
|---|---|---|---|---|
| 1 | 0:00–0:06（0–180f） | 开场字卡 | 逐词压印、强调「散」、品牌蓝短下划线收束 | 每天的事，散在会议、群聊和邮件里。 |
| 2 | 0:06–0:14（180–420f） | 四条消息落下 | 四张消息卡（会议/飞书群/微信/邮件，虚构内容）错峰落下、阴影抬起；邮件那张 140f 起飘走变灰 | 答应过的事，一忙就漏了。 |
| 3 | 0:14–0:26（420–780f） | 九路汇聚 → 待办清单 | 贝塞尔汇聚（200f），9 个已接入渠道（会议、飞书、微信、企业微信、钉钉、邮箱、Slack、Telegram、Jira）的节点被吸进应用图标；外圈淡淡列出「即将支持」，不连线；清单截图窗从汇聚点长出，落定后极缓推近 | 超级清单把它们自动收进待办。 |
| 4 | 0:26–0:36（780–1080f） | 理 | 同一截图窗继续推近；蓝色细线圈出「按项目 / 按联系人」，闭合闪一下；画面切到按联系人 | 按项目、按人，一眼理清。 |
| 5 | 0:36–0:47（1080–1410f） | 做① 后台做完 | 「给王岚发报价单」的交付停到左侧；三颗药丸发牌落下 | 固定套路的事，AI 在后台做完，做好了等你验收。 |
| 6 | 0:47–0:59（1410–1770f） | 做② 交接 | 推近交接卡；手绘下划线点出「在 ChatGPT 中接着聊」；ChatGPT / Claude / Cindy 三个去处 | 要你拿主意的，AI 先做几步，／再交到你的 ChatGPT、Claude 或 Cindy 原对话里，接着聊。 |
| 7 | 0:59–1:08（1770–2040f） | 学 | 标题站稳 → 降格成左上角标签；记忆页（关于人 / 关于做法 / 关于事情）在下方长出 | 它记得你的做法。／你纠正过一次，下次就照着办。 |
| 8 | 1:08–1:15（2040–2250f） | 本机 | 线描电脑，小清在屏幕里；Mac、Windows 药丸 | 数据在你自己的电脑上，／Mac 和 Windows 都能用。 |
| 9 | 1:15–1:24（2250–2520f） | 结尾 | 十字准星描画后淡出；小清、字标逐字压印；口号打字；网址淡入；hold 到片尾 | 真正的AI待办，自动收，直接办。 hyperlist.top |

音乐结构（`scripts/music.py`）：0–6s 只有铺底；13s 起钢琴分解和弦随产品画面进入；75s 品牌出现时一记明亮的收尾和弦，余音到片尾淡出。

### 英文文案（按英文的说法写，不逐句直译）

| # | 英文字幕 |
|---|---|
| 1 | Work shows up **everywhere:** meetings, group chats, email. |
| 2 | The things you agreed to are the first to **slip.** |
| 3 | Hyper List gathers them into one to-do list, **on its own.** （来源：Meetings、Feishu / Lark、WeChat、WeCom、DingTalk、Email、Slack、Telegram、Jira；外圈 Coming soon：Google Workspace、Microsoft 365、Notion、Obsidian、Salesforce、HubSpot、Zoho CRM、Tencent Meeting、Yuque） |
| 4 | Sorted by project and by person, **at a glance.** |
| 5 | Routine work gets done **in the background**, ready for you to review. （药丸：Reply drafts / Meeting notes / Weekly reports） |
| 6 | When a call is yours to make, the AI does the first few steps, ／ then hands off to **your own** ChatGPT, Claude, or Cindy conversation. |
| 7 | It learns **how you work.** ／ Correct it once, and next time it does it **your way.** |
| 8 | Your data stays on **your own computer.** ／ On Mac and Windows. |
| 9 | Hyper List · AI TO-DO ／ The AI to-do list that **finds your work and does it.** ／ hyperlist.top |

消息卡（虚构）：Meeting · Weekly sync「Send me the 2.3 test checklist by Friday.」、Feishu · Product team「@Lin can you take the membership page copy?」、WeChat · Wang Lan「Could I have the quote by Friday?」、Email · Wang Lan。

## 6. 数据安全

- 片中所有人名、公司、事项、聊天、邮件、报价都是 `scripts/demo/seed.py` 虚构的；没有复制任何真实数据目录。
- 演示服务只读演示目录、只监听 127.0.0.1、HOME 指向空目录；截图脚本拒绝连接演示端口以外的地址。
- 截图里出现的「GPT-6 Astra」是产品默认的模型名，不是个人信息。
- 记忆页显示的是经验原文（产品原样，含「## 小节标题」）；演示经验写成完整的句子，不用粗体等其他标记。

## 7. 重新出片

```bash
npm install
# 演示数据和截图（需要主仓库的 Python 环境）
HOME=$(mktemp -d) PYTHONPATH=../../src python scripts/demo/seed.py /tmp/hyperlist-demo/root
HOME=$(mktemp -d) PYTHONPATH=../../src python scripts/demo/serve.py /tmp/hyperlist-demo/root 47991 &
npm run capture
npm run music                 # 生成 public/music.wav（需要 numpy）
npm run render                # 中文横版 out/hyperlist-promo-zh-16x9.mp4
npm run render:vertical       # 中文竖版
npm run render:en             # 英文横版
npm run render:en:vertical    # 英文竖版
npx remotion render src/index.ts Promo   out/hyperlist-promo-zh-16x9-nomusic.mp4 --props='{"bgm":false,"lang":"zh"}'
npx remotion render src/index.ts PromoEN out/hyperlist-promo-en-16x9-nomusic.mp4 --props='{"bgm":false,"lang":"en"}'
for c in Cover CoverVertical CoverEN CoverVerticalEN; do npx remotion still src/index.ts $c out/$c.png; done
# 每支 mp4 都加 --color-space=bt709，再补上原色和传输特性标记（无损）：
# ffmpeg -i in.mp4 -c copy -bsf:v h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1 out.mp4
```

渲染引擎 Remotion 有自己的许可：个人和小团队免费，公司规模较大时需要购买许可（<https://www.remotion.dev/license>）。
