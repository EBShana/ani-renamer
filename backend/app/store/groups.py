"""目录组（groups.json）读写与边界校验。"""

from __future__ import annotations

from typing import Any

from ..config import get_media_root
from ..core.groups import normalize_group, validate_groups
from .db import GROUPS_FILE, _LOCK, _now, _read_json, _write_json

GROUPS_VERSION = 1

def _ensure_groups() -> dict[str, Any]:
    """确保 groups.json 存在。目录组由用户自己添加，避免默认根目录把子目录组挡住。"""
    with _LOCK:
        doc = _read_json(GROUPS_FILE)
        if isinstance(doc, dict) and isinstance(doc.get("groups"), list):
            groups = [normalize_group(item) for item in doc["groups"] if isinstance(item, dict)]
            normalized = {"version": GROUPS_VERSION, "groups": groups}
            if doc.get("version") != GROUPS_VERSION:
                _write_json(GROUPS_FILE, normalized)
            return normalized

        doc = {"version": GROUPS_VERSION, "groups": []}
        _write_json(GROUPS_FILE, doc)
        return doc


def list_groups() -> list[dict[str, Any]]:
    return [dict(item) for item in _ensure_groups()["groups"]]


def get_group(group_id: str) -> dict[str, Any] | None:
    return next((item for item in list_groups() if item["id"] == group_id), None)


def validate_group_payload(payload: dict[str, Any], ignore_id: str | None = None) -> list[str]:
    """校验一个“待保存”的目录组：把它放进现有组列表里整体检查边界。"""
    candidate = normalize_group({**payload, "id": payload.get("id") or ignore_id or "group-new"})
    groups = [item for item in list_groups() if item["id"] != ignore_id]
    groups.append(candidate)
    return validate_groups(groups, get_media_root())


def create_group(payload: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        doc = _ensure_groups()
        group = normalize_group({**payload, "created_at": _now(), "updated_at": _now()})
        doc["groups"].append(group)
        _write_json(GROUPS_FILE, doc)
    return group


def update_group(group_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    with _LOCK:
        doc = _ensure_groups()
        target = next((item for item in doc["groups"] if item["id"] == group_id), None)
        if target is None:
            return None
        updated = normalize_group(
            {
                "id": group_id,
                "name": payload.get("name", target.get("name")),
                "source": payload.get("source", target.get("source")),
                "target": payload.get("target", target.get("target")),
                "created_at": target.get("created_at"),
                "updated_at": _now(),
            }
        )
        doc["groups"][doc["groups"].index(target)] = updated
        _write_json(GROUPS_FILE, doc)
    return updated


def delete_group(group_id: str) -> bool:
    with _LOCK:
        doc = _ensure_groups()
        target = next((item for item in doc["groups"] if item["id"] == group_id), None)
        if target is None:
            return False
        doc["groups"].remove(target)
        _write_json(GROUPS_FILE, doc)
    return True
