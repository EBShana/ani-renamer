"""外部联动入库引擎：供 Radarr / Sonarr 类内容库管理工具调用。

完整流水线：
1. 校验传入路径（必须在 MEDIA_ROOT 内）并定位所属目录组（或校验显式 target_dir）；
2. 定向扫描该文件/目录（不扫整个源目录），单文件自动带出同主名字幕；
3. 按传入的 TMDB ID / Bangumi ID（支持单传或双传）拉取完整元数据并强制绑定所有扫描条目；
4. 用同一套 preview.build_preview 生成目标路径（所见即所得），出现路径撞车等预览错误时安全拦下；
5. 按移动 / 硬链接执行入库并落入标准执行历史（支持在网页端一键撤销）；
6. 如启用刮削，直接复用本次已拉取的元数据写出 NFO 与海报/背景图/季海报/单集剧照。
"""

from __future__ import annotations

import errno
import json
import os
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..config import (
    get_media_root,
    load_settings,
    naming_settings_from_options,
    read_integration_workflow_preset_id,
    workflow_settings_from_options,
)
from ..scanner_helpers import is_under
from ..store import (
    create_integration_job,
    finalize_operation,
    get_group,
    get_naming_preset,
    get_operation,
    get_workflow_preset,
    list_groups,
    list_rules,
    operation_item_counts,
    update_integration_job,
    update_operation_item,
    update_operation_summary,
)
from .executor import (
    DirIndex,
    build_group_map,
    execute_item,
    is_within,
    normalize_policy,
    normalize_transfer_mode,
)
from .metadata import USER_AGENT, MetadataError, download_binary
from .operations import (
    _write_move_markers,
    build_plan,
    build_summary,
    collect_extracted_by_folder,
    create_operation,
)
from .preview import build_preview, load_preset
from .scan_store import put_scan, save_scan
from .scanner import ScanError, resolve_entry, scan_target_path
from .scraper import fetch_merged_metadata, infer_show_root, scrape_work
from .throttle import (
    is_low_io_for_paths,
    item_delay_ms as configured_item_delay_ms,
    should_throttle_paths,
    sleep_jitter_ms,
)


class IntegrationError(Exception):
    """可直接返回给调用方的中文错误说明。"""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def resolve_group_for_path(
    source_path: Path,
    media_root: Path,
    group_id: str = "",
    target_dir: str = "",
) -> dict[str, Any]:
    """根据传入路径匹配最合适的目录组；未命中且给了 target_dir 时构造受边界约束的临时组。"""
    if group_id:
        group = get_group(group_id)
        if group is None:
            raise IntegrationError(f"指定的目录组不存在：{group_id}", 404)
        group_source = Path(str(group["source"])).expanduser().resolve()
        if not is_under(source_path, group_source):
            raise IntegrationError(
                f"路径不在目录组「{group.get('name') or group_id}」的源目录内：{source_path}", 400
            )
        return dict(group)

    # 自动匹配：选择包含 source_path 且源路径最长（最精确）的目录组
    matched: list[tuple[int, dict[str, Any]]] = []
    for item in list_groups():
        try:
            g_src = Path(str(item["source"])).expanduser().resolve()
        except OSError:
            continue
        if is_under(source_path, g_src):
            matched.append((len(str(g_src)), dict(item)))
    if matched:
        matched.sort(key=lambda pair: pair[0], reverse=True)
        group = matched[0][1]
        if target_dir:
            resolved_target = _resolve_target_dir(target_dir, media_root)
            group = {**group, "target": str(resolved_target)}
        return group

    if target_dir:
        resolved_target = _resolve_target_dir(target_dir, media_root)
        virtual_source = source_path.parent if source_path.is_file() else source_path.parent
        if not is_under(virtual_source, media_root):
            virtual_source = media_root
        return {
            "id": "ext-custom",
            "name": "外部联动",
            "source": str(virtual_source),
            "target": str(resolved_target),
        }

    raise IntegrationError(
        "路径不属于任何已配置的目录组，请先在网页端添加包含该下载目录的目录组，或在请求里传入 target_dir",
        400,
    )


def _resolve_target_dir(raw: str, media_root: Path) -> Path:
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = media_root / raw
    resolved = candidate.expanduser().resolve()
    if not is_under(resolved, media_root):
        raise IntegrationError(f"目标目录不在媒体根目录内：{raw}", 400)
    return resolved


