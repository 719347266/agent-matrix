# 架构审查：问题清单

基于 cloud 分支 1ef7e6d（2026-11-30）。每条：现象 / 触发 / 后果 / 文件 / 建议 / 优先级。
分类：**A 立即可修的缺陷**，**B 分期重构建议**。属于另一会话负责区域的只记录，不在本分支改。
验证方式：读代码 + 本机实测（进程、LaunchAgent、plist）；没有在真实数据上跑破坏性操作。

## A. 立即可修的缺陷（按收益/风险排序）

### R-01 本机常驻服务跑在开发树上（P0，运维）
- 现象：`com.agent-matrix.listen` 用仓库 `.venv` 启动，而 `.venv` 是 editable 安装，指向 `.worktrees/live/src`（detached HEAD 8a204c8）；账号服务 LaunchAgent 的 `PYTHONPATH=.worktrees/live/cloud`，`ba2af67` 只把解释器换成了独立 venv，代码仍在开发树；`超级清单.app` 的 `AgentMatrixRoot` 指向仓库根（main 冻结版）。
- 触发：任何人在 `.worktrees/live` 里切分支/改文件/删 worktree。
- 后果：后台和账号服务立刻跟着变，甚至起不来；用户的实际运行版本无法说清。
- 定位：`~/Library/LaunchAgents/com.superlist.account-local.plist`、`launchd/install-listen.sh`、`macapp/build.sh`。
- 建议：账号服务按 `ba2af67` 的思路也把 live 代码拷到 `AccountService/code`（发布时 rsync，带版本号）；监听用「安装目录 + 版本」而不是开发树。另一会话已在修，此项只复核：**截至目前仍未修完**。

### R-02 免费版超过 2 种来源时，所有来源都被停读，且没有任何入口去选（P0，功能断链）
- 现象：`membership.selection` 在「已接来源种类 > 2 且本人没选过」时返回 `allowed=[]`、`selection_required=True`；`membership.choose` 是选择的唯一实现，但 **没有任何 API 调用它**（`app.py` 无 `membership.choose`，`/api/cloud` 没有对应 op），页面 `xinxiang.html` 也不读 `settings.cloud.membership`（该字段只在 `app.py:576` 生成）。
- 触发：免费用户接了第 3 种来源（或从旧档位降级）。
- 后果：所有来源静默停止读取，用户看不到原因、也无法恢复（只有 80% 提醒进「消息」，`selection_required` 没有任何提示）。
- 定位：`membership.py:selection/choose`、`app.py:cloud_action`、`xinxiang.html`（设置 → 我的会员）。
- 建议：1) `cloud_action` 加 `membership_choose`（调用 `membership.choose`）；2) 「我的会员」页展示来源种类用量、已选/被锁来源、80% 提醒与选择入口；3) 临时兜底：`selection_required` 时默认保留最早接入的 N 种，而不是全部停读。属于另一会话的「商业化改版」区域，**我没改**，需要 Lead 转交。

### R-03 `membership.can_connect` 在接入流程里没有被调用（P1，功能断链）
- 现象：只有新写的 `assist` 调用它；`/api/settings` 的来源开关、`/api/mail`、`/api/telegram`、`/api/connect` 等都不检查。
- 后果：免费用户能无限接入来源，接完才发现「超出种类，暂不读取」；微信开关能打开但读不了。
- 建议：在接入端点统一先问 `can_connect`，不允许时返回带升级说明的 400；Windows 版用不带升级字样的文案。同属商业化改版区域。

### R-04 会员凭证校验过去相信「首次抓到的公钥」且无时钟保护（P1，已在本分支修）
- 已修：见任务四提交 c63a27b 与 `MEMBERSHIP-SECURITY.md`（公钥内置、原因码、时钟回拨、服务器计数补回、服务端二次核对）。
- 遗留：`trust.BUILT_IN` 现在只有本机账号服务那一把开发钥；**正式上线前必须换成生产钥并发版**，否则生产服务签的凭证会被判为不受信（降级成免费版）。

### R-05 死代码与只被测试引用的模块（P2）
- `agents/meeting_followup.py`：没有任何引用；`automation_demo.py`、`linked_sync.py` 只被各自的测试引用；`precheck.py` 只被 `tools/e2e` 引用。
- 后果：看起来在用，实际没通；维护者误以为改了会生效。
- 建议：确认后删除或移到 `tools/`，同步删测试。

### R-06 状态流转表只记录不拦截（P2）
- 现象：`lifecycle.ENFORCE = False`，表外流转照常写入，只留一条 `lifecycle` 记录。
- 建议：看一段时间日志，没有误报后改为拦截（`lifecycle.py:32`）。

