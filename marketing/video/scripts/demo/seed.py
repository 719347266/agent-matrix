"""A fictional 超级清单 data folder for the product video: an invented company, people, chats, meetings, items,
conversations and memory. Nothing here is copied from anyone's real data.

    python seed.py <root>          (run with PYTHONPATH pointing at the product's src)
"""
import json
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

root = Path(sys.argv[1]).resolve()
if root.exists():
    shutil.rmtree(root)
(root / "state").mkdir(parents=True)
(root / "config.yaml").write_text(
    "owner_name: 林夏\napp_port: 47991\nworker_enabled: false\nlark_binary: /usr/bin/false\n", encoding="utf-8")

from agent_matrix import db as database, jobstore, library, memory, people, projects, specs, thread, versions, xiaobo  # noqa: E402
from agent_matrix.timeutil import TZ  # noqa: E402

TODAY = datetime(2026, 12, 1, 9, 30, tzinfo=TZ)


def at(days=0, hours=0, minutes=0):
    return (TODAY + timedelta(days=days, hours=hours, minutes=minutes)).isoformat(timespec="seconds")


# ---- where things come from: meetings and chats -------------------------------------------------------------------
state = database.open(root, "state")
with state:
    for mid, topic, start in (("7300000000000000001", "青柠周会", "2026-12-01 10:00"),
                              ("7300000000000000002", "官网改版评审", "2026-11-28 15:00")):
        state.execute("INSERT INTO meeting_queue (meeting_id, metadata, status, next_check) VALUES (?,?,?,?)",
                      (mid, json.dumps({"topic": topic, "start_time": start}, ensure_ascii=False), "done", at()))
    chats = [
        ("om_d001", "oc_demo_prod", "青柠产品群", "group", "周屿", "2026-12-01 09:12", "@林夏 2.3 会员页的文案你这边跟一下，周三提测"),
        ("om_d002", "oc_demo_prod", "青柠产品群", "group", "苏晴", "2026-12-01 09:20", "首页改版的两版稿子放群里了，@林夏 看下选哪版"),
        ("om_d003", "oc_demo_prod", "青柠产品群", "group", "陈默", "2026-11-30 18:40", "11 月运营周报这周要交，林夏你那边能先出个初稿吗"),
        ("wechat:d004", "wx_wanglan", "微信 · 王岚", "p2p", "王岚", "2026-11-30 20:05", "林经理，年度合作的报价单周五前能发我吗？"),
        ("wechat:d005", "wx_wanglan", "微信 · 王岚", "p2p", "林夏", "2026-11-30 20:09", "可以，周五前发你。"),
        ("mail:d006", "mail_wanglan", "邮箱 · 王岚", "p2p", "王岚", "2026-11-29 11:30", "【远山咖啡】年度会员合作细节：门店数和结算周期"),
    ]
    for mid, cid, name, mode, who, sent, text in chats:
        state.execute("INSERT INTO chat_candidates (message_id, chat_id, chat_name, chat_mode, sender_name, sent_at, text, kind, status) "
                      "VALUES (?,?,?,?,?,?,?,?,?)",
                      (mid, cid, name, mode, who, sent, text, "我说的" if who == "林夏" else "别人说的", f"item:{mid}"))
state.close()

# ---- the items ----------------------------------------------------------------------------------------------------
FEISHU = "https://applink.feishu.cn/client/chat/open?openChatId=oc_demo_prod"
MEET = "https://example.feishu.cn/minutes/demo?meetingId={}"
rows = []


def item(n, title, src, who, status, progress, nxt, *, link="", quote="", key="", due="", created=None, extra=""):
    rid = f"recDEMO{n:03d}"
    rows.append({"record_id": rid, "编号": str(n), "标题": title, "来源": src, "执行方": who, "状态": status, "进度": progress,
                 "下一步动作": nxt, "来源链接": link, "原话引用": quote, "去重键": key, "截止日": due, "创建时间": created or at(-1),
                 "更新时间": at(), "补充材料": extra, "卡点": None, "交付物链接": None, "验收结果": None, "退回意见": None,
                 "排除本人提醒": False, "预做结果摘要": None, "交付情况": None, "完成时间": None, "完成标准": None,
                 "关联任务链接": None, "父事项": []})
    return rid


R = {}
R[12] = item(12, "给王岚发年度合作报价单", "聊天", "AI", "待验收", "1/1 已交付", "整理三档年度合作报价，周五前发给王岚",
             quote="[微信 · 王岚 2026-11-30 20:05 王岚] 林经理，年度合作的报价单周五前能发我吗？", key="chat:wechat:d004:1", due="2026-12-04")
R[13] = item(13, "跟进 2.3 会员页文案", "聊天", "AI", "待验收", "1/1 已交付", "按周屿的要求写好会员页文案，周三提测前给他",
             link=FEISHU, quote="[青柠产品群 2026-12-01 09:12 周屿] @林夏 2.3 会员页的文案你这边跟一下，周三提测", key="chat:om_d001:1", due="2026-12-02")
