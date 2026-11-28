import hmac
from typing import Literal
from fastapi import APIRouter, Depends, Request, Query
from pydantic import Field
from sqlalchemy import select
from .schemas import Strict, Key
from .models import User, CreditLedger, CreditGrant
from .security import authenticate
from .db import get_db
from .quota import membership, usage
from .billing import balance, debit, ledger_view, grant_view, month_key
from .common import fail

router = APIRouter(tags=["AI 点数"])


class DebitRequest(Strict):
    user_id: str = Field(max_length=36)
    request_id: Key
    operation: str = Field(min_length=1, max_length=64)
    provider: Literal["hosted", "byo"]
    quantity: int = Field(default=1, ge=1, le=1000000)


@router.get("/v1/credits")
def get_balance(request: Request, auth=Depends(authenticate), db=Depends(get_db)):
    return {
        **balance(db, auth.user.id, auth.plan, request.app.state.settings),
        "operation_costs": request.app.state.plans["_billing"]["operation_costs"],
        "warnings": usage(db, auth.user, auth.plan)["warnings"],
    }


@router.get("/v1/credits/packages")
def packages(
    after_id: str = Query(default="", max_length=36),
    limit: int = Query(default=100, ge=1, le=500),
    auth=Depends(authenticate),
    db=Depends(get_db),
):
    rows = list(
        db.scalars(
            select(CreditGrant)
            .where(CreditGrant.user_id == auth.user.id, CreditGrant.id > after_id)
            .order_by(CreditGrant.id)
            .limit(limit + 1)
        )
    )
    return {
        "packages": [grant_view(g) for g in rows[:limit]],
        "has_more": len(rows) > limit,
        "next_after_id": rows[min(limit, len(rows)) - 1].id if rows else after_id,
    }


@router.get("/v1/credits/ledger")
def ledger(
    request: Request,
    month: str | None = Query(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
    after_id: str = Query(default="", max_length=36),
    limit: int = Query(default=100, ge=1, le=500),
    auth=Depends(authenticate),
    db=Depends(get_db),
):
    month = month or month_key(request.app.state.settings)
    entries = list(
        db.scalars(
            select(CreditLedger)
            .where(
                CreditLedger.user_id == auth.user.id,
                CreditLedger.month == month,
                CreditLedger.id > after_id,
            )
            .order_by(CreditLedger.id)
            .limit(limit + 1)
        )
    )
    return {
        "month": month,
        "entries": [ledger_view(e) for e in entries[:limit]],
        "has_more": len(entries) > limit,
        "next_after_id": entries[min(limit, len(entries)) - 1].id
        if entries
        else after_id,
    }


def internal_authorization(request: Request):
    key = request.app.state.settings.internal_api_key
    supplied = request.headers.get("X-Service-Key", "")
    if not key or not hmac.compare_digest(supplied, key):
        fail(
            401,
            "SERVICE_AUTH_REQUIRED",
            "此接口只允许可信的 AI 执行服务调用，请联系管理员配置服务凭证",
        )


@router.post("/internal/credits/debit", dependencies=[Depends(internal_authorization)])
def debit_credits(body: DebitRequest, request: Request, db=Depends(get_db)):
    user = db.scalar(select(User).where(User.id == body.user_id).with_for_update())
    if not user:
        fail(404, "NOT_FOUND", "账号不存在，请核对用户编号")
    _, plan = membership(db, user, request.app.state.plans)
    result = debit(
        db,
        user,
        plan,
        request.app.state.plans,
        request.app.state.settings,
        **body.model_dump(exclude={"user_id"}),
    )
    return {**result, "warnings": usage(db, user, plan)["warnings"]}
