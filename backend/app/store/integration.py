"""外部联动入库任务记录（SQLite integration_jobs 表）。"""

from __future__ import annotations

import json
import uuid
from typing import Any

from .db import _connect, _now


def _row_to_job(row) -> dict[str, Any]:
    try:
        summary = json.loads(row["summary"] or "{}")
    except json.JSONDecodeError:
        summary = {}
    summary_dict = summary if isinstance(summary, dict) else {}
    targets = summary_dict.get("targets")
    webhook = summary_dict.get("webhook")
    return {
        "id": row["id"],
        "external_ref": row["external_ref"] or "",
        "source_path": row["source_path"] or "",
        "id_type": row["id_type"] or "tmdb",
        "work_id": row["work_id"] or "",
        "tmdb_id": row["tmdb_id"],
        "bangumi_id": row["bangumi_id"],
        "work_title": row["work_title"] or "",
        "media_type": row["media_type"] or "tv",
        "season": row["season"],
        "transfer_mode": row["transfer_mode"] or "move",
        "scrape": bool(row["scrape"]),
        "status": row["status"] or "queued",
        "scan_id": row["scan_id"] or "",
        "operation_id": row["operation_id"] or "",
        "message": row["message"] or "",
        "targets": targets if isinstance(targets, list) else [],
        "webhook": webhook if isinstance(webhook, dict) else None,
        "summary": summary_dict,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def create_integration_job(
    *,
    source_path: str,
    id_type: str,
    work_id: str,
    tmdb_id: int | None = None,
    bangumi_id: int | None = None,
    media_type: str = "tv",
    season: int | None = None,
    transfer_mode: str = "move",
    scrape: bool = False,
    external_ref: str = "",
    status: str = "running",
    message: str = "",
) -> dict[str, Any]:
    job_id = f"job-{uuid.uuid4().hex[:10]}"
    now = _now()
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO integration_jobs(
                id, external_ref, source_path, id_type, work_id, tmdb_id, bangumi_id,
                work_title, media_type, season, transfer_mode, scrape, status,
                scan_id, operation_id, message, summary, created_at, updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?, '', '', ?, '{}', ?, ?)
            """,
            (
                job_id,
                str(external_ref or ""),
                str(source_path or ""),
                str(id_type or "tmdb"),
                str(work_id or ""),
                tmdb_id,
                bangumi_id,
                str(media_type or "tv"),
                season,
                str(transfer_mode or "move"),
                1 if scrape else 0,
                status,
                str(message or ""),
                now,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM integration_jobs WHERE id = ?", (job_id,)).fetchone()
    return _row_to_job(row)


def update_integration_job(
    job_id: str,
    *,
    status: str | None = None,
    tmdb_id: int | None = None,
    bangumi_id: int | None = None,
    work_title: str | None = None,
    media_type: str | None = None,
    scan_id: str | None = None,
    operation_id: str | None = None,
    external_ref: str | None = None,
    message: str | None = None,
    summary: dict[str, Any] | None = None,
    summary_patch: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    fields: list[str] = ["updated_at = ?"]
    params: list[Any] = [_now()]
    if status is not None:
        fields.append("status = ?")
        params.append(status)
    if tmdb_id is not None:
        fields.append("tmdb_id = ?")
        params.append(int(tmdb_id))
    if bangumi_id is not None:
        fields.append("bangumi_id = ?")
        params.append(int(bangumi_id))
    if work_title is not None:
        fields.append("work_title = ?")
        params.append(str(work_title))
    if media_type is not None:
        fields.append("media_type = ?")
        params.append(str(media_type))
    if scan_id is not None:
        fields.append("scan_id = ?")
        params.append(str(scan_id))
    if operation_id is not None:
        fields.append("operation_id = ?")
        params.append(str(operation_id))
    if external_ref is not None:
        fields.append("external_ref = ?")
        params.append(str(external_ref))
    if message is not None:
        fields.append("message = ?")
        params.append(str(message))
    with _connect() as conn:
        if summary is not None:
            merged_summary = dict(summary)
            if summary_patch:
                merged_summary.update(summary_patch)
            fields.append("summary = ?")
            params.append(json.dumps(merged_summary, ensure_ascii=False))
        elif summary_patch is not None:
            existing_row = conn.execute(
                "SELECT summary FROM integration_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if existing_row is None:
                return None
            try:
                current_summary = json.loads(existing_row["summary"] or "{}")
            except json.JSONDecodeError:
                current_summary = {}
            if not isinstance(current_summary, dict):
                current_summary = {}
            current_summary.update(summary_patch)
            fields.append("summary = ?")
            params.append(json.dumps(current_summary, ensure_ascii=False))
        params.append(job_id)
        conn.execute(f"UPDATE integration_jobs SET {', '.join(fields)} WHERE id = ?", params)
        row = conn.execute("SELECT * FROM integration_jobs WHERE id = ?", (job_id,)).fetchone()
    return _row_to_job(row) if row is not None else None


def get_integration_job(job_id: str) -> dict[str, Any] | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM integration_jobs WHERE id = ?", (job_id,)).fetchone()
    return _row_to_job(row) if row is not None else None


def list_integration_jobs(limit: int = 30) -> list[dict[str, Any]]:
    capped = max(1, min(int(limit or 30), 200))
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM integration_jobs ORDER BY created_at DESC LIMIT ?",
            (capped,),
        ).fetchall()
    return [_row_to_job(row) for row in rows]
