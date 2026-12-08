"""一键全流程编排引擎（借鉴 AutoAnimeMv 一条龙思路 + 安全分流护栏）。

串联：
  1. scan    —— 扫描并识别选中的目录组；
  2. match   —— 自动匹配 TMDB（支持 AI 换词 / 挑候选兜底）+ 多季自动按线索分季 + 唯一归属特典目录自动确认；
  3. filter  —— 安全分流：只放行“已归属 + 已匹配 + 季号明确 + 预览零报错零重集冲突”的作品条目，
                其余不确定的安全留在原地并给出明确中文原因，供用户一键跳转人工处理；
  4. execute —— 调用同一套执行引擎后台移动 / 硬链接（每条落库，随时可撤销）；
  5. scrape  —— 自动本地刮削 NFO 与海报/背景图/季海报/单集剧照，实时回报双进度条。
"""

from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from ..config import get_media_root, load_settings
from ..store import (
    ensure_run,
    get_group,
    get_operation_progress,
    list_assignments,
    list_groups,
    list_rules,
    update_run,
)
from .ai import AiError, ai_status, pick_candidate
from .executor import normalize_transfer_mode
from .identify import apply_identification, special_suggestions
from .matcher import auto_pick, build_groups, find_group
from .merge import merge_same_work
from .metadata import MetadataError
from .operations import build_plan, create_operation, manager as operation_manager
from .pattern_cache import auto_apply_scan
from .pending import sync_for_scan
from .preview import build_preview, load_preset
from .queue import get_entries, init_queue, move as move_queue_entries, refresh_queue
from .scan_store import put_scan, save_scan
from .scanner import ScanError, scan_groups

_ACTIVE_OP_STATUSES = ("queued", "running", "paused")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class PipelineError(Exception):
    pass


