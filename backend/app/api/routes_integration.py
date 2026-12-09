"""外部联动 API：供类 Radarr/Sonarr 内容库管理工具触发自动匹配、硬链接/移动重命名与刮削。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..config import (
    read_api_key,
    read_integration_workflow_preset_id,
    write_integration_workflow_preset_id,
)
from ..core import auth
from ..core.integration import IntegrationError, run_ingest, submit_ingest_async
from ..store import (
    get_integration_job,
    get_workflow_preset,
    list_integration_jobs,
    list_workflow_presets,
)

router = APIRouter(prefix="/integration")


def _require_integration_auth(request: Request) -> None:
    """外部入库鉴权：启用了 API Key 时，必须携带有效 X-API-Key / Bearer（或已登录的网页会话）。"""
    if not auth.api_key_enabled():
        return
    if auth.verify_api_key(auth.extract_api_key(request.headers)):
        return
    if auth.password_enabled() and auth.is_authenticated(request.cookies.get(auth.COOKIE_NAME)):
        return
    raise HTTPException(
        status_code=401,
        detail="外部联动 API Key 无效或缺失（请在请求头传入 X-API-Key 或 Authorization: Bearer <key>）",
    )


class IngestRequest(BaseModel):
    path: str
    id_type: str = "tmdb"
    work_id: str | int | None = None
    tmdb_id: int | None = None
    bangumi_id: int | None = None
    media_type: str = ""
    season: int | None = None
    group_id: str = ""
    target_dir: str = ""
    workflow_preset_id: str = ""
    naming_preset_id: str = ""
    transfer_mode: str | None = None
    scrape: bool | None = None
    conflict_policy: str | None = None
    dry_run: bool = False
    async_mode: bool = False
    webhook_url: str = ""
    external_ref: str = ""


class IntegrationConfigPayload(BaseModel):
    default_workflow_preset_id: str = ""


@router.get("/api-key")
def api_key_status() -> dict:
    key = read_api_key()
    return {
        "enabled": bool(key),
        "api_key": key,
        "masked": auth.mask_api_key(key),
    }


@router.post("/api-key/rotate")
def api_key_rotate() -> dict:
    key = auth.generate_api_key()
    return {
        "enabled": True,
        "api_key": key,
        "masked": auth.mask_api_key(key),
    }


@router.delete("/api-key")
def api_key_delete() -> dict:
    auth.clear_api_key()
    return {"enabled": False, "api_key": "", "masked": ""}


@router.get("/config")
def integration_config() -> dict:
    """读取外部联动专属配置（如外部任务默认使用的工作流预设）。"""
    preset_id = read_integration_workflow_preset_id()
    preset = get_workflow_preset(preset_id) if preset_id else None
    if preset_id and preset is None:
        preset_id = ""
    return {
        "default_workflow_preset_id": preset_id,
        "default_workflow_preset_name": str(preset.get("name") or "") if preset else "",
        "workflow_presets": [
            {
                "id": item["id"],
                "name": item["name"],
                "naming_preset_id": item.get("naming_preset_id") or "",
                "transfer_mode": (item.get("options") or {}).get("transfer_mode") or "move",
                "scraper_enabled": bool((item.get("options") or {}).get("scraper_enabled")),
                "is_default": bool(item.get("is_default")),
            }
            for item in list_workflow_presets()
        ],
    }


@router.put("/config")
def update_integration_config(payload: IntegrationConfigPayload) -> dict:
    """设置外部任务默认工作流预设（留空表示跟随网页端当前全局设置）。"""
    target_id = str(payload.default_workflow_preset_id or "").strip()
    preset = None
    if target_id:
        preset = get_workflow_preset(target_id)
        if preset is None:
            raise HTTPException(status_code=404, detail=f"指定的工作流预设不存在：{target_id}")
    saved_id = write_integration_workflow_preset_id(target_id)
    return {
        "default_workflow_preset_id": saved_id,
        "default_workflow_preset_name": str(preset.get("name") or "") if preset else "",
    }


@router.post("/ingest")
def ingest(payload: IngestRequest, request: Request) -> dict:
    """外部工具一键入库接口：传入路径 + TMDB/Bangumi ID，完成匹配、硬链接/移动重命名与刮削。"""
    _require_integration_auth(request)
    kwargs = dict(
        path=payload.path,
        id_type=payload.id_type,
        work_id=payload.work_id,
        tmdb_id=payload.tmdb_id,
        bangumi_id=payload.bangumi_id,
        media_type=payload.media_type,
        season=payload.season,
        group_id=payload.group_id,
        target_dir=payload.target_dir,
        workflow_preset_id=payload.workflow_preset_id,
        naming_preset_id=payload.naming_preset_id,
        transfer_mode=payload.transfer_mode,
        scrape=payload.scrape,
        conflict_policy=payload.conflict_policy,
        dry_run=payload.dry_run,
        external_ref=payload.external_ref,
        webhook_url=payload.webhook_url,
    )
    try:
        if payload.async_mode and not payload.dry_run:
            return submit_ingest_async(**kwargs)
        return run_ingest(**kwargs)
    except IntegrationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/jobs")
def jobs(limit: int = 30) -> dict:
    return {"jobs": list_integration_jobs(limit)}


@router.get("/jobs/{job_id}")
def job_detail(job_id: str) -> dict:
    job = get_integration_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="联动任务不存在")
    return job
