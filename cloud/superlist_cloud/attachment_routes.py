import os
import tempfile
from datetime import timedelta
from urllib.parse import quote
from fastapi import APIRouter, Depends, Request, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from .models import Attachment, now, uid
from .db import get_db
from .security import writable, bound
from .quota import ensure_storage, usage, mobile_permission, feature_permission
from .schemas import AttachmentCreate
from .common import fail, owned, iso
from .storage import LocalStorage

router = APIRouter(prefix="/v1/attachments", tags=["附件"])


def attachment_view(obj):
    return {
        "id": obj.id,
        "filename": obj.filename,
        "content_type": obj.content_type,
        "size_bytes": obj.size_bytes,
        "state": obj.state,
        "deleted_at": iso(obj.deleted_at),
        "expires_at": iso(obj.expires_at),
    }


def pending_attachment(db, attachment_id, auth):
    obj = owned(db, Attachment, attachment_id, auth.user.id)
    if obj.state != "pending" or obj.deleted_at or obj.expires_at <= now():
        fail(409, "UPLOAD_EXPIRED", "上传申请已完成或过期，请重新申请上传地址")
    return obj


@router.post("")
def reserve(
    body: AttachmentCreate, request: Request, auth=Depends(writable), db=Depends(get_db)
):
    feature_permission(auth.plan, "attachments")
    mobile_permission(auth.device, auth.plan, "attach")
    settings = request.app.state.settings
    if body.size_bytes > settings.max_upload_bytes:
        fail(
            413,
            "FILE_TOO_LARGE",
            "文件超出单次上传大小限制，请压缩或拆分后上传",
            max_bytes=settings.max_upload_bytes,
        )
    ensure_storage(db, auth.user, auth.plan, body.size_bytes)
    aid = uid()
    obj = Attachment(
        id=aid,
        user_id=auth.user.id,
        **body.model_dump(),
        object_key=f"objects/{auth.user.id}/{aid}",
        expires_at=now() + timedelta(minutes=settings.upload_minutes),
    )
    target = request.app.state.storage.upload_target(
        obj.object_key, body.size_bytes, body.content_type, settings.upload_minutes * 60
    )
    if isinstance(request.app.state.storage, LocalStorage):
        target["url"] = (
            settings.public_url.rstrip("/") + f"/v1/attachments/{aid}/upload"
        )
    db.add(obj)
    db.flush()
    return {
        "attachment": attachment_view(obj),
        "upload": target,
        **usage(db, auth.user, auth.plan),
    }