R[14] = item(14, "整理周会纪要并同步待办", "会议", "AI", "完成", "完成", "把青柠周会的结论和待办整理成纪要，发到产品群",
             link=MEET.format("7300000000000000001"))
R[15] = item(15, "想 2 个新用户首周留存的活动玩法", "会议", "AI", "卡住", "交给你接着聊", "先找同类做法，列出 2 个方向后交给林夏定",
             link=MEET.format("7300000000000000001"), due="2026-12-05")
R[16] = item(16, "核对 11 月付费转化数据", "飞书任务", "AI", "进行中", "1/3 读数据看板", "按看板口径核对 11 月付费转化，标出异常天")
R[17] = item(17, "确认官网首屏文案", "会议", "我", "未开始", "0/1 未开始", "在两版首屏文案里选一版，周三前回给苏晴",
             link=MEET.format("7300000000000000002"), due="2026-12-03")
R[18] = item(18, "选首页改版稿", "聊天", "我", "未开始", "0/1 未开始", "看苏晴放在群里的两版稿子，选一版",
             link=FEISHU, quote="[青柠产品群 2026-12-01 09:20 苏晴] 首页改版的两版稿子放群里了，@林夏 看下选哪版", key="chat:om_d002:1")
R[19] = item(19, "提交 2.3 版本验收清单", "会议", "我", "未开始", "0/1 未开始", "列出 2.3 要验收的页面和标准，周五前交给周屿",
             link=MEET.format("7300000000000000001"), due="2026-12-04")
R[20] = item(20, "回复王岚：门店数和结算周期", "聊天", "AI", "待确认", "0/1 待确认", "按合作方案回复王岚的邮件，说明门店数和结算周期",
             quote="[邮箱 · 王岚 2026-11-29 11:30 王岚] 【远山咖啡】年度会员合作细节：门店数和结算周期", key="chat:mail:d006:1")
R[21] = item(21, "写 11 月运营周报", "聊天", "AI", "待验收", "1/1 已交付", "按上月格式写 11 月运营周报初稿",
             link=FEISHU, quote="[青柠产品群 2026-11-30 18:40 陈默] 11 月运营周报这周要交，林夏你那边能先出个初稿吗", key="chat:om_d003:1")
