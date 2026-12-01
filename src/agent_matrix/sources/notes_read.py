"""Read only the repositories, documents and local notebooks selected by their owner."""

import re
from urllib.parse import urlsplit

from .context_readers import MAX_RECORDS, exchange, query, row
from ..models import MatrixError

KINDS = {"yuque", "siyuan"}
BOOK_ID = re.compile(r"[0-9]{14}-[a-z0-9]{7}")
BASE = "http://127.0.0.1:6806/api"
YUQUE = "https://www.yuque.com/api/v2/repos/"


def credentials(kind, body):
    token = str(body.get("token") or "").strip()
    if not token:
        raise MatrixError("请填写笔记访问令牌。")
    selected = {}
    for choice in body.get("pages") or []:
        key = str(choice.get("id") or "").strip()
        typ = choice.get("kind")
        if typ not in {"person", "project"}:
            raise MatrixError("请选择人物或项目资料。")
        if kind == "yuque":
            url = urlsplit(key)
            if url.scheme:
                if url.scheme != "https" or url.netloc not in {"yuque.com", "www.yuque.com"}:
                    raise MatrixError("请输入语雀知识库或文档的链接。")
                key = url.path.strip("/")
            if not re.fullmatch(r"[\w-]+/[\w-]+(?:/[\w-]+)?", key, re.ASCII):
                raise MatrixError("语雀链接应包含团队、知识库，或再加文档路径。")
        elif not BOOK_ID.fullmatch(key):
            raise MatrixError("请选择有效的思源笔记本。")
        if key in selected and selected[key] != typ:
            raise MatrixError("同一份笔记请选择一种资料类型。")
        selected[key] = typ
    if not 1 <= len(selected) <= 100:
        raise MatrixError("请选择 1 至 100 个读取范围。")
    return {"access_token": token, "selected": selected}


def _kernel(token, endpoint, body, call):
    if not token:
        raise MatrixError("请填写思源的 API 令牌。")
    data = call(BASE + endpoint, headers={"Authorization": "Token " + token}, payload=body)
    if data.get("code") != 0:
        raise MatrixError("思源未能读取所选资料，请确认笔记本已打开、令牌有效。")
    return data["data"]


def notebooks(token, call=exchange):
    data = _kernel(token, "/notebook/lsNotebooks", {}, call)
    return [
        {"id": v["id"], "name": v["name"]}
        for v in data["notebooks"]
        if not v.get("closed") and BOOK_ID.fullmatch(v["id"])
    ]


def _siyuan(token, selected, call):
    allowed = {b["id"] for b in notebooks(token, call)}
    for book, typ in selected.items():
        if not BOOK_ID.fullmatch(book) or book not in allowed:
            raise MatrixError("所选思源笔记本不可读，请在思源中打开后重试。")
        offset = 0
        while True:
            sql = f"SELECT id,content FROM blocks WHERE box='{book}' AND type='d' ORDER BY id LIMIT 50 OFFSET {offset}"
            docs = _kernel(token, "/query/sql", {"stmt": sql}, call)
            if not docs:
                break
            for doc in docs:
                if not BOOK_ID.fullmatch(doc["id"]):
                    raise MatrixError("思源返回了无效的文档标识。")
                data = _kernel(token, "/export/exportMdContent", {"id": doc["id"]}, call)
                yield row(typ, doc["id"], doc["content"], data["content"])
            offset += len(docs)


def _yuque(token, selected, call):
    headers = {"X-Auth-Token": token, "User-Agent": "Superlist-ReadOnly"}
    for key, typ in selected.items():
        team, book, *slug = key.split("/")
        base = YUQUE + team + "/" + book + "/docs"
        if slug:
            docs = [slug[0]]
        else:
            docs = []
            offset = 0
            while True:
                page = call(query(base, offset=offset, limit=100), headers=headers)["data"]
                if not page:
                    break
                docs.extend(str(d["slug"]) for d in page)
                offset += len(page)
                if offset > MAX_RECORDS or len(set(docs)) != len(docs):
                    raise MatrixError("语雀目录过大或分页重复，请选择更具体的文档。")
        for doc in docs:
            if not re.fullmatch(r"[\w-]+", doc, re.ASCII):
                raise MatrixError("语雀返回了无效的文档路径。")
            data = call(base + "/" + doc, headers=headers)["data"]
            yield row(selected.get(f"{team}/{book}/{doc}", typ), data["id"], data["title"], data["body"])


def read(kind, creds, call=exchange):
    records = {}
    read_docs = _yuque if kind == "yuque" else _siyuan
    for r in read_docs(creds["access_token"], creds["selected"], call):
        records[r["id"]] = r
        if len(records) > MAX_RECORDS:
            raise MatrixError("资料过多，请选择更小的范围。")
    return list(records.values())