@router.put("/{attachment_id}/upload")
async def upload(
    attachment_id: str, request: Request, auth=Depends(writable), db=Depends(get_db)
):
    feature_permission(auth.plan, "attachments")
    mobile_permission(auth.device, auth.plan, "attach")
    obj = pending_attachment(db, attachment_id, auth)
    storage = request.app.state.storage
    if not isinstance(storage, LocalStorage):
        fail(400, "DIRECT_UPLOAD_REQUIRED", "请使用申请接口返回的对象存储上传地址")
    if request.headers.get("content-length") != str(obj.size_bytes):
        fail(400, "SIZE_MISMATCH", "上传大小与申请大小不同，请重新申请上传地址")
    target = storage.path("pending/" + obj.object_key)
    target.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    fd, path = tempfile.mkstemp(dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            async for chunk in request.stream():
                size += len(chunk)
                if size > obj.size_bytes:
                    fail(413, "SIZE_MISMATCH", "文件超过申请的大小，请重新申请上传地址")
                file.write(chunk)
        if size != obj.size_bytes:
            fail(400, "SIZE_MISMATCH", "文件未传完整，请重新上传")
        os.replace(path, target)
    finally:
        if os.path.exists(path):
            os.unlink(path)
    return {"message": "文件已接收，请调用完成上传接口"}


@router.post("/{attachment_id}/complete")
def complete(
    attachment_id: str, request: Request, auth=Depends(writable), db=Depends(get_db)
):
    feature_permission(auth.plan, "attachments")
    mobile_permission(auth.device, auth.plan, "attach")
    obj = owned(db, Attachment, attachment_id, auth.user.id)
    if obj.state == "ready" and not obj.deleted_at:
        return {"attachment": attachment_view(obj), **usage(db, auth.user, auth.plan)}
    pending_attachment(db, attachment_id, auth)
    storage = request.app.state.storage
    try:
        size = storage.staged_size(obj.object_key)
    except Exception:
        fail(409, "UPLOAD_MISSING", "还没有收到完整文件，请先上传后再确认")
    if size != obj.size_bytes:
        storage.delete(obj.object_key)
        fail(409, "SIZE_MISMATCH", "实际文件大小与申请不符，请重新上传")
    # 已预留额度；期间降档则不把超额临时对象转成正式附件。
    if (
        auth.plan["storage_bytes"] is not None
        and usage(db, auth.user, auth.plan)["usage"]["storage_bytes"]
        > auth.plan["storage_bytes"]
    ):
        fail(
            409,
            "STORAGE_LIMIT",
            "当前存储已超额，暂时不能完成新附件，请清理数据或调整会员档位",
        )
    storage.finalize(obj.object_key)
    obj.state = "ready"
    return {"attachment": attachment_view(obj), **usage(db, auth.user, auth.plan)}


@router.get("")
def list_attachments(
    after_id: str = Query(default="", max_length=36),
    limit: int = Query(default=100, ge=1, le=500),
    auth=Depends(bound),
    db=Depends(get_db),
):
    objects = list(
        db.scalars(
            select(Attachment)
            .where(Attachment.user_id == auth.user.id, Attachment.id > after_id)
            .order_by(Attachment.id)
            .limit(limit + 1)
        )
    )
    return {
        "attachments": [attachment_view(a) for a in objects[:limit]],
        "has_more": len(objects) > limit,
        "next_after_id": objects[min(limit, len(objects)) - 1].id
        if objects
        else after_id,
    }


@router.get("/{attachment_id}/download")
def download(
    attachment_id: str, request: Request, auth=Depends(bound), db=Depends(get_db)
):
    obj = owned(db, Attachment, attachment_id, auth.user.id)
    if obj.state != "ready" or obj.deleted_at:
        fail(
            404, "ATTACHMENT_UNAVAILABLE", "附件尚未上传完成或已经删除，请检查附件列表"
        )
    try:
        stream = request.app.state.storage.open(obj.object_key)
    except Exception:
        fail(503, "STORAGE_UNAVAILABLE", "附件暂时无法读取，请稍后重试或联系管理员")

    def chunks():
        try:
            while chunk := stream.read(65536):
                yield chunk
        finally:
            stream.close()

    return StreamingResponse(
        chunks(),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''"
            + quote(obj.filename),
            "Content-Length": str(obj.size_bytes),
        },
    )


@router.delete("/{attachment_id}")
def delete_attachment(attachment_id: str, auth=Depends(writable), db=Depends(get_db)):
    mobile_permission(auth.device, auth.plan, "attach")
    obj = owned(db, Attachment, attachment_id, auth.user.id)
    if obj.deleted_at is None:
        obj.deleted_at = now()
    return {
        "attachment": attachment_view(obj),
        "message": "附件已移入回收站，恢复期结束后才释放存储空间",
    }


@router.post("/{attachment_id}/restore")
def restore_attachment(attachment_id: str, auth=Depends(writable), db=Depends(get_db)):
    mobile_permission(auth.device, auth.plan, "attach")
    obj = owned(db, Attachment, attachment_id, auth.user.id)
    if (
        obj.state != "ready"
        or not obj.deleted_at
        or obj.deleted_at + timedelta(days=auth.plan["recovery_days"]) <= now()
    ):
        fail(409, "RECOVERY_EXPIRED", "附件未被删除或已超出恢复期，请检查回收站")
    obj.deleted_at = None
    return {"attachment": attachment_view(obj)}
