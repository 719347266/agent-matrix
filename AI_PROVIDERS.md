# AI 供应商接入地址

以 `src/agent_matrix/api_providers.py` 为准（本文件由它生成，2026-11-29 与 Cindy 内置的供应商目录及各家官方文档对齐）。

| 供应商 | 套餐 | 默认格式 | Anthropic | OpenAI Responses | Chat Completions | 拿 Key |
|---|---|---|---|---|---|---|
| 智谱 GLM | 订阅 · Coding Plan | Anthropic | https://open.bigmodel.cn/api/anthropic | https://open.bigmodel.cn/api/v1 | https://open.bigmodel.cn/api/coding/paas/v4 | https://bigmodel.cn/apikey/coding-plan-per |
| 智谱 GLM | 按量 API | Anthropic | https://open.bigmodel.cn/api/anthropic | — | https://open.bigmodel.cn/api/paas/v4 | https://bigmodel.cn/usercenter/proj-mgmt/apikeys |
| MiniMax | 订阅 · M Plan（原 Coding Plan） | Anthropic | https://api.minimaxi.com/anthropic | https://api.minimaxi.com/v1 | https://api.minimaxi.com/v1 | https://platform.minimaxi.com/user-center/basic-information/interface-key |
| MiniMax | 按量 API | Anthropic | https://api.minimaxi.com/anthropic | https://api.minimaxi.com/v1 | https://api.minimaxi.com/v1 | https://platform.minimaxi.com/user-center/basic-information/interface-key |
| Kimi | 订阅 · Kimi Code | Anthropic | https://api.kimi.com/coding | https://api.kimi.com/coding/v1 | https://api.kimi.com/coding/v1 | https://www.kimi.com/code/console |
| Kimi | 按量 API | Anthropic | https://api.moonshot.cn/anthropic | https://api.moonshot.cn/v1 | https://api.moonshot.cn/v1 | https://platform.kimi.com/console/api-keys |
| 火山方舟 | 订阅 · Coding Plan | Anthropic | https://ark.cn-beijing.volces.com/api/coding | https://ark.cn-beijing.volces.com/api/coding/v3 | https://ark.cn-beijing.volces.com/api/coding/v3 | https://ark.volcengine.com/region:cn-beijing/apikey |
| 火山方舟 | 订阅 · Agent Plan | Anthropic | https://ark.cn-beijing.volces.com/api/plan | https://ark.cn-beijing.volces.com/api/plan/v3 | https://ark.cn-beijing.volces.com/api/plan/v3 | https://ark.volcengine.com/region:cn-beijing/apikey |
| 火山方舟 | 按量 API | OpenAI Responses | — | https://ark.cn-beijing.volces.com/api/v3 | https://ark.cn-beijing.volces.com/api/v3 | https://ark.volcengine.com/region:cn-beijing/apikey |
| 阿里云百炼 | 订阅 · Coding Plan | Anthropic | https://coding.dashscope.aliyuncs.com/apps/anthropic | — | https://coding.dashscope.aliyuncs.com/v1 | https://bailian.console.aliyun.com/cn-beijing/subscription/coding-plan |
| 阿里云百炼 | 订阅 · Token Plan | Anthropic | https://token-plan.cn-beijing.maas.aliyuncs.com/apps/anthropic | https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1 | https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1 | https://bailian.console.aliyun.com/ |
| 阿里云百炼 | 按量 API | Anthropic | https://dashscope.aliyuncs.com/apps/anthropic | https://dashscope.aliyuncs.com/compatible-mode/v1 | https://dashscope.aliyuncs.com/compatible-mode/v1 | https://bailian.console.aliyun.com/?apiKey=1 |
| DeepSeek | 按量 API | Anthropic | https://api.deepseek.com/anthropic | https://api.deepseek.com | https://api.deepseek.com | https://platform.deepseek.com/api_keys |
| 腾讯云 | 订阅 · Coding Plan | Anthropic | https://api.lkeap.cloud.tencent.com/coding/anthropic | — | https://api.lkeap.cloud.tencent.com/coding/v3 | https://console.cloud.tencent.com/lkeap |
| 小米 MiMo | 订阅 · Token Plan | Anthropic | https://token-plan-cn.xiaomimimo.com/anthropic | https://token-plan-cn.xiaomimimo.com/v1 | https://token-plan-cn.xiaomimimo.com/v1 | https://platform.xiaomimimo.com/token-plan |
| 小米 MiMo | 按量 API | Anthropic | https://api.xiaomimimo.com/anthropic | https://api.xiaomimimo.com/v1 | https://api.xiaomimimo.com/v1 | https://platform.xiaomimimo.com |
| 硅基流动 | 按量 API | OpenAI Chat Completions | — | — | https://api.siliconflow.cn/v1 | https://cloud.siliconflow.cn/account/ak |
| OpenRouter | 按量 API | OpenAI Responses | https://openrouter.ai/api | https://openrouter.ai/api/v1 | https://openrouter.ai/api/v1 | https://openrouter.ai/settings/keys |
| OpenAI | 按量 API | OpenAI Responses | — | https://api.openai.com/v1 | — | https://platform.openai.com/api-keys |
| Google Gemini | 按量 API | OpenAI Chat Completions | — | — | https://generativelanguage.googleapis.com/v1beta/openai | https://aistudio.google.com/apikey |

说明：模型列表在填好地址和 Key 后自动从供应商拉取；预设里的模型只作推荐。阿里云百炼、火山方舟的 Coding Plan 限编程工具使用，不适合后台批量任务。