class PipelineManager:
    """管理一键全流程后台任务：同一时刻最多运行一个，支持实时查进度与取消。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []
        self._cancel_flags: dict[str, threading.Event] = {}
        self._active_job_id: str | None = None

    def _public_snapshot(self, job: dict[str, Any]) -> dict[str, Any]:
        snap = {
            "job_id": job["job_id"],
            "status": job["status"],
            "stage": job["stage"],
            "group_ids": list(job["group_ids"]),
            "dry_run": bool(job["dry_run"]),
            "transfer_mode": job["transfer_mode"],
            "scrape": bool(job["scrape"]),
            "use_ai": bool(job["use_ai"]),
            "scan_id": job.get("scan_id"),
            "operation_id": job.get("operation_id"),
            "scan_stats": dict(job.get("scan_stats") or {}),
            "match_progress": dict(job.get("match_progress") or {}),
            "filter_summary": {
                **(job.get("filter_summary") or {}),
                "skipped_items": list((job.get("filter_summary") or {}).get("skipped_items") or []),
            },
            "operation_progress": None,
            "error": job.get("error") or "",
            "message": job.get("message") or "",
            "started_at": job["started_at"],
            "finished_at": job.get("finished_at"),
        }
        op_id = job.get("operation_id")
        if op_id:
            snap["operation_progress"] = get_operation_progress(str(op_id))
        return snap

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            return self._public_snapshot(job)

    def latest(self) -> dict[str, Any] | None:
        with self._lock:
            if not self._order:
                return None
            job = self._jobs.get(self._order[-1])
            return self._public_snapshot(job) if job else None

    def cancel(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            flag = self._cancel_flags.get(job_id)
            if flag is not None:
                flag.set()
            op_id = job.get("operation_id")
        if op_id:
            try:
                operation_manager.cancel(str(op_id))
            except Exception:
                pass
        return self.get(job_id)

    def start(
        self,
        group_ids: list[str] | None = None,
        *,
        naming_preset_id: str | None = None,
        transfer_mode: str | None = None,
        scrape: bool | None = None,
        use_ai: bool = True,
        dry_run: bool = False,
        run_sync: bool = False,
    ) -> dict[str, Any]:
        settings = load_settings()
        if not str(settings.get("providers.tmdb_api_key") or "").strip():
            raise PipelineError("请先在「设置」页填写 TMDB API Key 再运行一键全流程")

        resolved_groups = []
        if group_ids:
            for gid in group_ids:
                g = get_group(gid)
                if g is None:
                    raise PipelineError(f"目录组不存在：{gid}")
                resolved_groups.append(g)
        else:
            resolved_groups = list_groups()
        if not resolved_groups:
            raise PipelineError("请先添加并选择至少一个目录组")

        preset = load_preset(naming_preset_id)
        if preset is None:
            raise PipelineError("未找到可用的命名预设")

        resolved_mode = normalize_transfer_mode(
            transfer_mode or settings.get("execution.transfer_mode")
        )
        resolved_scrape = (
            bool(scrape) if scrape is not None else bool(settings.get("scraper.enabled", False))
        )

        with self._lock:
            if self._active_job_id:
                cur = self._jobs.get(self._active_job_id)
                if cur and cur["status"] == "running":
                    raise PipelineError("已有一个一键全流程任务正在运行，请等待完成或先取消")
            if not dry_run and operation_manager.running():
                raise PipelineError("当前有文件执行任务正在运行，请等它结束后再启动一键全流程")

            job_id = f"pipe-{uuid.uuid4().hex[:10]}"
            cancel_event = threading.Event()
            job: dict[str, Any] = {
                "job_id": job_id,
                "status": "running",
                "stage": "scan",
                "group_ids": [str(g["id"]) for g in resolved_groups],
                "dry_run": bool(dry_run),
                "transfer_mode": resolved_mode,
                "scrape": resolved_scrape,
                "use_ai": bool(use_ai),
                "scan_id": None,
                "operation_id": None,
                "scan_stats": {},
                "match_progress": {
                    "total_groups": 0,
                    "done_groups": 0,
                    "auto_matched": 0,
                    "ai_matched": 0,
                    "need_manual": 0,
                    "current_work": "",
                },
                "filter_summary": {
                    "ready_works": 0,
                    "ready_entries": 0,
                    "ready_files": 0,
                    "skipped_works": 0,
                    "skipped_items": [],
                },
                "error": "",
                "message": "正在扫描目录组…",
                "started_at": _now(),
                "finished_at": None,
            }
            self._jobs[job_id] = job
            self._order.append(job_id)
            self._cancel_flags[job_id] = cancel_event
            self._active_job_id = job_id
            # 最多保留最近 20 条记录
            while len(self._order) > 20:
                oldest = self._order.pop(0)
                if oldest != self._active_job_id:
                    self._jobs.pop(oldest, None)
                    self._cancel_flags.pop(oldest, None)

        args = (job_id, resolved_groups, preset, resolved_mode, resolved_scrape, bool(use_ai), bool(dry_run))
        if run_sync:
            self._worker(*args)
            return self.get(job_id) or self._public_snapshot(job)

        thread = threading.Thread(target=self._worker, args=args, daemon=True)
        thread.start()
        return self.get(job_id) or self._public_snapshot(job)

    def _update(self, job_id: str, **patch: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.update(patch)

    def _cancelled(self, job_id: str) -> bool:
        flag = self._cancel_flags.get(job_id)
        return bool(flag and flag.is_set())

    def _worker(
        self,
        job_id: str,
        groups: list[dict],
        preset: dict,
        transfer_mode: str,
        scrape: bool,
        use_ai: bool,
        dry_run: bool,
    ) -> None:
        # 延迟导入，避免模块循环依赖
        from ..api.routes_match import (
            _ai_retry_search,
            _apply_meta_with_retry,
            _decorate_groups,
            _finalize_pending_base_seasons,
            _search_tmdb_with_retry,
            _work_payload,
        )

        try:
            settings = load_settings()
            api_key = str(settings.get("providers.tmdb_api_key") or "").strip()
            language = str(settings.get("providers.tmdb_lang") or "zh-CN")

            # ---------------- 阶段 1：扫描与识别 ----------------
            self._update(job_id, stage="scan", message="正在扫描并识别目录组…")
            scan = scan_groups(groups, get_media_root(), settings, list_rules())
            apply_identification(scan, list_assignments(), settings, [])
            auto_apply_scan(scan, preset, settings)
            init_queue(scan)
            put_scan(scan)
            scan_id = str(scan["scan_id"])

            run = ensure_run(scan_id, scan.get("groups") or [])
            update_run(
                run["id"],
                stage="scan",
                snapshot_patch={
                    "scan": {
                        "file_count": len(scan.get("files") or []),
                        "groups": [str(g.get("name") or g.get("id") or "") for g in scan.get("groups") or []],
                    }
                },
            )
            sync_for_scan(scan)

            work_groups = build_groups(scan.get("files") or [])
            videos = [f for f in scan.get("files") or [] if f.get("category") == "video"]
            unassigned_videos = [
                f for f in videos if not str((f.get("identify") or {}).get("work_id") or "").strip()
            ]
            self._update(
                job_id,
                scan_id=scan_id,
                scan_stats={
                    "total_files": len(scan.get("files") or []),
                    "video_count": len(videos),
                    "works_count": len(work_groups),
                    "unassigned_count": len(unassigned_videos),
                },
            )

            if self._cancelled(job_id):
                self._finish(job_id, "cancelled", "任务已取消")
                return

            # ---------------- 阶段 2：自动匹配 TMDB + 自动分季 ----------------
            ai = ai_status(settings) if use_ai else {"configured": False, "batch_limit": 0}
            ai_budget = int(ai.get("batch_limit") or 0) if ai.get("configured") else 0

            rows_by_work_id: dict[str, list[dict]] = {}
            for row in videos:
                wid = str((row.get("identify") or {}).get("work_id") or "")
                if wid:
                    rows_by_work_id.setdefault(wid, []).append(row)

            total_groups = len(work_groups)
            done_groups = 0
            auto_matched = 0
            ai_matched = 0
            need_manual = 0
            manual_reasons: dict[str, str] = {}

            self._update(
                job_id,
                stage="match",
                message=f"正在自动匹配 {total_groups} 部作品…",
                match_progress={
                    "total_groups": total_groups,
                    "done_groups": 0,
                    "auto_matched": 0,
                    "ai_matched": 0,
                    "need_manual": 0,
                    "current_work": "",
                },
            )

            for group in work_groups:
                if self._cancelled(job_id):
                    save_scan(scan)
                    self._finish(job_id, "cancelled", "匹配阶段已取消")
                    return

                gid = str(group["group_id"])
                title = str(group.get("title") or "")
                self._update(
                    job_id,
                    message=f"正在匹配：{title}",
                    match_progress={
                        "total_groups": total_groups,
                        "done_groups": done_groups,
                        "auto_matched": auto_matched,
                        "ai_matched": ai_matched,
                        "need_manual": need_manual,
                        "current_work": title,
                    },
                )
                rows = rows_by_work_id.get(gid) or find_group(scan.get("files") or [], gid)
                if not title:
                    need_manual += 1
                    manual_reasons[gid] = "标题为空，需手动搜索"
                    done_groups += 1
                    continue

                try:
                    candidates = _search_tmdb_with_retry(title, api_key, language)
                except MetadataError as exc:
                    need_manual += 1
                    manual_reasons[gid] = f"TMDB 搜索失败：{exc}"
                    done_groups += 1
                    continue

                if not candidates and ai_budget > 0:
                    ai_budget -= 1
                    candidates, _ai_q, err = _ai_retry_search(
                        group, rows, title, api_key, language, settings
                    )
                    if not candidates:
                        need_manual += 1
                        manual_reasons[gid] = f"未搜到结果（{err or '需手动搜索'}）"
                        done_groups += 1
                        continue

                if not candidates:
                    need_manual += 1
                    manual_reasons[gid] = "TMDB 未搜到匹配作品，需手动搜索"
                    done_groups += 1
                    continue

                pick_status, chosen, scored = auto_pick(group, candidates)
                applied = False
                if pick_status == "auto" and chosen is not None:
                    try:
                        _apply_meta_with_retry(
                            scan, group, rows, int(chosen["id"]), str(chosen["media_type"]), persist=False
                        )
                        auto_matched += 1
                        applied = True
                    except MetadataError as exc:
                        manual_reasons[gid] = f"拉取详情失败：{exc}"
                elif pick_status == "choose" and len(scored) >= 2 and ai_budget > 0:
                    ai_budget -= 1
                    try:
                        picked = pick_candidate(
                            _work_payload(group, rows),
                            [item["candidate"] for item in scored[:6]],
                            settings,
                        )
                    except AiError as exc:
                        picked = {"id": None, "valid": True, "message": str(exc)}
                    chosen_cand = None
                    if picked.get("id") is not None:
                        chosen_cand = next(
                            (
                                item["candidate"]
                                for item in scored
                                if str(item["candidate"].get("id")) == str(picked["id"])
                            ),
                            None,
                        )
                    if picked.get("valid") and chosen_cand is not None:
                        try:
                            _apply_meta_with_retry(
                                scan,
                                group,
                                rows,
                                int(chosen_cand["id"]),
                                str(chosen_cand["media_type"]),
                                persist=False,
                            )
                            ai_matched += 1
                            applied = True
                        except MetadataError as exc:
                            manual_reasons[gid] = f"AI 选中后拉取详情失败：{exc}"
                    else:
                        manual_reasons[gid] = str(
                            picked.get("message") or "有多个相似候选，AI 也无法唯一确定，请手动挑选"
                        )
                else:
                    manual_reasons[gid] = "有多个相似候选，需手动挑选"

                if not applied:
                    need_manual += 1
                done_groups += 1

            _finalize_pending_base_seasons(scan)
            merge_same_work(scan)

            # 自动确认「结构唯一归属」的特典目录（例如作品文件夹下唯一的 SPs / CDs / EXTRA）
            decorated_after = _decorate_groups(scan, build_groups(scan.get("files") or []))
            safe_work_ids: set[str] = set()
            decorated_by_id: dict[str, dict] = {}
            for g in decorated_after:
                wid = str(g["group_id"])
                decorated_by_id[wid] = g
                if g.get("match") and not g.get("season_pending") and not g.get("mixed_match"):
                    safe_work_ids.add(wid)

            special_decisions = scan.setdefault("special_decisions", {})
            for sug in special_suggestions(scan, []):
                fkey = str(sug.get("folder_key") or "")
                cands = sug.get("candidates") or []
                if not fkey or fkey in special_decisions or len(cands) != 1:
                    continue
                owner_wid = str(cands[0].get("work_id") or "")
                if owner_wid in safe_work_ids:
                    owner_group = decorated_by_id.get(owner_wid) or {}
                    match_info = owner_group.get("match") or {}
                    special_decisions[fkey] = {
                        "work_id": owner_wid,
                        "title": str(match_info.get("name") or cands[0].get("title") or ""),
                        "year": cands[0].get("year"),
                        "source": "auto",
                    }

            refresh_queue(scan)
            save_scan(scan)

            self._update(
                job_id,
                match_progress={
                    "total_groups": total_groups,
                    "done_groups": done_groups,
                    "auto_matched": auto_matched,
                    "ai_matched": ai_matched,
                    "need_manual": need_manual,
                    "current_work": "",
                },
            )

            if self._cancelled(job_id):
                self._finish(job_id, "cancelled", "任务已取消")
                return

            # ---------------- 阶段 3：安全分流（只放行完全确定的条目） ----------------
            self._update(job_id, stage="filter", message="正在校验命名预览并安全分流…")
            preview_data = build_preview(scan, preset, settings)
            rows_by_entry: dict[str, list[dict]] = {}
            for prow in preview_data.get("rows") or []:
                eid = str(prow.get("entry_id") or "")
                if eid:
                    rows_by_entry.setdefault(eid, []).append(prow)

            all_entries = get_entries(scan)
            ready_entry_ids: list[str] = []
            match_stage_ids: list[str] = []
            preview_hold_ids: list[str] = []
            ready_work_set: set[str] = set()
            ready_file_count = 0

            skipped_by_key: dict[tuple[str, str], dict[str, Any]] = {}

            def add_skip(title_text: str, category: str, reason_text: str, count: int = 1) -> None:
                k = (title_text or "未命名", category)
                item = skipped_by_key.get(k)
                if item is None:
                    skipped_by_key[k] = {
                        "title": title_text or "未命名",
                        "category": category,
                        "reason": reason_text,
                        "count": count,
                    }
                else:
                    item["count"] += count

            for entry in all_entries:
                eid = str(entry.get("entry_id") or "")
                wid = str(entry.get("work_id") or "")
                etitle = str(entry.get("title") or entry.get("filename") or "")

                if entry.get("needs_assign") or not wid:
                    match_stage_ids.append(eid)
                    add_skip(etitle, "unassigned", "未归属到作品，请到「匹配作品 → 未归属区」指派")
                    continue

                group_info = decorated_by_id.get(wid)
                if group_info is None or not group_info.get("match"):
                    match_stage_ids.append(eid)
                    reason = manual_reasons.get(wid) or "未匹配到唯一 TMDB 作品，需手动匹配"
                    add_skip(etitle, "unmatched", reason)
                    continue

                if group_info.get("season_pending"):
                    match_stage_ids.append(eid)
                    add_skip(
                        str((group_info.get("match") or {}).get("name") or etitle),
                        "season_pending",
                        f"多季剧集（{len(group_info.get('season_options') or [])} 季）缺少季号线索，请到「匹配作品」页选季",
                    )
                    continue

                if group_info.get("mixed_match"):
                    match_stage_ids.append(eid)
                    add_skip(etitle, "unmatched", "同组存在多个不同 TMDB 匹配，需手动确认")
                    continue

                erows = rows_by_entry.get(eid) or []
                if not erows:
                    match_stage_ids.append(eid)
                    continue

                if any(r.get("collection") and r.get("action") == "skip" for r in erows):
                    match_stage_ids.append(eid)
                    add_skip(etitle, "collection", "整季合集文件需手动选择原样搬运或指定季存放")
                    continue

                if any(r.get("status") == "error" for r in erows):
                    preview_hold_ids.append(eid)
                    first_err = next(
                        (
                            "；".join(r.get("messages") or [])
                            for r in erows
                            if r.get("status") == "error"
                        ),
                        "存在重复集或路径冲突，需手动处理",
                    )
                    add_skip(
                        str((group_info.get("match") or {}).get("name") or etitle),
                        "conflict",
                        first_err or "存在重复集或路径冲突，需手动处理",
                    )
                    continue

                actionable_rows = [r for r in erows if r.get("action") == "rename" and r.get("status") != "error"]
                if not actionable_rows:
                    continue

                ready_entry_ids.append(eid)
                ready_work_set.add(wid)
                ready_file_count += len(actionable_rows)

            if match_stage_ids:
                move_queue_entries(scan, match_stage_ids, "match")
            if ready_entry_ids or preview_hold_ids:
                move_queue_entries(scan, ready_entry_ids + preview_hold_ids, "preview")
            scan.setdefault("selections", {})["preview"] = list(ready_entry_ids)
            save_scan(scan)

            skipped_list = sorted(
                skipped_by_key.values(), key=lambda x: (x["category"], -int(x["count"]), x["title"])
            )
            filter_summary = {
                "ready_works": len(ready_work_set),
                "ready_entries": len(ready_entry_ids),
                "ready_files": ready_file_count,
                "skipped_works": len(skipped_list),
                "skipped_items": skipped_list[:50],
            }
            self._update(job_id, filter_summary=filter_summary)

            if dry_run:
                self._finish(
                    job_id,
                    "done",
                    f"预演完成：可自动整理 {len(ready_work_set)} 部作品（{ready_file_count} 个文件），"
                    f"安全跳过 {len(skipped_list)} 组待人工项",
                )
                return

            if not ready_entry_ids:
                self._finish(
                    job_id,
                    "done",
                    "扫描与匹配已完成，但没有可直接自动执行的条目（其余条目已安全保留在待人工区）",
                )
                return

            # ---------------- 阶段 4 & 5：执行整理 + 本地刮削 ----------------
            ready_entry_set = set(ready_entry_ids)
            selected_file_ids = [
                fid
                for entry in all_entries
                if entry.get("entry_id") in ready_entry_set and not entry.get("is_folder")
                for fid in (entry.get("file_ids") or [])
            ]
            selected_folder_ids = [
                str(entry.get("folder_key") or "")
                for entry in all_entries
                if entry.get("entry_id") in ready_entry_set and entry.get("is_folder") and entry.get("folder_key")
            ]

            exec_preview = build_preview(
                scan,
                preset,
                settings,
                file_ids=selected_file_ids,
                folder_ids=selected_folder_ids,
            )
            exec_rows = [
                r
                for r in exec_preview.get("rows") or []
                if r.get("action") == "rename" and r.get("status") != "error"
            ]
            if not exec_rows:
                self._finish(job_id, "done", "没有可执行的有效文件")
                return

            policy = str(settings.get("execution.conflict_policy") or "skip")
            keep_empty_dirs = bool(settings.get("execution.keep_empty_dirs", False))
            plan = build_plan(exec_rows)
            op_id, _batches = create_operation(
                scan_id=scan_id,
                preset_id=str(preset.get("id") or ""),
                preset_name=str(preset.get("name") or ""),
                items=plan,
                groups=exec_preview["groups"],
                policy=policy,
                transfer_mode=transfer_mode,
                extra_summary={
                    "scrape_requested": scrape,
                    "pipeline_job_id": job_id,
                },
            )
            self._update(
                job_id,
                stage="execute",
                operation_id=op_id,
                message=f"正在整理 {len(exec_rows)} 个文件…",
            )
            started = operation_manager.start(
                op_id,
                policy,
                keep_empty_dirs,
                transfer_mode=transfer_mode,
            )
            if not started:
                self._finish(job_id, "failed", "无法启动后台整理任务（可能有其他执行任务正在进行）")
                return

            # 等待后台整理 + 刮削完成，同步更新当前阶段
            while True:
                prog = get_operation_progress(op_id)
                if prog is None:
                    break
                op_status = str(prog.get("status") or "")
                sp = (prog.get("summary") or {}).get("scrape_progress") or {}
                if sp.get("status") == "running":
                    self._update(job_id, stage="scrape", message="正在刮削 NFO 与海报/剧照…")
                elif op_status in _ACTIVE_OP_STATUSES:
                    self._update(job_id, stage="execute", message=f"正在整理文件（{prog.get('processed', 0)}/{prog.get('total', 0)}）…")
                if op_status not in _ACTIVE_OP_STATUSES:
                    break
                time.sleep(0.5)

            final_prog = get_operation_progress(op_id) or {}
            final_op_status = str(final_prog.get("status") or "done")
            done_cnt = int(final_prog.get("done") or 0)
            scrape_info = (final_prog.get("summary") or {}).get("scrape") or {}
            if final_op_status == "cancelled" or self._cancelled(job_id):
                self._finish(job_id, "cancelled", f"任务已取消（已处理 {done_cnt} 个文件）")
            else:
                scrape_text = (
                    f"，刮削 NFO {scrape_info.get('nfo_written', 0)} 个 / 图片 {scrape_info.get('images_downloaded', 0)} 张"
                    if scrape_info and scrape_info.get("works_scraped", 0) > 0
                    else ""
                )
                skip_text = (
                    f"，安全跳过 {len(skipped_list)} 组待人工项"
                    if skipped_list
                    else ""
                )
                self._finish(
                    job_id,
                    "done",
                    f"一键全流程完成：成功整理 {done_cnt} 个文件{scrape_text}{skip_text}",
                )
        except (ScanError, MetadataError, PipelineError, ValueError, OSError) as exc:
            self._finish(job_id, "failed", f"运行失败：{exc}", error=str(exc))
        except Exception as exc:
            self._finish(job_id, "failed", f"运行出错：{exc}", error=str(exc))

    def _finish(self, job_id: str, status: str, message: str, error: str = "") -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job["status"] = status
                job["stage"] = "done" if status == "done" else job["stage"]
                job["message"] = message
                if error:
                    job["error"] = error
                job["finished_at"] = _now()
            if self._active_job_id == job_id:
                self._active_job_id = None


pipeline_manager = PipelineManager()
