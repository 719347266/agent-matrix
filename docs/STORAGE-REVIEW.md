# 本机存储排查 · 2026-11-30

建议保留七个主库。当前日志显示一次小清写文件冲突，已经复现并修正。保存事项出现秒级等待有另一个可复现的原因：后台短暂持有项目锁时，手动保存会等到下一秒才再次尝试。两者需要分别处理。

## SQLite 的内容和写入频率

结构与连接参数见 `src/agent_matrix/db.py` 的 `FILES`、`SCHEMAS` 和 `connect`。下表的频率是代码的触发条件。没有读取个人业务库来推算本人每天的操作量。

| 文件 | 记录 | 写入者及节奏 |
| --- | --- | --- |
| items.db | 事项字段、编号、外部 ID 对照、备份队列 | itemstore 在每次新增、修改、完成时写；事项变更和待备份记录同事务。后台按批次更新备份结果。 |
| state.db | 来源读取进度、幂等操作回执、运行记录、会议和预做队列、聊天候选 | listen、来源模块、Gateway、worker 和命令处理；每轮有进度的扫描、每个状态变化或操作回执可写多次。 |
| xinxiang.db | 事项对话、交付和完成记录、项目归属、设置、偏好、AI 工作和记忆队列 | thread、projects、memory、worker 等；按消息、用户编辑、任务阶段和记忆回执写。 |
| app-commands.db | 按钮请求 ID、操作内容、当前状态及结果 | Commands.submit 入队时写一次；drain 接手、汇报进度和完成时再写，重试及隐藏结果也会写。 |
| activity.db | 运行事件与各组件最后一次心跳 | activity.log 随事件追加；listen 的实时监听心跳约每 60 秒更新，其他组件在工作时更新。 |
| inbox.db | 简报、系统通知、去重键、已读状态 | inbox 随通知投递、通知替换和本人标已读而写。 |
| ai-usage.db | AI 请求标识、用量回执、分组计价和导入记录 | usage 按请求的可归属回执写，价格设置和账单导入另外写。普通手动保存、完成不会生成模型用量。 |

写连接使用 WAL，默认忙等待 30 秒，按钮队列明确设为 10 秒。首次切换 WAL 遇到占用时可以延后切换。代码另支持按需创建的 `cindy-pickup.sqlite`，供 Cindy 会话交接与回执使用。

## JSON 的内容和写入频率

下列文件均以数据根目录的 `state/` 为起点。清单从写入和读取代码整理，部分文件只在开启相应功能后出现。

