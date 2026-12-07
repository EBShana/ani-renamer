"""AI 命名规律缓存（pattern_cache.json）与取舍记录（pattern_decisions.json）。"""

from __future__ import annotations

import uuid
from typing import Any

from .db import (
    PATTERN_CACHE_FILE,
    PATTERN_CACHE_VERSION,
    PATTERN_DECISIONS_FILE,
    PATTERN_DECISIONS_VERSION,
    _LOCK,
    _now,
    _read_json,
    _write_json,
)

PATTERN_DECISIONS = ("adopted", "rejected", "later")
PATTERN_DECISION_LABELS = {
    "adopted": "采用",
    "rejected": "不采用",
    "later": "稍后再说",
}
# 缓存条目的来源：AI 首次生成 / 用户手动改过 / 从别的指纹命中后写入
PATTERN_SOURCES = ("ai", "manual", "cache_hit")
PATTERN_SOURCE_LABELS = {
    "ai": "AI 生成",
    "manual": "用户手动修改",
    "cache_hit": "从缓存命中",
}


def _normalize_pattern_entry(item: dict[str, Any]) -> dict[str, Any]:
    """命名规律缓存条目：指纹 + 目录组 + 子目录 + 结构 + 来源 + 命中次数。"""
    now = _now()
    structure = item.get("structure")
    if not isinstance(structure, dict):
        structure = {}
    source = str(item.get("source") or "ai").strip().lower()
    if source not in PATTERN_SOURCES:
        source = "ai"
    try:
        hits = max(int(item.get("hits") or 0), 0)
    except (TypeError, ValueError):
        hits = 0
    return {
        "id": str(item.get("id") or f"pc-{uuid.uuid4().hex[:10]}"),
        "fingerprint": str(item.get("fingerprint") or "").strip(),
        "group_id": str(item.get("group_id") or ""),
        "dir_rel": str(item.get("dir_rel") or "").strip("/").replace("\\", "/"),
        "structure": structure,
        "source": source,
        "source_label": PATTERN_SOURCE_LABELS.get(source, "AI 生成"),
        "enabled": bool(item.get("enabled", True)),
        "hits": hits,
        "created_at": str(item.get("created_at") or now),
        "updated_at": str(item.get("updated_at") or now),
        "last_used_at": str(item.get("last_used_at") or ""),
    }


def _ensure_pattern_cache() -> dict[str, Any]:
    with _LOCK:
        doc = _read_json(PATTERN_CACHE_FILE)
        if isinstance(doc, dict) and isinstance(doc.get("entries"), list):
            entries = [
                _normalize_pattern_entry(item)
                for item in doc["entries"]
                if isinstance(item, dict) and str(item.get("fingerprint") or "").strip()
            ]
            normalized = {"version": PATTERN_CACHE_VERSION, "entries": entries}
            if doc.get("version") != PATTERN_CACHE_VERSION:
                _write_json(PATTERN_CACHE_FILE, normalized)
            return normalized
        doc = {"version": PATTERN_CACHE_VERSION, "entries": []}
        _write_json(PATTERN_CACHE_FILE, doc)
        return doc


def list_pattern_entries() -> list[dict[str, Any]]:
    return [dict(item) for item in _ensure_pattern_cache()["entries"]]


def find_pattern_entry(fingerprint_code: str) -> dict[str, Any] | None:
    code = str(fingerprint_code or "").strip()
    if not code:
        return None
    target = next(
        (item for item in _ensure_pattern_cache()["entries"] if item["fingerprint"] == code),
        None,
    )
    return dict(target) if target is not None else None


def save_pattern_entry(payload: dict[str, Any]) -> dict[str, Any]:
    """按指纹新增或更新；同一指纹只保留一条，避免出现两份互相矛盾的规律。"""
    with _LOCK:
        doc = _ensure_pattern_cache()
        entry = _normalize_pattern_entry(payload)
        if not entry["fingerprint"]:
            raise ValueError("缺少指纹，无法保存命名规律")
        target = next(
            (item for item in doc["entries"] if item["fingerprint"] == entry["fingerprint"]),
            None,
        )
        if target is None:
            doc["entries"].append(entry)
        else:
            entry["id"] = target["id"]
            entry["created_at"] = target.get("created_at") or entry["created_at"]
            entry["hits"] = int(target.get("hits") or 0)
            entry["last_used_at"] = str(target.get("last_used_at") or "")
            doc["entries"][doc["entries"].index(target)] = entry
        _write_json(PATTERN_CACHE_FILE, doc)
    return entry