### R-07 公开发布渠道有两套并行（P2）
- 现象：旧客户端检查 `xiaobo-releases`，新代码已改到 `hyperlist-releases`；`windows/diagnose.ps1`、`update-test.ps1` 仍指向旧 `agent-matrix`。
- 建议：新包发布后，把旧 `xiaobo-releases` 的最新 Release 说明改成「请到 hyperlist-releases 下载」，旧客户端才能迁过来；CI 脚本改用 `hyperlist`。

### R-08 `docs/` 被 .gitignore 忽略但仓库里跟踪了其中文件（P3）
- 现象：`.gitignore` 有 `docs/`，已有文件是强制加入的；新增文档必须 `git add -f`，容易漏提交。
- 建议：改为只忽略 `docs/` 下的生成物，或去掉这行。

### R-09 `macapp/build.sh` 产出的 .app 不能分发（P1，发布）
- 现象：Info.plist 写死 `AgentMatrixRoot`（源码目录）和 `AgentMatrixAppURL`，依赖本机 `.venv`，只是菜单栏壳，里面没有 Python 和代码。
- 后果：做不出别人下载能用的 Mac 包；签名/公证再正确也没用。
- 建议：做「自带 Python 运行时 + 代码」的完整包（类似 Windows 的嵌入式 Python），`tools/mac_release.py` 已按这种目录结构写了由内向外签名。另一会话负责 Mac 测试包，需和它对齐。

## 小清与 AI 执行是否顺畅

- **沙箱里查邮件**：AI 在沙箱里跑 `xinxiang mail …`，请求写进中转目录，由小清聊天（`xiaobo_chat.answer`，`on_tick`）和事项作业（`worker.py:140/191`）的循环在沙箱外代为查询、回写；密码不进沙箱。顺畅，但中转只在这些 AI 运行期间被轮询；外部 AI（提示词驱动）用 `xinxiang next` 领活时没有这条中转，查邮件走不通。建议在文档里说明，或让 `xinxiang mail` 在没有中转目录时给出明确提示。
- **小清聊天一天一段**：`_session` 在 AI/模型变化时丢掉原线程，上下文靠每轮重新拼的「现状」补；长对话成本高（每轮带事项清单前 60 条）。可以按需裁剪，属 B 类。
- **产品助手**：识别靠关键词 + 提问词的代码规则（`assist.topics`），可能漏判口语问法；漏判时只是不带产品说明，小清仍会照常回答，没有安全问题。可以用日志统计漏判后再补词。
- **自主执行事项**：流程闭环（领活 → 校验 → 交付 → 验收）完整；多个 worker 并发上限默认 10，各自独立工作文件夹。失败的活转为问本人或标失败并通知。未发现断链。
- **会员状态进 AI 流程**：AI 动作 `setting` 打开来源会再过一次会员额度判断，不依赖模型自觉。

## B. 分期重构建议（不建议微服务）

1. **`app.py`（2600 行）和 `xinxiang.html`（7500 行）拆分**（收益高，风险中）：`app.py` 的 `do_POST` 是一长串 `if path == ...`，按资源拆成 `routes/*.py` 注册表，一次一个资源，靠现有 `test_client*.cjs` 兜底。HTML 按页面拆成多文件由后端拼，减少多会话改同一文件冲突。
2. **配置读写集中**（收益中，风险低）：`app.py` 里有二十多处 `load_config → 改字段 → save_config`，容易互相覆盖。抽一个 `config.update(root, **fields)` 带文件锁。
3. **会员判断唯一入口已落地**（`membership.can`），下一步让 listen / 接入端点 / 页面摘要都只经它，页面用 `summary` 渲染。
4. **后台进程与页面服务分离**（收益中，风险中）：现在页面 HTTP 与 listen 循环同进程；某一轮读取卡死会拖慢页面。可先加每个来源的超时与线程隔离，再考虑分进程。
5. **提示词与说明的一致性测试**：`prompts/product/*` 与界面文案靠人维护；可以加一个脚本从 `xinxiang.html` 抽设置项名，检查产品说明里写到的入口都存在。
6. **云端**：`config.py` 里默认联系邮箱是真实地址（私有仓库内，建议改成必填配置）；上线前补备案/域名/证书续期验收（见 `project_superlist-cloud-deploy`）。

## 已知且已处理 / 不处理

- 账号服务 LaunchAgent 在开发树上：见 R-01，未修完。
- 不做微服务、不做重型加壳。
