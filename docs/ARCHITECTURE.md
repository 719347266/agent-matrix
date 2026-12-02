# 超级清单 / Hyper List 架构

产品：本机 Python 后台 + 单页界面（Mac 菜单栏壳 / Windows 窗口壳）+ 云端账号服务。小清是产品里的 AI 助手。
基于 cloud 分支 1ef7e6d（2026-11-30）。问题清单见 `ARCHITECTURE-REVIEW.md`；历史上的五层骨架说明见根目录 `心响架构.md`（分层规则仍有效）。

## 1. 进程与部署

```
  ┌─────────────── 用户的电脑 ────────────────────────────────────────────────┐
  │ 超级清单.app（Swift 菜单栏壳）  ──打开──▶  http://127.0.0.1:47865/（页面）   │
  │ 超级清单后台.app（Launcher，持有「完全磁盘访问」）                            │
  │      └─ 启动 python -m agent_matrix.listen   ◀── launchd com.agent-matrix.listen│
  │            ├─ 本地 HTTP 服务（app.py，页面和 /api/*，同进程线程）            │
  │            ├─ 定时循环：各来源读取、提醒、云端同步（约每分钟）              │
  │            └─ 拉起 worker 子进程：python -m agent_matrix.worker run          │
  │                  └─ 引擎（engines.py）起 codex / claude / gemini / API 调用  │
  │ Windows：XinxiangWindow.cs（WebView 壳）+ winclient.py 同一套后台             │
  └───────────────────────────────┬───────────────────────────────────────────┘
                                  │ HTTPS（账号、会员凭证、设备、计数补报；事项内容不上传）
  ┌───────────────────────────────▼───────────────────────────────────────────┐
  │ cloud/（FastAPI）：登录（Apple/邮箱/钉钉/飞书/企业微信/Google）、会员、设备、 │
  │ 端到端加密中转（relay）、点数账本；Ed25519 签会员凭证；SQLite/Postgres       │
  └───────────────────────────────────────────────────────────────────────────┘
```

本机现状（2026-11-30 实测）：监听进程和账号服务 `com.superlist.account-local`（127.0.0.1:48020）都跑在开发树 `.worktrees/live`（detached HEAD）上；`~/Applications/超级清单.app` 的 `AgentMatrixRoot` 指向仓库根目录。见审查清单 R-01。

## 2. 本机后端模块地图（src/agent_matrix，约 120 个模块，六层，只能向下引用）

| 层 | 模块 | 职责 |
|---|---|---|
| 入口 | `listen` `app` `cli` `scheduled` `monitor` `tray` `commands` `update` `setupcheck` `winclient` | 进程循环、本地 HTTP、命令队列、菜单栏数据、更新、配置检查 |
| AI 执行 | `engines` `itemwork` `drive` `worker` `sessions` `local_sessions` `cindy_pickup` `aidrivers` `wakeup` `modelcheck` `project_locations` `xiaobo_chat` | 引擎调用、领活/干活/交活协议、事项作业、本机 AI 会话、外部 AI 接入、小清聊天 |
| 业务规则 | `workflow`(Gateway) `reply` `merge` `prework` `meeting_*` `chat_review` `brief_*` `agents/*` `proactive` `reminders` `membership` `assist` `xiaobo` `task_calendar` `linked_sync` `sources/feishu_tasks` `sources/jira` | 提取、合并、状态流转、简报、提醒、会员额度、产品助手 |
| 外部连接 | `feishu` `bitable` `records` `notion` `storemode` `cloudaccount` `account_gate` `api_profiles` `mailtool` `hymem` `workenv` `accounts` `sources/*`（chats、wechat、wecom、dingtalk、mail、mailoauth、slack、telegram、outside、connect） | 各来源读取、云账号、供应商 API、AI 运行环境 |
| 存储 | `state` `spaces` `itemstore` `thread` `inbox` `memory` `activity` `usage` `contacts` `people` `projects` `organization` `library` `tidy` `keydates` `specs` … | 本机数据库读写 |
| 基础 | `db` `lifecycle` `models` `config` `schema` `values` `timeutil` `ed25519` `trust` `promptfile` … | 不依赖业务的底座 |

