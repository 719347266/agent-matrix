# 超级清单云端 API（v1）

本文件是中文接口契约；请求字段的机器可读定义见运行服务的 `/openapi.json`，可交互文档见 `/docs`。所有数据属于当前访问凭证的账号，不接受客户端指定同步数据的 `user_id`。开发示例均为虚构数据。

## 通用约定

- 除验证码、登录、刷新、公钥、健康检查和 OAuth 占位外，传 `Authorization: Bearer ACCESS_TOKEN`。
- 登录后先 `POST /v1/devices` 登记当前设备；同步、指令、附件、推送、微信/会议额度要求已绑定设备。账号、会员、点数、导出、设备管理只需登录。
- 写清单要求账号不在注销冷静期、设备没有超额只读；功能开关和手机操作许可由配置决定。默认三档功能全开，设备数不限。
- 时间为 ISO 8601 UTC；字节为整数。`null` 额度代表不限；所有错误文案都是中文。JSON 不接受未声明字段，默认最多 4 MB，批次最多 100 条。
- 通常成功 HTTP 200；`/sync/push` 在 HTTP 200 中逐条报告成功/冲突/拒绝，必须逐条检查。
- 通用错误：401 未登录/令牌过期或撤销；403 设备未登记/只读/权限或注销限制；404 当前账号不存在该对象（不透露是否属于别人）；422 格式错误；429 限频；500/503 暂时失败。格式：

```json
{"error":{"code":"STORAGE_LIMIT","message":"云端存储额度不足，请先清理不再需要的数据或调整会员档位；本次内容请保留在待同步，已有数据不会删除"}}
```

- 返回的 `warnings` 形如 `[{"resource":"monthly_meetings","used":8,"limit":10,"message":"本月会议场数已达到额度的 80%"}]`。提醒不自动删除数据。
- 单对象路径传返回的 id。常规分页 `limit` 默认 100、1–500；按 id 分页的 `after_id` 初始为空；返回 `has_more` 和 `next_after_id`。在分页同时写入新对象时，重新刷新列表；清单一致性使用专门的同步游标，不拿普通列表分页做同步。

## 登录

| 方法与路径 | 参数 | 返回 | 额外错误/规则 |
|---|---|---|---|
| POST `/v1/auth/code` | JSON `channel=email/phone`、`destination` | `message, expires_in` | 429 限频；503 未配置/发送失败。不回传验证码 |
| POST `/v1/auth/login` | 上述两字段 + 六位字符串 `code` | `access_token, refresh_token, token_type, expires_in, device_id, user_id, deletion_at` | 400 `CODE_INCORRECT/CODE_EXPIRED`；新账号自动创建并试用 premium 14 天 |
| POST `/v1/auth/refresh` | JSON `refresh_token` | 新访问/刷新凭证、`expires_in, device_id` | 401 旧刷新凭证重放会撤销这次会话；客户端必须原子替换、串行刷新 |
| POST `/v1/auth/logout` | 无 | `message` | 立即撤销本次访问和刷新凭证 |
| POST `/v1/auth/logout-all` | 无 | `message` | 撤销账号所有会话，设备记录保留 |
| POST `/v1/auth/oauth/{provider}` | 路径 `apple/google`，无正文 | 501 中文错误 | 其它 provider 返回 404；未实现真实 OAuth |

邮箱去除空白并转小写；手机号必须是带 `+` 国家区号的 E.164 格式。默认验证码 5 分钟有效、同目标每 60 秒最多 1 次、每小时 5 次、每个 IP 每小时 30 次，最多尝试 5 次；验证本身也按 IP 限频。配置可调。验证码以带服务密钥的摘要保存，只能用一次。默认访问令牌 15 分钟、会话最长 30 天，刷新不延长绝对会话期限。

## 设备与会员

设备对象：`id, kind, name, last_seen, online, revoked_at, read_only`。`kind=desktop/mobile`；在线定义为最近 120 秒有认证访问，不表示电脑一定能执行任务。