R[22] = item(22, "约设计评审时间", "手动", "我", "未开始", "0/1 未开始", "和苏晴、周屿约周四下午的设计评审")
(root / "state/tasks.json").write_text(json.dumps({"at": at(), "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")

# ---- projects, versions, people -----------------------------------------------------------------------------------
app = projects.create(root, "青柠 App")
site = projects.create(root, "官网改版")
projects.assign(root, [R[13], R[16], R[19], R[15], R[14], R[21]], app)
projects.assign(root, [R[17], R[18], R[22]], site)
for name, kind in (("王岚", "客户"), ("周屿", "同事"), ("苏晴", "同事"), ("陈默", "同事"), ("何川", "同事")):
    people.set_kind(root, name, kind)
from agent_matrix import organization  # noqa: E402
organization.edit(root, [R[12], R[20]], ownership={"kind": "client", "client": "王岚"})
for n, who in ((12, "王岚"), (13, "周屿"), (14, "周屿"), (15, "陈默"), (16, "何川"), (17, "苏晴"), (18, "苏晴"), (19, "周屿"), (20, "王岚"),
               (21, "陈默"), (22, "苏晴")):
    organization.edit(root, [R[n]], participants={"initiator": who, "executor": None, "feedback": None, "related": []})
(root / "state/people").mkdir(parents=True, exist_ok=True)
(root / "state/people/王岚.md").write_text(
    "# 王岚\n\n## 是谁\n- 远山咖啡的采购负责人，在谈明年的年度会员合作，合作到了报价阶段。（11-30 微信）\n\n"
    "## 在意什么\n- 价格分档要清楚，门店数和结算周期要提前说好。（11-29 邮件）\n\n"
    "## 怎么跟TA打交道\n- 习惯微信沟通，重要信息再走邮件；喜欢先看结论再看明细。（11-30 微信）\n", encoding="utf-8")
(root / "state/people/周屿.md").write_text(
    "# 周屿\n\n## 是谁\n- 青柠 App 的研发负责人，排期和提测都找他。（12-01 青柠周会）\n\n"
    "## 在意什么\n- 文案和需求要在提测前定稿，改动越早说越好。（12-01 产品群）\n", encoding="utf-8")

# ---- conversations on items -----------------------------------------------------------------------------------------
def say(rid, sender, kind, text, minutes, driver=None):
    thread.add(root, rid, sender, kind, text, driver=driver, at=at(minutes=minutes))


say(R[12], "ai", "say", "计划写好了：按上次给连锁门店的报价格式，出三档年度合作价，周五前给王岚。", -50, "小清")
say(R[12], "me", "feedback", "照小清的计划做", -48)
say(R[12], "system", "say", "本机 GPT 开始处理", -47)
say(R[12], "ai", "deliver",
    "王岚您好，年度会员合作的报价整理好了，分三档：\n\n"
    "1. 基础档：10 家门店以内，每店每月 380 元\n2. 标准档：11–30 家门店，每店每月 320 元\n3. 连锁档：30 家以上，每店每月 280 元\n\n"
    "结算按季度，首季度可以先试用一个月。您看哪一档合适，我再把合同细节发您。", -12, "本机 GPT")
say(R[15], "ai", "say", "计划写好了：这件事要你拿主意。我先找 3 个同类产品的首周活动，列出 2 个方向，再交给你。", -90, "小清")
say(R[15], "me", "feedback", "照小清的计划做", -88)
say(R[15], "system", "say", "本机 GPT 开始处理", -87)
say(R[15], "ai", "handoff",
    "先做到这里，交给你接着聊。\n\n**做了什么**　看了 3 个记账 App 的首周活动，整理出两个方向：「7 天记账打卡」和「第一笔预算」。\n\n"
    "**接下来要你定**　选哪个方向先做；我倾向「7 天记账打卡」，门槛更低。", -20, "本机 GPT")
(root / "state/work" / R[15]).mkdir(parents=True, exist_ok=True)
(root / "state/work" / R[15] / "交接.json").write_text(json.dumps({
    "at": at(minutes=-20), "job": f"item-{R[15]}-demo0001", "driver": "本机 GPT", "version": "demo",
    "done": "看了 3 个记账 App 的首周活动，整理出两个方向：「7 天记账打卡」和「第一笔预算」。",
    "next": "选哪个方向先做；我倾向「7 天记账打卡」，门槛更低。", "choices": ["7 天记账打卡", "第一笔预算"]}, ensure_ascii=False), encoding="utf-8")
for rid, status, minutes in ((R[15], "blocked", -20), (R[12], "done", -12)):
    jobstore._save(root, {"id": f"item-{rid}-demo0001", "kind": "item", "title": "演示", "n": None, "ref": {"record_id": rid, "version": "demo"},
                          "folder": str(root / "state/work" / rid), "driver": "本机 GPT", "status": status, "step": "", "rounds": 0,
                          "lease_until": None, "created": at(minutes=minutes - 30), "updated": at(minutes=minutes),
                          "session": "01a30000-0000-7000-8000-00000000d015" if rid == R[15] else "01a30000-0000-7000-8000-00000000d012",
                          "session_engine": "gpt", "open_with": "chatgpt"})

# ---- memory: 关于人 / 关于做法 / 关于事情 --------------------------------------------------------------------------------
memory.set_profile(root, "# 关于林夏\n\n## 岗位和职责\n青柠科技的产品经理，负责青柠记账 App 的会员和增长，也在推进官网改版。\n\n"
                         "## 交付习惯\n第一屏给结论，能用表格就不写长段落；需求写清用户点哪里、看到什么。\n\n"
                         "## 常一起干活的人\n| 同事 | 一起做什么 |\n|---|---|\n| 周屿 | 研发排期与提测 |\n| 苏晴 | 设计稿与官网视觉 |\n| 陈默 | 运营活动与周报 |\n")
library.folder(root).mkdir(parents=True, exist_ok=True)
(library.folder(root) / ".migrated").write_text("demo", encoding="utf-8")
library.save(root, library.GENERAL, library.render(library.GENERAL, "每件事动手前都读：交付怎么写、哪些事不用管。",
             "## 交付先给结论\n第一屏给结论，再给依据。（林夏说：先告诉我结论）\n\n"
             "## 不是我负责的事不用管\n群里别人之间的事，不收进我的待办。（林夏说：不是我负责的不用管）"))
library.save(root, "回复客户经验", library.render("回复客户经验", "要回复客户、发报价或合同时打开。",
             "## 报价分档写清门店数\n报价按门店数分档，每档写清单价和结算周期。原因：客户最先问的就是门店数和结算周期。"))
specs.folder(root).mkdir(parents=True, exist_ok=True)
specs._path(root, "周报").write_text("## 结构\n1. 本周结论\n2. 关键数据\n3. 下周计划\n\n## 要求\n- 数据注明截至哪天\n", encoding="utf-8")
versions.upsert(root, "青柠 App", "2.3", "current")
versions.upsert(root, "青柠 App", "2.4", "next")
thread.set_setting(root, "onboarded", True)
print(json.dumps({"root": str(root), "items": len(rows)}, ensure_ascii=False))

# the conversations the AI had (session ids are made up; the page only shows the button)
_db = database.open(root, "xinxiang")
with _db:
    for rid, sid in ((R[15], "01a30000-0000-7000-8000-00000000d015"), (R[12], "01a30000-0000-7000-8000-00000000d012")):
        _db.execute("UPDATE jobs SET session=?, session_engine='gpt', open_with='chatgpt' WHERE id=?", (sid, f"item-{rid}-demo0001"))
_db.close()
