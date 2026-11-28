from datetime import timedelta
from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy import select
from .db import get_db
from .models import Record, Change, Mutation, Attachment, now
from .schemas import PushChanges
from .security import bound, writable
from .quota import (
    ensure_storage,
    usage,
    mobile_permission,
    source_names,
    record_read_only,
    feature_permission,
)
from .common import fail, iso, encoded, digest

router = APIRouter(prefix="/v1", tags=["清单同步"])


def record_view(record):
    return {
        "id": record.id,
        "kind": record.kind,
        "version": record.version,
        "updated_at": iso(record.updated_at),
        "deleted": record.deleted_at is not None,
        "deleted_at": iso(record.deleted_at),
        "device_id": record.device_id,
        "content": record.content,
    }


def get_record(db, user_id, rid):
    record = db.get(Record, (user_id, rid))
    if not record:
        fail(404, "NOT_FOUND", "没有找到这条清单记录，请先同步再重试")
    return record


def validate_references(db, user_id, content):
    for field, expected in (("project_id", "project"), ("item_id", "item")):
        if content.get(field):
            target = db.get(Record, (user_id, content[field]))
            if not target or target.kind != expected or target.deleted_at:
                fail(422, "REFERENCE_INVALID", "关联事项或项目不存在，请先同步关联记录")
    for rid in content.get("person_ids", []):
        target = db.get(Record, (user_id, rid))
        if not target or target.kind != "person" or target.deleted_at:
            fail(422, "REFERENCE_INVALID", "关联人员不存在，请先同步人员记录")
    for aid in content.get("attachment_ids", []):
        target = db.get(Attachment, aid)
        if (
            not target
            or target.user_id != user_id
            or target.state != "ready"
            or target.deleted_at
        ):
            fail(422, "ATTACHMENT_INVALID", "关联附件不可用，请先完成附件上传")


def apply_change(change, auth, db):
    request_digest = digest(encoded(change.model_dump(mode="json")))
    existing = db.get(Mutation, (auth.user.id, change.mutation_id))
    if existing:
        if existing.digest != request_digest:
            fail(
                409,
                "MUTATION_REUSED",
                "变更编号已用于另一项修改，请为新修改生成新的编号",
            )
        return {**existing.result, "replayed": True}
    record = db.get(Record, (auth.user.id, change.id))
    if (record.version if record else 0) != change.base_version:
        return {
            "id": change.id,
            "mutation_id": change.mutation_id,
            "status": "conflict",
            "message": "云端记录已发生变化，请对照云端版本合并后重试",
            "current": record_view(record) if record else None,
        }
    if record and record.kind != change.kind:
        fail(409, "KIND_IMMUTABLE", "记录类型不能修改，请使用新的记录编号")
    if change.operation != "upsert" and not record:
        fail(404, "NOT_FOUND", "没有找到要删除或恢复的记录，请先同步")
    if change.operation == "restore":
        if (
            not record.deleted_at
            or record.deleted_at + timedelta(days=auth.plan["recovery_days"]) <= now()
        ):
            fail(
                409,
                "RECOVERY_EXPIRED",
                "记录未被删除或已超出当前会员恢复期，请检查回收站",
            )
        mobile_permission(auth.device, auth.plan, "restore")
        content, deleted_at = record.content, None
        validate_references(db, auth.user.id, content)
    elif change.operation == "delete":
        mobile_permission(auth.device, auth.plan, "delete")
        if record.deleted_at:
            fail(409, "ALREADY_DELETED", "记录已经删除，请同步最新版本")
        content, deleted_at = record.content, now()
    else:
        if record and record.deleted_at:
            fail(409, "RESTORE_REQUIRED", "记录已删除，请先在恢复期内恢复，再修改内容")
        content, deleted_at = change.content, None
        validate_references(db, auth.user.id, content)
        operation = "edit" if record else "create"
        if record and record.kind == "item":
            changed = {k for k in content if content.get(k) != record.content.get(k)}
            if changed <= {"status"} and content["status"] == "done":
                operation = "complete"
            elif changed <= {"due_at"}:
                operation = "reschedule"
        mobile_permission(auth.device, auth.plan, operation)
    if change.operation != "delete":
        if record and record_read_only(db, auth.user, record, auth.plan):
            fail(
                403,
                "RECORD_READ_ONLY",
                "这条记录超出当前存储额度，暂时只读；可导出或删除，调整会员档位后可继续修改",
            )
        sources = source_names(db, auth.user.id)
        source = content.get("source")
        limit = auth.plan["sources"]
        if (
            source
            and limit is not None
            and (
                (source not in sources and len(sources) >= limit)
                or (source in sources and source not in sources[:limit])
            )
        ):
            fail(
                409,
                "SOURCE_LIMIT",
                "来源数量超出会员额度，这个来源暂时只读；请减少来源或调整会员档位",
            )
    timestamp = now()
    snapshot = {
        "id": change.id,
        "kind": change.kind,
        "version": change.base_version + 1,
        "updated_at": iso(timestamp),
        "deleted": deleted_at is not None,
        "deleted_at": iso(deleted_at),
        "device_id": auth.device.id,
        "content": content,
    }
    size = len(encoded(content))
    event_size = len(encoded(snapshot))
    if change.operation != "delete":
        ensure_storage(
            db,
            auth.user,
            auth.plan,
            size - (record.size_bytes if record else 0) + event_size,
        )
    auth.user.sequence += 1
    if not record:
        record = Record(
            user_id=auth.user.id,
            id=change.id,
            kind=change.kind,
            created_sequence=auth.user.sequence,
        )
        db.add(record)
    record.version, record.updated_at, record.deleted_at = (
        snapshot["version"],
        timestamp,
        deleted_at,
    )
    record.device_id, record.content, record.size_bytes = auth.device.id, content, size
    db.add(
        Change(
            user_id=auth.user.id,
            sequence=auth.user.sequence,
            record_id=record.id,
            snapshot=snapshot,
            size_bytes=event_size,
        )
    )
    result = {
        "id": change.id,
        "mutation_id": change.mutation_id,
        "status": "accepted",
        "version": record.version,
        "cursor": auth.user.sequence,
    }
    db.add(
        Mutation(
            user_id=auth.user.id,
            id=change.mutation_id,
            digest=request_digest,
            result=result,
        )
    )
    db.flush()
    return result


