"""Tencent Meeting enterprise read APIs, signed locally. Only recordings for the selected member's attended meetings."""

import base64
from collections import defaultdict
from datetime import datetime, timedelta
import hashlib
import hmac
from pathlib import Path
import secrets
import time
from urllib.parse import quote, urlencode
from ..models import MatrixError
from ..timeutil import TZ
from .context_readers import exchange
from .tencent_exports import original


def credentials(body):
    if not body.get("secret_id"):
        folder = str(body.get("folder") or "").strip()
        if not folder:
            raise MatrixError("请选择腾讯会议导出文件夹。")
        return {"folder": folder}
    c = {
        k: str(body.get(k) or "").strip()
        for k in ("app_id", "sdk_id", "secret_id", "secret_key", "user", "ticket_file")
    }
    if not all(c[k] for k in ("app_id", "secret_id", "secret_key", "user")):
        raise MatrixError("请填写企业应用的 AppId、AK、SK 和本人企业用户 ID。")
    return c


def get_api(c, http):
    def get(path, **params):
        uri = path + "?" + urlencode(params)
        ts = str(int(time.time()))
        nonce = str(secrets.randbelow(2**31 - 1) + 1)
        canonical = f"GET\nX-TC-Key={c['secret_id']}&X-TC-Nonce={nonce}&X-TC-Timestamp={ts}\n{uri}\n"
        mac = hmac.new(c["secret_key"].encode(), canonical.encode(), hashlib.sha256).hexdigest().encode()
        headers = {
            "AppId": c["app_id"],
            "X-TC-Key": c["secret_id"],
            "X-TC-Nonce": nonce,
            "X-TC-Timestamp": ts,
            "X-TC-Registered": "1",
            "X-TC-Signature": base64.b64encode(mac).decode(),
            "Content-Type": "application/json",
        }
        if c.get("sdk_id"):
            headers["SdkId"] = c["sdk_id"]
        if path.endswith("/transcripts/details") and c.get("ticket_file"):
            file = Path(c["ticket_file"])
            if not file.is_absolute() or file.is_symlink() or not file.is_file() or file.stat().st_size > 8192:
                raise MatrixError("请检查企业管理员配置的本机 STS 票据文件。")
            token = file.read_text(encoding="utf-8").strip()
            if not token or not token.isascii() or not token.isprintable():
                raise MatrixError("本机 STS 票据格式错误。")
            headers["STS-Token"] = token
        data = http("https://api.meeting.qq.com" + uri, headers=headers)
        if data.get("error_info"):
            raise MatrixError("腾讯会议拒绝读取，请核对应用权限和 STS 票据。")
        return data

    return get


def pages(get, path, field, params):
    for page in range(1, 501):
        data = get(path, page=page, page_size=20, **params)
        if not isinstance(data.get(field), list):
            raise MatrixError("腾讯会议未返回完整列表。")
        yield from data[field]
        if page >= int(data["total_page"]):
            return
    raise MatrixError("腾讯会议分页超出可读取范围。")


def participants(get, mid, meeting, user):
    args = {"userid": user}
    if meeting.get("sub_meeting_id"):
        args["sub_meeting_id"] = meeting["sub_meeting_id"]
    names = set()
    seen = set()
    while True:
        data = get("/v1/meetings/" + quote(mid, safe="") + "/participants", **args, size=100)
        for p in data["participants"]:
            if p.get("user_name"):
                names.add(base64.b64decode(p["user_name"], validate=True).decode())
        if not data.get("has_remaining"):
            return sorted(names)
        pos = data.get("next_pos")
        if pos is None or pos in seen or len(seen) > 500:
            raise MatrixError("腾讯会议参会人分页未能完成。")
        seen.add(pos)
        args["pos"] = pos


def words(data):
    minutes = data.get("minutes") or {}
    if data.get("more") or minutes.get("is_transcripts_complete") is False or minutes.get("no_permission_ranges"):
        raise MatrixError("腾讯会议未返回完整逐字稿，请导出原文后导入。")
    result = []
    for p in minutes.get("paragraphs", []):
        name = (p.get("speaker_info") or {}).get("username", "")
        sentences = ["".join(w["text"] for w in s.get("words", [])) for s in p.get("sentences", [])]
        if any(sentences):
            result.append((name + "：" if name else "") + "".join(sentences))
    return "\n".join(result)


def read(c, http=exchange, now=None):
    now = now or datetime.now(TZ)
    get = get_api(c, http)
    user = c["user"]
    dates = {"start_time": int((now - timedelta(days=3)).timestamp()), "end_time": int(now.timestamp())}
    operator = {"operator_id_type": 1, "operator_id": user}
    history = defaultdict(list)
    for m in pages(get, "/v1/history/meetings/" + quote(user, safe=""), "meeting_info_list", dates):
        history[str(m["meeting_id"])].append(m)
    files = defaultdict(dict)
    for recording in pages(get, "/v1/records", "record_meetings", {**dates, **operator}):
        mid = str(recording["meeting_id"])
        start = int(recording.get("media_start_time") or 0) / 1000
        matches = [m for m in history.get(mid, []) if int(m["start_time"]) <= start <= int(m["end_time"])]
        if len(matches) != 1 or int(recording.get("state", 0)) != 3:
            continue
        m = matches[0]
        for file in recording.get("record_files", []):
            files[mid, int(m["start_time"])][str(file["record_file_id"])] = (file, m)
    rows = []
    for (mid, start), records in files.items():
        texts = []
        qualities = set()
        for fid, (file, m) in sorted(
            records.items(), key=lambda pair: (int(pair[1][0].get("record_start_time", 0)), pair[0])
        ):
            data = get(
                "/v1/records/transcripts/details",
                **operator,
                meeting_id=mid,
                record_file_id=fid,
                transcripts_type=0,
            )
            text = words(data)
            quality = "逐字稿"
            if not text:
                summary = get("/v1/smart/minutes/" + quote(fid, safe=""), **operator, text_type=1)
                text = summary.get("meeting_minute", {}).get("minute", "")
                quality = "纪要"
            if not text:
                break  # one file is still preparing; read the entire meeting together on the next tick
            texts.append(text)
            qualities.add(quality)
        else:
            people = participants(get, mid, m, user)
            at = datetime.fromtimestamp(start, TZ)
            key = f"{m.get('meeting_code') or mid}:{at:%Y-%m-%d %H:%M}"
            quality = "逐字稿" if qualities == {"逐字稿"} else "纪要" if qualities == {"纪要"} else "转写与纪要"
            rows.append(
                original(
                    key,
                    m["subject"],
                    "\n\n".join(texts),
                    quality,
                    start_time=at.isoformat(),
                    end_time=datetime.fromtimestamp(int(m["end_time"]), TZ).isoformat(),
                    attendees=people,
                )
            )
    return rows