def _to_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _bind_scan_to_metadata(
    scan: dict[str, Any],
    meta: dict[str, Any],
    *,
    work_key: str,
    forced_season: int | None = None,
) -> None:
    """将定向扫描出的所有视频和特典目录直接绑定到指定作品元数据。"""
    title = str(meta.get("name") or meta.get("original_name") or "").strip()
    year = meta.get("year")
    media_type = str(meta.get("media_type") or "tv")
    episodes_map = meta.get("episodes") if isinstance(meta.get("episodes"), dict) else {}
    tmdb_id = meta.get("tmdb_id")
    bgm_id = meta.get("bangumi_id")

    match_info = {
        "source": "tmdb" if tmdb_id else "bangumi",
        "tmdb_id": tmdb_id,
        "bangumi_id": bgm_id,
        "media_type": media_type,
        "name": title,
        "original_name": str(meta.get("original_name") or ""),
        "year": year,
        "poster": str(meta.get("poster") or ""),
    }

    for row in scan.get("files") or []:
        if not isinstance(row, dict):
            continue
        fields = row.setdefault("fields", {})
        if row.get("category") != "video":
            continue

        row["identify"] = {
            "work_id": work_key,
            "title": title,
            "year": year,
            "confidence": "confirmed",
            "source": "external_id",
            "segment": "",
            "needs_confirm": False,
        }
        row["match"] = dict(match_info)
        fields["series"] = title
        fields["media_type"] = media_type
        if tmdb_id:
            fields["tmdb_id"] = str(tmdb_id)
        if bgm_id:
            fields["bangumi_id"] = str(bgm_id)
        if year:
            fields["year"] = int(year)

        if media_type == "movie" and row.get("kind") != "special":
            row["kind"] = "movie"
            row["season"] = None
            row["episode"] = None
            fields["season"] = None
            fields["episode"] = None
            if meta.get("premiered") or meta.get("release_date"):
                fields["air_date"] = str(meta.get("premiered") or meta.get("release_date") or "")
            continue

        if row.get("kind") == "unknown":
            row["kind"] = "episode"
        if row.get("kind") == "episode":
            if forced_season is not None:
                fields["season"] = int(forced_season)
                row["season"] = int(forced_season)
            elif _to_int(fields.get("season")) is None:
                fields["season"] = 1
                row["season"] = 1
            else:
                row["season"] = _to_int(fields.get("season"))
        elif row.get("kind") == "special" and _to_int(fields.get("season")) is None:
            fields["season"] = 0
            row["season"] = 0

        season_int = _to_int(fields.get("season"))
        ep_int = _to_int(fields.get("episode"))
        if season_int is not None and ep_int is not None:
            ep_meta = episodes_map.get(f"{season_int}:{ep_int}")
            if isinstance(ep_meta, dict):
                if ep_meta.get("name"):
                    fields["ep_title"] = str(ep_meta["name"])
                if ep_meta.get("air_date"):
                    fields["air_date"] = str(ep_meta["air_date"])

    # 将本次定向扫描里跳过的特典目录（CDs/SPs/Scans 等）一并归属到该作品
    special_decisions = scan.setdefault("special_decisions", {})
    for item in scan.get("ignored_dirs") or []:
        if not isinstance(item, dict) or item.get("reason") != "special":
            continue
        gid = str(item.get("group_id") or "")
        rel = str(item.get("path") or "").strip("/")
        if rel:
            special_decisions[f"{gid}:{rel}"] = {
                "work_id": work_key,
                "title": title,
                "year": year,
            }