| 方法与路径 | 参数 | 返回 | 额外错误/规则 |
|---|---|---|---|
| POST `/v1/devices` | JSON `kind`、`name`（1–80 字符） | `device, device_token, usage, limits, warnings` | 首次返回 device_token，请保存在系统钥匙串；重复登记不再返回；409 设备数量超额；同会话同类设备重复登记返回原设备 |
| POST `/v1/devices/{device_id}/bind` | JSON `device_token`；新登录的 Bearer | `device,usage,limits,warnings` | 403 恢复凭证无效/设备已撤销；409 会话已绑另一设备；保留原设备 id 与排队指令 |
| GET `/v1/devices` | 无 | `devices, usage, limits, warnings` | 只列本人设备，包括已撤销记录 |
| PATCH `/v1/devices/{device_id}` | JSON `name` | 设备对象 | 404 非本人设备 |
| DELETE `/v1/devices/{device_id}` | 无 | `message` | 撤销该设备会话/推送令牌，并取消它的未完成指令 |
| POST `/v1/devices/heartbeat` | 无 | 当前设备对象 | 建议电脑每 60 秒调用；服务端记录最近在线 |
| GET `/v1/membership` | 无 | `plan, subscription, limits, usage, warnings, credits, billing` | 自动应用已到期的降级或取消 |
| GET `/.well-known/entitlement-key` | 无，公开 | `kid, algorithm=EdDSA, region, public_key_pem` | 只公开公钥 |
| POST `/v1/membership/entitlement` | 无 | `credential, expires_at` | 只发给额度内已登记电脑；有效期最长 7 天，并受订阅/预定降级时间限制 |

订阅对象：`plan, channel, trial, expires_at, billing_interval, period_started_at, period_ends_at, scheduled_plan, scheduled_at, pending_channel, pending_interval, cancel_at_period_end`。`billing_interval=monthly/yearly`。只有管理员 CLI 改订阅，没有公开付费或改档接口。等级由配置 rank 决定；升级立即生效，降级/取消周期末生效；没有自动续费。

默认档位：免费微信 5 个、会议每月 10 场、1 GB；基础 50 个、60 场、20 GB；高级不限微信和会议、100 GB、允许未来云端运行。设备、其它来源和手机功能全开，订阅默认不附赠自营 AI 点数。参考价格在配置里：基础 ¥9.9/月或 ¥99/年，高级 ¥29/月或 ¥299/年，尚未接收款。

## 微信与会议额度

这些接口只传业务 id，**不接收微信钥匙、聊天凭据、会议正文**。自然月使用 `CLOUD_BILLING_TIMEZONE`（默认 UTC，国内部署建议 Asia/Shanghai）。额度保留在服务端数据库，并发调用不会越限。

| 方法与路径 | 参数 | 返回 | 额外错误/规则 |
|---|---|---|---|
| GET `/v1/quotas/wechat` | 查询 `after_id, limit` | `used, limit, selection_required, message, conversations, has_more, next_after_id, warnings` | 每项 `conversation_id, allowed_to_read`；超额后所有读取资格暂停，待用户自行选择保留哪些 |
| POST `/v1/quotas/wechat` | JSON `conversation_id`，1–200 字符，只允许字母数字 `_.:@-` | `conversation_id, allowed_to_read, used, limit, selection_required, message, warnings` | 只允许电脑调用；409 `WECHAT_LIMIT`；已存在不重复占额度 |
| DELETE `/v1/quotas/wechat/{conversation_id}` | 无 | `message, used, limit, selection_required` | 手机/电脑都可移除；404 不属于当前集合。只移除读取授权，不删除已有事项/对话 |
| GET `/v1/quotas/meetings` | 无 | `month, used, limit, remaining, warnings` | 不限时剩余额度为 null |
| POST `/v1/quotas/meetings/claim` | JSON `meeting_id`，1–200 字符，只允许字母数字 `_.:@-` | `claim_id, meeting_id, claimed_month, replayed, quota` | 只允许电脑调用；409 `MEETING_LIMIT`；同场会议稳定 id 重试不重复计数，跨月重试仍复用原申请 |

电脑版每次开始读微信前核对会话集合/资格；降级超额不会擅自删除任何授权记录，由用户挑选后 DELETE 移除。会议在整理前先申请场次；申请失败时保留本机未整理队列，下月 1 日重置后重试。整理执行失败也应复用同一个 meeting_id，已申请场次不会因重试再扣。这里不是 AI 扣点，自带 AI 免费但仍受微信/会议产品额度约束。

