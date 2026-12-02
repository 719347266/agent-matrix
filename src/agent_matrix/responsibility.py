"""Facts about who said what, checked before an AI's reading of a meeting or chat is acted on.

Whether words are a commitment is the AI's judgment (see prompts/meeting_extract.md and chat_extract.md): code does not
overrule it. Code checks facts only: the words are really there, the speaker is who the AI says, the person the work is
given to is named. One soft signal remains, `doubt`: words shaped like a question, a condition, a suggestion or a refusal
lower an item to 「可能漏掉的事」 for the owner to decide; they never make it disappear.

undertaking / request_to_recipient / acceptance are kept for attribution (who asked whom) where no AI judgment exists."""
import re


_FIRST_PERSON = re.compile(
    r"(?<![让叫请喊问劝替帮给])我(?:这边)?(?:会|来|负责|去|明[早天]|今晚|稍后|等下|一会|待会|马上|晚点|先|把|给你|发你|帮你|替你|准备|打算|买|整理|跟进|安排|处理|提交|确认|明晚|下周|下班后|最晚|能在)"
    r"|交给我|包在我身上|由我|(?:明[天早]|稍后|晚点|一会儿?)(?:发给?你|给你|回你)"
    r"|\bI(?:['’]ll| will| can (?:take|handle)| am going to)\b", re.I)
_REFUSAL = re.compile(r"[？?]|(?:吗|么)[。！!\s]*$|要不|如果|假如|建议|最好|(?:我|暂时)(?:不|没)|不行|不用|算了|不方便|做不到|不能|别找我|"
                      r"\b(?:not|won't|can't|cannot|if)\b", re.I)
_QUOTED = re.compile(r'“[^”]*”|「[^」]*」|"[^"]*"|【[^】]*】')
_DELEGATION = re.compile(r"(?:你|您)(?:来|去|先|帮|负责|可以)|帮我|替我|(?:他|她|对方)说")
_ASSENT = re.compile(r"^(?:好的?|可以|行|没问题|收到|没问题我来|ok(?:ay)?|yes|sure)[啦啊的。！!\s]*$", re.I)


def named_recipient(text, names):
    for name in names:
        address = re.escape(name)
        if re.search(rf"@{address}(?![A-Za-z0-9_])|(?:^|[，,。！!\s]){address}[，,：:、\s]|{address}(?:请|麻烦|你|负责|来|帮)", text):
            return True
    return False


def possible_followup(text, phrase):
    """Uncertain but concrete future work can be offered. Casual questions and finished work need no decision."""
    if completion(text) or re.search(r"(?:我来)?(?:吐槽|提个建议|问个问题|举个例子)|不需要|不用了|算了", text):
        return False
    if request_to_recipient(text, phrase) or undertaking(text, phrase):
        return True
    if re.search(r"[？?]|建议|要不|请问", text):
        return False
    return bool(re.search(r"需要|也许|可能|待定|待确认|还缺|待补|下周|明天|待办|要准备|will need|might need|to be confirmed", text, re.I))


def undertaking(text, phrase):
    """Only the clause carrying the quoted undertaking can establish its speaker's responsibility."""
    if not phrase or phrase not in text:
        return False
    spoken = _QUOTED.sub(" ", text)
    for sentence in re.findall(r"[^。！？!?；;\n]+[！？?]?", spoken):
        if _REFUSAL.search(sentence) or re.search(r"我来(?:问(?:一句|一下|个问题)|提(?:个|一点)建议|吐槽|举个例子)", sentence):
            continue
        for clause in re.split(r"[,，]", sentence):
            if (phrase in clause or (clause.strip() and clause.strip() in phrase)) and _FIRST_PERSON.search(clause):
                if not _DELEGATION.search(clause) and not re.search(r"(?:完了|好了|过了|买了|发了|已经|刚刚)", clause):
                    return True
    return False


_REQUEST = re.compile(
    r"请(?:你|您|帮忙|帮我)?|麻烦|劳烦|(?:帮|替)(?:我|忙)|(?:需要|得由|希望|辛苦)(?:你|您)|"
    r"(?:你|您)(?:们)?(?:来|负责|记得|试完|看完|做完|先把|把|查|核对|检查|看一下|试一下)|"
    r"记得|务必|别忘|交给你|(?:发|给|交|回|同步|汇报|反馈)(?:给)?我|"
    r"(?:能不能|能否|能|可以)(?:.{0,8})(?:帮|发|给我|开.{0,4}权限)|"
    r"(?:查|确认|整理|处理|联系|准备|安排|审核|评估|排查|上传|更新|补充|提交|寄|发送)(?:一下|下|好|完|.{0,12}(?:前|后|给|到))|"
    r"(?:告诉|通知|交付给)(?:我|本人)|(?:再|在)拉一下看看|发(?:一份|一个|一版).{0,16}(?:给我|过来)|"
    r"\b(?:please|could you|can you|would you|you need to|send me)\b", re.I)


