# 连接只读资料来源

在「设置 → 数据接入 → 日历、客户与笔记」选择来源。首次连接会检测能否实际读取。状态显示上次成功读取的记录数，读取失败会保留上次成功的资料。暂停会保留本机授权，移除会删除此来源的本机授权与资料快照。需要撤销供应商那一侧的授权时，请到该供应商的应用管理页面操作。

在「记忆 → 关于人 → 身边的人」和「记忆 → 关于事情」打开「来源资料」。记录保留原来源和稳定 ID。CRM 客户的公司、商机和往来按供应商的关联 ID 展示。已有本机人物笔记独立保留，小清只引用可唯一匹配的来源背景。

| 来源 | 管理员或本人需要准备 | 可读取的范围 |
| --- | --- | --- |
| Google Workspace | 发布方在 Google Cloud 启用 Calendar API、People API，注册桌面 OAuth 客户端，配置同意屏。公开应用请求敏感范围须按官方要求验证。 | 主日历过去 7 天至未来 30 天，以及账号联系人。使用只读日历事件和联系人范围。Gmail 保持原授权。 [Calendar](https://developers.google.com/workspace/calendar/api/v3/reference/events/list) · [People](https://developers.google.com/people/api/rest/v1/people.connections/list) · [授权审核](https://developers.google.com/identity/protocols/oauth2/production-readiness/sensitive-scope-verification) |
| Microsoft Workspace | 发布方在 Microsoft Entra 注册桌面客户端，配置委托权限 Calendars.Read、Contacts.Read、offline_access。部分租户需管理员同意。 | 当前用户的默认日历和默认联系人文件夹。使用 Microsoft Graph 全球服务。 [日历](https://learn.microsoft.com/en-us/graph/api/calendar-list-calendarview?view=graph-rest-1.0) · [联系人](https://learn.microsoft.com/en-us/graph/api/user-list-contacts?view=graph-rest-1.0) |
| Notion | 工作区管理员创建内部集成，启用 Read content，将所选页面分享给集成。本人按人物或项目填写页面 ID。 | 只读取指定页面及其文本块，跳过其他页面、数据库和引用的同步块。原先的事项备份单独配置。 [权限](https://developers.notion.com/reference/capabilities) |
| Obsidian | 本人选择本机或已下载到本机的 iCloud 笔记库或文件夹。 | 读取 Markdown，跳过隐藏目录、符号链接和目录联接。含 YAML 属性 type: person 或 type: contact 的笔记进入「关于人」，其余笔记进入「关于事情」。每条展示最多 4000 字符的背景摘要。 |
| Salesforce | 企业管理员创建 External Client App，允许授权码、PKCE 与刷新令牌。Salesforce 的 api 范围较宽，应通过集成用户的对象权限落实只读。 | 联系人、公司、商机、最近 30 天更新的任务和会议。[应用注册](https://developer.salesforce.com/docs/platform/sfdx-dev/guide/sfdx-dev-auth-eca.html) |
| HubSpot | 管理员可直接创建只读 private app token。开发者也可用已登记 localhost 回调的测试 OAuth 应用。公开发布 OAuth 应用需另行满足 HubSpot 的 HTTPS 和分发要求。 | 联系人、公司、商机、最近 30 天的电话、会议和邮件记录及其关联。[OAuth](https://developers.hubspot.com/changelog/v1-oauth-api-deprecation) · [本机回调限制](https://developers.hubspot.com/changelog/2018-03-05-oauth2-redirect-uri-served-over-http-localhost) |
| Zoho CRM | 发布方在 Zoho API Console 注册应用，在账号对应的数据中心开通。跨区发行须启用多数据中心并配置相应客户端凭证。 | 联系人、公司、商机、最近 30 天更新的任务、通话和活动。可选中国、美国、欧洲、印度、澳大利亚、日本、加拿大或沙特数据中心。[应用注册](https://www.zoho.com/crm/developer/docs/api/v8/register-client.html) · [授权](https://www.zoho.com/crm/developer/docs/api/v8/auth-request.html) |

## 配置 OAuth 应用

在本机受保护的 config.yaml 中设置 context_oauth_apps。来源键为 google_workspace、microsoft_workspace、salesforce、hubspot、zoho。Zoho 可按数据中心分别配置 zoho.cn、zoho.eu 等键，界面只列可用区。每个键对应 client_id 与该应用类型需要的 client_secret。缺少配置时，设置页会说明需要先注册开发者应用。默认回调是 http://localhost:47865/oauth/context，使用自定义端口时登记对应回调。回调按本机工作区、登录账号、一次性 state 校验。Google、Microsoft、Salesforce 同时使用 S256 PKCE。客户端密钥只供管理该电脑的人配置，分发安装包不携带共享密钥。

日历会出现在本机日程，工作时间内可产生去重的会前准备和会后跟进提示。跟进提示来自会议时间及已有资料，会议决议仍以实际纪要为准。每个启用的来源种类分别计入会员来源数，达到上限沿用原有选择流程。已暂停自动接入或下班时，后台停止这些资料的定时读取。正常间隔 15 分钟，失败逐步退避。账号令牌收在本机受保护的 state/cloud 下，读取结果按账号、来源和记录 ID 存放在本机数据库，账号服务只沿用原有会员计量。

Gmail 的受限 OAuth 范围有独立审核，服务端存储或传输受限数据时还可能需要安全评估。新增 Google 日历和联系人授权不请求 Gmail 范围。[Google 受限范围要求](https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification)

## 验证范围

自动化验收使用虚构的 HTTP 响应、临时笔记库和本机 SQLite，覆盖读取、分页、OAuth、停用、移除、额度、跨账号隔离和资料引用。尚未使用供应商正式组织、用户日历或 CRM 数据验收。