## 点数与点数包

客户端能查询，不能决定扣点。平台 AI 执行服务在运行前扣点；自带 AI 填 `byo` 记零点，默认三档自带 AI 不限。点数包由管理员 CLI 发放，任意档位可拥有多个包、余额叠加。默认发放有效至本月月底（沿用“不结转”要求），管理员可显式设有效期或永久；最终商业有效期可改配置。

| 方法与路径 | 参数 | 返回 | 额外错误/规则 |
|---|---|---|---|
| GET `/v1/credits` | 无 | `month, timezone, used, limit, remaining, monthly_limit, monthly_used, monthly_remaining, package_remaining, active_used, resets, operation_costs, warnings` | `used` 是当月实际消费；`active_used` 是当前有效额度内已使用点数，用于 80% 提醒 |
| GET `/v1/credits/packages` | 查询 `after_id, limit` | `packages, has_more, next_after_id` | 只列本人包；每项 `id, request_id, credits, remaining, channel, created_at, expires_at`，也包含已过期记录 |
| GET `/v1/credits/ledger` | 查询 `month=YYYY-MM`（默认本月）、`after_id, limit` | `month, entries, has_more, next_after_id` | 每项见下方账本格式 |
| POST `/internal/credits/debit` | 仅可信服务头 `X-Service-Key`；JSON `user_id, request_id, operation, provider, quantity` | `entry, balance, replayed, warnings` | 401 非服务调用/未配置；409 点数不足/重复编号内容不同；422 未配置操作 |

`operation` 取配置表，目前 `chat` 30 点、`morning_brief` 30 点、`useful_email_sync` 3 点。`provider=hosted/byo`；`quantity` 默认 1，1–1,000,000。只有可信服务决定 provider；普通用户 Bearer 凭证不能调用内部扣点，也不能通过上报 provider 绕过真实收费。

账本项：`id, request_id, month, operation, provider, quantity, unit_price, credits, monthly_credits, created_at`。`monthly_credits` 表示本次扣在档位月度额度的部分，其余记录到具体点数包分摊表。先用月度额度，再按到期先后扣独立包。幂等编号在整个账号生命周期内唯一，跨月重放不会再扣。功能开关可全开，点数不足只暂停平台 AI，不影响数据读写和自带 AI。

档位月度点数仍保留为配置能力，默认三档均为 0；如果以后按月给点，月初自然重新使用新月份上限，旧月不结转，年付也按月。点数包按明确有效期独立生效，升降会员不会清空包。当前不开通真实购买、加量支付或自动退款。

## 清单同步

记录对象：

```json
{"id":"fictional-item-1","kind":"item","version":1,"updated_at":"2026-11-28T12:00:00+00:00","deleted":false,"deleted_at":null,"device_id":"SERVER_DEVICE_ID","content":{"title":"虚构测试事项","description":"","status":"todo","due_at":null,"project_id":null,"person_ids":[],"source":null,"source_reference":null,"original_text":"","attachment_ids":[]}}
```

`id/mutation_id` 1–80 字符，只允许字母数字 `_.:-`，建议 UUID。类型不能原地改变。content 白名单：

| kind | 必填 | 选填与限制 |
|---|---|---|
| item | `title`，最多 500 字符 | `description, original_text` 各 32,000 字符；`status=todo/in_progress/done/cancelled/awaiting_review`；`due_at` 时间字符串/null；`project_id`；`person_ids` 最多100；`source` 标识最多64，仅小写字母数字下划线横线；`source_reference` 最多500；`attachment_ids` 最多100 |
| message | `conversation_id, role=user/assistant/system, text` | text 最多32,000；`item_id, attachment_ids` |
| project | `name` 最多500 | `description` 最多32,000；`status=active/archived` |
| person | `name` 最多200 | `notes` 最多32,000；`organization` 最多500 |
| deliverable | `title` 最多500 | `item_id, text, attachment_ids`；`status=draft/awaiting_review/accepted/rejected` |

关联项目/人员/事项必须先同步且属于本人；附件必须先完成上传。不允许任意扩展字段或嵌套“来源配置”。未来客户端增加业务字段必须明确升级服务 schema。

