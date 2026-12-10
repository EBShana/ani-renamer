from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..config import (
    LEGACY_PRESET_NOTICE,
    SETTING_SPECS,
    load_settings,
    naming_settings_from_options,
    read_integration_workflow_preset_id,
    save_settings,
    workflow_settings_from_options,
    write_integration_workflow_preset_id,
)
from ..core.preview import KINDS, build_preview, load_preset
from ..core.preview_helpers import _season_folder, _show_folder
from ..core.scan_store import build_samples, get_scan
from ..core.template import build_filename, validate_template
from ..store import (
    create_naming_preset,
    create_workflow_preset,
    delete_naming_preset,
    delete_workflow_preset,
    duplicate_naming_preset,
    duplicate_workflow_preset,
    ensure_run,
    export_presets,
    get_naming_preset,
    get_workflow_preset,
    import_presets,
    list_naming_presets,
    list_rules,
    list_workflow_presets,
    naming_preset_references,
    set_default_naming_preset,
    set_default_workflow_preset,
    update_naming_preset,
    update_run,
    update_workflow_preset,
)

router = APIRouter()


class TemplateSpec(BaseModel):
    pattern: str = ""
    output_mode: str = "filename"
    legacy_dir: str = ""


class NamingPresetPayload(BaseModel):
    name: str = "未命名命名预设"
    library_profile: str = "generic"
    templates: dict[str, TemplateSpec] = Field(default_factory=dict)
    options: dict | None = None


class WorkflowPresetPayload(BaseModel):
    name: str = "未命名工作流预设"
    library_profile: str = "generic"
    naming_preset_id: str | None = None
    options: dict | None = None


def _template_dict(templates: dict) -> dict:
    return {
        key: value.model_dump() if hasattr(value, "model_dump") else value
        for key, value in templates.items()
    }


def _settings_changes(next_values: dict) -> list[dict]:
    current = load_settings()
    specs = {spec.key: spec for spec in SETTING_SPECS}
    changes = []
    for key, value in next_values.items():
        if current.get(key) == value:
            continue
        spec = specs.get(key)
        changes.append(
            {
                "key": key,
                "label": spec.label if spec else key,
                "current": current.get(key),
                "next": value,
            }
        )
    return changes


# ---------------------------- 命名预设 ----------------------------


@router.get("/naming-presets")
def read_naming_presets() -> dict:
    return {"presets": list_naming_presets()}


@router.post("/naming-presets")
def add_naming_preset(payload: NamingPresetPayload) -> dict:
    data = payload.model_dump()
    data["templates"] = _template_dict(data["templates"])
    return create_naming_preset(data)


@router.put("/naming-presets/{preset_id}")
def modify_naming_preset(preset_id: str, payload: NamingPresetPayload) -> dict:
    data = payload.model_dump()
    data["templates"] = _template_dict(data["templates"])
    preset = update_naming_preset(preset_id, data)
    if preset is None:
        raise HTTPException(status_code=404, detail="命名预设不存在")
    return preset


@router.delete("/naming-presets/{preset_id}")
def remove_naming_preset(preset_id: str) -> dict:
    references = naming_preset_references(preset_id)
    if references:
        names = "、".join(f"「{item['name']}」" for item in references)
        raise HTTPException(
            status_code=409,
            detail=f"这个命名预设正被工作流预设 {names} 使用，请先在这些工作流预设里换成别的命名预设，再删除。",
        )
    if not delete_naming_preset(preset_id):
        raise HTTPException(status_code=404, detail="命名预设不存在")
    return {"ok": True}


@router.post("/naming-presets/{preset_id}/duplicate")
def copy_naming_preset(preset_id: str) -> dict:
    preset = duplicate_naming_preset(preset_id)
    if preset is None:
        raise HTTPException(status_code=404, detail="命名预设不存在")
    return preset


@router.post("/naming-presets/{preset_id}/default")
def make_default_naming_preset(preset_id: str) -> dict:
    preset = set_default_naming_preset(preset_id)
    if preset is None:
        raise HTTPException(status_code=404, detail="命名预设不存在")
    return preset


@router.get("/naming-presets/{preset_id}/settings-diff")
def naming_preset_settings_diff(preset_id: str) -> dict:
    """只比较命名这一层的设置，不把工作流设置算进来。"""
    preset = get_naming_preset(preset_id)
    if preset is None:
        raise HTTPException(status_code=404, detail="命名预设不存在")
    next_values = naming_settings_from_options(preset.get("options") or {})
    return {
        "preset_id": preset_id,
        "preset_name": preset["name"],
        "changes": _settings_changes(next_values),
    }