分层由 `tools/archmap.py` + `tests/test_architecture.py` 守着：无向上引用、无循环依赖、只有 `db.py` 连库。

## 3. 一条消息的旅程（数据流）

```
 来源读取（listen 循环，纯代码）            会员门禁 membership.source_on / intake_open
 飞书会议/聊天/任务·微信·企业微信·钉钉·邮箱·Jira·Slack·电报
        │  过滤（屏蔽词、@我、等对方说完、3 天前不收）
        ▼
 state.db 候选（chat_candidates）──▶ drive 派活 "chat"/"meeting"/"triage"
        │                                  │ AI 领活（本机 worker 或外部 AI 用 `xinxiang next`）
        │                                  ▼ 交活由代码校验（原话必须真实存在、负责人被点名），最多修 2 轮
        ▼
 workflow.Gateway.create ──▶ items.db（事项）  ──▶ lifecycle 状态流转（目前只记录不拦截）
        │   record_auto 计入「每月自动收进」
        ▼
 prework 写计划 ─▶ 本人「开始执行」─▶ itemwork 在项目文件夹里干活（engines 起 AI）
        ▼
 交付版本（thread / deliverables）─▶ 本人「通过」或「让 AI 再改」─▶ 完成
        │
        └─▶ proactive 决定是否提醒 ─▶ 系统通知 / 页面卡片 / inbox「消息」/ 飞书早晚报
```

小清聊天：页面 `/api/xiaobo` → `xiaobo_chat.ask` → 后台线程 `answer`：拼上下文（事项、计划、档案、记忆、产品说明）→ `engines` 起 AI → 读 `动作.json` → `apply` 执行白名单动作（命令、批准计划、新建事项、记忆、日子、设置）。

### 3a. AI 在本人的项目文件夹里干活（跟本人直接用一样）

- 工作目录是事项所属项目的文件夹（`ownerdir.work_folder`；没有项目文件夹的用 `~/Documents/超级清单/<项目名>`，根目录在设置里改）。用本人自己的 Claude / Codex 配置，读本人的 CLAUDE.md、AGENTS.md、技能和项目记忆。事项的中间文件留在事项自己的文件夹（`XINXIANG_ITEM_DIR`），不写进项目。
- 插件和钩子按本人的决定「跟我直接用一样」：Codex 的 computer-use、browser 插件和每轮结束的通知都原样加载，不关。
- 每轮跑完列出项目里改了哪些文件；git 项目可以在对话里「撤销这一轮的改动」，只还原这一轮 AI 改的，本人原本没提交的不动（`ownerdir.undo_round`）。
- 带多少记忆由 `briefing` 定：必带（画像、本人的写法模板）、全文（最相关的几条，有字数上限）、只给目录；AI 自己会读的原生记忆不重复。每次带了什么记在事项的「任务结果」里。
- 纠正按范围落地（`memories._scoped` → `nativemem`）：
  - 个人的：改本人的写法模板，可撤销；
  - 这个项目的：写回各 AI 的原生项目记忆。Claude 记忆文件即时写；给 Cindy 的先排进「待写回 Cindy」；
  - 只这件事的：留在事项上。
- 本人两条说法冲突时以哪条为准（`habits.decide`，一处定义；给执行 AI、小清核对、小清聊天、提炼作业的说明都用同一句 `habits.PRECEDENCE`）：
  1. 作用范围更具体的优先：只这件事的 > 这个项目的（模板里标〔项目〕的句子、各 AI 的原生项目记忆）> 个人通用的写法；
  2. 范围相同，较新的优先（按出处的时间；多数出处只有日期，同一天分不出先后）；
  3. 分不出先后时，本人原话（纠正、交代、会上说的、本人手改）胜过从文档里读出来的；两条都是本人原话、又判断不了的，不替他挑：两句都留在模板里，标「待本人确认」（`conflicts`），交给 AI 时说明照更贴这件事的一种做并在结果里请本人定；记忆页顶部提示一次（`seen_conflicts` 记下已提示），之后留在那份模板的卡片里，本人点「以这句为准」或「不冲突，都留着」（`habits.choose`），每次都是一版、可撤销。
  - 代码里落地的地方：提炼作业交回的 `conflicts` 由 `habits.settle` 按规则定（AI 只指出哪两句冲突）；`habits.amend` 只在同一范围里用新的替换旧的，〔项目〕的句子不会被一句通用的纠正覆盖（两句并存），本人新说的落在一处「待本人确认」上就由它定。
