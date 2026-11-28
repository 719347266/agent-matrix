from fastapi import APIRouter, Depends, Request, Query
from pydantic import Field
from sqlalchemy import select, func
from .schemas import Strict
from .db import get_db
from .security import bound, writable
from .models import WechatAllowance, MeetingClaim
from .billing import month_key
from .quota import usage
from .common import fail

router = APIRouter(prefix="/v1/quotas", tags=["微信和会议额度"])


class WechatRequest(Strict):
    conversation_id: str = Field(
        min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_.:@-]+$"
    )


class MeetingRequest(Strict):
    meeting_id: str = Field(
        min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_.:@-]+$"
    )


def require_desktop(auth):
    if auth.device.kind != "desktop":
        fail(403, "DESKTOP_REQUIRED", "请在已登记的电脑上申请读取微信或整理会议的额度")


def wechat_summary(db, auth):
    count = db.scalar(
        select(func.count())
        .select_from(WechatAllowance)
        .where(WechatAllowance.user_id == auth.user.id)
    )
    limit = auth.plan["wechat_conversations"]
    over = limit is not None and count > limit
    return {
        "used": count,
        "limit": limit,
        "selection_required": over,
        "message": "微信会话超过当前额度，请自己选择保留哪些会话；选择完成前暂停读取，已有清单不会删除"
        if over
        else "微信会话额度正常",
    }


@router.get("/wechat")
def list_wechat(
    after_id: str = Query(default="", max_length=200),
    limit: int = Query(default=100, ge=1, le=500),
    auth=Depends(bound),
    db=Depends(get_db),
):
    summary = wechat_summary(db, auth)
    rows = list(
        db.scalars(
            select(WechatAllowance)
            .where(
                WechatAllowance.user_id == auth.user.id,
                WechatAllowance.conversation_id > after_id,
            )
            .order_by(WechatAllowance.conversation_id)
            .limit(limit + 1)
        )
    )
    return {
        **summary,
        "conversations": [
            {
                "conversation_id": r.conversation_id,
                "allowed_to_read": not summary["selection_required"],
            }
            for r in rows[:limit]
        ],
        "has_more": len(rows) > limit,
        "next_after_id": rows[min(limit, len(rows)) - 1].conversation_id
        if rows
        else after_id,
        "warnings": usage(db, auth.user, auth.plan)["warnings"],
    }


@router.post("/wechat")
def allow_wechat(body: WechatRequest, auth=Depends(writable), db=Depends(get_db)):
    require_desktop(auth)
    summary = wechat_summary(db, auth)
    existing = db.get(WechatAllowance, (auth.user.id, body.conversation_id))
    if summary["selection_required"] or (
        not existing
        and summary["limit"] is not None
        and summary["used"] >= summary["limit"]
    ):
        fail(
            409,
            "WECHAT_LIMIT",
            "可读取的微信会话已超出或达到额度，请自己选择保留哪些会话，移除不用的会话后再添加；已有事项不会删除",
            quota=summary,
        )
    if not existing:
        db.add(
            WechatAllowance(user_id=auth.user.id, conversation_id=body.conversation_id)
        )
        db.flush()
    return {
        "conversation_id": body.conversation_id,
        "allowed_to_read": True,
        **wechat_summary(db, auth),
        "warnings": usage(db, auth.user, auth.plan)["warnings"],
    }


@router.delete("/wechat/{conversation_id}")
def remove_wechat(conversation_id: str, auth=Depends(bound), db=Depends(get_db)):
    # 降级后仍能在手机挑选，设备只读或功能额度不影响移除授权；账号数据不删。
    existing = db.get(WechatAllowance, (auth.user.id, conversation_id))
    if not existing:
        fail(404, "NOT_FOUND", "没有找到已允许的微信会话，请刷新列表")
    db.delete(existing)
    db.flush()
    return {
        "message": "已停止读取这个会话，已有清单和对话没有删除",
        **wechat_summary(db, auth),
    }


@router.get("/meetings")
def meeting_quota(request: Request, auth=Depends(bound), db=Depends(get_db)):
    month = month_key(request.app.state.settings)
    used = db.scalar(
        select(func.count())
        .select_from(MeetingClaim)
        .where(MeetingClaim.user_id == auth.user.id, MeetingClaim.month == month)
    )
    limit = auth.plan["monthly_meetings"]
    return {
        "month": month,
        "used": used,
        "limit": limit,
        "remaining": max(0, limit - used) if limit is not None else None,
        "warnings": usage(db, auth.user, auth.plan)["warnings"],
    }


@router.post("/meetings/claim")
def claim_meeting(
    body: MeetingRequest, request: Request, auth=Depends(writable), db=Depends(get_db)
):
    require_desktop(auth)
    existing = db.scalar(
        select(MeetingClaim).where(
            MeetingClaim.user_id == auth.user.id,
            MeetingClaim.meeting_id == body.meeting_id,
        )
    )
    if existing:
        return {
            "claim_id": existing.id,
            "meeting_id": existing.meeting_id,
            "claimed_month": existing.month,
            "replayed": True,
            "quota": meeting_quota(request, auth, db),
        }
    quota = meeting_quota(request, auth, db)
    if quota["remaining"] == 0:
        fail(
            409,
            "MEETING_LIMIT",
            "本月整理会议场数已用完，请保留未整理会议，等下月 1 日额度恢复或调整会员档位后再整理；已有数据不会删除",
            quota=quota,
        )
    claim = MeetingClaim(
        user_id=auth.user.id, meeting_id=body.meeting_id, month=quota["month"]
    )
    db.add(claim)
    db.flush()
    return {
        "claim_id": claim.id,
        "meeting_id": claim.meeting_id,
        "claimed_month": claim.month,
        "replayed": False,
        "quota": meeting_quota(request, auth, db),
    }
