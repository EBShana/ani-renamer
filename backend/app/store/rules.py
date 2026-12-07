"""文件名与目录识别规则（rules.json）读写与内置规则补齐。"""

from __future__ import annotations

import re
import uuid
from typing import Any

from ..core.rules import BUILTIN_RULES, Rule
from .db import RULES_FILE, _LOCK, _legacy_rows, _read_json, _write_json

def _append_missing_builtin_rules(rules: list[dict[str, Any]]) -> bool:
    """把新版本新增的内置规则补进现有规则表；用户改过的旧规则保持原样。"""
    existing = {str(item.get("id")) for item in rules}
    added = False
    for rule in BUILTIN_RULES:
        if rule.id in existing:
            continue
        rules.append(
            {
                "id": rule.id,
                "name": rule.name,
                "scope": rule.scope,
                "kind": rule.kind,
                "priority": rule.priority,
                "regex": rule.regex,
                "enabled": bool(rule.enabled),
                "description": rule.description,
                "sample": rule.sample,
            }
        )
        added = True
    return added


def _ensure_rules() -> list[dict[str, Any]]:
    """确保 rules.json 存在；没有就从旧数据库或内置规则生成。"""
    with _LOCK:
        doc = _read_json(RULES_FILE)
        if isinstance(doc, dict) and isinstance(doc.get("rules"), list) and doc["rules"]:
            rules = [dict(item) for item in doc["rules"] if isinstance(item, dict)]
            if _append_missing_builtin_rules(rules):
                _write_json(RULES_FILE, {"version": 1, "rules": rules})
            return rules

        legacy = _legacy_rows("rules")
        if legacy:
            rules = [
                {
                    "id": row.get("id"),
                    "name": row.get("name"),
                    "scope": row.get("scope"),
                    "kind": row.get("kind"),
                    "priority": int(row.get("priority") or 0),
                    "regex": row.get("regex"),
                    "enabled": bool(row.get("enabled")),
                    "description": row.get("description") or "",
                    "sample": row.get("sample") or "",
                }
                for row in legacy
            ]
        else:
            rules = [
                {
                    "id": rule.id,
                    "name": rule.name,
                    "scope": rule.scope,
                    "kind": rule.kind,
                    "priority": rule.priority,
                    "regex": rule.regex,
                    "enabled": bool(rule.enabled),
                    "description": rule.description,
                    "sample": rule.sample,
                }
                for rule in BUILTIN_RULES
            ]
        _write_json(RULES_FILE, {"version": 1, "rules": rules})
        return rules


BUILTIN_RULE_IDS = {rule.id for rule in BUILTIN_RULES}


def _rule_dict(item: dict[str, Any]) -> dict[str, Any]:
    rule_id = str(item.get("id") or "")
    return {
        "id": rule_id,
        "name": str(item.get("name") or ""),
        "scope": str(item.get("scope") or "filename"),
        "kind": str(item.get("kind") or "episode"),
        "priority": int(item.get("priority") or 0),
        "regex": str(item.get("regex") or ""),
        "enabled": bool(item.get("enabled")),
        "description": str(item.get("description") or ""),
        "sample": str(item.get("sample") or ""),
        # 内置规则不允许删除，只能启用 / 停用；用户自定义规则可以自由增删改。
        "builtin": rule_id in BUILTIN_RULE_IDS,
    }


def list_rule_dicts() -> list[dict[str, Any]]:
    rules = [_rule_dict(item) for item in _ensure_rules()]
    rules.sort(key=lambda item: (item["scope"], item["priority"], item["id"]))
    return rules


def _validate_rule(rule_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    from ..core.rules import validate_rule_payload

    errors = validate_rule_payload(payload)
    if errors:
        raise ValueError("；".join(errors))
    return {
        "id": rule_id,
        "name": str(payload.get("name") or "").strip()[:80] or rule_id,
        "scope": str(payload.get("scope") or "filename"),
        "kind": str(payload.get("kind") or "episode"),
        "priority": int(payload.get("priority") or 0),
        "regex": str(payload.get("regex") or "").strip(),
        "enabled": bool(payload.get("enabled", True)),
        "description": str(payload.get("description") or "")[:500],
        "sample": str(payload.get("sample") or "")[:500],
    }


def _save_rules(rules: list[dict[str, Any]]) -> None:
    _write_json(RULES_FILE, {"version": 1, "rules": rules})


def create_rule(payload: dict[str, Any]) -> dict[str, Any]:
    with _LOCK:
        rule_id = f"rule-{uuid.uuid4().hex[:10]}"
        rule = _validate_rule(rule_id, payload)
        rules = _ensure_rules()
        rules.append(rule)
        _save_rules(rules)
    return _rule_dict(rule)


def update_rule(rule_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    with _LOCK:
        rules = _ensure_rules()
        for index, item in enumerate(rules):
            if str(item.get("id")) != rule_id:
                continue
            # 内置规则的 id 保持不变，只允许改启用状态、优先级等字段
            merged = {**item, **payload}
            if rule_id in BUILTIN_RULE_IDS:
                merged["id"] = rule_id
            rule = _validate_rule(rule_id, merged)
            rules[index] = rule
            _save_rules(rules)
            return _rule_dict(rule)
    return None


def delete_rule(rule_id: str) -> bool:
    if rule_id in BUILTIN_RULE_IDS:
        raise ValueError("内置规则不能删除，可以停用它")
    with _LOCK:
        rules = _ensure_rules()
        remaining = [item for item in rules if str(item.get("id")) != rule_id]
        if len(remaining) == len(rules):
            return False
        _save_rules(remaining)
    return True


def reset_builtin_rules() -> list[dict[str, Any]]:
    """恢复内置默认：重置内置规则，保留用户自定义规则。"""
    with _LOCK:
        rules = _ensure_rules()
        custom = [item for item in rules if str(item.get("id")) not in BUILTIN_RULE_IDS]
        builtin = [
            {
                "id": rule.id,
                "name": rule.name,
                "scope": rule.scope,
                "kind": rule.kind,
                "priority": rule.priority,
                "regex": rule.regex,
                "enabled": bool(rule.enabled),
                "description": rule.description,
                "sample": rule.sample,
            }
            for rule in BUILTIN_RULES
        ]
        _save_rules(builtin + custom)
    return list_rule_dicts()


def list_rules() -> list[Rule]:
    rules = _ensure_rules()
    ordered = sorted(rules, key=lambda item: (str(item.get("scope")), int(item.get("priority") or 0), str(item.get("id"))))
    result: list[Rule] = []
    for item in ordered:
        try:
            result.append(
                Rule(
                    id=str(item.get("id")),
                    name=str(item.get("name") or ""),
                    scope=str(item.get("scope") or ""),
                    kind=str(item.get("kind") or ""),
                    priority=int(item.get("priority") or 0),
                    regex=str(item.get("regex") or ""),
                    enabled=bool(item.get("enabled")),
                    description=str(item.get("description") or ""),
                    sample=str(item.get("sample") or ""),
                )
            )
        except re.error:
            # 手工改坏的正则直接跳过，避免整个扫描因此崩溃
            continue
    return result