| 方法与路径 | 参数 | 返回 | 额外错误/规则 |
|---|---|---|---|
| POST `/v1/sync/push` | JSON `changes`，1–100 项：`mutation_id,id,kind,base_version>=0,operation,content` | `results,cursor,usage,limits,warnings` | operation 默认 upsert，可 delete/restore；后两者不传 content。逐条结果见下方 |
| GET `/v1/sync/pull` | 查询 `cursor>=0`（默认0）、`limit` | `changes:[{cursor,record}],next_cursor,has_more,server_cursor,usage,limits,warnings` | 410 `CURSOR_EXPIRED` 需全量快照；400 游标超前 |
| GET `/v1/sync/snapshot` | 查询 `after_id`（默认空）、`limit` | `records,next_after_id,has_more,cursor` | 含墓碑；保存**第一页**的 cursor，全部翻完从它拉增量，按版本合并 |
| GET `/v1/records/{record_id}` | 无 | 记录对象 + `read_only` | 404 不存在或属于别人 |
| GET `/v1/records/{record_id}/history` | 查询 `before_cursor>=1`（可选）、`limit` | `changes:[{cursor,record}],has_more` | 按游标倒序；下一页 before_cursor 传上一页最后一个 cursor；只返回恢复窗口内历史 |

逐条成功：`{id,mutation_id,status:"accepted",version,cursor}`；幂等重试多出 `replayed:true`。

逐条冲突：`{id,mutation_id,status:"conflict",message,current}`；current 是云端记录或 null，不保存本次修改。

逐条拒绝：`{id,mutation_id,status:"rejected",error:{code,message}}`。常见代码：`MUTATION_REUSED`、`KIND_IMMUTABLE`、`RECOVERY_EXPIRED`、`RESTORE_REQUIRED`、`ALREADY_DELETED`、`REFERENCE_INVALID`、`ATTACHMENT_INVALID`、`STORAGE_LIMIT`、`RECORD_READ_ONLY`。旧配置模式还可能有 `SOURCE_LIMIT/PLAN_OPERATION`。失败项不占用 mutation_id，可修正后重试；冲突合并后的新修改用新 mutation_id。

游标只属于当前账号和部署区域。删除保留墓碑；超恢复期清空正文，不复用 id。云端不会自动合并冲突，不按客户端时间覆盖其他设备。

## 附件

附件对象：`id,filename,content_type,size_bytes,state,deleted_at,expires_at`。state 为 pending/ready。文件名最多255字符，不允许路径分隔符和控制字符；Content-Type 最多100字符，默认 application/octet-stream。

| 方法与路径 | 参数 | 返回 | 额外错误/规则 |
|---|---|---|---|
| POST `/v1/attachments` | JSON `filename,size_bytes>=1,content_type?` | `attachment,upload,usage,limits,warnings` | 413 单文件超默认50MB；409 存储不足；立即预留额度，上传授权默认30分钟 |
| PUT `/v1/attachments/{attachment_id}/upload` | 仅磁盘模式；Bearer、Content-Length 和二进制正文 | `message` | 长度须与申请完全一致；400/413 大小不符；409 过期/已完成 |
| POST `/v1/attachments/{attachment_id}/complete` | 无 | `attachment,usage,limits,warnings` | 409 文件未到/大小不符/超额/过期；ready 可安全重试 |
| GET `/v1/attachments` | 查询 `after_id,limit` | `attachments,has_more,next_after_id` | 含 pending 和回收站，供客户端展示和导出 |
| GET `/v1/attachments/{attachment_id}/download` | 无 | 二进制流，强制附件下载 | 404 不可用/非本人；503 存储故障；不回传对象存储读凭证 |
| DELETE `/v1/attachments/{attachment_id}` | 无 | `attachment,message` | 软删；恢复期内仍占空间，不删除引用它的事项 |
| POST `/v1/attachments/{attachment_id}/restore` | 无 | `attachment` | 409 未删除/未完成/超恢复期 |

磁盘上传目标：`{method:"PUT",url,headers,requires_bearer:true}`。S3 目标：`{method:"POST",url,fields,requires_bearer:false}`，按预签名表单上传文件；只写 pending/ 临时键且校验大小。调用 complete 后复制到不可变正式键，旧上传地址不能改已完成附件。临时键在授权到期后清理。不要把自己的 Bearer 传给 S3。

