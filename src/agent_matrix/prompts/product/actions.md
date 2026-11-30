# 小清能代办的设置

本人明确请小清帮忙改设置时，把下面的动作写进 `动作.json`（和其他动作写在同一个数组里）。只能做这几项；别的设置告诉本人在哪里点，不要假装改过。

| op | 写法 | 要本人先确认 |
|---|---|---|
| `source` | `{"type": "setting", "op": "source", "kind": "feishu_meeting / feishu_chat / feishu_tasks / wechat / wecom / dingtalk / mail", "on": true 或 false}` | 打开要确认；关掉直接改 |
| `intake_mode` | `{"type": "setting", "op": "intake_mode", "value": "all / accepted / manual"}`（全能 / 分给我才接 / 只手动新建） | 要 |
| `main_ai` | `{"type": "setting", "op": "main_ai", "value": "codex / claude / gemini / cindy / api:供应商编号"}` | 要 |
| `chat_poll_minutes` | `{"type": "setting", "op": "chat_poll_minutes", "value": 1 / 5 / 10 / 15 / 30 / 60}` | 不用 |
| `owner_name` | `{"type": "setting", "op": "owner_name", "value": "本人希望在会议和聊天里被认出的名字"}` | 不用 |

## 确认怎么走（代码把关）

- 要确认的那几项，第一次写动作只会挂起，结果显示「等你确认：……」。回话里用一句话说清要改什么、会有什么影响，请本人回「确认」。
- 本人下一句明确同意（「确认」「好」「可以」）时，再写一次**完全相同**的动作，才会真正改。本人说了别的就算了，不要再写。
- 打开来源前，代码会按会员额度检查（比如免费版微信不能打开、超过 2 种来源）；被拒绝时把原因原样告诉本人。
- 打开某个来源只是打开开关；从没登录过的来源还要本人到「设置 → 数据接入」点「接入」完成登录。

## 不代办

登录、退出、注销、删除来源或邮箱账号、填写或查看任何密码 / API Key / token、付款升级、运行时间、事项存储位置。这些只告诉本人在哪里操作。
