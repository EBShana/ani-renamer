"""网盘防风控限速工具：带随机抖动的温和延时与限流错误检测。

约定：
- 本地盘默认延迟为 0ms，完全零开销；
- 开启「网盘模式」后自动填入温和的单文件操作间隔与扫描目录间隔，
  并在延时中加入 ±20% 随机抖动，避免固定频率请求被网盘挂载端（Alist / CD2 / rclone）判定为脚本突发；
- 遇到 429 / 限流 / 繁忙类错误时自动加倍退避。
"""

from __future__ import annotations

import os
import random
import time
from pathlib import Path
from typing import Any

from ..scanner_helpers import is_under

_RATE_LIMIT_HINTS = (
    "429",
    "too many requests",
    "rate limit",
    "ratelimit",
    "throttl",
    "resource temporarily unavailable",
    "device or resource busy",
    "限流",
    "过于频繁",
)


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, num))


def parse_network_drive_paths(settings: dict[str, Any] | None) -> list[Path]:
    """解析网盘限速目录列表（支持换行分隔，自动规范化路径并去重）。"""
    raw = str((settings or {}).get("execution.network_drive_paths") or "")
    if not raw.strip():
        return []
    result: list[Path] = []
    seen: set[str] = set()
    for line in raw.replace("\r", "\n").split("\n"):
        text = line.strip()
        if not text:
            continue
        try:
            p = Path(text).expanduser().resolve()
        except OSError:
            p = Path(os.path.normpath(text))
        key = str(p)
        if key not in seen:
            seen.add(key)
            result.append(p)
    return result


def _path_matches_any(candidate: Path | str | None, targets: list[Path]) -> bool:
    if candidate is None:
        return False
    text = str(candidate).strip()
    if not text:
        return False
    raw_path = Path(text).expanduser()
    try:
        resolved = raw_path.resolve()
    except OSError:
        resolved = Path(os.path.normpath(str(raw_path)))
    for base in targets:
        if is_under(resolved, base) or is_under(raw_path, base):
            return True
    return False


def should_throttle_paths(
    settings: dict[str, Any] | None,
    *paths: Path | str | None,
) -> bool:
    """判断本次涉及的路径是否应触发限速（两处任一触发即生效，只有两边都未触发才关闭限速）：

    1. 工作流预设「强制开启网盘模式」（execution.workflow_force_network_drive=True）：
       无论设置页网盘开关是否开启、也无论路径是否在网盘地址列表中，一律触发限速；
    2. 设置页「网盘模式」（execution.network_drive_mode=True，作为基础）：
       - 已填写「网盘限速地址」时，仅涉及这些目录或其子目录时触发；
       - 未填写「网盘限速地址」时，对全部路径触发；
    3. 两边均未触发时返回 False（关闭限速，保持全速）。
    """
    values = settings or {}
    if bool(values.get("execution.workflow_force_network_drive")):
        return True
    if not bool(values.get("execution.network_drive_mode")):
        return False
    net_paths = parse_network_drive_paths(values)
    if net_paths:
        if not paths:
            return False
        return any(_path_matches_any(p, net_paths) for p in paths)
    return True


def is_low_io_for_paths(
    settings: dict[str, Any] | None,
    *paths: Path | str | None,
) -> bool:
    """判断本次操作是否应启用网盘低 IO 缓存优化（与限速触发条件一致：两处任一触发即开启）。"""
    return should_throttle_paths(settings, *paths)


def item_delay_ms(settings: dict[str, Any] | None) -> int:
    values = settings or {}
    return _clamp_int(values.get("execution.item_delay_ms"), 0, 0, 10000)


def scan_dir_delay_ms(settings: dict[str, Any] | None) -> int:
    values = settings or {}
    return _clamp_int(values.get("execution.scan_dir_delay_ms"), 0, 0, 5000)


def scraper_write_delay_ms(settings: dict[str, Any] | None) -> int:
    """刮削写盘专属间隔（毫秒）；为 0 时由调用方回退到 execution.item_delay_ms。"""
    values = settings or {}
    return _clamp_int(values.get("scraper.write_delay_ms"), 0, 0, 10000)


def scraper_write_concurrency(settings: dict[str, Any] | None) -> int:
    """刮削全局写盘并发上限（默认 1，严格串行，范围 1~8）。"""
    values = settings or {}
    return _clamp_int(values.get("scraper.write_concurrency"), 1, 1, 8)


def sleep_jitter_ms(delay_ms: int, jitter_ratio: float = 0.2) -> float:
    """按毫秒延时并带 ±20% 随机抖动；delay_ms <= 0 时不等待，返回实际等待秒数。"""
    if delay_ms <= 0:
        return 0.0
    factor = random.uniform(max(0.1, 1.0 - jitter_ratio), 1.0 + jitter_ratio)
    seconds = (delay_ms / 1000.0) * factor
    time.sleep(seconds)
    return seconds


def is_rate_limit_error(message: str) -> bool:
    text = str(message or "").lower()
    return any(hint in text for hint in _RATE_LIMIT_HINTS)
