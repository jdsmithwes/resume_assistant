"""Saved resume sessions in S3.

Layout, one folder per Cognito user id (`sub`):

    users/<user_id>/sessions/<session_id>/meta.json     title, timestamps, job, score
    users/<user_id>/sessions/<session_id>/session.json  draft + analysis + the inputs
    users/<user_id>/sessions/<session_id>/resume.docx
    users/<user_id>/sessions/<session_id>/resume.pdf

The user id always comes from a Cognito-verified sign-in (see accounts.py), never
from the browser, so one user can't read another user's folder.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

import boto3

from .schemas import JobAnalysis, ResumeDraft

_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")


def enabled() -> bool:
    return bool(os.getenv("RESUME_BUCKET"))


def _s3():
    return boto3.client("s3", region_name=os.getenv("AWS_REGION", "us-east-1"))


def _bucket() -> str:
    b = os.getenv("RESUME_BUCKET")
    if not b:
        raise RuntimeError("RESUME_BUCKET is not set in .env.")
    return b


def _prefix(user_id: str, session_id: str | None = None) -> str:
    if not _ID.match(user_id or "") or (session_id is not None and not _ID.match(session_id)):
        raise ValueError("Invalid id.")
    p = f"users/{user_id}/sessions/"
    return p + f"{session_id}/" if session_id else p


def save_session(user_id: str, *, title: str, draft: ResumeDraft, analysis: JobAnalysis | None,
                 background: str, jd: str, preferences: str, score: int | None,
                 docx_path: str, pdf_path: str, session_id: str | None = None) -> str:
    """Create a session, or overwrite `session_id` if given. Returns the session id."""
    s3, bucket = _s3(), _bucket()
    session_id = session_id or uuid.uuid4().hex
    p = _prefix(user_id, session_id)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    meta = {
        "session_id": session_id,
        "title": (title or "").strip()[:120] or draft.resume.headline[:120] or "Untitled resume",
        "job": (f"{analysis.job_title} · {analysis.company}" if analysis and analysis.company
                else analysis.job_title if analysis else ""),
        "score": score,
        "saved_at": now,
    }
    body = {
        "draft": draft.model_dump(mode="json"),
        "analysis": analysis.model_dump(mode="json") if analysis else None,
        "background": background, "jd": jd, "preferences": preferences,
    }
    put = lambda key, data, ctype: s3.put_object(Bucket=bucket, Key=p + key, Body=data, ContentType=ctype,  # noqa: E731
                                                 ServerSideEncryption="AES256")
    put("session.json", json.dumps(body).encode(), "application/json")
    put("resume.docx", Path(docx_path).read_bytes(),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    put("resume.pdf", Path(pdf_path).read_bytes(), "application/pdf")
    put("meta.json", json.dumps(meta).encode(), "application/json")  # last: a listed session is complete
    return session_id


def list_sessions(user_id: str) -> list[dict]:
    """Newest first."""
    s3, bucket = _s3(), _bucket()
    keys = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=_prefix(user_id)):
        keys += [o["Key"] for o in page.get("Contents", []) if o["Key"].endswith("/meta.json")]
    metas = [json.loads(s3.get_object(Bucket=bucket, Key=k)["Body"].read()) for k in keys]
    return sorted(metas, key=lambda m: m.get("saved_at", ""), reverse=True)


def load_session(user_id: str, session_id: str) -> dict:
    """Returns dict(draft=ResumeDraft, analysis=JobAnalysis|None, background, jd, preferences)."""
    obj = _s3().get_object(Bucket=_bucket(), Key=_prefix(user_id, session_id) + "session.json")
    d = json.loads(obj["Body"].read())
    return {
        "draft": ResumeDraft.model_validate(d["draft"]),
        "analysis": JobAnalysis.model_validate(d["analysis"]) if d.get("analysis") else None,
        "background": d.get("background", ""), "jd": d.get("jd", ""), "preferences": d.get("preferences", ""),
    }


def download_files(user_id: str, session_id: str, out_dir: Path, base_name: str) -> tuple[str, str]:
    """Fetch the exact .docx and .pdf that were saved. Returns (docx_path, pdf_path)."""
    s3, bucket, p = _s3(), _bucket(), _prefix(user_id, session_id)
    out_dir = Path(out_dir) / user_id / session_id   # per-user folder: no name clashes between users
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for ext in ("docx", "pdf"):
        dest = out_dir / f"{base_name}.{ext}"
        s3.download_file(bucket, p + f"resume.{ext}", str(dest))
        paths.append(str(dest))
    return paths[0], paths[1]


def delete_session(user_id: str, session_id: str) -> None:
    """Delete current versions (the bucket keeps old versions for 30 days)."""
    s3, bucket, p = _s3(), _bucket(), _prefix(user_id, session_id)
    keys = [{"Key": p + k} for k in ("meta.json", "session.json", "resume.docx", "resume.pdf")]
    s3.delete_objects(Bucket=bucket, Delete={"Objects": keys, "Quiet": True})
