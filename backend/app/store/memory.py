"""记住的指派规则（assignments.json）、特典记忆（special_memory.json）与作品别名锚点（aliases.json）。"""

from __future__ import annotations

import uuid
from typing import Any

from .db import (
    ALIASES_FILE,
    ASSIGNMENTS_FILE,
    SPECIAL_MEMORY_FILE,
    SPECIAL_MEMORY_VERSION,
    _LOCK,
    _now,
    _read_json,
    _repair_text,
    _write_json,
)

ASSIGNMENTS_VERSION = 1
ALIASES_VERSION = 1

def _normalize_assignment(item: dict[str, Any]) -> dict[str, Any]:
    now = _now()
    year = item.get("year")
    try:
        year_value = int(year) if year not in (None, "") else None
    except (TypeError, ValueError):
        year_value = None
    return {
        "id": str(item.get("id") or f"as-{uuid.uuid4().hex[:10]}"),
        "group_id": str(item.get("group_id") or ""),
        "segment": _repair_text(str(item.get("segment") or ""))[:300],
        "title": _repair_text(str(item.get("title") or ""))[:300],
        "year": year_value,
        "created_at": str(item.get("created_at") or now),
        "updated_at": str(item.get("updated_at") or now),
    }


def _ensure_assignments() -> dict[str, Any]:
    """确保 assignments.json 存在；保存“目录组 + 名称段 → 作品名”的记忆映射。"""
    with _LOCK:
        doc = _read_json(ASSIGNMENTS_FILE)
        if isinstance(doc, dict) and isinstance(doc.get("assignments"), list):
            assignments = [
                _normalize_assignment(item)
                for item in doc["assignments"]
                if isinstance(item, dict)
            ]
            normalized = {"version": ASSIGNMENTS_VERSION, "assignments": assignments}
            if doc.get("version") != ASSIGNMENTS_VERSION:
                _write_json(ASSIGNMENTS_FILE, normalized)
            return normalized

        doc = {"version": ASSIGNMENTS_VERSION, "assignments": []}
        _write_json(ASSIGNMENTS_FILE, doc)
        return doc


def list_assignments() -> list[dict[str, Any]]:
    return [dict(item) for item in _ensure_assignments()["assignments"]]


