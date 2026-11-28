"""User profiles and saved resume sessions.

Files live in S3 when RESUME_BUCKET is set, otherwise in a local folder (LOCAL_DATA_DIR,
default ~/.jams-resume-tool) for single-user copies. One folder per user id:

    users/<user_id>/sessions/<session_id>/resume.docx
    users/<user_id>/sessions/<session_id>/resume.pdf
    users/<user_id>/sessions/<session_id>/original.<ext>   uploaded resumes (kind="original")

Everything else (profile, session list, resume data) lives in DynamoDB when DATA_TABLE is
set - one table, one partition per user:

    pk = USER#<user_id>   sk = PROFILE              email, industry, years, timestamps
    pk = USER#<user_id>   sk = SESSION#<session_id> title, kind, score, saved_at, ... + body (JSON)
    LSI by_saved_at (pk, saved_at)                  -> "my sessions, newest first" in one query

Without DATA_TABLE it falls back to JSON files in S3 (meta.json / session.json / profile.json).

Session "kind": "generated" (built in the app), "original" (an uploaded resume as-is),
"improved" (the reviewed/enhanced version of an uploaded original) or "cover_letter".

The user id always comes from a Cognito-verified sign-in (see accounts.py), never from the
browser, so one user can't read another user's data.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import boto3

from .schemas import JobAnalysis, ResumeDraft

_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")
_MAX_BODY = 350_000          # DynamoDB items max out at 400 KB; leave headroom for attributes
_META_FIELDS = ("session_id", "kind", "title", "job", "score", "saved_at", "industry", "years",
                "original_id", "file_sha", "file_ext")
_CTYPES = {".pdf": "application/pdf", ".txt": "text/plain", ".png": "image/png", ".jpg": "image/jpeg",
           ".jpeg": "image/jpeg", ".webp": "image/webp",
           ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


def enabled() -> bool:
    return bool(os.getenv("RESUME_BUCKET"))


def using_dynamodb() -> bool:
    return bool(os.getenv("DATA_TABLE"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _region() -> str:
    return os.getenv("AWS_REGION", "us-east-1")


def _s3():
    return boto3.client("s3", region_name=_region())


def _table():
    return boto3.resource("dynamodb", region_name=_region()).Table(os.environ["DATA_TABLE"])


def _bucket() -> str:
    b = os.getenv("RESUME_BUCKET")
    if not b:
        raise RuntimeError("RESUME_BUCKET is not set in .env.")
    return b


def _check(user_id: str, session_id: str | None = None) -> None:
    if not _ID.match(user_id or "") or (session_id is not None and not _ID.match(session_id)):
        raise ValueError("Invalid id.")


def _prefix(user_id: str, session_id: str | None = None) -> str:
    _check(user_id, session_id)
    p = f"users/{user_id}/sessions/"
    return p + f"{session_id}/" if session_id else p


# ---------------------------------------------------------------------------
# Blob store: S3 when RESUME_BUCKET is set, else a local folder
# ---------------------------------------------------------------------------
def local_dir() -> Path:
    return Path(os.getenv("LOCAL_DATA_DIR") or Path.home() / ".jams-resume-tool").expanduser()


def _local(key: str) -> Path:
    path = (local_dir() / key).resolve()
    if local_dir().resolve() not in path.parents:
        raise ValueError("Invalid path.")
    return path


def _put_file(key: str, data: bytes, ctype: str) -> None:
    if enabled():
        _s3().put_object(Bucket=_bucket(), Key=key, Body=data, ContentType=ctype, ServerSideEncryption="AES256")
        return
    path = _local(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)   # atomic: a half-written file is never listed


def _get_file(key: str) -> bytes | None:
    if enabled():
        try:
            return _s3().get_object(Bucket=_bucket(), Key=key)["Body"].read()
        except _s3().exceptions.NoSuchKey:
            return None
    path = _local(key)
    return path.read_bytes() if path.exists() else None


def _keys(prefix: str) -> list[str]:
    if enabled():
        s3, out = _s3(), []
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=_bucket(), Prefix=prefix):
            out += [o["Key"] for o in page.get("Contents", [])]
        return out
    root = local_dir()
    base = _local(prefix) if prefix else root
    if not base.exists():
        return []
    return [str(f.relative_to(root)) for f in base.rglob("*") if f.is_file() and not f.name.endswith(".tmp")]


def _delete_prefix(prefix: str) -> None:
    keys = _keys(prefix)
    if enabled():
        if keys:
            _s3().delete_objects(Bucket=_bucket(), Delete={"Objects": [{"Key": k} for k in keys], "Quiet": True})
        return
    for k in keys:
        _local(k).unlink(missing_ok=True)


def _copy_to(key: str, dest: Path) -> None:
    data = _get_file(key)
    if data is None:
        raise FileNotFoundError(key)
    Path(dest).write_bytes(data)


def _plain(v):
    """DynamoDB returns numbers as Decimal; hand back ints/floats."""
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    return v


# ---------------------------------------------------------------------------
# Record store: DynamoDB, or JSON files in S3 as a fallback
# ---------------------------------------------------------------------------
def _record_put(user_id: str, meta: dict, body: dict) -> None:
    sid = meta["session_id"]
    body_json = json.dumps(body)
    if using_dynamodb():
        if len(body_json.encode()) > _MAX_BODY:
            raise ValueError("This resume is too large to save.")
        item = {"pk": f"USER#{user_id}", "sk": f"SESSION#{sid}", "body": body_json,
                **{k: v for k, v in meta.items() if v is not None and v != ""}}
        _table().put_item(Item=item)
    else:
        p = _prefix(user_id, sid)
        _put_file(p + "session.json", body_json.encode(), "application/json")
        _put_file(p + "meta.json", json.dumps(meta).encode(), "application/json")  # last: listed = complete


def _record_list(user_id: str) -> list[dict]:
    """Newest first, metadata only."""
    _check(user_id)
    if using_dynamodb():
        from boto3.dynamodb.conditions import Key
        items, kwargs = [], {"IndexName": "by_saved_at", "ScanIndexForward": False,
                             "KeyConditionExpression": Key("pk").eq(f"USER#{user_id}")}
        while True:
            r = _table().query(**kwargs)
            items += r["Items"]
            if "LastEvaluatedKey" not in r:
                break
            kwargs["ExclusiveStartKey"] = r["LastEvaluatedKey"]
        return [{k: _plain(i.get(k)) for k in _META_FIELDS if k in i} for i in items]
    keys = [k for k in _keys(_prefix(user_id)) if k.endswith("/meta.json")]
    metas = [json.loads(b) for k in keys if (b := _get_file(k)) is not None]
    return sorted(metas, key=lambda m: m.get("saved_at", ""), reverse=True)


def _record_get(user_id: str, session_id: str) -> tuple[dict, dict]:
    """(meta, body)."""
    _check(user_id, session_id)
    if using_dynamodb():
        item = _table().get_item(Key={"pk": f"USER#{user_id}", "sk": f"SESSION#{session_id}"}).get("Item")
        if not item:
            raise KeyError("That session no longer exists.")
        return {k: _plain(item.get(k)) for k in _META_FIELDS if k in item}, json.loads(item["body"])
    p = _prefix(user_id, session_id)
    meta, body = _get_file(p + "meta.json"), _get_file(p + "session.json")
    if meta is None or body is None:
        raise KeyError("That session no longer exists.")
    return json.loads(meta), json.loads(body)


def _record_delete(user_id: str, session_id: str) -> None:
    _check(user_id, session_id)
    if using_dynamodb():
        _table().delete_item(Key={"pk": f"USER#{user_id}", "sk": f"SESSION#{session_id}"})


# ---------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------
def get_profile(user_id: str) -> dict:
    _check(user_id)
    if using_dynamodb():
        item = _table().get_item(Key={"pk": f"USER#{user_id}", "sk": "PROFILE"}).get("Item") or {}
        return {k: _plain(v) for k, v in item.items() if k not in ("pk", "sk")}
    data = _get_file(f"users/{user_id}/profile.json")
    return json.loads(data) if data else {}


def update_profile(user_id: str, **fields) -> None:
    """Set the given fields (empty values are skipped); records created_at the first time."""
    _check(user_id)
    fields = {k: v for k, v in fields.items() if v not in (None, "")}
    now = _now()
    if using_dynamodb():
        names = {f"#{k}": k for k in fields} | {"#u": "updated_at", "#c": "created_at"}
        values = {f":{k}": v for k, v in fields.items()} | {":now": now}
        sets = [f"#{k} = :{k}" for k in fields] + ["#u = :now", "#c = if_not_exists(#c, :now)"]
        _table().update_item(Key={"pk": f"USER#{user_id}", "sk": "PROFILE"},
                             UpdateExpression="SET " + ", ".join(sets),
                             ExpressionAttributeNames=names, ExpressionAttributeValues=values)
        return
    profile = get_profile(user_id)
    profile = {"created_at": now, **profile, **fields, "updated_at": now}
    _put_file(f"users/{user_id}/profile.json", json.dumps(profile).encode(), "application/json")


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------
def save_session(user_id: str, *, title: str, draft: ResumeDraft, analysis: JobAnalysis | None,
                 background: str, jd: str, preferences: str, score: int | None,
                 docx_path: str, pdf_path: str, session_id: str | None = None,
                 extra_meta: dict | None = None, extra_body: dict | None = None) -> str:
    """Create a session, or overwrite `session_id` if given. Returns the session id."""
    session_id = session_id or uuid.uuid4().hex
    p = _prefix(user_id, session_id)
    meta = {
        "session_id": session_id,
        "title": (title or "").strip()[:120] or draft.resume.headline[:120] or "Untitled resume",
        "job": (f"{analysis.job_title} · {analysis.company}" if analysis and analysis.company
                else analysis.job_title if analysis else ""),
        "score": score,
        "saved_at": _now(),
        "kind": "generated",
        **(extra_meta or {}),
    }
    body = {
        **(extra_body or {}),
        "draft": draft.model_dump(mode="json"),
        "analysis": analysis.model_dump(mode="json") if analysis else None,
        "background": background, "jd": jd, "preferences": preferences,
    }
    _put_file(p + "resume.docx", Path(docx_path).read_bytes(), _CTYPES[".docx"])
    _put_file(p + "resume.pdf", Path(pdf_path).read_bytes(), _CTYPES[".pdf"])
    _record_put(user_id, meta, body)  # last: a listed session always has its files
    return session_id


def save_original(user_id: str, *, title: str, file_path: str, text: str, notes: list[str],
                  industry: str, years: str, file_sha: str) -> str:
    """Store an uploaded resume exactly as uploaded, plus its extracted text."""
    session_id = uuid.uuid4().hex
    p = _prefix(user_id, session_id)
    ext = Path(file_path).suffix.lower()
    if ext not in _CTYPES:
        raise ValueError("Unsupported file type.")
    meta = {"session_id": session_id, "kind": "original", "title": (title or "My resume").strip()[:120],
            "job": "", "score": None, "industry": industry, "years": years, "file_sha": file_sha,
            "file_ext": ext, "saved_at": _now()}
    body = {"kind": "original", "text": text, "notes": notes, "industry": industry, "years": years,
            "file_name": Path(file_path).name}
    _put_file(p + "original" + ext, Path(file_path).read_bytes(), _CTYPES[ext])
    _record_put(user_id, meta, body)
    return session_id


def save_cover_letter(user_id: str, *, title: str, letter_text: str, jd: str, company: str, job: str,
                      docx_path: str, pdf_path: str, review_md: str = "", session_id: str | None = None) -> str:
    """Store a cover letter (its editable text + the Word/PDF built from it)."""
    session_id = session_id or uuid.uuid4().hex
    p = _prefix(user_id, session_id)
    meta = {"session_id": session_id, "kind": "cover_letter",
            "title": (title or "").strip()[:120] or (f"Cover letter - {company}" if company else "Cover letter"),
            "job": job, "score": None, "saved_at": _now()}
    body = {"kind": "cover_letter", "letter_text": letter_text, "jd": jd, "company": company, "review_md": review_md}
    _put_file(p + "resume.docx", Path(docx_path).read_bytes(), _CTYPES[".docx"])
    _put_file(p + "resume.pdf", Path(pdf_path).read_bytes(), _CTYPES[".pdf"])
    _record_put(user_id, meta, body)
    return session_id


def find_original(user_id: str, file_sha: str) -> dict | None:
    """The saved original with this exact file content, if any (avoids duplicate uploads)."""
    return next((m for m in list_sessions(user_id) if m.get("kind") == "original" and m.get("file_sha") == file_sha), None)


def list_sessions(user_id: str) -> list[dict]:
    """Newest first."""
    return _record_list(user_id)


def load_session(user_id: str, session_id: str) -> dict:
    """Generated/improved: dict(kind, draft, analysis, background, jd, preferences, review).
    Original: dict(kind="original", text, notes, industry, years, file_name, file_ext)."""
    meta, d = _record_get(user_id, session_id)
    if d.get("kind") == "original":
        return {**d, "file_ext": meta.get("file_ext", "")}
    if d.get("kind") == "cover_letter":
        return {**d, "title": meta.get("title", "")}
    return {
        "kind": d.get("kind", "generated"), "review": d.get("review"),
        "draft": ResumeDraft.model_validate(d["draft"]),
        "analysis": JobAnalysis.model_validate(d["analysis"]) if d.get("analysis") else None,
        "background": d.get("background", ""), "jd": d.get("jd", ""), "preferences": d.get("preferences", ""),
    }


def download_original(user_id: str, session_id: str, out_dir: Path, file_name: str, file_ext: str) -> str:
    if file_ext not in _CTYPES:
        raise ValueError("Unsupported file type.")
    dest_dir = Path(out_dir) / user_id / session_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / (Path(file_name).stem + file_ext)
    _copy_to(_prefix(user_id, session_id) + "original" + file_ext, dest)
    return str(dest)


def download_files(user_id: str, session_id: str, out_dir: Path, base_name: str) -> tuple[str, str]:
    """Fetch the exact .docx and .pdf that were saved. Returns (docx_path, pdf_path)."""
    p = _prefix(user_id, session_id)
    out_dir = Path(out_dir) / user_id / session_id   # per-user folder: no name clashes between users
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for ext in ("docx", "pdf"):
        dest = out_dir / f"{base_name}.{ext}"
        _copy_to(p + f"resume.{ext}", dest)
        paths.append(str(dest))
    return paths[0], paths[1]


def delete_session(user_id: str, session_id: str) -> None:
    """Delete the record and its files (the bucket keeps old file versions for 30 days)."""
    _record_delete(user_id, session_id)
    _delete_prefix(_prefix(user_id, session_id))


# ---------------------------------------------------------------------------
# One-off migration: S3 JSON records -> DynamoDB
# ---------------------------------------------------------------------------
def migrate_s3_records_to_dynamodb() -> list[str]:
    """Copy every S3 meta.json/session.json/profile.json into DynamoDB. Idempotent. Leaves the S3 JSON in place."""
    if not using_dynamodb():
        raise RuntimeError("Set DATA_TABLE first.")
    s3, bucket, done = _s3(), _bucket(), []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="users/"):
        for o in page.get("Contents", []):
            parts = o["Key"].split("/")
            if parts[-1] == "meta.json" and len(parts) == 5:
                user_id, sid = parts[1], parts[3]
                meta = json.loads(s3.get_object(Bucket=bucket, Key=o["Key"])["Body"].read())
                body = json.loads(s3.get_object(Bucket=bucket, Key=o["Key"][:-9] + "session.json")["Body"].read())
                meta.setdefault("kind", body.get("kind", "generated"))
                _record_put(user_id, meta, body)
                done.append(f"session {sid}")
            elif parts[-1] == "profile.json" and len(parts) == 3:
                prof = json.loads(s3.get_object(Bucket=bucket, Key=o["Key"])["Body"].read())
                update_profile(parts[1], **{k: v for k, v in prof.items() if k not in ("created_at", "updated_at")})
                done.append(f"profile {parts[1][:8]}…")
    return done


# ---------------------------------------------------------------------------
# App status (written by the budget guard Lambda) and "download everything"
# ---------------------------------------------------------------------------
def get_app_status() -> dict:
    """{'level': 'ok' | 'warn' | 'paused', 'message': str} for the current month."""
    if not using_dynamodb():
        return {"level": "ok", "message": ""}
    item = _table().get_item(Key={"pk": "APP", "sk": "STATUS"}).get("Item") or {}
    if item.get("month") != datetime.now(timezone.utc).strftime("%Y-%m"):
        return {"level": "ok", "message": ""}
    return {"level": item.get("level", "ok"), "message": item.get("message", "")}


def export_all(user_id: str, out_dir: Path) -> str | None:
    """Zip every saved file for this user. Returns the zip path, or None if there's nothing saved."""
    import zipfile
    sessions = list_sessions(user_id)
    if not sessions:
        return None
    dest_dir = Path(out_dir) / user_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    zip_path = dest_dir / f"my_resumes_{datetime.now(timezone.utc):%Y-%m-%d}.zip"
    used: set[str] = set()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for m in sessions:
            p = _prefix(user_id, m["session_id"])
            label = {"original": "Original", "improved": "Improved", "cover_letter": "Cover letter"}.get(m.get("kind"), "Resume")
            stem = re.sub(r"[^\w\- ]+", "", f"{m.get('saved_at', '')[:10]} {label} - {m.get('title', 'resume')}").strip()[:90]
            files = ([("original" + m["file_ext"], m["file_ext"])] if m.get("kind") == "original"
                     else [("resume.docx", ".docx"), ("resume.pdf", ".pdf")])
            for key, ext in files:
                name, n = f"{stem}{ext}", 2
                while name in used:
                    name, n = f"{stem} ({n}){ext}", n + 1
                used.add(name)
                data = _get_file(p + key)
                if data is not None:
                    zf.writestr(name, data)
    return str(zip_path)
