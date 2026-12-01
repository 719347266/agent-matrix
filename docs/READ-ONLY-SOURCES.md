# 连接只读资料来源

在「设置 → 数据接入 → 会议与日历、客户或笔记」选择来源。展开来源即可配置。每个来源显示本机当前的接入状态，首次连接时检查能否读取。状态显示上次成功读取的记录数，读取失败会保留上次成功的资料。暂停会保留本机授权，移除会删除此来源的本机授权与资料快照。需要撤销供应商那一侧的授权时，请到该供应商的应用管理页面操作。

在「记忆 → 关于人 → 身边的人」和「记忆 → 关于事情」打开「来源资料」。记录保留原来源和稳定 ID。CRM 客户的公司、商机和往来按供应商的关联 ID 展示。已有本机人物笔记独立保留，小清只引用可唯一匹配的来源背景。

| 来源 | 管理员或本人需要准备 | 可读取的范围 |
| --- | --- | --- |
| Google Workspace | 发布方在 Google Cloud 启用 Calendar API、People API、Drive API，注册桌面 OAuth 客户端，配置同意屏。公开应用请求敏感范围须按官方要求验证；Drive 只读（drive.readonly）是受限范围，公开发布前要过受限范围审核。 | 主日历过去 7 天至未来 30 天，以及账号联系人。使用只读日历事件和联系人范围。Gmail 保持原授权。本人是所有者的 Google 文档（近两年、标题说得出是哪类交付的）：用修订记录判断作者是不是本人（第一版和多数修改是本人才算），导出正文给记忆模板提炼，只读、只在本机（`owndocs._google`、`context_readers.google_docs`）。在加入 Drive 范围之前连接的，要在数据接入里重新连接一次。 [Calendar](https://developers.google.com/workspace/calendar/api/v3/reference/events/list) · [People](https://developers.google.com/people/api/rest/v1/people.connections/list) · [授权审核](https://developers.google.com/identity/protocols/oauth2/production-readiness/sensitive-scope-verification) |
| Microsoft 365 | 发布方在 Microsoft Entra 注册桌面客户端，配置委托权限 Calendars.Read、Contacts.Read、offline_access。部分租户需管理员同意。 | 当前用户的默认日历和默认联系人文件夹。使用 Microsoft Graph 全球服务。 [日历](https://learn.microsoft.com/en-us/graph/api/calendar-list-calendarview?view=graph-rest-1.0) · [联系人](https://learn.microsoft.com/en-us/graph/api/user-list-contacts?view=graph-rest-1.0) |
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

## 国内资料来源

「设置 → 数据接入」将国内和海外来源放在同一组。正常读取间隔为 15 分钟。「立即读取」可立刻检测新的导出文件或企业资料。笔记和 CRM 资料经过 memories.py 进入本机账号的「关于人」或「关于事情」。腾讯会议的记忆条目保存摘要，供会后提取的原文另存本机，沿用已有的逐字稿交给模型许可。

| 来源 | 由谁开通，如何选择范围 | 可用资料与限制 |
| --- | --- | --- |
| 腾讯会议导出 | 本人在腾讯会议下载有权导出的逐字稿或纪要，选择一个专门存放导出的本机文件夹。 | 支持 DOCX、TXT、SRT、Markdown 和有文字层的 PDF。只读取所选文件夹及其子目录。定时发现新文件，按会议号与开始时间识别同场会议。缺少标识的导出可按场次放在单独的文件夹，同场文件使用相同主文件名，例如「例会-逐字稿.srt」与「例会-会议纪要.txt」。无法确定是同场时分别保留。待处理会议优先使用逐字稿，已提取的会议不会重复派活。参会人和时间按文件内已有信息填写。[腾讯会议版本说明](https://meeting.tencent.com/support/version/index.html) |
| 腾讯会议企业接口 | 企业管理员在「企业管理 → 高级 → 企业自建应用」为实际操作者开通历史会议、录制、转写、智能纪要和参会明细的读取权限。先在本机 config.yaml 的 context_oauth_apps.tencent_meeting.app_id 填企业 AppId，再在腾讯会议来源表单的「使用企业自建应用」填 AppId、SdkId、AK、SK 与本人企业用户 ID。较早的应用如未获分配 SdkId 可留空。 | 仅导入本人已结束会议与获准读取录制的交集，回溯近 3 天。优先逐字稿，若接口成功但未提供文字再查智能纪要。权限错误会显示失败。新自建应用需由企业管理员开通并维护 STS 票据，通过企业自己的事件订阅取得，保存在本机限制访问的纯文本文件，在设置里填写该文件位置；每次读取都会重新加载。票据有效期为 6、12 或 24 小时。超级清单不接收公网回调。[企业签名](https://cloud.tencent.com/document/api/1095/42413) · [STS 票据](https://cloud.tencent.com/document/product/1095/127650) · [逐字稿](https://cloud.tencent.com/document/api/1095/65111) · [智能纪要](https://cloud.tencent.com/document/product/1095/109458) |
| 企业微信客户联系 | 企业管理员创建或选定自建应用，在客户联系管理中配置可调用接口的应用、成员可见范围和企业可信 IP。本人在本机填写企业 ID、相应 Secret、获授权成员的 UserID。 | 当前检查的 wecom-cli 只提供内部通讯录命令，客户联系使用企业微信的外部联系人接口。读取所选成员的客户档案、企业标签与跟进成员填写的备注或描述；不读取未选成员的记录。已有企业微信接入和客户联系共计一种来源。[客户列表](https://developer.work.weixin.qq.com/document/path/92113) · [客户详情](https://developer.work.weixin.qq.com/document/path/92114) |
| 纷享销客 | 企业管理员开通 OpenAPI，配置有权只读这四类对象的企业自建应用，取得应用 ID、Secret、企业永久授权码和指定成员的 OpenUserID。 | 使用标准国内开放平台域名，按企业选择商机对象，读取客户、联系人、商机、销售记录。企业自定义字段、私有云地址须另行适配。[开放平台](https://developer.fxiaoke.com/openapi_v2/start/example/old.html) · [对象与字段](https://developer.fxiaoke.com/apl_v2/func-introduce/base/use.html) |
| 销售易 | 企业管理员确认租户开通销售易 v1 API，创建集成连接器、限制集成用户的读权限，在本机填访问令牌。可在 context_oauth_apps.xiaoshouyi 中填写 client_id、client_secret，并登记本机回调以使用账号授权；授权回调必须返回原 state 与刷新令牌。 | 读取客户、联系人、商机及最近 30 天的活动。使用访问令牌接入时，可填写租户的客户、联系人、商机活动对象编号，以这些编号与记录 ID 关联跟进。未提供映射的活动保留为独立记录。手填的访问令牌过期后需更新。[销售易 API 开发手册](https://www.xiaoshouyi.com/wp-content/uploads/2017/01/APIV1.2.9.pdf) |
| 语雀 | 本人在语雀的个人设置中生成可读所选文档的令牌，按「人物资料」和「项目资料」分别填写知识库或文档链接。组织限制应用访问时需由空间管理员开通。 | 只读取列表所选范围；使用整个知识库时分页获取其文档。[语雀开放平台](https://www.yuque.com/yuque/developer) |
| 思源笔记 | 本人在电脑打开思源，取得本机 API 令牌，在来源表单选择已打开的笔记本及资料类型。 | 通过 127.0.0.1:6806 调用本地接口，只读取所选笔记本的 Markdown 文档。[思源内核 API](https://github.com/siyuan-note/siyuan/blob/master/API.md) |

以上企业 API 已按接口契约用模拟服务验证，未使用个人或企业生产账号。腾讯会议导出以合成的真实格式文件验证；扫描件 PDF 需要重新导出文字版本。

## 来源图标

图标随客户端提供。Google Workspace 使用 Google 标识，Microsoft 365 使用微软品牌资源库的产品图标，其余使用发布方在 App Store 提供的应用图标。

| 产品 | 图标来源 |
| --- | --- |
| Google Workspace | [官方页面](https://workspace.google.com/) · [图像](https://www.gstatic.com/images/branding/product/2x/googleg_96dp.png) |
| Microsoft 365 | [官方页面](https://www.microsoft365.com/) · [图像](https://res-1.cdn.office.net/files/fabric-cdn-prod_20230815.002/assets/brand-icons/product/svg/m365_48x1.svg) |
| 腾讯会议 | [官方页面](https://apps.apple.com/cn/app/%E8%85%BE%E8%AE%AF%E4%BC%9A%E8%AE%AE-%E5%A4%9A%E4%BA%BA%E5%AE%9E%E6%97%B6%E8%A7%86%E9%A2%91%E4%BC%9A%E8%AE%AE%E8%BD%AF%E4%BB%B6/id1484048379) · [图像](https://is1-ssl.mzstatic.com/image/thumb/Purple211/v4/3f/de/64/3fde649f-3cad-d123-2d03-4ee8c62379fc/AppIcon-Release-0-0-1x_U007epad-0-9-0-85-220.png/512x512bb.jpg) |
| Salesforce | [官方页面](https://apps.apple.com/us/app/salesforce/id404249815) · [图像](https://is1-ssl.mzstatic.com/image/thumb/Purple221/v4/be/ec/04/beec042b-028b-627f-9d97-1401a9d1220f/SalesforceAppIcon-0-0-1x_U007epad-0-1-0-0-0-85-220.png/512x512bb.jpg) |
| HubSpot | [官方页面](https://apps.apple.com/us/app/hubspot/id1107711722) · [图像](https://is1-ssl.mzstatic.com/image/thumb/Purple211/v4/2d/81/c8/2d81c86e-5d0d-26ff-a9a1-7e19106951f5/AppIcon-0-0-1x_U007epad-0-1-85-220.png/512x512bb.jpg) |
| Zoho CRM | [官方页面](https://apps.apple.com/us/app/zoho-crm-sales-marketing/id444908810) · [图像](https://is1-ssl.mzstatic.com/image/thumb/Purple211/v4/04/bc/12/04bc1266-cdf0-d681-e52a-2c3132ab2078/AppIcon-0-0-1x_U007emarketing-0-8-0-85-220.png/512x512bb.jpg) |
| 纷享销客 | [官方页面](https://apps.apple.com/cn/app/%E7%BA%B7%E4%BA%AB%E9%94%80%E5%AE%A2-%E6%99%BA%E8%83%BD%E5%9E%8Bcrm/id560969504) · [图像](https://is1-ssl.mzstatic.com/image/thumb/Purple211/v4/fe/ea/d0/feead003-b3f1-cc1a-e037-06b048649c4a/AppIcon-0-0-1x_U007emarketing-0-5-0-sRGB-85-220.png/512x512bb.jpg) |
| 销售易 | [官方页面](https://apps.apple.com/cn/app/%E9%94%80%E5%94%AE%E6%98%93crm/id654720925) · [图像](https://is1-ssl.mzstatic.com/image/thumb/Purple221/v4/23/f5/22/23f5220b-457f-b743-eb8e-cffdb835ea6d/AppIcon-0-0-1x_U007emarketing-0-8-0-85-220.png/512x512bb.jpg) |
| Obsidian | [官方页面](https://apps.apple.com/us/app/obsidian-connected-notes/id1557175442) · [图像](https://is1-ssl.mzstatic.com/image/thumb/Purple221/v4/9f/6e/41/9f6e419e-d85c-d3b6-550b-40c51bf9ff26/AppIcon-0-0-1x_U007epad-0-1-85-220.png/512x512bb.jpg) |
| 语雀 | [官方页面](https://apps.apple.com/cn/app/%E8%AF%AD%E9%9B%80-%E6%96%87%E6%A1%A3%E7%AC%94%E8%AE%B0%E5%92%8C%E7%9F%A5%E8%AF%86%E5%BA%93%E5%B7%A5%E5%85%B7/id1601937668) · [图像](https://is1-ssl.mzstatic.com/image/thumb/Purple221/v4/ad/37/98/ad3798bf-ca68-42af-fe7d-0aa5ddc58d72/AppIcon-0-0-1x_U007emarketing-0-8-0-0-85-220.png/512x512bb.jpg) |
| 思源笔记 | [官方页面](https://apps.apple.com/cn/app/%E6%80%9D%E6%BA%90%E7%AC%94%E8%AE%B0/id1583226508) · [图像](https://is1-ssl.mzstatic.com/image/thumb/Purple211/v4/13/af/25/13af2556-5daa-fde3-1118-8c57e73f08c6/logo-0-0-1x_U007epad-0-1-85-220.png/512x512bb.jpg) |
