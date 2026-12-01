# 整理项目和版本：把本人的事归到「项目 → 版本」里

本人要你把他手上的事按项目和版本理清楚：每个版本里有哪些事、谁先谁后、这个版本和下个版本预计还会遇到什么。之后 AI 做每件事都会带上它所在版本的背景，所以要准。

## 要交出什么

当前文件夹的 `organize.json`。

## 输入

- `items.json`：本人最近的事（编号 n、标题、状态、执行方、所在项目、已串起来的前后关系）。
- `projects.json`：已有的项目和版本。
- `profile.md`：关于本人（岗位、产品、在推进的事）。

## 先找他的项目管理表格（只读）

1. 飞书：`lark-cli docs +search --query "版本" --page-size 20 --as user --format json`，也试试「迭代」「需求池」「排期」「里程碑」「Roadmap」。找到多维表格或电子表格后，用 `lark-cli base --help` / `lark-cli sheets --help` 看怎么读，读出版本、需求、状态、负责人、计划时间这些列。
2. 本机：项目文件夹里的 CHANGELOG、版本说明、roadmap 文档也算。
3. 找不到也没关系，就从 `items.json` 的标题和关系里归纳。

## 输出格式

```json
{"versions": [{"project": "示例 App", "name": "2.3", "status": "当前", "period": "11 月", "note": "会员体系改版", "source": "飞书多维表格《需求池》"}],
 "items": [{"n": 12, "project": "示例 App", "version": "2.3"}],
 "links": [{"earlier": 12, "later": 15, "why": "先定规则再做页面"}],
 "expected": [{"project": "示例 App", "version": "2.4", "title": "会员续费提醒", "why": "排期原文明确请本人核对续费提醒", "for_owner": true, "url": "https://example.com/roadmap", "row": "需求行的稳定 ID"}]}
```

- `status` 只用：当前 / 下一版 / 规划中 / 已提审 / 已完成；只有已经提交审核才写「已提审」，已经上线或结束写「已完成」。
- `items` 只放有把握的；看不出属于哪个版本的不要硬塞。
- `links`：明显有先后的两件事（同一件事的前置、做完这件才能做那件），两边都必须是 `items.json` 里的编号。
- `expected` 仅列出能在需求池或排期原文定位、明确交给本人、当前尚未成为事项的工作。附可回看的真实网址 url、原表行标识 row、交办原文 why、for_owner=true；不知道、已提审、已完成或已过期就留空。不要从一般发布惯例预测。