@router.post("/sync/push")
def push(body: PushChanges, auth=Depends(writable), db=Depends(get_db)):
    feature_permission(auth.plan, "sync")
    results = []
    for change in body.changes:
        try:
            results.append(apply_change(change, auth, db))
        except HTTPException as error:
            results.append(
                {
                    "id": change.id,
                    "mutation_id": change.mutation_id,
                    "status": "rejected",
                    "error": error.detail,
                }
            )
    return {
        "results": results,
        "cursor": auth.user.sequence,
        **usage(db, auth.user, auth.plan),
    }


@router.get("/sync/pull")
def pull(
    cursor: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    auth=Depends(bound),
    db=Depends(get_db),
):
    if cursor < auth.user.min_cursor:
        fail(
            410,
            "CURSOR_EXPIRED",
            "增量记录已超过保留期，请先下载全量快照，再继续增量同步",
            min_cursor=auth.user.min_cursor,
        )
    if cursor > auth.user.sequence:
        fail(400, "CURSOR_INVALID", "同步游标不属于当前账号，请重新获取全量快照")
    changes = list(
        db.scalars(
            select(Change)
            .where(Change.user_id == auth.user.id, Change.sequence > cursor)
            .order_by(Change.sequence)
            .limit(limit + 1)
        )
    )
    page = changes[:limit]
    return {
        "changes": [{"cursor": c.sequence, "record": c.snapshot} for c in page],
        "next_cursor": page[-1].sequence if page else cursor,
        "has_more": len(changes) > limit,
        "server_cursor": auth.user.sequence,
        **usage(db, auth.user, auth.plan),
    }


@router.get("/sync/snapshot")
def snapshot(
    after_id: str = Query(default="", max_length=80),
    limit: int = Query(default=100, ge=1, le=500),
    auth=Depends(bound),
    db=Depends(get_db),
):
    records = list(
        db.scalars(
            select(Record)
            .where(Record.user_id == auth.user.id, Record.id > after_id)
            .order_by(Record.id)
            .limit(limit + 1)
        )
    )
    page = records[:limit]
    return {
        "records": [record_view(r) for r in page],
        "next_after_id": page[-1].id if page else after_id,
        "has_more": len(records) > limit,
        "cursor": auth.user.sequence,
    }


@router.get("/records/{record_id}")
def read_record(record_id: str, auth=Depends(bound), db=Depends(get_db)):
    record = get_record(db, auth.user.id, record_id)
    return {
        **record_view(record),
        "read_only": record_read_only(db, auth.user, record, auth.plan),
    }


@router.get("/records/{record_id}/history")
def history(
    record_id: str,
    before_cursor: int | None = Query(default=None, ge=1),
    limit: int = Query(default=100, ge=1, le=500),
    auth=Depends(bound),
    db=Depends(get_db),
):
    get_record(db, auth.user.id, record_id)
    query = select(Change).where(
        Change.user_id == auth.user.id,
        Change.record_id == record_id,
        Change.created_at >= now() - timedelta(days=auth.plan["recovery_days"]),
    )
    if before_cursor is not None:
        query = query.where(Change.sequence < before_cursor)
    changes = list(db.scalars(query.order_by(Change.sequence.desc()).limit(limit + 1)))
    return {
        "changes": [
            {"cursor": c.sequence, "record": c.snapshot} for c in changes[:limit]
        ],
        "has_more": len(changes) > limit,
    }
