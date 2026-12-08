"""一键全流程接口：扫描 → 自动匹配与分季 → 安全分流 → 整理（移动/硬链接）→ 刮削。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..core.pipeline import PipelineError, pipeline_manager

router = APIRouter()


class PipelineRunRequest(BaseModel):
    group_ids: list[str] = []
    naming_preset_id: str | None = None
    transfer_mode: str | None = None
    scrape: bool | None = None
    use_ai: bool = True
    dry_run: bool = False


@router.post("/pipeline/run")
def run_pipeline(payload: PipelineRunRequest) -> dict:
    """启动一键全流程后台任务，立即返回 job_id 供前端轮询进度。"""
    try:
        return pipeline_manager.start(
            group_ids=payload.group_ids or None,
            naming_preset_id=payload.naming_preset_id,
            transfer_mode=payload.transfer_mode,
            scrape=payload.scrape,
            use_ai=payload.use_ai,
            dry_run=payload.dry_run,
        )
    except PipelineError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/pipeline/latest")
def latest_pipeline() -> dict:
    """读取最近一次一键全流程任务状态（用于刷新页面后恢复显示）。"""
    return {"job": pipeline_manager.latest()}


@router.get("/pipeline/{job_id}")
def pipeline_status(job_id: str) -> dict:
    job = pipeline_manager.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="一键全流程任务不存在或已过期")
    return job


@router.post("/pipeline/{job_id}/cancel")
def cancel_pipeline(job_id: str) -> dict:
    job = pipeline_manager.cancel(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="一键全流程任务不存在")
    return job