- 量和改（每晚整理时段里一轮一次，后台监听程序把 `improve.tidy_hook` 加进 `tidytime.hooks`）：
  - 量（`quality.report`，存 `state/quality/<日期>.json`）：每类交付的一次通过率；退回和要改的原因按分句归到模板的节（结构、必有内容……）或「方向和范围」；本人通过后对 AI 稿改了多少（AI 的 交付.md 对比文档现在的正文，需要读回文档）；带给 AI 的记忆用上了多少（带了什么.json 对比 结果.json 的 used）。`tools/eval_work_memory.py` 也打印这几项。
  - 改（`improve.run`）：同一类交付里，因为模板同一节被退回过至少 2 件事（同一件事退回几次只算一件）、模板里又没说到的，提议在那一节加一句本人退回时的原话；用回放（`replay.py`，`tools/blindtest.py` 也用它）把那几件事只给当初的材料，现在的写法和改过的写法各让小清写一次计划，比计划提前想到了几成本人后来的要求（回放用设置里「规划用」的模型，和真实写计划时同一个；一次最多 30 分钟，超时这条算没试成、记一笔、不采用、下一晚再试）；总分更高、没有一件变差才采用（`habits.amend`，一版），记进「近期自动记录」（`tidy.record_template`），第二天早上小清的整理小结里说、可撤销。一晚最多试 1 条、每条回放 2 件；没有能回放的 AI 时只量不改。
- 模板同一节里同一句写了两遍：`habits.dedupe` 留一句、出处合并，记一版、可撤销；本人在记忆页手改时同一句写两遍也只留一句。
- 「待写回 Cindy」给每天的整理时段用：
  - `nativemem.pending_cindy(root)` 列出在等的，按文件夹分组；
  - 整理时段调用 `cindy_writeback.flush(root)`，几秒内返回还没发出去的条数（0 = 发完或本来就没有）。它调用 `nativemem.flush_cindy`，把每个文件夹的多条合成一条「记到 memory: …」，只在本人那段对话空闲时交给 Cindy 桥，忙就留到下次；
  - 桥发之前还会再查一次是否空闲。
  - Cindy 目前没有给外部程序新建对话的入口，所以发到本人在那个文件夹最近用的对话。

### 3b. 「异常」只放本人不动手就一直坏、产品和 AI 都修不了的事

系统里发生的事分四类，各去各的地方：

| 类别 | 例子 | 去哪 |
|---|---|---|
| 要本人做 | 授权失效、少了权限、AI 要重新登录、端口被占、选顶班的 AI、AI 查过说只能本人来 | 顶部「异常」：一句话出了什么事、一句话要你做什么、一个直接做这件事的按钮（去重新授权、去补权限、重启超级清单…）；AI 查到的、错误码和原文在折叠的「详情」里，「让 AI 去查」也在详情里 |
| 产品自己修 | 临时网络波动、额度用完（换顶班 AI）、命令行工具坏了（工具箱重装）、备份没写进去（自动重试）、后台停了（自动重启）、坏数据（跳过，下一轮接着做） | 后台修，不显示；修好了在小清对话里留一句「刚才 X 出了问题，已经修好：…」 |
| 交给 AI 修 | 原因不认识、反复失败的 | 后台自动走「让 AI 去修」那条路：开一段小清对话，带上原因、日志、代码位置，AI 查、能修就修，要改程序的建 AI 事项；同一原因一天 1 次、全天最多 3 次，没修好不反复试；会写外部的照旧先等审批。修好了同上；AI 说只能本人来的（最后一行「需要你：…」），进「异常」，写清 AI 查到了什么 |
| 过程记录、通知 | 会议整理去掉对不上的句子、自动重试成功、整理完成 | 事项对话（`thread.add`）或系统消息，不进「异常」 |

