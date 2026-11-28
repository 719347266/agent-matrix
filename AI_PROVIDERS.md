# 电脑版 AI 供应商接入

核对日期：2026-11-28。以下地址和模型来自各套餐所列官方文档。旧版单供应商配置保留原有值；新增配置使用这里的预设。

## 使用

设置 → AI 引擎 → 添加供应商 → 选供应商、套餐 → 粘贴 Key → 选择模型 → 保存并测试连接 → 设为默认。事项详情的 AI 按钮可单独选已保存的配置。

已保存的 Key 不回传页面，只显示是否填写和末四位。Key 保存在本机 config.yaml（原子替换文件权限 0600），不写入事项、测试记录或日志。

Anthropic 接口仍由本机 Claude Code 执行；Responses 仍由本机 Codex 执行。只有 Chat Completions 的接口通过每次运行独立的本机回环转换器交给 Claude Code，工具执行仍由 Claude Code 完成。转换器监听随机端口且要求短期随机凭证，不保存聊天或 Key。Chat Completions 暂按单轮完整响应转换为 Claude 事件，工具调用可连续执行，但这一接入方式不会逐字显示上游输出。

Chat Completions 接入用于小清内执行；终端里的接入向导须选 Anthropic 或 Responses 接口。原有 Claude Code / Codex 订阅登录不变。

## 地址与模型

接口列：Anthropic=Claude Code，Responses=Codex，Chat Completions=Claude Code 本机兼容转换。未列出的协议表示尚未核实，不代表服务商一定不支持。

### 智谱 GLM

**订阅 · Coding Plan**

- Anthropic: https://open.bigmodel.cn/api/anthropic
- Chat Completions: https://open.bigmodel.cn/api/coding/paas/v4
- Responses: https://open.bigmodel.cn/api/v1
- 模型：glm-5.4[1m]、glm-5.3-flash[1m]
- Key：https://bigmodel.cn/apikey/coding-plan-per
- 个人套餐、团队套餐、按量 API 的新 Key 分开管理，不互通。
- 官方依据：https://docs.bigmodel.cn/cn/coding-plan/tool/claude；https://docs.bigmodel.cn/cn/coding-plan/tool/others

**按量 API**

- Chat Completions: https://open.bigmodel.cn/api/paas/v4
- 模型：glm-5.3、glm-5.3-flash
- Key：https://bigmodel.cn/usercenter/proj-mgmt/apikeys
- 使用模型标准 API Key；按量 Anthropic 地址未单独确认，默认使用 OpenAI 兼容接口。
- 官方依据：https://docs.bigmodel.cn/cn/guide/develop/openai/introduction

### MiniMax

**订阅 · M Plan（原 Coding Plan）**

- Anthropic: https://api.minimax.cn/anthropic
- Chat Completions: https://api.minimax.cn/v1
- 模型：MiniMax-M3.1-Flash
- Key：https://platform.minimax.cn/console/plan
- 同一接口地址；订阅 Key 与按量 Key 不通用。
- 官方依据：https://platform.minimax.cn/docs/m-plan/quickstart；https://platform.minimax.cn/docs/guides/quickstart-preparation

**按量 API**

- Anthropic: https://api.minimax.cn/anthropic
- Chat Completions: https://api.minimax.cn/v1
- 模型：MiniMax-M3.1-Flash
- Key：https://platform.minimax.cn/user-center/basic-information/interface-key
- 官方依据：https://platform.minimax.cn/docs/api-reference/text-anthropic-api；https://platform.minimax.cn/docs/api-reference/text-openai-api

### Kimi（月之暗面）

**订阅 · Kimi Code**

- Anthropic: https://api.kimi.com/coding
- Responses: https://api.kimi.com/coding/v1
- Chat Completions: https://api.kimi.com/coding/v1
- 模型：kimi-for-coding、kimi-for-coding-highspeed
- Key：https://www.kimi.com/code/console
- 会员编程套餐使用独立地址和 Key；高速模型需相应会员档位。
- 官方依据：https://www.kimi.com/code/docs/；https://www.kimi.com/code/docs/third-party-tools/claude-code.html

**按量 API**

- Anthropic: https://api.moonshot.cn/anthropic
- Chat Completions: https://api.moonshot.cn/v1
- Responses: https://api.moonshot.cn/v1
- 模型：kimi-k3.1-pro、kimi-k3.1-pro-highspeed
- Key：https://platform.kimi.com/console/api-keys
- 官方依据：https://platform.kimi.com/docs/get-api-key；https://platform.kimi.com/docs/guide/claude-code-kimi

### 火山方舟

**订阅 · Coding Plan**

- Anthropic: https://ark.cn-beijing.volces.com/api/coding
- 模型：ark-code-latest、doubao-seed-2.1-pro、glm-5.4
- Key：https://ark.volcengine.com/region:cn-beijing/apikey
- 套餐专用地址；仅限支持的编程或智能体工具。OpenAI 套餐地址及 Key 通用性以控制台为准。
- 官方依据：https://www.volcengine.com/docs/82379/1928261；https://ark.volcengine.com/region:cn-beijing/docs/coding-plan-personal-plan-overview

**订阅 · Agent Plan（手动核对）**