def create_assignment(payload: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        doc = _ensure_assignments()
        assignment = _normalize_assignment(payload)
        doc["assignments"].append(assignment)
        _write_json(ASSIGNMENTS_FILE, doc)
    return assignment


def update_assignment(assignment_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    with _LOCK:
        doc = _ensure_assignments()
        target = next((item for item in doc["assignments"] if item["id"] == assignment_id), None)
        if target is None:
            return None
        updated = _normalize_assignment(
            {
                "id": assignment_id,
                "group_id": payload.get("group_id", target.get("group_id")),
                "segment": payload.get("segment", target.get("segment")),
                "title": payload.get("title", target.get("title")),
                "year": payload.get("year", target.get("year")),
                "created_at": target.get("created_at"),
                "updated_at": _now(),
            }
        )
        doc["assignments"][doc["assignments"].index(target)] = updated
        _write_json(ASSIGNMENTS_FILE, doc)
    return updated


def delete_assignment(assignment_id: str) -> bool:
    with _LOCK:
        doc = _ensure_assignments()
        target = next((item for item in doc["assignments"] if item["id"] == assignment_id), None)
        if target is None:
            return False
        doc["assignments"].remove(target)
        _write_json(ASSIGNMENTS_FILE, doc)
    return True


def _normalize_special_memory(item: dict[str, Any]) -> dict[str, Any]:
    """特典目录的归属记忆：按「目录组 + 目录相对路径」记住用户确认过的作品。"""
    now = _now()
    year = item.get("year")
    try:
        year_value = int(year) if year not in (None, "") else None
    except (TypeError, ValueError):
        year_value = None
    return {
        "id": str(item.get("id") or f"sm-{uuid.uuid4().hex[:10]}"),
        "group_id": str(item.get("group_id") or ""),
        "rel_path": str(item.get("rel_path") or "").strip("/"),
        "work_id": str(item.get("work_id") or ""),
        "title": _repair_text(str(item.get("title") or ""))[:300],
        "year": year_value,
        "created_at": str(item.get("created_at") or now),
        "updated_at": str(item.get("updated_at") or now),
    }


def _ensure_special_memory() -> dict[str, Any]:
    with _LOCK:
        doc = _read_json(SPECIAL_MEMORY_FILE)
        if isinstance(doc, dict) and isinstance(doc.get("entries"), list):
            entries = [
                _normalize_special_memory(item)
                for item in doc["entries"]
                if isinstance(item, dict) and str(item.get("rel_path") or "").strip()
            ]
            normalized = {"version": SPECIAL_MEMORY_VERSION, "entries": entries}
            if doc.get("version") != SPECIAL_MEMORY_VERSION:
                _write_json(SPECIAL_MEMORY_FILE, normalized)
            return normalized
        doc = {"version": SPECIAL_MEMORY_VERSION, "entries": []}
        _write_json(SPECIAL_MEMORY_FILE, doc)
        return doc


def list_special_memory() -> list[dict[str, Any]]:
    return [dict(item) for item in _ensure_special_memory()["entries"]]


def remember_special_folder(payload: dict[str, Any]) -> dict[str, Any]:
    """记住特典目录的归属；同一目录组 + 同一目录已存在时直接更新。"""
    with _LOCK:
        doc = _ensure_special_memory()
        entry = _normalize_special_memory(payload)
        target = next(
            (
                item
                for item in doc["entries"]
                if item["group_id"] == entry["group_id"] and item["rel_path"] == entry["rel_path"]
            ),
            None,
        )
        if target is not None:
            entry["id"] = target["id"]
            entry["created_at"] = target.get("created_at") or entry["created_at"]
            doc["entries"][doc["entries"].index(target)] = entry
        else:
            doc["entries"].append(entry)
        _write_json(SPECIAL_MEMORY_FILE, doc)
    return entry


def delete_special_memory(memory_id: str) -> bool:
    with _LOCK:
        doc = _ensure_special_memory()
        target = next((item for item in doc["entries"] if item["id"] == memory_id), None)
        if target is None:
            return False
        doc["entries"].remove(target)
        _write_json(SPECIAL_MEMORY_FILE, doc)
    return True


def _normalize_alias(item: dict[str, Any]) -> dict[str, Any]:
    """别名：同一部作品的另一种写法（日文名 / 罗马音 / 简称 / 繁简差异）。

    只做精确匹配复用，不参与相似度合并，避免把两部作品自动合成一部。
    """
    now = _now()
    year = item.get("year")
    try:
        year_value = int(year) if year not in (None, "") else None
    except (TypeError, ValueError):
        year_value = None
    raw_id = item.get("tmdb_id")
    try:
        tmdb_id = int(raw_id) if raw_id not in (None, "") else None
    except (TypeError, ValueError):
        tmdb_id = None
    media_type = str(item.get("media_type") or "").strip().lower()
    if media_type not in ("tv", "movie"):
        media_type = ""
    return {
        "id": str(item.get("id") or f"al-{uuid.uuid4().hex[:10]}"),
        "title": _repair_text(str(item.get("title") or ""))[:300],
        "year": year_value,
        "alias": _repair_text(str(item.get("alias") or ""))[:300],
        "tmdb_id": tmdb_id,
        "media_type": media_type,
        "created_at": str(item.get("created_at") or now),
        "updated_at": str(item.get("updated_at") or now),
    }


def _ensure_aliases() -> dict[str, Any]:
    with _LOCK:
        doc = _read_json(ALIASES_FILE)
        if isinstance(doc, dict) and isinstance(doc.get("aliases"), list):
            aliases = [
                _normalize_alias(item) for item in doc["aliases"] if isinstance(item, dict)
            ]
            normalized = {"version": ALIASES_VERSION, "aliases": aliases}
            if doc.get("version") != ALIASES_VERSION:
                _write_json(ALIASES_FILE, normalized)
            return normalized

        doc = {"version": ALIASES_VERSION, "aliases": []}
        _write_json(ALIASES_FILE, doc)
        return doc


def list_aliases() -> list[dict[str, Any]]:
    return [dict(item) for item in _ensure_aliases()["aliases"]]


def create_alias(payload: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        doc = _ensure_aliases()
        alias = _normalize_alias(payload)
        doc["aliases"].append(alias)
        _write_json(ALIASES_FILE, doc)
    return alias


def update_alias(alias_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    with _LOCK:
        doc = _ensure_aliases()
        target = next((item for item in doc["aliases"] if item["id"] == alias_id), None)
        if target is None:
            return None
        updated = _normalize_alias(
            {
                "id": alias_id,
                "title": payload.get("title", target.get("title")),
                "year": payload.get("year", target.get("year")),
                "alias": payload.get("alias", target.get("alias")),
                "tmdb_id": payload.get("tmdb_id", target.get("tmdb_id")),
                "media_type": payload.get("media_type", target.get("media_type")),
                "created_at": target.get("created_at"),
                "updated_at": _now(),
            }
        )
        doc["aliases"][doc["aliases"].index(target)] = updated
        _write_json(ALIASES_FILE, doc)
    return updated


def delete_alias(alias_id: str) -> bool:
    with _LOCK:
        doc = _ensure_aliases()
        target = next((item for item in doc["aliases"] if item["id"] == alias_id), None)
        if target is None:
            return False
        doc["aliases"].remove(target)
        _write_json(ALIASES_FILE, doc)
    return True
