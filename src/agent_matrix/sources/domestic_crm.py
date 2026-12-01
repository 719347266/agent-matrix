"""Read-only enterprise CRM adapters. All requests originate on the owner's computer."""

from datetime import date, timedelta
import json
import secrets
from urllib.parse import urlencode
from .context_readers import exchange, row, MAX_RECORDS
from ..models import MatrixError

FIELDS = {
    "wecom_customers": ("corp_id", "secret", "members"),
    "fxiaoke": ("app_id", "secret", "permanent_code", "user"),
    "xiaoshouyi": ("access_token",),
}


def credentials(kind, body):
    result = {k: str(body.get(k) or "").strip() for k in FIELDS[kind]}
    if not all(result.values()):
        raise MatrixError("请填写管理员授权的凭证和读取范围。")
    if kind == "fxiaoke":
        result["deal_object"] = body.get("deal_object") or "NewOpportunityObj"
        if result["deal_object"] not in ("NewOpportunityObj", "SalesOpportunityObj", "OpportunityObj"):
            raise MatrixError("请选择企业启用的商机对象。")
    if kind == "xiaoshouyi":
        result["types"] = {}
        for name in ("company", "person", "deal"):
            value = str(body.get(name + "_type") or "").strip()
            if value:
                if not value.isdecimal() or value in result["types"]:
                    raise MatrixError("活动对象编号必须为互不相同的数字。")
                result["types"][value] = name
    return result


def checked(value, code, provider):
    if str(value.get(code)) != "0":
        raise MatrixError(f"{provider}未授权本次读取或接口限流，请核对应用权限后重试。")
    return value


def records_page(value, field):
    rows = value.get(field)
    if not isinstance(rows, list):
        raise MatrixError("供应商未返回完整记录列表，已保留上次读取结果。")
    return rows


def wecom(c, http):
    base = "https://qyapi.weixin.qq.com/cgi-bin/"

    def get(method, **params):
        return checked(http(base + method + "?" + urlencode(params)), "errcode", "企业微信")

    token = get("gettoken", corpid=c["corp_id"], corpsecret=c["secret"])["access_token"]
    users = set(c["members"].replace("，", " ").replace(",", " ").split())
    if not 1 <= len(users) <= 100:
        raise MatrixError("请选择 1 至 100 位获授权的客户联系成员。")
    ids = set()
    for member in sorted(users):
        ids.update(records_page(get("externalcontact/list", access_token=token, userid=member), "external_userid"))
        if len(ids) > MAX_RECORDS:
            raise MatrixError("联系人过多，请减少所选成员。")
    for uid in sorted(ids):
        cursor, seen, notes = "", set(), []
        while True:
            data = get("externalcontact/get", access_token=token, external_userid=uid, cursor=cursor)
            person = data["external_contact"]
            if person.get("external_userid") != uid:
                raise MatrixError("企业微信返回的客户标识不一致。")
            for f in records_page(data, "follow_user"):
                if f.get("userid") in users:
                    tags = "、".join(t["tag_name"] for t in f.get("tags", []) if t.get("tag_name"))
                    notes.append(
                        row(
                            "activity",
                            uid + ":" + f["userid"],
                            f.get("remark") or "客户跟进",
                            f.get("description"),
                            tags,
                            refs=["person:" + uid],
                        )
                    )
            cursor = data.get("next_cursor")
            if not cursor:
                break
            if cursor in seen or len(seen) > 500:
                raise MatrixError("企业微信分页未能完成。")
            seen.add(cursor)
        yield row(
            "person",
            uid,
            person.get("name"),
            person.get("corp_full_name") or person.get("corp_name"),
            person.get("position"),
        )
        yield from notes


def related(fields, mapping):
    refs = []
    for key, kind in mapping.items():
        value = fields.get(key)
        for uid in value if isinstance(value, list) else [value]:
            if isinstance(uid, dict):
                uid = uid.get("_id") or uid.get("id")
            if isinstance(uid, (str, int)) and uid:
                refs.append(f"{kind}:{uid}")
    return refs