- 规则在 `autofix.py`：`CAUSES` 按失败原因认已知原因（谁来修、要本人做什么、按钮），`PRODUCERS` 登记每一个会写失败（`activity.log(..., status="failed")`）或 ⚠ 系统消息的地方和它的处理方式；`tests/test_autofix.py` 扫源码，新写入点没登记、要本人做的没写「做什么」或没有直达按钮（只有「看运行日志」不算），测试就失败。
- 先自愈：只失败一次、之后成功过的，根本不处理；后台每 5 分钟跑一轮 `autofix.tick`。页面只读 `autofix.troubles`。
- 标题用 `activity.plain_title` 换成本人能懂的话，原标题、错误码、最近 3 条记录放「详情」。同一原因牵连多个步骤（例如飞书授权失效）合成一条。

### 3c. 文档里 @ 我

- `docmentions` 读别人写在文档里、点名本人的待办（「标题：内容（来自 X）@本人」）和 @ 本人的句子。飞书读智能纪要助手、云文档助手发给本人的文档链接（这两个是机器人，聊天来源本来就不读它们）。已勾掉的、只列参会人的不收。
- 读到的先存着（`docmentions:pending`），交给 AI 作业「看文档里 @ 你的事」（`drive` 的 `mentions`，提示词 `prompts/docmentions.md`）：连同本人进行中、待确认、近两周做完的事项，让 AI **按意思**判断每条——已经包含在某件事里的写进那件事的对话（有新信息就说清）；相关但不包含的放进「建议」并写「可能接着 #N」；真新的才放进「建议」；同一条工作线的几件小事合成一条。不再用标题相似度当主判断；代码只核对每条有且只有一个去处、编号存在且没取消。
- 几个人一起被点名、本人不是第一个的也给，写清谁牵头。
- 「建议」在顶部有独立的「建议 N」按钮（和「异常」并排，没有建议不显示，有新的会醒目），每条能收进事项、「已经在 #N 里」（并进那件事的对话）或忽略。

### 3d. 谁承接：提示词判断，代码只核对事实

- 「算不算承诺、是谁的事」由提取用的 AI 按提示词判断（`meeting_extract.md`、`chat_extract.md` 写清本人口语答应、别人交给本人、本人交给别人、只是建议四种说法和正反例）。
- 代码（`responsibility.py` 及调用处）只核对事实：原话在不在原文里、是不是 AI 说的那位说话人说的、被交办的人有没有被点名。像问句、假设、建议、转述别人原话、把事交给别人的，只作为降级信号：放进「可能漏掉的事」让本人选，不再丢掉。
- 原话对照（`snap`）容忍空白、标点和「那、吧、嗯」这类语气词。
- 会议的「在等的事」只记本人在等别人或外部条件，并记下在等谁（`person`）；等的是本人自己要做的（「等我想好方案」），按本人的事处理，拿不准的放进「可能漏掉的事」。卡片上可以一步改：「这是我的事」（变成本人事项）、「已经在 #N 里」（并进那件事的对话）。

## 4. 状态存放