def mark_pattern_hit(fingerprint_code: str) -> dict[str, Any] | None:
    """缓存命中自动套用后累加次数；只动命中统计，不改规律内容。"""
    code = str(fingerprint_code or "").strip()
    with _LOCK:
        doc = _ensure_pattern_cache()
        target = next((item for item in doc["entries"] if item["fingerprint"] == code), None)
        if target is None:
            return None
        target["hits"] = int(target.get("hits") or 0) + 1
        target["last_used_at"] = _now()
        _write_json(PATTERN_CACHE_FILE, doc)
        return dict(target)


def set_pattern_enabled(entry_id: str, enabled: bool) -> dict[str, Any] | None:
    with _LOCK:
        doc = _ensure_pattern_cache()
        target = next((item for item in doc["entries"] if item["id"] == entry_id), None)
        if target is None:
            return None
        target["enabled"] = bool(enabled)
        target["updated_at"] = _now()
        _write_json(PATTERN_CACHE_FILE, doc)
        return dict(target)


def delete_pattern_entry(entry_id: str) -> bool:
    with _LOCK:
        doc = _ensure_pattern_cache()
        target = next((item for item in doc["entries"] if item["id"] == entry_id), None)
        if target is None:
            return False
        doc["entries"].remove(target)
        _write_json(PATTERN_CACHE_FILE, doc)
    return True


def clear_pattern_cache() -> int:
    with _LOCK:
        doc = _ensure_pattern_cache()
        count = len(doc["entries"])
        doc["entries"] = []
        _write_json(PATTERN_CACHE_FILE, doc)
    return count


def _normalize_pattern_decision(item: dict[str, Any]) -> dict[str, Any]:
    now = _now()
    decision = str(item.get("decision") or "later").strip().lower()
    if decision not in PATTERN_DECISIONS:
        decision = "later"
    structure = item.get("structure")
    return {
        "id": str(item.get("id") or f"pd-{uuid.uuid4().hex[:10]}"),
        "group_id": str(item.get("group_id") or ""),
        "dir_rel": str(item.get("dir_rel") or "").strip("/").replace("\\", "/"),
        "decision": decision,
        "decision_label": PATTERN_DECISION_LABELS[decision],
        "note": str(item.get("note") or ""),
        "structure": structure if isinstance(structure, dict) else {},
        "created_at": str(item.get("created_at") or now),
        "updated_at": str(item.get("updated_at") or now),
    }


def _ensure_pattern_decisions() -> dict[str, Any]:
    with _LOCK:
        doc = _read_json(PATTERN_DECISIONS_FILE)
        if isinstance(doc, dict) and isinstance(doc.get("entries"), list):
            entries = [
                _normalize_pattern_decision(item)
                for item in doc["entries"]
                if isinstance(item, dict) and str(item.get("group_id") or "")
            ]
            normalized = {"version": PATTERN_DECISIONS_VERSION, "entries": entries}
            if doc.get("version") != PATTERN_DECISIONS_VERSION:
                _write_json(PATTERN_DECISIONS_FILE, normalized)
            return normalized
        doc = {"version": PATTERN_DECISIONS_VERSION, "entries": []}
        _write_json(PATTERN_DECISIONS_FILE, doc)
        return doc


def list_pattern_decisions() -> list[dict[str, Any]]:
    return [dict(item) for item in _ensure_pattern_decisions()["entries"]]


def get_pattern_decision(group_id: str, dir_rel: str) -> dict[str, Any] | None:
    """取某个「目录组 + 子目录」最近一次的取舍记录。"""
    group = str(group_id or "")
    rel = str(dir_rel or "").strip("/").replace("\\", "/")
    target = next(
        (
            item
            for item in _ensure_pattern_decisions()["entries"]
            if item["group_id"] == group and item["dir_rel"] == rel
        ),
        None,
    )
    return dict(target) if target is not None else None


def save_pattern_decision(payload: dict[str, Any]) -> dict[str, Any]:
    """记录采用 / 不采用 / 稍后再说；同一目录只保留最新一条。

    只写取舍记录，不删除、不改动规律缓存本身。
    """
    with _LOCK:
        doc = _ensure_pattern_decisions()
        entry = _normalize_pattern_decision(payload)
        if not entry["group_id"]:
            raise ValueError("缺少目录组，无法记录取舍")
        target = next(
            (
                item
                for item in doc["entries"]
                if item["group_id"] == entry["group_id"] and item["dir_rel"] == entry["dir_rel"]
            ),
            None,
        )
        if target is None:
            doc["entries"].append(entry)
        else:
            entry["id"] = target["id"]
            entry["created_at"] = target.get("created_at") or entry["created_at"]
            doc["entries"][doc["entries"].index(target)] = entry
        _write_json(PATTERN_DECISIONS_FILE, doc)
    return entry