| 文件 | 内容、写入者及触发条件 |
| --- | --- |
| app.json、worker.json、tray.json | app 启动写本机端口及 PID；workenv 随 AI 工作进程状态变化更新；托盘按通知阅读进度保存最后看到的位置。 |
| tasks.json | snapshot 保存最近一次事项列表快照；Gateway 读回行时可整份写出。已经初始化本地事项库时，页面优先读 items.db。 |
| positioning.json、workflows.json | positioning 在用户更改工作定位时保存；workflows 是兼容旧设置的读入来源。 |
| monitor-acks.json | monitor 在清除已解决提醒时更新确认时间。 |
| discovered.json、profile_scan.json、organize_ask.json | memory 的工具/项目发现结果按缓存过期或手动刷新重建；本人请求生成档案时写入扫描范围；versions 在请求整理时记录待办标记。 |
| workspace-owner.json、feishu-auth-ok.json | account_gate 在首次绑定或确认资料归属时写；Feishu 缓存成功授权检查供后续读取。 |
| mail_tokens.json、cindy-pickup.json | mailoauth 在授权完成、令牌变化或移除邮箱时更新；后者是可选 Cindy 接手配置，由集成方提供，桌面读取。 |
| cloud/account.json、pending.json、notice.json | cloudaccount 在登录、刷新会话与绑定设备时更新账号；第三方授权开始和结束时创建/清理待完成流程；会话失效时写原因。 |
| cloud/cache.json、devices.json、entitlement.json、pinned.json、clock.json | 同步账号与设备、保存签名权益和受信公钥记录；listen 通常每分钟同步一次、每五轮完整刷新。时钟记录在校验时向前推进超过五分钟才写。 |
| cloud/membership.json、wechat.json、meetings.json、quota_told.json | membership 和 cloudaccount 按来源选择、自动收进、微信或会议增量、用量补报写；提醒仅在相应额度节点去重登记。 |
| xiaobo/本机项目.json、xiaobo/计划/*.json | xiaobo 在项目目录缓存过期后重建；计划随生成、确认、退回更新。多个页面请求与后台均可能写入。 |
| approvals/*.json、cards/*.json、replies/*.json、chat-batches/*/*.json、meeting-transcripts/*/review.json | 分别按审批请求和裁决、卡片操作、对外回复、聊天批次和会议审阅保存，供其他进程读回或去重。 |

JSON 没有跨文件事务。cloudaccount 的单文件发布使用进程/线程各自的临时文件再替换；worker 状态也采用临时文件。app.json、tray.json、monitor-acks.json、discovered.json、profile_scan.json 和 organize_ask.json 有直接覆盖目标文件的写法，进程中途退出可能留下不完整 JSON。端口信息与发现缓存可重建；扫描范围或整理请求写坏可能需要本人重选。当前日志没有对应损坏证据。优先考虑日后让这些请求标记使用原子替换，再根据跨进程去重需求决定是否入库。账号与邮箱凭证应保留独立访问和迁移边界。

## 备份和日志

- 在 `item_store=local` 或 `notion` 模式，保存先提交 items.db 和 outbox，listen.backup_loop 在独立线程推飞书或 Notion。每次最多处理 30 条，正常约每 3 秒检查，等待重试时约 60 秒。纯设备模式也清理队列，回调不发网络请求。
- 在 `item_store=feishu` 模式，飞书本身是主存。手动保存需要在线验证、写入并读回；“完成”的命令可以先入按钮队列，后台执行命令仍需等待飞书。这个模式下网络直接影响保存完成时间。
- 排查范围为实际开发数据根的 logs 目录。扫描 listen.log、worker.log、debug.log 及该目录下的扫描清单；runlog 接口直接读取 listen.log 尾部，因此只计一次。主日志覆盖 11 月 17 日 09:55 至 11 月 30 日 21:45，debug.log 从 11 月 30 日 09:21 起，worker.log 没有统一行首时间戳。均为本机记录时间。以下计数为符合特征的日志行。
- SQLite 锁库、忙、只读、磁盘满、I/O 错误或损坏特征均为 0。飞书备份成功批次 332 条，飞书和 Notion 明确备份失败日志 0 条。逐项推送异常由 itemstore.backup 计入 outbox，达到重试上限还会写 inbox，因此只读日志无法得出完整的失败次数、时间或当前积压。
- 11 月 23 日 16:14:05–16:15:06 有 18 条记忆写入失败，调用栈均经过生成向量的接口。11 月 27 日 19:26:23 至 28 日 01:25:52 有 56 条 Documents 目录权限错误。前者涉及外部服务，后者涉及文件访问权限；均未显示 SQLite 写失败。
- 11 月 29 日 12:31:29 有一条小清项目缓存写入失败。两个写入者使用同一临时文件，先完成的写入者将它改名，另一个随后替换目标时遇到 FileNotFoundError。隔离测试让两个写入者同时抵达替换步骤，在原实现稳定复现；修正后双方均成功，最终文件是其中一份完整内容。修正在 xiaobo._write 使用同目录内各自独立的临时文件，出错清理临时文件。

## 保存与完成的逐库计时

Apple 芯片 Mac，临时空目录、虚构小事项，纯设备模式，关闭 AI worker。预热一轮，随后连续新增并完成 11 件。新增走 manual.add；完成走 Commands.submit、drain、run_action，校验队列结果和最终事项状态。只跳过账号联网门禁，在同一线程排空队列以便测量。结果是中位数，毫秒；括号内是执行的 INSERT、UPDATE、DELETE、REPLACE 语句数。

| 库或阶段 | 保存新事项 | 完成事项 |
| --- | ---: | ---: |
| items.db | 3.32（3） | 3.40（2） |
| state.db | 1.16（6） | 1.33（6） |
| app-commands.db | 未访问 | 4.63（7） |
| xinxiang.db | 未访问 | 2.04（2） |
| activity.db | 未访问 | 0.54（1） |
| inbox.db、ai-usage.db | 未访问 | 未访问 |
| 整条本机路径 | **9.16** | **17.25** |

逐库数累计 Python SQLite 连接、execute、事务退出/提交及关闭调用的耗时，含读回和 WAL 处理，不单独拆出物理磁盘刷新或结果行迭代。总时间另含锁、配置、序列化、快照等。小数据集的中位数不能代表大工作区尾部延迟。

单独验证保存的等待路径：另一线程持有同一把项目文件锁 200 毫秒，manual.add 耗时 **1016.5 毫秒**。state.exclusive_lock 冲突后每隔一秒再取锁，手动保存最多等 30 秒。按钮排查应分别记录等待 matrix.lock、真正持锁时长、事项列表条数和 tasks.json 序列化耗时。现有日志不足以判断本人每次慢操作是否正好遇到这把锁。

## 取舍

保留 items 与 outbox 同事务。高频心跳、用量、按钮回执维持各自写锁，消息与事项对话维持现有语义。仅因文件多而合并，会让新增事项和后台心跳争用同一写锁。低频且需要“恰好处理一次”的 profile_scan、organize_ask 等请求标记是将来合入既有设置库的候选，前提是先定好旧文件兼容、消费回执和回滚。运行端口、短期缓存、凭证没有同样的合并收益。