| 位置 | 内容 |
|---|---|
| `config.yaml`（0600 不入库） | 来源开关与各种 Key、token、聊天过滤、运行时间 |
| `state/state.db` | 聊天候选、读取游标、同步状态 |
| `state/items.db` | 事项（本机为准，后台排队备份到飞书多维表格/Notion） |
| `state/xinxiang.db` | 设置键值、事项对话与交付版本、项目、人物、记忆。事项对话只存「事」（计划、交付、验收、本人的操作、执行 AI 的汇报和提问）；一轮执行的回复只存指针和摘要，全文和完整过程按会话指针从各 AI 的原生会话读（`sessions.STORES`：Codex、Claude Code 及其 API Key / 多账号目录、Gemini CLI、Qwen Code、Kimi、OpenCode、Cindy，本人可追加；其余格式走通用解析），读不到时显示摘要和「在 X 中打开」 |
| `state/inbox.db` `activity.db` `app-commands.db` `ai-usage.db` `cindy-pickup.sqlite` | 消息、运行日志、按钮命令队列、AI 用量账本、Cindy 领活 |
| `state/cloud/*.json`（0600/0700） | 登录令牌、会员凭证、固定公钥、本机计数（membership.json）、时钟记录、HMAC 密钥 |
| `state/xiaobo/` | 小清的档案、计划、对话（对话.jsonl、对话/*.jsonl） |
| `accounts/index.json` `accounts/README.md` | 资料跟着账号走：每个账号一个空间（结构同上）；数据目录本身是第一个账号的，其他账号在 `accounts/<账号>/`；index.json 的 current 是当前登录（`spaces`） |
| `state/workspace-owner.json` | 旧版的单一归属文件，迁移到账号空间时读一次、备份后保留不再使用 |
| 实例专属的 `state/bin/xinxiang`（需要纯英文路径时按数据目录散列存放） | 外部 AI 用的领活命令 |
| 云端数据库 | 账号、设备、订阅、点数账本、用量计数、加密中转的密文 |

## 5. 依赖方向图

```
                 ┌────────────┐
   页面 xinxiang.html ── HTTP ──▶ │ app.py(入口)│──────────────┐
   Mac/Win 壳                     └─────┬──────┘               │
                                        ▼                      ▼
 listen(循环) ───────▶ worker/drive/itemwork/xiaobo_chat ──▶ engines ──▶ codex/claude/gemini/API
      │                       │         │                         ▲
      │ source_on             ▼         ▼                         │ 供应商 profile
      ▼                  workflow.Gateway ──▶ itemstore/thread/memory ──▶ db.py ──▶ SQLite
 sources/*  ──▶ chat_review/meeting_review ─▲
      │
 membership ──▶ cloudaccount ──▶ trust(内置公钥) / ed25519 ──HTTPS──▶ cloud/（账号·会员·设备·中转）
 account_gate ─▶ cloudaccount
 assist ───────▶ membership、config、api_profiles（小清代办设置）
```

## 6. 云端服务（cloud/superlist_cloud）

`main.py` 装配路由：`auth_routes`/`federated_routes`/`apple_auth`/`identity_providers`（登录）、`device_routes`、`entitlements`（凭证签发、用量补报）、`billing`/`credit_routes`/`membership_admin`（方案、点数账本、cli 开通）、`relay_routes`（端到端加密中转）、`push_routes`、`qr_routes`、`maintenance*`（清理）。`security.py` 管令牌与设备绑定，`quota.py` 读 `plans.json`（free / pro）。本机另有 `local_auth.py`（本机账号服务入口，端口 48020）。

## 7. 会员与门禁

- 账号门禁（`account_gate`）：必须登录。资料跟着账号走（`spaces`）：谁登录就进谁自己的空间，不再认领、不再挡「另一账号的资料」；换账号登录时登录信息直接写进那个账号的空间，停掉旧空间的 AI 员工，后台重启进新空间（Mac 原地 exec，Windows 退出码 75 由客户端立刻再起）。后台、各来源监听、定时任务、远程 MCP 都只为当前空间运行。本机资料不加密。
- 会员（`membership` → `cloudaccount.credential_state`）：见 `MEMBERSHIP-SECURITY.md`。
- 产品助手（`assist`）：不看会员。

## 8. 壳

- Mac：`macapp/*.swift`，菜单栏 App + 后台 Launcher；签名/公证用 `tools/mac_release.py`；`build.sh` 目前只产出「指向源码目录」的开发壳。
- Windows：`windows/` 下 `build.ps1`（嵌入式 Python + 安装包 installer.iss）、WebView 壳 `window/XinxiangWindow.cs`、CI `.github/workflows/windows.yml`（tag v* 构建并上传）。