DEFAULT_WEBHOOK_RETRY_DELAYS: tuple[float, ...] = (2.0, 5.0, 15.0)
_TRANSIENT_RMDIR_ERRNOS = frozenset(
    code
    for code in (
        getattr(errno, "EBUSY", None),
        getattr(errno, "EAGAIN", None),
        getattr(errno, "ENOTEMPTY", None),
        getattr(errno, "EIO", None),
    )
    if code is not None
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_target_season_episode(
    row: dict[str, Any] | None,
    category: object,
    final_media_type: str,
) -> tuple[int | None, int | None]:
    """提取目标条目的数字季号与集号；剧场版或非视频文件统一返回 (None, None)。"""
    if str(category or "") != "video" or final_media_type == "movie" or not isinstance(row, dict):
        return None, None
    kind = str(row.get("kind") or "")
    if kind == "movie":
        return None, None
    fields = row.get("fields") if isinstance(row.get("fields"), dict) else {}
    season_val = _to_int(fields.get("season"))
    episode_val = _to_int(fields.get("episode"))
    if episode_val is None and kind == "special":
        episode_val = _to_int(fields.get("special_no"))
    return season_val, episode_val


def _try_rmdir_if_empty(
    directory: Path,
    *,
    low_io: bool = False,
    delay_ms: int = 0,
) -> bool:
    """安全删除空目录：非空绝不删，云盘挂载权限或瞬时延迟报错吞掉不中断主流程。"""
    try:
        entries = os.scandir(directory)
        try:
            if next(entries, None) is not None:
                return False
        finally:
            entries.close()
    except OSError:
        return False

    try:
        os.rmdir(directory)
        if delay_ms > 0:
            sleep_jitter_ms(delay_ms)
        return True
    except OSError as exc:
        if exc.errno in _TRANSIENT_RMDIR_ERRNOS:
            try:
                time.sleep(0.2 if low_io else 0.05)
                entries = os.scandir(directory)
                try:
                    if next(entries, None) is not None:
                        return False
                finally:
                    entries.close()
                os.rmdir(directory)
                if delay_ms > 0:
                    sleep_jitter_ms(delay_ms)
                return True
            except OSError:
                return False
        return False


def _cleanup_moved_source_dirs(
    resolved_path: Path,
    *,
    resolved_was_dir: bool,
    group_source: Path,
    media_root: Path,
    low_io: bool = False,
    delay_ms: int = 0,
) -> None:
    """move 模式下清理传入 path 下已变空的子目录（适配 115 / CloudDrive2 / OpenList 挂载盘）。

    约束：
    - 仅在传入 path 范围内清理，绝不遍历外部兄弟任务目录；
    - 绝不删除非空目录，绝不删除 group_source 或 media_root 本身；
    - 任何挂载盘权限/缓存延迟引起的 OSError 均静默跳过，绝不中断入库主流程。
    """
    try:
        group_src_r = group_source.expanduser().resolve()
        media_root_r = media_root.expanduser().resolve()
    except OSError:
        return

    def _removable(candidate: Path) -> bool:
        try:
            cand_r = candidate.expanduser().resolve()
        except OSError:
            return False
        if cand_r == group_src_r or cand_r == media_root_r:
            return False
        return is_within(cand_r, group_src_r) and is_within(cand_r, media_root_r)

    if resolved_was_dir:
        try:
            if not resolved_path.is_dir():
                return
        except OSError:
            return
        try:
            for current, _dirs, _files in os.walk(
                resolved_path, topdown=False, onerror=lambda _err: None
            ):
                cand = Path(current)
                if not _removable(cand):
                    continue
                _try_rmdir_if_empty(cand, low_io=low_io, delay_ms=delay_ms)
        except OSError:
            return
        return

    # 传入的是单文件：仅检查其直接父目录，避免误删上层公共下载根目录
    parent = resolved_path.parent
    if _removable(parent):
        _try_rmdir_if_empty(parent, low_io=low_io, delay_ms=delay_ms)


def _validate_webhook_url(url: str) -> str:
    cleaned = str(url or "").strip()
    if not cleaned:
        return ""
    if not cleaned.startswith(("http://", "https://")):
        raise IntegrationError("webhook_url 必须以 http:// 或 https:// 开头", 400)
    return cleaned


def deliver_webhook(
    url: str,
    payload: dict[str, Any],
    timeout: int = 15,
    retry_delays: tuple[float, ...] = DEFAULT_WEBHOOK_RETRY_DELAYS,
    sleeper: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """向外部内容库管理工具发送完成回调通知：非 2xx 或超时自动轻量重试，并记录最终状态。"""
    target = str(url or "").strip()
    if not target:
        return {
            "sent": False,
            "status": 0,
            "error": "",
            "attempts": 0,
            "url": "",
            "last_attempt_at": "",
        }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    max_attempts = 1 + len(retry_delays)
    last_status = 0
    last_error = ""
    last_attempt_at = ""

    for attempt in range(1, max_attempts + 1):
        req = urllib.request.Request(
            target,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        last_attempt_at = _now_iso()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                code = int(getattr(resp, "status", 200))
                last_status = code
                if 200 <= code < 300:
                    return {
                        "sent": True,
                        "status": code,
                        "error": "",
                        "attempts": attempt,
                        "url": target,
                        "last_attempt_at": last_attempt_at,
                    }
                last_error = f"HTTP {code}"
        except urllib.error.HTTPError as exc:
            last_status = int(exc.code)
            last_error = f"HTTP {exc.code}"
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_status = 0
            last_error = str(exc)

        if attempt <= len(retry_delays):
            delay = float(retry_delays[attempt - 1])
            if delay > 0:
                sleeper(delay)

    return {
        "sent": False,
        "status": last_status,
        "error": last_error,
        "attempts": max_attempts,
        "url": target,
        "last_attempt_at": last_attempt_at,
    }


def _resolve_ingest_presets_and_settings(
    base_settings: dict[str, Any],
    *,
    workflow_preset_id: str = "",
    naming_preset_id: str = "",
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """计算本次外部联动任务生效的设置快照与预设（仅在内存中临时叠加，绝不改动网页端全局设置）。

    优先级（从高到低）：
    单次请求显式参数 > 请求传入的 workflow_preset_id > 外部联动默认工作流预设 > 当前全局设置。
    """
    effective = dict(base_settings)
    req_wf_id = str(workflow_preset_id or "").strip()
    req_naming_id = str(naming_preset_id or "").strip()

    wf_preset: dict[str, Any] | None = None
    wf_source = "global"
    if req_wf_id:
        wf_preset = get_workflow_preset(req_wf_id)
        if wf_preset is None:
            raise IntegrationError(f"指定的工作流预设不存在：{req_wf_id}", 404)
        wf_source = "request"
    else:
        default_wf_id = read_integration_workflow_preset_id()
        if default_wf_id:
            wf_preset = get_workflow_preset(default_wf_id)
            if wf_preset is not None:
                wf_source = "default"

    if wf_preset is not None:
        effective.update(workflow_settings_from_options(wf_preset.get("options") or {}))

    if req_naming_id:
        naming_preset = get_naming_preset(req_naming_id)
        if naming_preset is None:
            raise IntegrationError(f"指定的命名预设不存在：{req_naming_id}", 404)
        effective.update(naming_settings_from_options(naming_preset.get("options") or {}))
    elif wf_preset is not None and str(wf_preset.get("naming_preset_id") or "").strip():
        linked_id = str(wf_preset["naming_preset_id"]).strip()
        naming_preset = get_naming_preset(linked_id) or load_preset(None)
        if naming_preset is None:
            raise IntegrationError("没有可用的命名预设", 500)
        effective.update(naming_settings_from_options(naming_preset.get("options") or {}))
    else:
        naming_preset = load_preset(None)
        if naming_preset is None:
            raise IntegrationError("没有可用的命名预设", 500)

    preset_meta = {
        "workflow_preset_id": str(wf_preset["id"]) if wf_preset is not None else "",
        "workflow_preset_name": str(wf_preset.get("name") or "") if wf_preset is not None else "",
        "workflow_source": wf_source,
        "naming_preset_id": str(naming_preset["id"]),
        "naming_preset_name": str(naming_preset.get("name") or ""),
    }
    return effective, naming_preset, preset_meta


def run_ingest(
    *,
    path: str,
    id_type: str = "tmdb",
    work_id: str | int | None = None,
    tmdb_id: int | None = None,
    bangumi_id: int | None = None,
    media_type: str = "",
    season: int | None = None,
    group_id: str = "",
    target_dir: str = "",
    workflow_preset_id: str = "",
    naming_preset_id: str = "",
    transfer_mode: str | None = None,
    scrape: bool | None = None,
    conflict_policy: str | None = None,
    dry_run: bool = False,
    external_ref: str = "",
    webhook_url: str = "",
    existing_job_id: str = "",
    meta_fetcher: Callable[..., dict] | None = None,
    image_downloader: Callable[[str], bytes] = download_binary,
    webhook_sender: Callable[[str, dict[str, Any]], dict[str, Any]] = deliver_webhook,
) -> dict[str, Any]:
    """执行一次完整的外部联动入库：定向扫描 → 绑定作品 ID → 预览 → 硬链接/移动 → 本地刮削。"""
    base_settings = load_settings()
    media_root = get_media_root()

    # 解析作品 ID：支持 id_type + work_id，也支持直接传 tmdb_id / bangumi_id（或双传）
    norm_type = str(id_type or "tmdb").strip().lower()
    if norm_type in ("bgm", "bangumi"):
        norm_type = "bangumi"
    elif norm_type not in ("tmdb", "bangumi"):
        raise IntegrationError(f"不支持的 id_type：{id_type}（仅支持 tmdb 或 bangumi）", 400)

    resolved_tmdb = int(tmdb_id) if tmdb_id else None
    resolved_bgm = int(bangumi_id) if bangumi_id else None
    if work_id is not None and str(work_id).strip():
        try:
            numeric = int(str(work_id).strip())
        except ValueError as exc:
            raise IntegrationError(f"作品 ID 必须是数字：{work_id}", 400) from exc
        if norm_type == "bangumi":
            resolved_bgm = resolved_bgm or numeric
        else:
            resolved_tmdb = resolved_tmdb or numeric

    if not resolved_tmdb and not resolved_bgm:
        raise IntegrationError("请提供作品 ID（tmdb_id / bangumi_id 或 id_type + work_id）", 400)

    settings, preset, preset_meta = _resolve_ingest_presets_and_settings(
        base_settings,
        workflow_preset_id=workflow_preset_id,
        naming_preset_id=naming_preset_id,
    )

    effective_mode = normalize_transfer_mode(
        transfer_mode if transfer_mode is not None else settings.get("execution.transfer_mode", "move")
    )
    effective_scrape = (
        bool(scrape) if scrape is not None else bool(settings.get("scraper.enabled", False))
    )
    effective_policy = normalize_policy(
        conflict_policy if conflict_policy is not None else settings.get("execution.conflict_policy", "skip")
    )
    clean_webhook = _validate_webhook_url(webhook_url)

    try:
        resolved_path = resolve_entry(path, media_root)
    except ScanError as exc:
        raise IntegrationError(str(exc), 400) from exc
    resolved_was_dir = resolved_path.is_dir()

    group = resolve_group_for_path(resolved_path, media_root, group_id=group_id, target_dir=target_dir)

    if existing_job_id:
        job_id = existing_job_id
        update_integration_job(job_id, status="running", message="正在扫描并获取元数据")
    else:
        job = create_integration_job(
            source_path=str(resolved_path),
            id_type="bangumi" if (resolved_bgm and not resolved_tmdb) else "tmdb",
            work_id=str(resolved_tmdb or resolved_bgm),
            tmdb_id=resolved_tmdb,
            bangumi_id=resolved_bgm,
            media_type=media_type or "tv",
            season=season,
            transfer_mode=effective_mode,
            scrape=effective_scrape,
            external_ref=external_ref,
            status="running",
            message="正在扫描并获取元数据",
        )
        job_id = str(job["id"])

    def _notify(result_payload: dict[str, Any]) -> dict[str, Any]:
        if not clean_webhook:
            return result_payload
        raw_targets = result_payload.get("targets")
        cb_res = webhook_sender(
            clean_webhook,
            {
                "event": "integration.ingest.completed",
                "job_id": job_id,
                "external_ref": external_ref,
                "status": result_payload.get("status"),
                "work": result_payload.get("work"),
                "operation_id": result_payload.get("operation_id"),
                "scan_id": result_payload.get("scan_id"),
                "transfer_mode": effective_mode,
                "counts": result_payload.get("counts"),
                "scrape": result_payload.get("scrape"),
                "targets": raw_targets if isinstance(raw_targets, list) else [],
                "message": result_payload.get("message") or "",
            },
        )
        result_payload["webhook"] = cb_res
        try:
            update_integration_job(job_id, summary_patch={"webhook": cb_res})
        except Exception:
            pass
        return result_payload

    try:
        rules = list_rules()
        scan = scan_target_path(resolved_path, group, media_root, settings, rules)
        videos = [row for row in scan.get("files") or [] if row.get("category") == "video"]
        if not videos:
            update_integration_job(job_id, status="failed", message="指定路径下没有找到视频文件")
            raise IntegrationError("指定路径下没有找到视频文件", 400)

        # 收集涉及的季号（若外部显式传了 season 则优先加入）
        seasons_set: set[int] = set()
        if season is not None:
            seasons_set.add(int(season))
        for row in videos:
            s = _to_int((row.get("fields") or {}).get("season"))
            if s is not None:
                seasons_set.add(s)
            elif row.get("kind") == "special":
                seasons_set.add(0)
            else:
                seasons_set.add(1)

        fetcher = meta_fetcher or fetch_merged_metadata
        meta = fetcher(
            tmdb_id=resolved_tmdb,
            bangumi_id=resolved_bgm,
            media_type=media_type,
            seasons=sorted(seasons_set) or [1],
            settings=settings,
            season_for_bgm=season,
        )
        final_tmdb_id = int(meta["tmdb_id"]) if meta.get("tmdb_id") else resolved_tmdb
        final_bgm_id = int(meta["bangumi_id"]) if meta.get("bangumi_id") else resolved_bgm
        final_media_type = str(meta.get("media_type") or media_type or "tv")
        work_title = (
            str(meta.get("name") or meta.get("original_name") or "").strip()
            or (f"Bangumi-{final_bgm_id}" if final_bgm_id else f"TMDB-{final_tmdb_id}")
        )
        if not str(meta.get("name") or "").strip():
            meta = {**meta, "name": work_title}

        work_key = f"ext-{final_media_type}-{final_tmdb_id or final_bgm_id}"
        _bind_scan_to_metadata(scan, meta, work_key=work_key, forced_season=season)
        scan_id = str(put_scan(scan))
        saved_scan = scan
        files_by_id = {str(r.get("id") or ""): r for r in saved_scan.get("files") or []}

        preview_data = build_preview(saved_scan, preset, settings)
        preview_summary = preview_data.get("summary") or {}
        preview_rows = preview_data.get("rows") or []

        work_info = {
            "title": work_title,
            "original_title": str(meta.get("original_name") or ""),
            "year": meta.get("year"),
            "media_type": final_media_type,
            "tmdb_id": final_tmdb_id,
            "bangumi_id": final_bgm_id,
        }

        if dry_run:
            dry_targets: list[dict[str, Any]] = []
            for row in preview_rows:
                if row.get("action") != "rename":
                    continue
                src_row = files_by_id.get(str(row.get("file_id") or ""))
                t_season, t_ep = _extract_target_season_episode(
                    src_row, row.get("category"), final_media_type
                )
                dry_targets.append(
                    {
                        "original_path": row.get("original_path"),
                        "new_path": row.get("new_path"),
                        "target_path": row.get("new_path"),
                        "category": row.get("category"),
                        "status": row.get("status"),
                        "messages": row.get("messages") or [],
                        "season": t_season,
                        "episode": t_ep,
                    }
                )
            summary_payload = {
                "preview": preview_summary,
                "targets": dry_targets,
            }
            update_integration_job(
                job_id,
                status="dry_run",
                tmdb_id=final_tmdb_id,
                bangumi_id=final_bgm_id,
                work_title=work_title,
                media_type=final_media_type,
                scan_id=scan_id,
                message="演练预览完成（未改动磁盘）",
                summary=summary_payload,
            )
            return {
                "job_id": job_id,
                "external_ref": external_ref,
                "status": "dry_run",
                "dry_run": True,
                "work": work_info,
                "scan_id": scan_id,
                "operation_id": None,
                "transfer_mode": effective_mode,
                "scrape_enabled": effective_scrape,
                "preview": preview_summary,
                "targets": dry_targets,
            }

        # 预览有严重冲突（如多文件映射到同一目标路径）时安全拦下，不盲目写盘
        if int(preview_summary.get("error") or 0) > 0:
            err_msgs = [
                f"{Path(str(r.get('original_path') or '')).name}：{'；'.join(r.get('messages') or [])}"
                for r in preview_rows
                if r.get("status") == "error"
            ]
            summary_payload = {"preview": preview_summary, "errors": err_msgs[:20], "targets": []}
            update_integration_job(
                job_id,
                status="needs_attention",
                tmdb_id=final_tmdb_id,
                bangumi_id=final_bgm_id,
                work_title=work_title,
                media_type=final_media_type,
                scan_id=scan_id,
                message="预览发现目标路径冲突，已拦截等待人工处理",
                summary=summary_payload,
            )
            return _notify(
                {
                    "job_id": job_id,
                    "external_ref": external_ref,
                    "status": "needs_attention",
                    "work": work_info,
                    "scan_id": scan_id,
                    "operation_id": None,
                    "transfer_mode": effective_mode,
                    "message": "预览发现目标路径冲突，已拦截等待人工处理",
                    "preview": preview_summary,
                    "errors": err_msgs[:20],
                    "targets": [],
                }
            )

        plan = build_plan(preview_rows)
        if not plan:
            noop_counts = {"done": 0, "skipped": len(preview_rows), "failed": 0, "conflict": 0}
            update_integration_job(
                job_id,
                status="done",
                tmdb_id=final_tmdb_id,
                bangumi_id=final_bgm_id,
                work_title=work_title,
                media_type=final_media_type,
                scan_id=scan_id,
                message="所有文件已在目标位置，无需整理",
                summary={"counts": noop_counts, "targets": []},
            )
            return _notify(
                {
                    "job_id": job_id,
                    "external_ref": external_ref,
                    "status": "done",
                    "work": work_info,
                    "scan_id": scan_id,
                    "operation_id": None,
                    "transfer_mode": effective_mode,
                    "message": "所有文件已在目标位置，无需整理",
                    "counts": noop_counts,
                    "scrape": None,
                    "targets": [],
                }
            )

        groups_snapshot = saved_scan.get("groups") or [group]
        wf_label = preset_meta.get("workflow_preset_name") or ""
        op_preset_name = (
            f"{wf_label} / {preset['name']}（外部联动）"
            if wf_label
            else f"{preset['name']}（外部联动）"
        )
        extracted_by_folder = collect_extracted_by_folder(preview_rows)
        extra_summary_data: dict[str, Any] = {
            "source": "integration",
            "job_id": job_id,
            "external_ref": external_ref,
            "scrape_requested": effective_scrape,
            **preset_meta,
        }
        if extracted_by_folder:
            extra_summary_data["extracted_by_folder"] = extracted_by_folder
        operation_id, _ = create_operation(
            scan_id=scan_id,
            preset_id=preset["id"],
            preset_name=op_preset_name,
            items=plan,
            groups=groups_snapshot,
            policy=effective_policy,
            transfer_mode=effective_mode,
            extra_summary=extra_summary_data,
        )

        # 同步逐条执行（单作品一般 1~24 集，硬链接毫秒级完成，方便外部工具直接拿到结果）
        group_map = build_group_map(groups_snapshot, media_root)
        low_io = is_low_io_for_paths(
            settings,
            resolved_path,
            group.get("source"),
            group.get("target"),
        )
        per_item_delay = configured_item_delay_ms(settings)
        index = DirIndex(low_io=low_io)
        op_now = get_operation(operation_id) or {}
        targets_done: list[dict[str, Any]] = []
        done_videos_for_scrape: list[dict[str, Any]] = []

        for item in op_now.get("items") or []:
            if item.get("status") != "planned":
                continue
            st, final_target, msg = execute_item(
                item,
                group_map,
                media_root,
                effective_policy,
                index=index,
                transfer_mode=effective_mode,
            )
            update_operation_item(
                operation_id,
                int(item["seq"]),
                st,
                final_target or str(item.get("target_path") or ""),
                msg,
            )
            row = files_by_id.get(str(item.get("file_id") or "")) or {}
            target_season, target_episode = _extract_target_season_episode(
                row, item.get("category"), final_media_type
            )
            targets_done.append(
                {
                    "original_path": item.get("original_path"),
                    "target_path": final_target or item.get("target_path"),
                    "category": item.get("category"),
                    "status": st,
                    "message": msg,
                    "season": target_season,
                    "episode": target_episode,
                }
            )
            if st == "done" and item.get("category") == "video":
                fields = row.get("fields") or {}
                done_videos_for_scrape.append(
                    {
                        "target_path": final_target,
                        "season": target_season if target_season is not None else fields.get("season"),
                        "episode": target_episode if target_episode is not None else fields.get("episode"),
                        "kind": row.get("kind") or "episode",
                        "ep_title": fields.get("ep_title") or "",
                    }
                )
            if per_item_delay > 0 and should_throttle_paths(
                settings, item.get("original_path"), final_target or item.get("target_path")
            ):
                sleep_jitter_ms(per_item_delay)

        try:
            _write_move_markers(operation_id, settings=settings, transfer_mode=effective_mode)
        except Exception:
            pass

        keep_empty_dirs = bool(settings.get("execution.keep_empty_dirs", False))
        if (
            effective_mode != "hardlink"
            and not keep_empty_dirs
            and any(t["status"] == "done" for t in targets_done)
        ):
            try:
                group_source_path = Path(str(group.get("source") or media_root))
                _cleanup_moved_source_dirs(
                    resolved_path,
                    resolved_was_dir=resolved_was_dir,
                    group_source=group_source_path,
                    media_root=media_root,
                    low_io=low_io,
                    delay_ms=per_item_delay if should_throttle_paths(settings, resolved_path) else 0,
                )
            except Exception:
                pass

        counts = operation_item_counts(operation_id)
        op_status = (
            "conflict" if counts["conflict"] else ("partial" if counts["failed"] else "done")
        )

        scrape_summary: dict[str, Any] | None = None
        if effective_scrape and done_videos_for_scrape:
            boundary = Path(str(group.get("target") or group.get("source") or media_root))
            first_video = Path(str(done_videos_for_scrape[0]["target_path"]))
            show_root = infer_show_root(first_video, boundary, final_media_type, settings)
            res = scrape_work(
                show_root=show_root,
                meta=meta,
                video_entries=done_videos_for_scrape,
                settings=settings,
                boundary=boundary,
                downloader=image_downloader,
            )
            scrape_summary = {
                "works_scraped": 1,
                "nfo_written": res["nfo_written"],
                "images_downloaded": res["images_downloaded"],
                "skipped": res["skipped"],
                "failed": res["failed"],
                "errors": (res.get("errors") or [])[:10],
            }
            update_operation_summary(
                operation_id,
                {"scrape": scrape_summary, "scraped_files": res.get("files_written") or []},
            )

        finalize_operation(operation_id, op_status, build_summary(operation_id, effective_policy, groups_snapshot))
        save_scan(saved_scan)

        msg = (
            f"入库完成（成功 {counts['done']}）"
            if op_status == "done"
            else (
                f"部分目标已存在冲突（成功 {counts['done']}，冲突 {counts['conflict']}）"
                if op_status == "conflict"
                else f"部分文件处理失败（成功 {counts['done']}，失败 {counts['failed']}）"
            )
        )
        job_summary = {
            "counts": counts,
            "scrape": scrape_summary,
            "targets": targets_done,
            "preset": preset_meta,
        }
        update_integration_job(
            job_id,
            status=op_status,
            tmdb_id=final_tmdb_id,
            bangumi_id=final_bgm_id,
            work_title=work_title,
            media_type=final_media_type,
            scan_id=scan_id,
            operation_id=operation_id,
            message=msg,
            summary=job_summary,
        )
        return _notify(
            {
                "job_id": job_id,
                "external_ref": external_ref,
                "status": op_status,
                "work": work_info,
                "scan_id": scan_id,
                "operation_id": operation_id,
                "transfer_mode": effective_mode,
                "workflow_preset_id": preset_meta["workflow_preset_id"],
                "naming_preset_id": preset_meta["naming_preset_id"],
                "counts": counts,
                "scrape": scrape_summary,
                "targets": targets_done,
                "message": msg,
            }
        )
    except IntegrationError as exc:
        if clean_webhook:
            _notify({"status": "failed", "targets": [], "message": str(exc)})
        raise
    except (ScanError, MetadataError) as exc:
        update_integration_job(
            job_id, status="failed", message=str(exc), summary_patch={"targets": []}
        )
        if clean_webhook:
            _notify({"status": "failed", "targets": [], "message": str(exc)})
        raise IntegrationError(str(exc), 400) from exc
    except Exception as exc:
        update_integration_job(
            job_id, status="failed", message=f"执行异常：{exc}", summary_patch={"targets": []}
        )
        if clean_webhook:
            _notify({"status": "failed", "targets": [], "message": f"执行异常：{exc}"})
        raise IntegrationError(f"联动入库失败：{exc}", 500) from exc


def submit_ingest_async(**kwargs: Any) -> dict[str, Any]:
    """异步提交外部联动入库任务：先做前置校验并建单返回 job_id，再在后台线程执行并回调 webhook。"""
    base_settings = load_settings()
    media_root = get_media_root()
    norm_type = str(kwargs.get("id_type") or "tmdb").strip().lower()
    if norm_type in ("bgm", "bangumi"):
        norm_type = "bangumi"
    elif norm_type not in ("tmdb", "bangumi"):
        raise IntegrationError(f"不支持的 id_type：{kwargs.get('id_type')}（仅支持 tmdb 或 bangumi）", 400)

    resolved_tmdb = int(kwargs["tmdb_id"]) if kwargs.get("tmdb_id") else None
    resolved_bgm = int(kwargs["bangumi_id"]) if kwargs.get("bangumi_id") else None
    work_id = kwargs.get("work_id")
    if work_id is not None and str(work_id).strip():
        try:
            numeric = int(str(work_id).strip())
        except ValueError as exc:
            raise IntegrationError(f"作品 ID 必须是数字：{work_id}", 400) from exc
        if norm_type == "bangumi":
            resolved_bgm = resolved_bgm or numeric
        else:
            resolved_tmdb = resolved_tmdb or numeric
    if not resolved_tmdb and not resolved_bgm:
        raise IntegrationError("请提供作品 ID（tmdb_id / bangumi_id 或 id_type + work_id）", 400)

    settings, _preset, preset_meta = _resolve_ingest_presets_and_settings(
        base_settings,
        workflow_preset_id=str(kwargs.get("workflow_preset_id") or ""),
        naming_preset_id=str(kwargs.get("naming_preset_id") or ""),
    )

    _validate_webhook_url(str(kwargs.get("webhook_url") or ""))
    try:
        resolved_path = resolve_entry(str(kwargs.get("path") or ""), media_root)
    except ScanError as exc:
        raise IntegrationError(str(exc), 400) from exc
    resolve_group_for_path(
        resolved_path,
        media_root,
        group_id=str(kwargs.get("group_id") or ""),
        target_dir=str(kwargs.get("target_dir") or ""),
    )

    effective_mode = normalize_transfer_mode(
        kwargs.get("transfer_mode")
        if kwargs.get("transfer_mode") is not None
        else settings.get("execution.transfer_mode", "move")
    )
    effective_scrape = (
        bool(kwargs["scrape"])
        if kwargs.get("scrape") is not None
        else bool(settings.get("scraper.enabled", False))
    )
    job = create_integration_job(
        source_path=str(resolved_path),
        id_type="bangumi" if (resolved_bgm and not resolved_tmdb) else "tmdb",
        work_id=str(resolved_tmdb or resolved_bgm),
        tmdb_id=resolved_tmdb,
        bangumi_id=resolved_bgm,
        media_type=str(kwargs.get("media_type") or "tv"),
        season=kwargs.get("season"),
        transfer_mode=effective_mode,
        scrape=effective_scrape,
        external_ref=str(kwargs.get("external_ref") or ""),
        status="queued",
        message="已进入后台队列，等待处理",
    )
    job_id = str(job["id"])

    def _worker() -> None:
        try:
            run_ingest(**kwargs, existing_job_id=job_id)
        except Exception:
            # 异常已由 run_ingest 写入任务表与 webhook，后台线程静默退出即可
            pass

    thread = threading.Thread(target=_worker, name=f"ingest-{job_id}", daemon=True)
    thread.start()
    return {
        "job_id": job_id,
        "external_ref": str(kwargs.get("external_ref") or ""),
        "status": "queued",
        "async_mode": True,
        "transfer_mode": effective_mode,
        "scrape": effective_scrape,
        "workflow_preset_id": preset_meta["workflow_preset_id"],
        "naming_preset_id": preset_meta["naming_preset_id"],
        "message": "任务已提交到后台执行，可通过 /api/integration/jobs/{job_id} 查询进度",
    }
