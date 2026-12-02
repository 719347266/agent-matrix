"""Scheduled chat extraction: the model reads only the pre-filtered candidate lines.

    python -m agent_matrix.chat_review check      # 0 = a batch is due (wake the model), 2 = nothing to do
    python -m agent_matrix.chat_review prepare    # freeze the due batch; prints its path
    python -m agent_matrix.chat_review validate --review <batch>/review.json
    python -m agent_matrix.chat_review publish  --review <batch>/review.json

Quotes must be the message's own words, the owner must be the sender, named, or the one written to
privately, dates only when written. A candidate the model does not take goes in `skipped` with a kind;
a private message is never left out silently (see _every_private_line_decided). No task → no message.
"""
import argparse
from datetime import datetime, time, timedelta
from hashlib import sha1, sha256
import json
from pathlib import Path
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .bitable import js, require_owned
from .config import load
from .feishu import Feishu
from .models import MatrixError, MatrixBusy, intake
from . import requesters, responsibility
from .sources import chats
from .state import State, exclusive_lock
from .timeutil import TZ

DEFAULT_TIMES = ["11:30", "14:30", "17:30", "20:30"]
DEFAULT_SETTLE_MINUTES = 3
MAX_SETTLE_MINUTES = 12


class ChatAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message_id: str
    title: str = Field(min_length=1, max_length=60)
    quote: str = Field(min_length=1, max_length=500)
    commitment_phrase: str = Field(min_length=1, max_length=40)
    owner_name: str | None = None
    due_date: str | None = None
    due_phrase: str | None = None
    executor: Literal["我", "AI", "别人"] | None = None
    ai_can_prep: bool = False
    done_when: str | None = Field(default=None, max_length=60)
    basis: Literal["对方交办", "本人承诺", "已有事项进展", "他人的事", "待确认"] | None = None
    wechat_basis: Literal["对方交办", "本人承诺", "已有事项进展"] | None = None
    confidence: float = Field(ge=0, le=1)
    # Number of an existing open item this is the same thing as (see related_items.json); merged instead of re-created.
    same_as: int | None = None
    # Number of an item this one continues (the next step after it); see related_items.json. Not the same thing.
    follows: int | None = None
    # The owner's own words agreeing to take it ("好的", "我来"), copied from the message's `after` lines.
    accepted_quote: str | None = Field(default=None, max_length=80)


class ChatResolved(BaseModel):
    """An existing open item (in related_items.json) that this conversation just settled or finished."""
    model_config = ConfigDict(extra="forbid")
    n: int
    message_id: str
    evidence: str = Field(min_length=1, max_length=120)


class ChatReminderNew(BaseModel):
    """「X 之后告诉我 / 等 X 我再…」「等审核过了我告诉你」: something to wait for, then something to do."""
    model_config = ConfigDict(extra="forbid")
    message_id: str
    wait_for: str = Field(min_length=1, max_length=60)
    then_do: str | None = Field(default=None, max_length=60)
    person: str | None = Field(default=None, max_length=20)
    quote: str = Field(min_length=1, max_length=300)
    due_date: str | None = None
    due_phrase: str | None = None


class ChatReminderHit(BaseModel):
    """A reminder in reminders.json whose condition this batch shows has happened, in the message's own words."""
    model_config = ConfigDict(extra="forbid")
    id: int
    message_id: str
    quote: str = Field(min_length=1, max_length=300)


SKIP_KINDS = ("闲聊", "表态", "无关通知", "已办完", "点了别人", "同事的活", "并入另一条", "无明确待办")


