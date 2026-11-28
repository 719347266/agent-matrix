import shutil
import tempfile
import zipfile
from datetime import timedelta
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from .models import (
    Record,
    Change,
    Device,
    Command,
    Attachment,
    LoginIdentity,
    Subscription,
    CreditLedger,
    CreditGrant,
    CreditAllocation,
    WechatAllowance,
    MeetingClaim,
    now,
)
from .db import get_db
from .security import authenticate
from .schemas import Cancellation
from .common import iso, encoded, fail
from .sync_routes import record_view
from .device_routes import device_view
from .command_routes import command_view
from .attachment_routes import attachment_view
from .login_service import identity_view
from .billing import subscription_view, ledger_view, grant_view

router = APIRouter(prefix="/v1/account", tags=["导出与注销"])


@router.get("")
def profile(auth=Depends(authenticate)):
    return {
        "id": auth.user.id,
        "identity": auth.user.identity,
        "channel": auth.user.channel,
        "created_at": iso(auth.user.created_at),
        "deletion_at": iso(auth.user.deletion_at),
    }


@router.get("/export")
def export(request: Request, auth=Depends(authenticate), db=Depends(get_db)):
    # 临时文件落盘，避免把整个账号及附件装入内存；事务期间保持同一账号的一致视图。
    output = tempfile.TemporaryFile()
    subscription = db.get(Subscription, auth.user.id)
    try:
        with zipfile.ZipFile(
            output, "w", zipfile.ZIP_DEFLATED, allowZip64=True
        ) as archive:
            with archive.open("data.json", "w", force_zip64=True) as data:
                data.write(b'{"format_version":1,"account":')
                data.write(encoded(profile(auth)))
                data.write(b',"subscription":')
                data.write(encoded(subscription_view(subscription)))
                queries = [
                    ("login_identities", LoginIdentity, identity_view),
                    ("records", Record, record_view),
                    (
                        "history",
                        Change,
                        lambda c: {"cursor": c.sequence, "record": c.snapshot},
                    ),
                    ("devices", Device, device_view),
                    ("commands", Command, command_view),
                    ("attachments", Attachment, attachment_view),
                    ("credit_ledger", CreditLedger, ledger_view),
                    ("credit_packages", CreditGrant, grant_view),
                    (
                        "credit_allocations",
                        CreditAllocation,
                        lambda a: {
                            "ledger_id": a.ledger_id,
                            "grant_id": a.grant_id,
                            "credits": a.credits,
                        },
                    ),
                    (
                        "wechat_allowances",
                        WechatAllowance,
                        lambda a: {"conversation_id": a.conversation_id},
                    ),
                    (
                        "meeting_claims",
                        MeetingClaim,
                        lambda a: {
                            "id": a.id,
                            "meeting_id": a.meeting_id,
                            "month": a.month,
                        },
                    ),
                ]
                for name, model, serializer in queries:
                    data.write(b',"' + name.encode() + b'":[')
                    first = True
                    for obj in db.scalars(
                        select(model)
                        .where(model.user_id == auth.user.id)
                        .execution_options(yield_per=100)
                    ):
                        if not first:
                            data.write(b",")
                        data.write(encoded(serializer(obj)))
                        first = False
                    data.write(b"]")
                data.write(b"}")
            for attachment in db.scalars(
                select(Attachment).where(
                    Attachment.user_id == auth.user.id, Attachment.state == "ready"
                )
            ):
                source = request.app.state.storage.open(attachment.object_key)
                try:
                    with archive.open(
                        f"attachments/{attachment.id}", "w", force_zip64=True
                    ) as target:
                        shutil.copyfileobj(source, target, length=65536)
                finally:
                    source.close()
        output.seek(0)
    except Exception:
        output.close()
        fail(
            503,
            "EXPORT_UNAVAILABLE",
            "导出暂时失败，可能有附件无法读取；请稍后重试或联系管理员，不会删除任何数据",
        )

    def chunks():
        try:
            while chunk := output.read(65536):
                yield chunk
        finally:
            output.close()

    return StreamingResponse(
        chunks(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="superlist-export.zip"'},
    )


@router.post("/deletion")
def request_deletion(body: Cancellation, request: Request, auth=Depends(authenticate)):
    if auth.user.deletion_at is None:
        auth.user.deletion_at = now() + timedelta(
            days=request.app.state.settings.cancellation_days
        )
    return {
        "deletion_at": iso(auth.user.deletion_at),
        "message": "注销已申请。冷静期内可查看、导出或撤销；到期后将删除账号及全部云端数据",
    }


@router.delete("/deletion")
def cancel_deletion(auth=Depends(authenticate)):
    auth.user.deletion_at = None
    return {"message": "已撤销注销，账号可继续使用"}