## 手机到电脑指令

指令对象：`id,request_id,target_device_id,action,payload,status,progress,result,created_at,expires_at,lease_until`。status：queued/running/succeeded/failed/cancelled/expired。

| 方法与路径 | 参数 | 返回 | 额外错误/规则 |
|---|---|---|---|
| POST `/v1/commands` | 手机 JSON `request_id,target_device_id,action=send_to_ai/chat,payload,expires_in_seconds?` | 指令对象 | payload 包含 text（≤32000）、可选 item_id/conversation_id；默认86400秒，范围60–604800；404目标非本人；409目标非电脑/撤销/请求编号复用 |
| GET `/v1/commands` | 查询 `after_id,limit` | `commands,has_more,next_after_id` | 只列本人；读取时更新过期状态 |
| POST `/v1/commands/claim` | 电脑，无正文 | `{command,lease_token}` 或 `{command:null}` | 只目标电脑领取，租约5分钟，到期可重新领取；不可越过绝对过期时间 |
| GET `/v1/commands/{command_id}` | 无 | 指令对象 | 手机查看进度；电脑执行副作用前可检查取消状态 |
| POST `/v1/commands/{command_id}/report` | 目标电脑 JSON `lease_token,status=running/succeeded/failed,progress=0..100,result?` | 指令对象 | 403非目标电脑；409租约旧/到期/取消；进度不倒退，成功自动100；result 最多32000 |
| POST `/v1/commands/{command_id}/cancel` | 无 | 指令对象 | 取消 queued/running；结束状态保持原状；旧租约回报被拒绝 |

request_id 在该账号的指令记录存续期内去重；已结束指令在其到期30天后由维护清理。队列最多10,000条防无限堆积。租约不保证外部动作恰好一次，电脑需持久化 command.id 去重；执行中每分钟回报进度并检查取消。指令排队本身不扣 AI 点数；由可信 AI 服务在真实执行前扣点。

## 推送

| 方法与路径 | 参数 | 返回 | 额外错误/规则 |
|---|---|---|---|
| PUT `/v1/push/token` | 手机 JSON `provider,token` | `message,provider` | provider=apns/fcm/huawei/xiaomi/oppo/vivo/honor；token 8–512字符；每设备一个登记 |
| DELETE `/v1/push/token` | 无 | `message` | 只删除当前设备的令牌 |
| POST `/v1/push/test` | 无 | `message,delivery_mode` | 404未登记；503正式适配器未配；开发模式只写事件日志，不真实发送 |

推送令牌是云服务自身必要凭据，只放专表，不作为同步记录返回，也不写到日志。业务事件发送能力保留在 PushSender 接口，本期没有接任何实际推送厂商。

## 账号、导出、注销与运维

| 方法与路径 | 参数 | 返回 | 额外错误/规则 |
|---|---|---|---|
| GET `/v1/account` | 无 | `id,identity,channel,created_at,deletion_at` | 不返回任何令牌摘要 |
| GET `/v1/account/export` | 无 | `application/zip` 下载 | data.json（账号、订阅、清单、历史、设备、指令、附件清单、点数账本/包/分摊、微信授权、会议申请）+ attachments/{id} 文件；503任一附件读取失败，不静默漏数据 |
| POST `/v1/account/deletion` | JSON `confirmation:"确认注销超级清单账号"` | `deletion_at,message` | 默认7天冷静期；重复申请不延长；期间只读/导出/撤销 |
| DELETE `/v1/account/deletion` | 无 | `message` | 冷静期内撤销；到期后403，不能借撤销复活已清理账号 |
| GET `/health` | 无，公开 | `status:"ok",region` | 检查数据库连接 |

冷静期到期后账号即不可登录；维护进程每十分钟清理一次，附件先删除成功，再级联删除账号关联表、验证码及身份限频数据。对象存储故障保留数据库以便重试，日志不写个人数据。云备份和 S3 历史版本的最终销毁由部署策略负责，见 README。导出不包含访问/刷新凭证、验证码、推送令牌、对象存储授权。