@router.post("/naming-presets/{preset_id}/apply-settings")
def apply_naming_preset_settings(preset_id: str) -> dict:
    preset = get_naming_preset(preset_id)
    if preset is None:
        raise HTTPException(status_code=404, detail="命名预设不存在")
    values = naming_settings_from_options(preset.get("options") or {})
    return {"preset_id": preset_id, "values": save_settings(values)}


# ---------------------------- 工作流预设 ----------------------------


@router.get("/workflow-presets")
def read_workflow_presets() -> dict:
    return {"presets": list_workflow_presets()}


@router.post("/workflow-presets")
def add_workflow_preset(payload: WorkflowPresetPayload) -> dict:
    data = payload.model_dump()
    if data.get("naming_preset_id") is None:
        data.pop("naming_preset_id", None)
    return create_workflow_preset(data)


@router.put("/workflow-presets/{preset_id}")
def modify_workflow_preset(preset_id: str, payload: WorkflowPresetPayload) -> dict:
    data = payload.model_dump()
    if data.get("naming_preset_id") is None:
        data.pop("naming_preset_id", None)
    try:
        preset = update_workflow_preset(preset_id, data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if preset is None:
        raise HTTPException(status_code=404, detail="工作流预设不存在")
    return preset


@router.delete("/workflow-presets/{preset_id}")
def remove_workflow_preset(preset_id: str) -> dict:
    if not delete_workflow_preset(preset_id):
        raise HTTPException(status_code=404, detail="工作流预设不存在")
    if read_integration_workflow_preset_id() == preset_id:
        write_integration_workflow_preset_id("")
    return {"ok": True}


@router.post("/workflow-presets/{preset_id}/duplicate")
def copy_workflow_preset(preset_id: str) -> dict:
    preset = duplicate_workflow_preset(preset_id)
    if preset is None:
        raise HTTPException(status_code=404, detail="工作流预设不存在")
    return preset


@router.post("/workflow-presets/{preset_id}/default")
def make_default_workflow_preset(preset_id: str) -> dict:
    preset = set_default_workflow_preset(preset_id)
    if preset is None:
        raise HTTPException(status_code=404, detail="工作流预设不存在")
    return preset


@router.get("/workflow-presets/{preset_id}/settings-diff")
def workflow_preset_settings_diff(preset_id: str) -> dict:
    """只比较工作流这一层的设置，命名选项不参与。"""
    preset = get_workflow_preset(preset_id)
    if preset is None:
        raise HTTPException(status_code=404, detail="工作流预设不存在")
    next_values = workflow_settings_from_options(preset.get("options") or {})
    return {
        "preset_id": preset_id,
        "preset_name": preset["name"],
        "changes": _settings_changes(next_values),
    }


@router.post("/workflow-presets/{preset_id}/apply-settings")
def apply_workflow_preset_settings(preset_id: str) -> dict:
    preset = get_workflow_preset(preset_id)
    if preset is None:
        raise HTTPException(status_code=404, detail="工作流预设不存在")
    values = workflow_settings_from_options(preset.get("options") or {})
    return {"preset_id": preset_id, "values": save_settings(values)}


# ---------------------------- 导出 / 导入（仍保留旧路径） ----------------------------


@router.get("/presets/export")
def export_all() -> dict:
    return export_presets()


@router.post("/presets/import")
def import_all(payload: dict) -> dict:
    created = import_presets(payload)
    return {"created": len(created), "presets": created}


# ---------------------------- 旧接口：明确报错，不返回错数据 ----------------------------


@router.get("/presets")
def legacy_list_presets() -> dict:
    raise HTTPException(status_code=410, detail=LEGACY_PRESET_NOTICE)


@router.post("/presets")
def legacy_create_preset() -> dict:
    raise HTTPException(status_code=410, detail=LEGACY_PRESET_NOTICE)


@router.put("/presets/{preset_id}")
def legacy_update_preset(preset_id: str) -> dict:
    raise HTTPException(status_code=410, detail=LEGACY_PRESET_NOTICE)


@router.delete("/presets/{preset_id}")
def legacy_delete_preset(preset_id: str) -> dict:
    raise HTTPException(status_code=410, detail=LEGACY_PRESET_NOTICE)


@router.post("/presets/{preset_id}/duplicate")
def legacy_duplicate_preset(preset_id: str) -> dict:
    raise HTTPException(status_code=410, detail=LEGACY_PRESET_NOTICE)


@router.post("/presets/{preset_id}/default")
def legacy_default_preset(preset_id: str) -> dict:
    raise HTTPException(status_code=410, detail=LEGACY_PRESET_NOTICE)


@router.get("/presets/{preset_id}/settings-diff")
def legacy_preset_settings_diff(preset_id: str) -> dict:
    raise HTTPException(status_code=410, detail=LEGACY_PRESET_NOTICE)


@router.post("/presets/{preset_id}/apply-settings")
def legacy_apply_preset_settings(preset_id: str) -> dict:
    raise HTTPException(status_code=410, detail=LEGACY_PRESET_NOTICE)


# ---------------------------- 模板校验 / 预览 ----------------------------


class ValidateRequest(BaseModel):
    pattern: str
    output_mode: str = "filename"
    kind: str = "episode"
    show_folder_template: str | None = None
    season_folder_template: str | None = None


_VALIDATE_SAMPLE_FIELDS: dict[str, dict] = {
    "episode": {
        "series": "葬送的芙莉莲",
        "original_title": "葬送のフリーレン",
        "year": 2023,
        "season": 1,
        "episode": 1,
        "ep_title": "冒险的终点",
        "air_date": "2023-09-29",
        "group": "VCB-Studio",
        "resolution": "1080p",
        "source": "BDRip",
        "codec": "HEVC",
        "audio": "FLAC",
        "bit_depth": "10bit",
        "edition": "On Air",
        "version": "",
        "sub_lang": "CHS",
        "tmdb_id": "209867",
        "ext": "mkv",
        "original_stem": "[VCB-Studio] Sousou no Frieren [01][Ma10p_1080p][x265_flac]",
    },
    "special": {
        "series": "葬送的芙莉莲",
        "original_title": "葬送のフリーレン",
        "year": 2023,
        "season": 0,
        "episode": 1,
        "source_season": "S01",
        "special_type": "NCOP",
        "special_no": 1,
        "ep_title": "勇者",
        "air_date": "2023-09-29",
        "group": "VCB-Studio",
        "resolution": "1080p",
        "source": "BDRip",
        "codec": "HEVC",
        "audio": "FLAC",
        "bit_depth": "10bit",
        "edition": "On Air",
        "version": "",
        "sub_lang": "CHS",
        "tmdb_id": "209867",
        "ext": "mkv",
        "original_stem": "[VCB-Studio] Sousou no Frieren [NCOP01][Ma10p_1080p]",
    },
    "movie": {
        "series": "铃芽之旅",
        "original_title": "すずめの戸締まり",
        "year": 2022,
        "season": "",
        "episode": "",
        "ep_title": "",
        "air_date": "2022-11-11",
        "group": "VCB-Studio",
        "resolution": "1080p",
        "source": "BDRip",
        "codec": "HEVC",
        "audio": "FLAC",
        "bit_depth": "10bit",
        "edition": "IMAX",
        "version": "",
        "sub_lang": "CHS",
        "tmdb_id": "916224",
        "ext": "mkv",
        "original_stem": "[VCB-Studio] Suzume no Tojimari [Ma10p_1080p][x265_flac]",
    },
}


def _render_validate_preview(pattern: str, kind: str, settings: dict) -> tuple[str, str]:
    if kind == "show_folder":
        sample_fields = _VALIDATE_SAMPLE_FIELDS["episode"]
        effective = {**settings, "naming.show_folder_template": pattern}
        folder = _show_folder(sample_fields, effective)
        if not folder:
            return "", ""
        season_dir = _season_folder(sample_fields, 1, effective)
        return folder, f"{folder}/{season_dir}/葬送的芙莉莲 - S01E01 [1080p].mkv"

    if kind == "season_folder":
        sample_fields = _VALIDATE_SAMPLE_FIELDS["episode"]
        effective = {**settings, "naming.season_folder_template": pattern}
        season_dir = _season_folder(sample_fields, 1, effective)
        if not season_dir:
            return "", ""
        folder = _show_folder(sample_fields, effective)
        return season_dir, f"{folder}/{season_dir}/葬送的芙莉莲 - S01E01 [1080p].mkv"

    norm_kind = kind if kind in _VALIDATE_SAMPLE_FIELDS else "episode"
    sample_fields = _VALIDATE_SAMPLE_FIELDS[norm_kind]
    sample_row = {"kind": norm_kind, "fields": sample_fields}
    rendered, errors, _warnings = build_filename(
        sample_row, {"pattern": pattern, "output_mode": "filename"}, settings
    )
    if errors or not rendered:
        return "", ""
    if bool(settings.get("naming.preserve_structure", False)):
        return rendered, f"<原相对目录>/{rendered}"
    folder = _show_folder(sample_fields, settings)
    specials_dir = str(settings.get("naming.specials_dir") or "Season 00").strip() or "Season 00"
    if norm_kind == "special":
        return rendered, f"{folder}/{specials_dir}/{rendered}"
    if norm_kind == "movie":
        if str(settings.get("naming.movie_layout") or "folder") == "special":
            return rendered, f"{folder}/{specials_dir}/{rendered}"
        return rendered, f"{folder}/{rendered}"
    season_dir = _season_folder(sample_fields, 1, settings)
    return rendered, f"{folder}/{season_dir}/{rendered}"


@router.post("/templates/validate")
def validate(payload: ValidateRequest) -> dict:
    settings = dict(load_settings())
    if payload.show_folder_template is not None:
        settings["naming.show_folder_template"] = payload.show_folder_template
    if payload.season_folder_template is not None:
        settings["naming.season_folder_template"] = payload.season_folder_template
    result = validate_template(payload.pattern, payload.output_mode, settings)
    if payload.kind in ("show_folder", "season_folder"):
        # 文件夹模板不需要扩展名，过滤掉关于 {ext} 的提示
        result["warnings"] = [
            msg for msg in (result.get("warnings") or []) if "{ext}" not in str(msg)
        ]
    rendered, rendered_path = _render_validate_preview(payload.pattern, payload.kind, settings)
    result["rendered"] = rendered
    result["rendered_path"] = rendered_path
    return result


class PreviewRequest(BaseModel):
    scan_id: str | None = None
    preset_id: str | None = None
    naming_preset_id: str | None = None
    templates: dict[str, TemplateSpec] | None = None
    show_folder_template: str | None = None
    season_folder_template: str | None = None
    file_ids: list[str] | None = None
    folder_ids: list[str] | None = None
    subtitle_mode: str | None = None
    limit: int = 0


def _track_preview(scan_id: str, result: dict, naming_preset_id: str) -> None:
    """记下预览阶段快照：本次有多少警告 / 错误，方便运行记录和待人工清单复用。"""
    run = ensure_run(scan_id, naming_preset_id=naming_preset_id)
    issues = []
    for row in result.get("rows") or []:
        if not isinstance(row, dict) or row.get("status") not in ("warning", "error"):
            continue
        ref_id = str(
            row.get("entry_id") or row.get("file_id") or row.get("original_path") or ""
        )
        if not ref_id:
            continue
        issues.append(
            {
                "status": row.get("status"),
                "ref_id": ref_id,
                "title": str(row.get("new_name") or row.get("original_path") or ""),
                "original_path": row.get("original_path"),
                "target_path": row.get("new_path"),
                "reason": "；".join(str(text) for text in row.get("messages") or []),
            }
        )
    update_run(
        run["id"],
        stage="preview",
        preset_id=naming_preset_id,
        snapshot_patch={
            "naming_preset_id": naming_preset_id,
            "preview": {
                "summary": result.get("summary") or {},
                "issues": issues,
            },
        },
    )


@router.post("/preview")
def preview(payload: PreviewRequest) -> dict:
    # 设置页是唯一权威：命名预设只提供模板与命名选项快照；编辑中的目录格式草稿仅用于本次预览
    settings = dict(load_settings())
    if payload.show_folder_template is not None:
        settings["naming.show_folder_template"] = payload.show_folder_template
    if payload.season_folder_template is not None:
        settings["naming.season_folder_template"] = payload.season_folder_template

    preset = load_preset(payload.naming_preset_id or payload.preset_id)
    if preset is None:
        raise HTTPException(status_code=500, detail="没有可用命名预设")

    scan_payload = get_scan(payload.scan_id) if payload.scan_id else None
    if scan_payload is None:
        scan_payload = build_samples(settings, list_rules())

    templates = {
        kind: spec.model_dump() if hasattr(spec, "model_dump") else spec
        for kind, spec in (payload.templates or {}).items()
        if kind in KINDS
    }

    result = build_preview(
        scan_payload,
        preset,
        settings,
        templates,
        payload.file_ids,
        payload.limit,
        payload.subtitle_mode,
        payload.folder_ids,
    )
    if payload.scan_id and not result.get("is_sample"):
        _track_preview(payload.scan_id, result, preset["id"])
    return {
        "preset_id": result["preset_id"],
        "preset_name": result["preset_name"],
        "is_sample": result["is_sample"],
        "subtitle_mode": result["subtitle_mode"],
        "rows": result["rows"],
        "summary": result["summary"],
        "duplicates": result.get("duplicates", []),
    }