class ChatSkip(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message_id: str
    kind: Literal[SKIP_KINDS]
    why: str = Field(min_length=1, max_length=40)


class ChatReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch_id: str
    actions: list[ChatAction] = Field(default_factory=list)
    skipped: list[ChatSkip] = Field(default_factory=list)
    resolved_items: list[ChatResolved] = Field(default_factory=list)
    reminders_new: list[ChatReminderNew] = Field(default_factory=list)
    reminders_hit: list[ChatReminderHit] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def discard_legacy_memory_report(cls, data):
        # Earlier job instructions requested these item-only fields even for chat extraction.
        if isinstance(data, dict) and ("memory" in data or "memory_drafts" in data):
            return {k: v for k, v in data.items() if k not in ("memory", "memory_drafts")}
        return data


def _times(config):
    return getattr(config, "chat_review_times", None) or DEFAULT_TIMES


def due_slot(config, state, now):
    """The latest review time already passed today that has no batch yet; or, every N minutes, "every"."""
    every = getattr(config, "chat_review_every_minutes", 0)
    if every:
        last = state.get("chat-review:last")
        return None if last and now - datetime.fromisoformat(last) < timedelta(minutes=every) else "every"
    passed = [t for t in _times(config) if now.time() >= time.fromisoformat(t)]
    if not passed:
        return None
    slot = f"{now.date().isoformat()}T{passed[-1]}"
    return None if state.get("chat-review:slot:" + slot) else slot


URGENT = re.compile(r"今天|今晚|马上|立刻|立即|尽快|赶紧|抓紧|急|现在|等下|一会|待会|asap|ASAP|\d{1,2}[:：点]")


def _sent(message, now):
    try:
        at = datetime.fromisoformat(str(message.get("sent_at") or "").replace(" ", "T"))
        return at if at.tzinfo else at.replace(tzinfo=TZ)
    except ValueError:
        return now


def _settle_minutes(config):
    raw = getattr(config, "chat_settle_minutes", DEFAULT_SETTLE_MINUTES)
    try:
        return max(0, min(30, int(raw)))
    except (TypeError, ValueError):
        return DEFAULT_SETTLE_MINUTES


def _preview_title(chat_name, who, msgs):
    """Compact, readable preview title while a conversation is still active (no LLM call)."""
    partner = re.sub(r"^(?:微信|飞书|Slack|企业微信|钉钉)\s*·\s*", "", str(chat_name or who or "")).strip()[:14]
    candidates = []
    for m in msgs:
        t = " ".join(re.sub(r"https?://\S+", "", str(m.get("text") or "")).split())
        if len(t) >= 4:
            candidates.append(t)
    snippet = max(candidates, key=lambda x: min(len(x), 24)) if candidates else " ".join(str(msgs[-1].get("text") or "").split())
    snippet = snippet[:24] + ("…" if len(snippet) > 24 else "")
    if partner and snippet:
        return f"{partner}：{snippet}"
    return snippet or (f"与 {partner} 沟通中" if partner else "新对话沟通中")


def partition_settling(config, waiting, now, *, force=False):
    """Split pending chat lines into (ready_messages, settling_chats).

    An active conversation (latest message < chat_settle_minutes old and oldest < MAX_SETTLE_MINUTES old) stays in
    '正在沟通中' so back-and-forth messages merge into ONE extraction batch instead of spawning fragmented items.
    Clicking 「立即同步 / 立即整理」 (`force=True`) or setting `chat_settle_minutes=0` flushes immediately."""
    settle_min = _settle_minutes(config)
    if force or settle_min <= 0:
        return list(waiting), []
    by_chat = {}
    no_chat = []
    for m in waiting:
        cid = m.get("chat_id")
        if cid:
            by_chat.setdefault(cid, []).append(m)
        else:
            no_chat.append(m)
    ready_msgs, settling = list(no_chat), []
    for cid, msgs in by_chat.items():
        times = [_sent(m, now) for m in msgs]
        latest, oldest = max(times), min(times)
        quiet_sec = (now - latest).total_seconds()
        span_sec = (now - oldest).total_seconds()
        if quiet_sec < settle_min * 60 and span_sec < MAX_SETTLE_MINUTES * 60:
            last_m = max(msgs, key=lambda m: str(m.get("sent_at") or ""))
            rem_min = max(1, int((settle_min * 60 - max(0, quiet_sec) + 59) // 60))
            chat_name = str(last_m.get("chat_name") or "")
            who = str(last_m.get("sender_name") or "")
            settling.append({
                "chat_id": cid,
                "chat": chat_name,
                "who": who,
                "title": _preview_title(chat_name, who, msgs),
                "p2p": last_m.get("chat_mode") == "p2p",
                "count": len(msgs),
                "latest": str(last_m.get("text") or "")[:80],
                "last_at": str(last_m.get("sent_at") or "")[11:16] or str(last_m.get("sent_at") or "")[-5:],
                "settle_in": rem_min,
            })
        else:
            ready_msgs.extend(msgs)
    ready_msgs.sort(key=lambda m: str(m.get("sent_at") or ""))
    settling.sort(key=lambda c: c["last_at"], reverse=True)
    return ready_msgs, settling


def ready(config, waiting, now, slot=None, *, force=False):
    """When the waiting chat lines go to the AI. Chats are read every few minutes; each extraction costs a model
    call, so it runs only when there is something worth it:
        - Active chats still receiving messages wait `chat_settle_minutes` (default 3 min, max 12 min) so rapid
          back-and-forth turns consolidate into ONE batch instead of fragmenting into multiple items.
        - Once settled: @you, a private ask, or someone asks you with a time or a push (今天 / 尽快 / 3点) → at once
        - Otherwise at the pace chosen on the 系统 page: every N minutes (chat_review_every_minutes), or the fixed times
        - Late at night only the urgent ones run; the rest wait for the morning
    Returns why it should run now, or None."""
    settled, _ = partition_settling(config, waiting, now, force=force)
    if not settled:
        return None
    urgent = [m for m in settled if m.get("kind") in ("@你", "客户群") or (m.get("kind") == "找你的" and (
        m.get("chat_mode") == "p2p" or URGENT.search(m.get("text") or "")))]  # a private ask is someone waiting on you
    if urgent:
        return f"有 {len(urgent)} 条私聊、@你、客户群提问、带时间或催办，对话已静默，马上合并提取"
    hour = now.strftime("%H:%M")
    if hour < config.chat_extract_from or hour >= config.chat_extract_until:
        return None
    if slot == "every":
        return f"离上一轮满 {config.chat_review_every_minutes} 分钟"
    if slot:
        return f"到了整理时间 {slot[-5:]}"
    return None


def _active_batch(state, opened, now):
    """A failed round can outlive its evidence. Release the still-recent lines for a fresh batch."""
    chats.expire_old(state, now)
    expired = state.db.execute("SELECT 1 FROM chat_candidates WHERE batch=? AND status LIKE 'skip:太久以前%' LIMIT 1",
                               (opened.get("batch_id"),)).fetchone()
    if not expired:
        return True
    state.set("chat-review:open", None)
    return False


def check(config, state, now, root=None):
    open_batch = state.get("chat-review:open")
    if open_batch and _active_batch(state, open_batch, now):
        return {"ok": True, "run_model": True, "reason": "batch_open", "batch": open_batch}
    chats.expire_old(state, now)   # said days ago (a backlog, a first read): filed with the reason, not for the AI
    waiting = chats.pending(state)
    if root is not None:
        from . import membership
        if not membership.intake_open(root, now):   # 本月自动收进已满：候选原样留着（不丢、不标跳过），升级后照常提取
            return {"ok": True, "run_model": False, "reason": "quota_full", "candidates": len(waiting), "settling": 0}
    slot = due_slot(config, state, now)
    from . import syncnow
    forced = syncnow.active(state, now)
    settled, settling = partition_settling(config, waiting, now, force=forced)
    why = ready(config, waiting, now, slot, force=forced) or (
        f"你点了立即同步，{len(settled)} 条马上提取" if settled and forced else None)
    if why:
        return {"ok": True, "run_model": True, "reason": "batch_due", "why": why, "candidates": len(settled),
                "settling": len(settling), "slot": slot,
                "instruction": "按 prompts/chat_extract.md 处理：先 chat_review prepare，再写 review.json，validate 后 publish。"}
    if slot and slot != "every" and not waiting:
        state.set("chat-review:slot:" + slot, "empty")
    reason = "settling" if settling and not settled else ("waiting" if waiting else "idle")
    return {"ok": True, "run_model": False, "reason": reason, "candidates": len(waiting), "settling": len(settling)}


def wechat_unknown(message):
    return str(message.get("message_id") or "").startswith("wechat:") and "微信未标发送人" in str(message.get("context"))


def attach_local_replies(state, messages):
    """Attach nearby replies already read on this device, including short acknowledgments."""
    by_chat = {}
    for m in messages:
        source = m["message_id"].partition(":")[0]
        if source in ("wechat", "wecom", "dingtalk", "mail", "telegram") and m.get("sent_at"):
            by_chat.setdefault((source, m["chat_id"]), []).append(m)
    for (source, cid), batch in by_chat.items():
        recent = state.get(f"{source}:dialog:{cid}") or []
        # Recent lines retain source order within a minute, including replies filtered out of the task queue.
        timeline = {r["id"]: r for r in recent}
        for m in batch:
            sender = "发送人未确定" if wechat_unknown(m) else m["sender_name"]
            if sender in ("我", "本人") and direction(m) != "本人发出":
                sender = "对方"
            timeline.setdefault(m["message_id"], {"id": m["message_id"], "at": m["sent_at"], "who": sender, "text": m["text"]})
        ordered = sorted(timeline.values(), key=lambda r: r["at"])
        positions = {r["id"]: i for i, r in enumerate(ordered)}
        for m in batch:
            start = datetime.fromisoformat(m["sent_at"])
            later = []
            m["verified_followups"] = True
            for r in ordered[positions[m["message_id"]] + 1:]:
                if source == "mail":
                    if r["at"] == m["sent_at"] or not responsibility.mail_subject(m["text"]) or responsibility.mail_subject(r["text"]) != responsibility.mail_subject(m["text"]):
                        continue
                if datetime.fromisoformat(r["at"]) - start > (timedelta(days=3) if source == "mail" else timedelta(minutes=30)):
                    break
                later.append(f"[{r['at'][5:16]} {r['who']}] {r['text'][:200]}")
            # Keep the immediate answer and the end of a busy exchange, where delivery is often confirmed.
            m["after"] = later if len(later) <= 10 else later[:4] + later[-6:]


def prepare(config, state, root, now, *, force=False):
    open_batch = state.get("chat-review:open")
    if open_batch and _active_batch(state, open_batch, now):
        return open_batch
    chats.expire_old(state, now)
    waiting = chats.pending(state)
    from . import membership
    if not membership.intake_open(root, now):
        raise MatrixError("本月自动收进已满，已读到的消息先留着，下个月自动补上。" if membership.windows()
                          else "本月自动收进已满，已读到的消息先留着，升级 Pro 后自动补上。")
    from . import syncnow
    forced = force or syncnow.active(state, now)
    settled, _ = partition_settling(config, waiting, now, force=forced)
    chosen = settled if settled else (waiting if forced else [])
    if not chosen:
        raise MatrixError("没有待提取的聊天（活跃对话正在静默沉淀中）。" if waiting else "没有待提取的聊天。")
    batch = "chat-" + now.strftime("%Y%m%d-%H%M%S-%f")
    folder = Path(root) / "state/chat-batches" / batch
    folder.mkdir(parents=True, exist_ok=True); folder.chmod(0o700)
    attach_local_replies(state, chosen)
    for m in chosen:
        m["direction"] = direction(m)
        meta = state.get("reply-source:" + m["message_id"])
        if meta:
            m["source_metadata"] = meta
    (folder / "candidates.json").write_text(json.dumps({"batch_id": batch, "owner_name": config.owner_name,
                                                        "owner_aliases": config.owner_aliases, "wechat_evidence_required": True, "evidence_required": True, "messages": chosen},
                                                       ensure_ascii=False, indent=1))
    for m in chosen:
        state.db.execute("UPDATE chat_candidates SET batch=? WHERE message_id=?", (batch, m["message_id"]))
    state.db.commit()
    result = {"batch_id": batch, "candidates_path": str(folder / "candidates.json"),
              "review_path": str(folder / "review.json"), "messages": len(chosen)}
    state.set("chat-review:open", result)
    slot = due_slot(config, state, now)
    if getattr(config, "chat_review_every_minutes", 0):
        state.set("chat-review:last", now.isoformat())  # an urgent round also restarts the regular pace
    elif slot:
        state.set("chat-review:slot:" + slot, batch)
    return result


def _batch(root, batch_id):
    return json.loads((Path(root) / "state/chat-batches" / batch_id / "candidates.json").read_text())


def direction(m):
    if wechat_unknown(m):
        return "未确定"
    if m.get("direction"):
        return m["direction"]
    if "kind" in m:
        return "本人发出" if m["kind"] == "我说的" else "他人发出"
    return "本人发出" if m.get("sender_name") == "我" else "他人发出"


def owner_accepted(config, a, m):
    """Fact: the owner said the words themselves (the message is theirs and holds the phrase), or the owner's own reply
    after it holds the words the AI cites as taking it on. Whether those words are a yes is the AI's reading."""
    if direction(m) == "本人发出":
        return bool(a.commitment_phrase) and a.commitment_phrase in m["text"]
    return bool(owner_reply(config, a, m))


def owner_reply(config, a, m):
    """The owner's reply (in `after`) that holds the AI's accepted_quote, or ""."""
    quote = (a.accepted_quote or "").strip()
    if not quote:
        return ""
    names = {"我", "本人"} if m.get("verified_followups") else {config.owner_name, "我", "本人", *getattr(config, "owner_aliases", [])} - {""}
    for line in m.get("after") or []:
        head, _, said = str(line).partition("] ")
        if quote in said and any(head.endswith(" " + name) for name in names):
            return said
    return ""


def unsure(config, a, m):
    """The words lean towards a question, a supposition or a suggestion: offered to the owner, not made an item."""
    reply = owner_reply(config, a, m)
    own = direction(m) == "本人发出"
    if responsibility.doubt(m["text"], a.commitment_phrase, own=own) or bool(reply and responsibility.doubt(reply, a.accepted_quote)):
        return True
    # someone else's message that is their own undertaking (「我明天把报价发你」), read as asked of the owner, and the owner's
    # reply (if any) does not take anything on (「好的」 is a thanks here): the two readings disagree, so the owner decides
    return (not own and responsibility.undertaking(m["text"], a.commitment_phrase)
            and not (reply and responsibility.undertaking(reply, a.accepted_quote)))


def validate(config, review, root, *, proposals=None):
    from .meeting_review import aliases, resolve_due, MIN_CONFIDENCE, _loose
    batch = _batch(root, review.batch_id)
    by_id = {m["message_id"]: m for m in batch["messages"]}
    kept = []
    for a in review.actions:
        m = by_id.get(a.message_id)
        if not m:
            raise MatrixError(f"「{a.title}」引用的消息不在本批里。")
        for name in ("quote", "commitment_phrase", "due_phrase"):  # same words, different spacing: use the message's own
            value = getattr(a, name, None)
            if value and value not in m["text"]:
                found = _loose(value).search(m["text"]) if _loose(value) else None
                if found:
                    setattr(a, name, found.group(0))
        if a.quote not in m["text"]:
            raise MatrixError(f"「{a.title}」的原话不在那条消息里，不能改写。")
        if a.commitment_phrase not in m["text"]:
            raise MatrixError(f"「{a.title}」缺少承接或指派的原话，不算待办。")
        if a.owner_name:
            sender = config.owner_name if direction(m) == "本人发出" else m["sender_name"]
            extra = config.owner_aliases if a.owner_name == config.owner_name else ()
            named = any(x in m["text"] for x in aliases(a.owner_name, extra))
            # The evidence and direction for the product owner are checked below.
            # Someone else is the owner only when they said it themselves or were named.
            for_owner = a.owner_name == config.owner_name
            if a.owner_name != sender and not named and not for_owner:
                raise MatrixError(f"「{a.title}」的负责人{a.owner_name}既不是发消息的人，也没被点名；改为 null。")
        if a.due_date:
            # "下周", "月底": no exact day can be worked out from the words. The date is left empty (the item
            # then waits for the owner to set one) instead of sending the whole batch back to the model.
            sent = datetime.fromisoformat(m["sent_at"].replace(" ", "T")) if m.get("sent_at") else datetime.now(TZ)
            from .timeutil import parse_date
            found = parse_date(a.due_phrase.rstrip("前之"), sent.date()) if a.due_phrase and a.due_phrase in m["text"] else None
            if not found or found.isoformat() != a.due_date:
                a.due_date = a.due_phrase = None
        wechat = a.message_id.startswith("wechat:")
        basis = a.basis or a.wechat_basis
        if batch.get("evidence_required") and not basis:
            raise MatrixError("请按原话填写 basis：对方交办、本人承诺、已有事项进展、他人的事或待确认。")
        if basis == "已有事项进展" and not a.same_as:
            raise MatrixError("已有事项进展需要填写对应的 same_as。")
        names = aliases(config.owner_name, config.owner_aliases)
        named_me = any(n in m["text"] for n in names)
        if (wechat and m.get("chat_mode") == "group" and m.get("kind") != "@你"
                and not responsibility.named_recipient(m["text"], names)):
            continue
        if basis == "待确认":   # the AI is not sure whose it is: the owner decides
            if proposals is not None and a.executor != "别人" and a.owner_name in (None, "", config.owner_name):
                proposals.append((a, m))
            continue
        mine = direction(m) == "本人发出"
        if a.owner_name == config.owner_name and a.executor == "别人" and basis != "已有事项进展":
            continue
        if a.owner_name == config.owner_name and basis != "已有事项进展":
            accepted = owner_accepted(config, a, m)
            if basis == "他人的事" or (basis == "对方交办" and mine) or (basis == "本人承诺" and not accepted):
                continue
            if direction(m) == "未确定" and not (named_me or accepted):
                continue
            customer = m.get("kind") == "客户群" and not mine
            if not mine and m.get("chat_mode") == "group" and m.get("kind") not in ("@你", "回你的", "客户群") and not (named_me or accepted):
                continue
            if mine and not accepted:
                continue
            # a customer's question is a request even when it is only a question
            # words that ask, suppose or suggest: the owner decides (「可能漏掉的事」), they are not made an item
            if not customer and unsure(config, a, m):
                if proposals is not None:
                    proposals.append((a, m))
                continue
        if wechat:
            if batch.get("wechat_evidence_required") and not basis:
                raise MatrixError("微信待办请标明原话依据 wechat_basis；没有明确交办或承诺的消息归入 skipped。")
            if basis != "已有事项进展" and (a.owner_name != config.owner_name or a.executor == "别人"):
                continue
        if (intake(config, "chats") == "accepted" and a.owner_name == config.owner_name
                and m.get("kind") != "客户群" and not owner_accepted(config, a, m)):
            if not private(m):
                continue  # 全自动: asked of the owner in a group but not taken on by them, so it is not an item
            # someone asked the owner directly: never dropped in silence, it waits for the owner's yes (待确认 + ask)
            m["handed"] = True
        if a.confidence < MIN_CONFIDENCE or (not a.owner_name and a.executor != "别人"):
            if (proposals is not None and a.owner_name in (None, "", config.owner_name)
                    and a.executor != "别人" and basis != "他人的事"):
                proposals.append((a, m))
        else:
            kept.append((a, m))
    for r in review.resolved_items:
        m = by_id.get(r.message_id)
        if not m:
            raise MatrixError(f"resolved_items 中 #{r.n} 引用的消息 {r.message_id} 不在本批里。")
        pool = str(m.get("text") or "") + "\n" + "\n".join(str(x) for x in (m.get("after") or []))
        if r.evidence not in pool:
            found = _loose(r.evidence).search(pool) if _loose(r.evidence) else None
            if found:
                r.evidence = found.group(0)
            else:
                raise MatrixError(f"resolved_items 中 #{r.n} 的依据「{r.evidence[:30]}」不在消息或后续对话里，不能编造。")
    check_reminders(review, by_id, root)
    _every_private_line_decided(review, batch, by_id)
    return kept


def check_reminders(review, by_id, root):
    """New reminders and hits must stand on a message of this batch, in its own words (as resolved_items)."""
    from . import reminders
    from .timeutil import parse_date
    for r in review.reminders_new:
        m = by_id.get(r.message_id)
        if not m:
            raise MatrixError(f"reminders_new「{r.wait_for[:20]}」引用的消息 {r.message_id} 不在本批里。")
        found = reminders.check_quote(r.quote, m.get("text"), *(m.get("after") or []))
        if not found:
            raise MatrixError(f"reminders_new「{r.wait_for[:20]}」的原话「{r.quote[:30]}」不在消息里，不能编造。")
        r.quote = found
        if r.due_date:
            sent = _sent(m, datetime.now(TZ)).date()
            day = parse_date(r.due_phrase.rstrip("前之"), sent) if r.due_phrase and r.due_phrase in str(m.get("text") or "") else None
            if not day or day.isoformat() != r.due_date:
                r.due_date = r.due_phrase = None
    for h in review.reminders_hit:
        m = by_id.get(h.message_id)
        if not m:
            raise MatrixError(f"reminders_hit #{h.id} 引用的消息 {h.message_id} 不在本批里。")
        found = reminders.check_quote(h.quote, m.get("text"), *(m.get("after") or []))
        if not found:
            raise MatrixError(f"reminders_hit #{h.id} 的原话「{h.quote[:30]}」不在消息里，不能编造。")
        h.quote = found
        if root is not None:
            got = reminders.get(root, h.id)
            if not got or got["status"] != "open":
                raise MatrixError(f"reminders_hit #{h.id} 不在 reminders.json 的在等列表里。")


def remember_mail_source(root, record_id, m):
    """An item made from an email keeps which exchange (owner|other person's address) it came from, so its background
    can carry the same exchange (background.mail_exchange)."""
    if not str(m.get("message_id") or "").startswith("mail:") or "|" not in str(m.get("chat_id") or ""):
        return
    from . import thread as conversation
    key = "mail-source:" + record_id
    if not conversation.setting(Path(root), key, None):
        conversation.set_setting(Path(root), key, {"chat_id": m["chat_id"], "name": m.get("chat_name") or ""})


def apply_reminders(config, client, state, review, batch_by_id):
    """Publish: new reminders kept, hits said (list, the item, its 小清 conversation); a parked item goes back to 待办."""
    from . import reminders
    made, hits = [], []
    for r in review.reminders_new:
        m = batch_by_id.get(r.message_id) or {}
        mail = str(r.message_id).startswith("mail:")
        person = r.person or (m.get("sender_name") if m.get("sender_name") not in (None, "", "我") else "")
        made.append(reminders.add(client.root, r.wait_for, r.then_do or "", person=person or "", due=r.due_date,
                                  source="mail" if mail else "chat", source_ref=f"{r.message_id}:{sha1(r.wait_for.encode()).hexdigest()[:8]}",
                                  quote=r.quote))
    for h in review.reminders_hit:
        m = batch_by_id.get(h.message_id) or {}
        where = ("邮件" if str(h.message_id).startswith("mail:") else "") + str(m.get("chat_name") or m.get("sender_name") or "聊天")
        if reminders.hit(client.root, h.id, {"message_id": h.message_id, "quote": h.quote, "where": where[:40],
                                              "at": str(m.get("sent_at") or "")}):
            hits.append(h.id)
            reminders.unpark(config, client, state, reminders.get(client.root, h.id))
    return made, hits



def answered(text):
    """An answer in a customer group closes the customer's question: anything said back that is not itself a question
    or a promise to look later ("我看下", "稍等")."""
    text = str(text or "").strip()
    return len(text) >= 4 and not re.search(r"[？?]|稍等|等下|我看(?:一)?下|查(?:一)?下|回头|晚点|明天|稍后", text)


def private(m):
    return m.get("chat_mode") == "p2p" and direction(m) != "本人发出"


def _every_private_line_decided(review, batch, by_id):
    """Someone wrote to the owner directly: such a line is never dropped in silence. Each one is an item or is
    in `skipped` with a reason kind; "并入另一条" needs an item from the same chat in this batch to go into."""
    for s in review.skipped:
        if s.message_id not in by_id:
            raise MatrixError(f"skipped 里的 {s.message_id} 不在本批里。")
    acted = {a.message_id for a in review.actions}
    chats_with_item = {by_id[i]["chat_id"] for i in acted if i in by_id}
    for s in review.skipped:
        m = by_id[s.message_id]
        if s.kind == "并入另一条" and private(m) and m["chat_id"] not in chats_with_item:
            raise MatrixError(f"私聊「{m['text'][:30]}」写了并入另一条，但这个私聊在本批里没有提取任何待办；"
                              "它说的事要么提取成待办，要么换成别的类别。")
    decided = acted | {s.message_id for s in review.skipped}
    missing = [m for m in batch["messages"] if private(m) and m["message_id"] not in decided]
    if missing:
        lines = "；".join(f"{m['message_id']}（{m['sender_name']}：{m['text'][:30]}）" for m in missing[:5])
        raise MatrixError(f"这几条私聊没有结论：{lines}。私聊的每一条要么提取成待办，要么写进 skipped 并选一个类别。")


def applink(config):
    return "applink.larksuite.com" if getattr(config, "lark_brand", "feishu") == "lark" else "applink.feishu.cn"


CUSTOMER_DONE = "起草给客户的答复（方案、功能说明、操作步骤），放进这件事的对话里给本人确认；由本人发到群里，AI 不直接在客户群发消息"


def task_fields(config, a, m):
    own = bool(config.owner_name and a.owner_name == config.owner_name and a.executor != "别人")
    customer = own and m.get("kind") == "客户群"   # a customer's question in their group: AI drafts the answer at once
    executor = ("AI" if a.executor == "AI" or customer else "我") if own else "别人"
    ready = (bool(a.due_date) or customer) and (own or executor == "别人")
    status = "未开始" if ready else "待确认"
    fields = {"标题": a.title, "类型": ["临时"], "状态": [status], "执行方": [executor],
              "进度": {"未开始": "0/1 等对方" if executor == "别人" else "0/1 未开始", "待确认": "0/1 待确认"}[status],
              "下一步动作": a.title, "来源": ["聊天"],
              "来源链接": m["message_id"] if m["message_id"].startswith("https://")  # Slack permalink
                          else None if m["message_id"].startswith(("wechat:", "wecom:", "dingtalk:", "mail:", "telegram:"))
                          else f"https://{applink(config)}/client/chat/open?openChatId={m['chat_id']}",
              "原话引用": f"[{m['chat_name']} {m.get('sent_at') or ''} {('发送人未确定' if wechat_unknown(m) else m['sender_name'])}] {m['text'][:300]}"}
    if executor == "别人" and m["kind"] != "找你的":
        fields["排除本人提醒"] = True
    if own:
        fields["负责人"] = [{"id": config.owner_open_id}]
        if executor == "我" and a.ai_can_prep:
            fields["能否AI预做"] = True
    if a.done_when:
        fields["完成标准"] = a.done_when
    if customer:
        fields["完成标准"] = CUSTOMER_DONE + ("；" + a.done_when if a.done_when else "")
    if a.due_date:
        fields["截止日"] = fields["首次截止日"] = a.due_date + " 00:00"
    return fields


_LATIN = re.compile(r"[a-zA-Z0-9_.-]{3,}")


def _same_chat_recent(rows, chat_name, title, now):
    """Safety net when rapid follow-up messages from the same chat spill across batches:
    match an open unconfirmed/recent item from the exact same chat within 2 hours if titles share subject or keyword."""
    from .merge import open_items, similarity
    prefix = f"[{chat_name} "
    tokens = {t.lower() for t in _LATIN.findall(str(title or "")) if not t.isdigit()}
    best, best_score = None, 0.0
    for r in open_items(rows):
        if not str(r.get("原话引用") or "").startswith(prefix):
            continue
        created = str(r.get("创建时间") or "").replace(" ", "T")
        try:
            at = datetime.fromisoformat(created)
            at = at if at.tzinfo else at.replace(tzinfo=TZ)
            if (now - at).total_seconds() > 2 * 3600:
                continue
        except ValueError:
            continue
        other = str(r.get("标题") or "")
        score = similarity(title, other)
        if tokens:
            other_toks = {t.lower() for t in _LATIN.findall(other) if not t.isdigit()}
            if tokens & other_toks:
                score = max(score, 0.45)
        if score >= 0.32 and score > best_score:
            best, best_score = r, score
    return best


def _compatible_chat(target, msg, chat_ids):
    """Different conversations cannot silently change each other's items, even if titles match."""
    from .people import QUOTE, source_message_id
    source_mid = source_message_id(target)
    if source_mid in chat_ids:
        return chat_ids[source_mid] == msg["chat_id"]
    header = QUOTE.match(str(target.get("原话引用") or ""))
    if header:
        return header.group("chat") == msg.get("chat_name")
    return not source_mid


def publish(config, client, state, review):
    from .workflow import Gateway
    from .brief_migration import number
    from .delivery import send_once
    require_owned(config, state)
    current = state.get("chat-review:open")
    if current and (current.get("batch_id") != review.batch_id or not _active_batch(state, current, datetime.now(TZ))):
        raise MatrixError("聊天批次已更新，请使用尚在三天内的消息重新提取。")
    if state.db.execute("SELECT 1 FROM chat_candidates WHERE batch=? AND status LIKE 'skip:太久以前%' LIMIT 1",
                        (review.batch_id,)).fetchone():
        raise MatrixError("这批聊天已过期，请使用最新候选。")
    proposals = []
    kept = validate(config, review, client.root, proposals=proposals)
    gateway = Gateway(client, state)
    created = []
    from . import itemlinks
    from .merge import _number, find_same, merge_into, open_items, similarity
    now = datetime.now(TZ)
    rows, merged, resolved_closed, resolved_hinted = gateway.rows(), [], [], []
    from .people import source_message_id
    source_ids = list({mid for r in rows if (mid := source_message_id(r))})
    chat_ids = {}
    for offset in range(0, len(source_ids), 400):
        ids = source_ids[offset:offset + 400]
        chat_ids.update(state.db.execute("SELECT message_id, chat_id FROM chat_candidates WHERE message_id IN ("
                                         + ",".join("?" for _ in ids) + ")", ids).fetchall())
    by_number = {_number(r): r for r in open_items(rows) if _number(r) is not None}
    # what became of each line, for the 聊天判断 page; a line the model took but code then dropped is said so too
    outcome = {s.message_id: f"skip:{s.kind}：{s.why}" for s in review.skipped}
    outcome.update({a.message_id: "drop:AI 拿不准，或是群里问你但你没接" for a in review.actions})
    from .intake_suggestions import offer, decision
    for a, m in proposals:
        if any(r.message_id == a.message_id for r in review.resolved_items) or a.same_as:
            continue
        key = "chat:" + a.message_id + ":" + sha1(re.sub(r"\s+", "", a.title).encode()).hexdigest()[:10]
        offer(state, key, task_fields(config, a, m), m.get("chat_name") or "聊天", request=requesters.chat(config, a, m, direction(m)))
        outcome[a.message_id] = "suggest:等待本人确认"
    for a, m in kept:
        key = "chat:" + a.message_id + ":" + sha1(re.sub(r"\s+", "", a.title).encode()).hexdigest()[:10]
        previous = decision(state, key)
        if previous:
            outcome[a.message_id] = "suggest:" + {"pending":"等待本人确认","accept":"已收进","dismiss":"已忽略"}[previous]
            continue
        compatible = [r for r in rows if _compatible_chat(r, m, chat_ids)]
        target = by_number.get(a.same_as)
        if target is not None and (target not in compatible or similarity(a.title, target.get("标题")) < 0.2):
            target = None
        if (a.basis or a.wechat_basis) == "已有事项进展" and target is None:
            outcome[a.message_id] = "skip:原事项已结束或不存在"
            continue
        if target is None:
            target, _, _ = find_same(compatible, a.title)
        if target is None:
            target = _same_chat_recent(compatible, m["chat_name"], a.title, now)
        if target is not None:
            merge_into(gateway, target, title=a.title, source="聊天「" + m["chat_name"][:10] + "」",
                       background=f"{m['sender_name']}：{m['text']}", key=key + ":merge", now=now)
            merged.append(target.get("编号"))
            remember_mail_source(client.root, target["record_id"], m)
            outcome[a.message_id] = "merged:" + target["record_id"]
            continue
        fields = task_fields(config, a, m)
        if m.get("handed"):
            fields.update({"状态": ["待确认"], "进度": "0/1 待确认"})
        rec_id = gateway.create(fields, key, "chat-review")["record_id_list"][0]
        requesters.remember(client.root, rec_id, requesters.chat(config, a, m, direction(m)))
        created.append(rec_id)
        remember_mail_source(client.root, rec_id, m)
        outcome[a.message_id] = "item:" + rec_id
        # keep in-memory rows current so later actions in the same batch can merge into this new item
        chat_ids[a.message_id] = m["chat_id"]
        stub = {**fields, "去重键": key, "record_id": rec_id, "编号": len(rows) + 1, "状态": fields["状态"][0],
                "创建时间": now.isoformat(timespec="seconds")}
        rows.append(stub)
        if m.get("handed"):
            from .thread import judge
            judge(client.root, rec_id, "ask", f"{m['sender_name']} 私聊发给你的")
        upstream = next((r for r in compatible if _number(r) == a.follows), None) if a.follows else None
        if upstream:
            itemlinks.link_by_number(client.root, rows, rec_id, a.follows)
    # Apply items explicitly resolved in this conversation
    batch_by_id = {m["message_id"]: m for m in _batch(client.root, review.batch_id).get("messages") or []}
    for r in review.resolved_items:
        target = by_number.get(r.n)
        if not target:
            continue
        st_raw = target.get("状态")
        st = (st_raw[0] if isinstance(st_raw, list) and st_raw else str(st_raw or "")).strip()
        src_m = batch_by_id.get(r.message_id) or {}
        evidence_lines = [src_m.get("text", ""), *(src_m.get("after") or [])]
        done = responsibility.completion
        if src_m.get("kind") == "客户群" or (src_m.get("kind") == "我说的" and CUSTOMER_DONE in str(target.get("完成标准") or "")):
            done = answered   # a customer's question is done once someone in the group answered it
        completed = any(r.evidence in line and done(line) for line in evidence_lines)
        if not _compatible_chat(target, src_m, chat_ids) or not completed or not done(r.evidence):
            continue
        same_next_step = any(a.follows == r.n and a.message_id == r.message_id for a, _ in kept)
        if not same_next_step and similarity(target.get("标题"), src_m.get("text", "") + r.evidence) < 0.2:
            continue
        if st == "待确认":
            rkey = f"chat:resolve:{r.message_id}:{r.n}"
            gateway.update(target, {"状态": ["完成"], "进度": "1/1 已完成",
                                    "完成时间": now.isoformat(timespec="seconds")}, rkey, "chat-resolved")
            from . import donecheck, thread as conversation
            conversation.closed(client.root, target["record_id"], "ai", "done", f"对话里已解决：「{r.evidence}」")
            donecheck.announce(client.root, target["record_id"], r.n, target.get("标题"),
                               {"evidence": r.evidence, "where": src_m.get("chat_name") or "聊天", "url": ""})
            resolved_closed.append(r.n)
        else:
            from . import donecheck, reply, thread as conversation
            hint = donecheck.accept(client.root, {"record_id": target["record_id"], "after": [r.evidence]},
                                    {"done": True, "evidence": r.evidence, "where": src_m.get("chat_name") or "聊天"}, now)
            # the chat shows it done (words checked above): closed the way the owner would, and the owner is told
            said = reply.handle(config, client, state, f"{r.n} 无交付", source="ai",
                                message_ref=f"chat-resolve:{r.message_id}") if hint else ""
            if hint and "✓" in str(said or ""):
                conversation.judge(client.root, target["record_id"], "done", "聊天里已经办完")
                donecheck.announce(client.root, target["record_id"], r.n, target.get("标题"), hint)
                resolved_closed.append(r.n)
            elif hint:
                conversation.add(client.root, target["record_id"], "ai", "say",
                                 f"看起来已经办完了：{hint['evidence']}\n出处：{hint['where']}\n点「完成」关掉；没办完就点「没办完」。")
                resolved_hinted.append(r.n)
        outcome.setdefault(r.message_id, f"skip:已办完：#{r.n} 已在对话中解决")
    apply_reminders(config, client, state, review, batch_by_id)
    state.db.executemany("UPDATE chat_candidates SET status=? WHERE message_id=?", [(v, k) for k, v in outcome.items()])
    state.db.execute("UPDATE chat_candidates SET status='skip:AI 看过，不是要你做的事' WHERE batch=? AND status='pending'",
                     (review.batch_id,))
    state.db.commit()
    state.set("chat-review:open", None)
    message_id = None
    rows = {r["record_id"]: r for r in gateway.rows() if r["record_id"] in created}
    shown = [r for r in rows.values() if not r.get("排除本人提醒")]
    if shown:
        groups = {}
        for r in shown:
            who = {"我": "你", "AI": "AI", "别人": "别人"}.get((r.get("执行方") or ["我"])[0], "你")
            groups.setdefault(who, []).append(f"#{number(r['编号'])}")
        parts = " / ".join(k + " " + " ".join(v) for k, v in groups.items())
        first = next(iter(groups.values()))[0].lstrip("#")
        text = f"聊天 · 新增 {len(shown)} 件：{parts}\n回复：展开 {first} 看原话"
        if merged:
            text += "\n另有 " + "、".join(f"#{n}" for n in merged) + " 收到新进展，已并入"
        if resolved_closed:
            text += "\n另外 " + "、".join(f"#{n}" for n in resolved_closed) + " 已在对话里解决，自动标为完成"
        key = "chat-review-" + sha256(review.batch_id.encode()).hexdigest()[:24]
        message_id = send_once(state, key, lambda: client.send_self(text, key)).get("message_id")
    from . import activity
    bits = []
    if created:
        bits.append(f"新增 {len(created)} 件")
    if merged:
        bits.append(f"并入 {len(merged)} 件")
    if resolved_closed:
        bits.append(f"自动完成 {len(resolved_closed)} 件")
    activity.log(client.root, "detect", f"聊天提取完成：看了 {len(batch_by_id)} 条，" + ("、".join(bits) if bits else "没有新待办"))
    return {"ok": True, "batch_id": review.batch_id, "created": len(created), "merged": len(merged),
            "resolved": len(resolved_closed), "shown": len(shown), "message_id": message_id}


def main(argv=None):
    p = argparse.ArgumentParser(description="聊天定时提取")
    p.add_argument("command", choices=["check", "prepare", "validate", "publish"])
    p.add_argument("--review", type=Path)
    p.add_argument("--config", type=Path, default=Path("config.yaml"))
    args = p.parse_args(argv)
    path = args.config.resolve(); root = path.parent
    try:
        with exclusive_lock(root / "state", wait=0 if args.command == "check" else 90):
            config = load(path)
            if args.command != "validate" and not (config.chat_watch_enabled or config.wechat_enabled or config.dingtalk_enabled or config.wecom_enabled or config.mail_enabled):
                print(js({"ok": args.command == "check", "run_model": False, "reason": "paused",
                          "note": "聊天待办提取已暂停。"}))
                return 2
            state = State(root / "state/state.db")
            try:
                now = datetime.now(TZ)
                if args.command == "check":
                    result = check(config, state, now, root)
                    from . import activity
                    activity.beat(root, "聊天检查", f"候选 {result.get('candidates', 0)} 条")
                    print(js(result)); return 0 if result["run_model"] else 2
                if args.command == "prepare":
                    print(js({"ok": True, **prepare(config, state, root, now)})); return 0
                try:
                    review = ChatReview.model_validate_json(args.review.read_text(encoding="utf-8"))
                except ValidationError as exc:
                    # Tell the model what to repair, without copying chat text or a library exception to the UI.
                    errors = exc.errors(include_url=False, include_input=False, include_context=False)
                    fields = [".".join(map(str, e["loc"])) or "JSON" for e in errors[:5]]
                    raise MatrixError("聊天整理结果格式有误，请按 review.schema.json 修正：" + "、".join(fields)) from exc
                if args.command == "validate":
                    kept = validate(config, review, root)
                    print(js({"ok": True, "actions": len(kept), "skipped": len(review.skipped),
                              "dropped_low_confidence": len(review.actions) - len(kept)})); return 0
                client = Feishu(config, root); client.verify_owner(client.auth())
                print(js(publish(config, client, state, review))); return 0
            finally:
                state.close()
    except MatrixBusy:
        print(js({"ok": True, "run_model": False, "reason": "busy"})); return 2
    except (MatrixError, OSError, ValueError) as exc:
        from . import activity
        if args.command == "validate" and isinstance(exc, MatrixError):
            # drive.submit asks the model to fix the result and reports a failure only if retries run out.
            activity.log(root, "detect", "本批聊天整理结果需要重新核对", status="deferred")
        else:
            activity.log(root, "error", f"聊天 {args.command} 出错", detail=str(exc), status="failed")
        print(js({"ok": False, "error": str(exc) if isinstance(exc, MatrixError) else f"处理失败（{type(exc).__name__}）"})); return 1


if __name__ == "__main__":
    raise SystemExit(main())