- 模型：须从套餐控制台核对
- Key：https://ark.volcengine.com/region:cn-beijing/apikey
- 尚未核实独立 Agent Plan 的地址和模型，请从当前套餐控制台复制；不要套用 Coding Plan 地址。
- 官方依据：https://www.volcengine.com/docs/82379/1330310

**按量 API**

- Responses: https://ark.cn-beijing.volces.com/api/v3
- Chat Completions: https://ark.cn-beijing.volces.com/api/v3
- 模型：doubao-seed-2-1-pro-260915
- Key：https://ark.volcengine.com/region:cn-beijing/apikey
- 使用已开通的模型 ID；Anthropic 按量地址未核实。
- 官方依据：https://www.volcengine.com/docs/82379/1399008

### 阿里云百炼

**订阅 · Coding Plan**

- Anthropic: https://coding.dashscope.aliyuncs.com/apps/anthropic
- Chat Completions: https://coding.dashscope.aliyuncs.com/v1
- 模型：qwen3.7-plus、qwen3.6-plus、kimi-k2.5、glm-5、MiniMax-M2.5
- Key：https://bailian.console.aliyun.com/cn-beijing/subscription/coding-plan
- 仅用 sk-sp- 套餐 Key，与按量地址和 Key 不互通。套餐限编程工具，禁止后台批量 API 调用。
- 官方依据：https://help.aliyun.com/zh/model-studio/coding-plan

**按量 API**

- Anthropic: https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/apps/anthropic
- Chat Completions: https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1
- 模型：qwen4-max
- Key：https://bailian.console.aliyun.com/
- 将地址中的 {WorkspaceId} 换成业务空间 ID；Key 与地址必须属于同一地域。
- 官方依据：https://help.aliyun.com/zh/model-studio/anthropic-api-messages；https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope

### DeepSeek

**按量 API**

- Anthropic: https://api.deepseek.com/anthropic
- 模型：deepseek-flash、deepseek-v4-pro
- Key：https://platform.deepseek.com/api_keys
- 使用开放平台 Key；网页会员不等于 API 额度。
- 官方依据：https://api-docs.deepseek.com/guides/anthropic_api/

### 腾讯混元

**按量 API**

- Chat Completions: https://api.hunyuan.cloud.tencent.com/v1
- 模型：hunyuan-turbos-latest
- Key：https://console.cloud.tencent.com/hunyuan/start
- 使用混元 API Key，不是 SecretId/SecretKey。旧平台保留已购服务；新账号请在 TokenHub 核对地址和 Key。Anthropic 地址未核实。
- 官方依据：https://cloud.tencent.com/document/product/1729/111007

### 硅基流动

**按量 API**

- Anthropic: https://api.siliconflow.cn
- Chat Completions: https://api.siliconflow.cn/v1
- 模型：deepseek-ai/DeepSeek-V4-Flash、moonshotai/Kimi-K2.7-Code
- Key：https://cloud.siliconflow.cn/account/ak
- 同一 Key；模型须以当前账号可用列表为准。
- 官方依据：https://docs.siliconflow.cn/docs/api/messages-post；https://docs.siliconflow.cn/docs/api/chat-completions-post

### OpenRouter

**按量 API**

- Anthropic: https://openrouter.ai/api
- Responses: https://openrouter.ai/api/v1
- Chat Completions: https://openrouter.ai/api/v1
- 模型：~openai/gpt-sol-latest、~anthropic/claude-sonnet-latest
- Key：https://openrouter.ai/settings/keys
- 各协议共用 OpenRouter Key。
- 官方依据：https://openrouter.ai/docs/quickstart

### OpenAI

**按量 API**

- Responses: https://api.openai.com/v1
- 模型：gpt-6.2-astra
- Key：https://platform.openai.com/api-keys
- ChatGPT 订阅请使用上方 Codex 登录；API 单独计费。
- 官方依据：https://developers.openai.com/api/docs/quickstart

## 已验证与边界

- 14 个无需账号信息即可确定的套餐默认地址，均实际发送了一次虚构内容、故意无效 Key 的最小请求，并收到可识别的认证失败。未使用真实 Key，未发送用户数据；这不能证明真实账号余额、模型权限或整轮任务可用。
- 百炼按量接口需要当前业务空间 ID 和地域，因此没有用占位地址发请求。
- 火山 Agent Plan 独立地址、模型和 Key 与 Coding Plan 的关系尚未核实；保留手动配置入口，不预填猜测值。火山 Coding Plan 的 OpenAI 地址也未写入预设。
- 智谱按量、火山按量、混元的 Anthropic 地址未核实；使用已核实的其他协议。
- 腾讯官方文档说明新模型服务迁移 TokenHub；当前混元预设适用于原已购服务。新账号应先在 https://console.cloud.tencent.com/tokenhub 核对新服务地址和 Key。
- 百炼 Coding Plan 官方限制编程工具场景并禁止后台批量 API 调用；火山套餐也限定支持的编程或智能体工具。订阅套餐不能被当作通用按量额度；用于自动整理、后台批量工作前，应确认套餐允许该用途，否则选择按量 API。
- 模型与套餐会变动。成功的连接测试仅验证此刻地址、Key 和模型的最小请求，不代表所有工具、多模态或长上下文参数均兼容。