def request_to_recipient(text, phrase):
    """A request for a future action. A factual question or a suggestion carries no obligation."""
    for sentence in re.split(r"[。！？!?；;\n]", _QUOTED.sub(" ", text)):
        if not sentence.strip() or (phrase not in sentence and sentence.strip() not in phrase):
            continue
        if re.search(r"要么|要不|(?:是不是|是吗)|(?:要|想)(?:的?话|就)|建议|如果你想", sentence):
            continue
        if re.match(r"请问.{0,40}(?:吗|么|有没有|是不是)", sentence.strip()) and not re.search(r"帮我|能否|能不能|请你", sentence):
            continue
        if _REQUEST.search(sentence):
            return True
        # A concrete deadline with a directed action can be an imperative without a polite prefix.
        if re.search(r"(?:今天|明天|周[一二三四五六日]|这周|下周|下班|点)[^，,]{0,8}前.{1,24}(?:发|提交|上传|完成|整理|准备|交付|出)", sentence):
            return True
    return False


def acceptance(text, quote):
    if quote not in text or _REFUSAL.search(text):
        return False
    return undertaking(text, quote) or bool(_ASSENT.fullmatch(text.strip())) or (
        bool(_ASSENT.fullmatch(quote.strip())) and undertaking(text, text))


def completion(text):
    """A receipt, question, refusal or future promise alone is insufficient for automatic closure."""
    text = text.strip()
    if re.search(r"[？?]|如果|明天|打算|将会|准备把|等.{0,8}了再|还没|尚未|还未|未完成|没(?:有)?(?:发|做|交|完成|收到)|不用了|取消|"
                 r"\b(?:not|haven't|pending)\b", text, re.I):
        return False
    return bool(re.search(r"已(?:经)?(?:发|交|做|给|确认|处理|完成|收到|开通|上线|解决|修|通过|签)|"
                          r"(?:好|完|发|加上|发过去|发出|提交|收到|开通|解决|修复|交付|通过|上传|优化过|确认过)了|"
                          r"见附件|请查收|\b(?:shipped|delivered|completed|sent|received|done)\b", text, re.I))


def mail_subject(text):
    head, sep, _ = text.partition("】")
    if not sep:
        return ""
    return re.sub(r"^(?:(?:re|fw|fwd|回复|转发)[:：]\s*)+", "", head.lstrip("【"), flags=re.I).strip().casefold()


def named(text, names):
    """Fact: one of the person's names (full name, 小X, 老X, a nickname) is in these words."""
    return any(n and n in str(text or "") for n in names)


_DOUBT = re.compile(r"[？?]|(?:吗|么)\s*$|要不|如果|假如|万一|建议|最好|可以考虑|考虑一下|是不是|要不要|能不能|(?:我|暂时|先)(?:不|没)|不行|"
                    r"不用|算了|不方便|做不到|不能|别找我|\b(?:not|won't|can't|cannot|if|maybe|perhaps|should we)\b", re.I)


def doubt(text, phrase, own=False):
    """A sign that the words may bind nobody: the sentence carrying the phrase asks, supposes, suggests or declines; the
    phrase is only inside reported speech (他说“…”); or, when the words are the assignee's own (own=True), they hand the
    work on (「你来…」「帮忙把…」 with no 我 in it). Lowers an item to 「可能漏掉的事」; it is not a verdict."""
    text, phrase = str(text or ""), str(phrase or "")
    spoken = _QUOTED.sub(" ", text)
    if phrase and phrase in text and phrase not in spoken and not any(phrase in s for s in re.split(r"[“”「」\"]", spoken)):
        return True   # only inside quotation marks: someone's words reported, not said
    for sentence in re.findall(r"[^。！？!?；;\n]+[！？?]?", spoken):
        if not phrase or not (phrase in sentence or sentence.strip() and sentence.strip() in phrase):
            continue
        if _DOUBT.search(sentence):
            return True
        if own:
            clause = next((c for c in re.split(r"[,，]", sentence) if phrase in c or c.strip() and c.strip() in phrase), sentence)
            if _DELEGATION.search(clause) or ("我" not in sentence and request_to_recipient(sentence, phrase)):
                return True
        return False
    return False


def aliases(name, extra=()):
    """Ways colleagues address someone: 李大伟 → 大伟 / 小李; plus configured nicknames."""
    out = {name, *extra}
    if name and len(name) >= 3:
        out |= {name[1:], "小" + name[0], "老" + name[0]}
    return {a for a in out if a and len(a) >= 2}