def fxiaoke(c, http):
    def post(method, body):
        return checked(
            http(
                "https://open.fxiaoke.com/cgi/" + method + "?thirdTraceId=" + secrets.token_hex(12), payload=body
            ),
            "errorCode",
            "纷享销客",
        )

    auth = post(
        "corpAccessToken/get/V2",
        {"appId": c["app_id"], "appSecret": c["secret"], "permanentCode": c["permanent_code"]},
    )
    common = {"corpAccessToken": auth["corpAccessToken"], "corpId": auth["corpId"], "currentOpenUserId": c["user"]}
    for obj, typ in (
        ("AccountObj", "company"),
        ("ContactObj", "person"),
        (c.get("deal_object", "NewOpportunityObj"), "deal"),
        ("ActiveRecordObj", "activity"),
    ):
        offset = 0
        while True:
            info = {"offset": offset, "limit": 100, "filters": [], "orders": [{"fieldName": "_id", "isAsc": True}]}
            data = post(
                "crm/v2/data/query",
                {**common, "returnTotalNum": 1, "data": {"dataObjectApiName": obj, "search_query_info": info}},
            )["data"]
            rows = records_page(data, "dataList")
            for rec in rows:
                yield row(
                    typ,
                    rec["_id"],
                    rec.get("name") or rec.get("content"),
                    rec.get("content"),
                    rec.get("description"),
                    rec.get("email"),
                    rec.get("position"),
                    rec.get("sales_stage"),
                    refs=related(
                        rec,
                        {
                            "account_id": "company",
                            "contact_id": "person",
                            "contacts": "person",
                            "opportunity_id": "deal",
                            "sales_opportunity_id": "deal",
                            "new_opportunity_id": "deal",
                        },
                    ),
                )
            offset += len(rows)
            if offset >= int(data["total"]):
                break
            if not rows or offset > MAX_RECORDS:
                raise MatrixError("纷享销客分页未能完成，请缩小读取范围。")


def xiaoshouyi(c, http):
    base = "https://api.xiaoshouyi.com/data/v1/"
    headers = {"Authorization": "Bearer " + c["access_token"]}
    types = (
        ("Account", "company", "accountName", ""),
        ("Contact", "person", "contactName", ",accountId,email"),
        ("Opportunity", "deal", "opportunityName", ",accountId"),
    )
    for obj, typ, name, fields in types:
        offset = 0
        while True:
            q = f"select id,{name}{fields} from {obj} order by id limit {offset},100"
            data = http(base + "query?" + urlencode({"q": q}), headers=headers)
            rows = records_page(data, "records")
            for r in rows:
                yield row(typ, r["id"], r[name], r.get("email"), refs=related(r, {"accountId": "company"}))
            offset += len(rows)
            if offset >= int(data["totalSize"]):
                break
            if not rows or offset > MAX_RECORDS:
                raise MatrixError("销售易分页未能完成，请缩小读取范围。")
    today = date.today()
    criteria = {"startTime": str(today - timedelta(days=30)), "endTime": str(today)}
    count = 0
    for page in range(1, 1 + MAX_RECORDS // 30 + 1):
        data = http(
            base + "feed/activityRecord/list",
            headers=headers,
            form={"q": json.dumps(criteria), "page": page, "pageSize": 30},
        )
        rows = records_page(data, "records")
        for r in rows:
            typ = c.get("types", {}).get(str(r.get("belongId")))
            refs = [f"{typ}:{r['objectId']}"] if typ and r.get("objectId") else []
            yield row(
                "activity",
                r["id"],
                r.get("typeName") or "跟进记录",
                r.get("objectName"),
                r.get("content"),
                refs=refs,
            )
        count += len(rows)
        if count >= int(data["totalSize"]):
            return
        if not rows:
            break
    raise MatrixError("销售易活动记录分页未能完成。")


def read(kind, creds, http=exchange):
    result = {}
    for rec in {"wecom_customers": wecom, "fxiaoke": fxiaoke, "xiaoshouyi": xiaoshouyi}[kind](creds, http):
        if len(result) >= MAX_RECORDS:
            raise MatrixError("来源记录过多，请缩小授权范围。")
        result[rec["id"]] = rec
    return list(result.values())
