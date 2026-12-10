"""本地刮削模块：生成 Jellyfin / Emby / Kodi 标准 NFO 与下载海报/背景图/季海报/单集剧照。

支持按字段独立配置来源（TMDB 优先 / Bangumi 优先 / 仅 TMDB / 仅 Bangumi / 合并）：
- 标题、简介、单集标题与简介、评分、类型与标签、声优/制作人员、主海报、季海报各自独立选择；
- 背景图（fanart.jpg）与单集剧照（-thumb.jpg）由 TMDB 提供；
- NFO 内会同时保留 TMDB ID 与 Bangumi ID。
"""

from __future__ import annotations

import contextlib
import re
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable

from .executor import is_within
from .lexicon import SPECIAL_SEASON_FOLDER_NAMES
from .preview_helpers import _season_override_for, is_season_folder_name
from .throttle import (
    item_delay_ms as configured_item_delay_ms,
    scraper_write_concurrency as configured_write_concurrency,
    scraper_write_delay_ms as configured_write_delay_ms,
    should_throttle_paths,
    sleep_jitter_ms,
)
from .metadata import (
    MetadataError,
    download_binary,
    fetch_bangumi_subject,
    fetch_movie_full,
    fetch_tv_full,
    name_language_order,
    resolve_bangumi_from_tmdb,
    resolve_display_name,
    resolve_tmdb_from_bangumi,
)

METADATA_SOURCES = ("hybrid", "tmdb", "bangumi")
FIELD_SOURCE_OPTIONS = ("tmdb_first", "bangumi_first", "tmdb", "bangumi", "merge")
DEFAULT_FIELD_SOURCES: dict[str, str] = {
    "title": "tmdb_first",
    "overview": "bangumi_first",
    "episodes": "bangumi_first",
    "rating": "bangumi_first",
    "tags": "merge",
    "credits": "bangumi_first",
    "poster": "tmdb_first",
    "season_poster": "tmdb_first",
}
_SEASON_DIR_RE = re.compile(r"^(?:season\s*\d+|s\d{1,2}|specials?)$", re.IGNORECASE)
_HAS_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


class _WriteGate:
    """动态并发上限闸门：限制全局同时落盘的刮削写入数，防止并发入库打爆云盘挂载。"""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._active = 0

    @contextlib.contextmanager
    def slot(self, limit: int):
        cap = max(1, int(limit or 1))
        with self._cond:
            while self._active >= cap:
                self._cond.wait()
            self._active += 1
        try:
            yield
        finally:
            with self._cond:
                self._active = max(0, self._active - 1)
                self._cond.notify_all()


_SCRAPE_WRITE_GATE = _WriteGate()


def normalize_metadata_source(value: object) -> str:
    text = str(value or "").strip().lower()
    return text if text in METADATA_SOURCES else "hybrid"


def _normalize_field_source(value: object, default: str) -> str:
    text = str(value or "").strip().lower()
    return text if text in FIELD_SOURCE_OPTIONS else default


def field_sources_from_settings(settings: dict[str, Any] | None) -> dict[str, str]:
    values = settings or {}
    return {
        key: _normalize_field_source(values.get(f"scraper.source_{key}"), default)
        for key, default in DEFAULT_FIELD_SOURCES.items()
    }


def _sources_for_legacy_mode(mode: str) -> dict[str, str]:
    m = normalize_metadata_source(mode)
    if m == "tmdb":
        return {key: "tmdb" for key in DEFAULT_FIELD_SOURCES}
    if m == "bangumi":
        return {
            "title": "bangumi_first",
            "overview": "bangumi_first",
            "episodes": "bangumi_first",
            "rating": "bangumi_first",
            "tags": "merge",
            "credits": "bangumi_first",
            "poster": "tmdb_first",
            "season_poster": "tmdb_first",
        }
    return {
        "title": "tmdb_first",
        "overview": "tmdb_first",
        "episodes": "tmdb_first",
        "rating": "tmdb_first",
        "tags": "merge",
        "credits": "tmdb_first",
        "poster": "tmdb_first",
        "season_poster": "tmdb_first",
    }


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


def _has_cjk(text: str) -> bool:
    return bool(_HAS_CJK_RE.search(text or ""))


def _pick_text(t_val: object, b_val: object, policy: str, prefer_cjk: bool = True) -> str:
    t = str(t_val or "").strip()
    b = str(b_val or "").strip()
    if policy == "tmdb":
        return t
    if policy == "bangumi":
        return b
    if policy == "bangumi_first":
        return b or t
    # tmdb_first：优先 TMDB；如开启 prefer_cjk 且 TMDB 为空或无中文时用 Bangumi 补齐
    if t and (not prefer_cjk or _has_cjk(t) or not b):
        return t
    return b or t


def _pick_list(t_val: list, b_val: list, policy: str) -> list:
    if policy == "tmdb":
        return list(t_val)
    if policy == "bangumi":
        return list(b_val)
    if policy == "bangumi_first":
        return list(b_val) if b_val else list(t_val)
    if policy == "merge":
        merged = list(t_val)
        for item in b_val:
            if item and item not in merged:
                merged.append(item)
        return merged
    return list(t_val) if t_val else list(b_val)


def _merge_episode(
    tmdb_ep: dict | None,
    bgm_ep: dict | None,
    ep_policy: str,
) -> dict:
    """合并单集信息；单集剧照（still_url）始终取 TMDB。"""
    t = tmdb_ep or {}
    b = bgm_ep or {}
    return {
        "season": t.get("season", b.get("season")),
        "episode": t.get("episode", b.get("episode")),
        "name": _pick_text(t.get("name"), b.get("name"), ep_policy, prefer_cjk=True),
        "overview": _pick_text(t.get("overview"), b.get("overview"), ep_policy, prefer_cjk=True),
        "air_date": _pick_text(t.get("air_date"), b.get("air_date"), ep_policy, prefer_cjk=False),
        "rating": t.get("rating") or b.get("rating") or 0.0,
        "votes": t.get("votes") or b.get("votes") or 0,
        "runtime": t.get("runtime") or b.get("runtime") or 0,
        "still_url": t.get("still_url") or b.get("still_url") or "",
    }


def merge_metadata(
    tmdb_meta: dict | None,
    bgm_meta: dict | None,
    source_mode: str = "hybrid",
    season_for_bgm: int | None = None,
    field_sources: dict[str, str] | None = None,
) -> dict:
    """按逐项来源配置合并 TMDB 与 Bangumi 元数据（同时兼容旧版 source_mode 参数）。

    Bangumi 单集没有多季概念（默认写在 1:ep），如果传入了 season_for_bgm（如第 2 季），
    会把 Bangumi 的本篇单集映射到该季号上，方便精准补全多季作品的单集标题与简介。
    """
    if tmdb_meta is None and bgm_meta is None:
        return {}
    if tmdb_meta is None:
        # 纯 Bangumi 兜底模式：同样应用 season_for_bgm 单集映射与季海报信息，确保冷门 OVA/SP 能完整重命名与刮削
        b = dict(bgm_meta or {})
        target_season = int(season_for_bgm) if season_for_bgm is not None else 1
        mapped_eps: dict[str, dict] = {}
        for key, ep in (b.get("episodes") or {}).items():
            if not isinstance(ep, dict):
                continue
            s_str, _, e_str = str(key).partition(":")
            try:
                s_num = int(s_str)
                e_num = int(e_str)
            except ValueError:
                continue
            mapped_s = 0 if s_num == 0 else target_season
            mapped_eps[f"{mapped_s}:{e_num}"] = {**ep, "season": mapped_s, "episode": e_num}
        bgm_poster = str(b.get("poster_url") or "").strip()
        raw_seasons = [dict(item) for item in (b.get("seasons") or []) if isinstance(item, dict)]
        if raw_seasons:
            seasons = [
                {
                    **item,
                    "season_number": target_season if int(item.get("season_number") or 1) != 0 else 0,
                    "poster_url": str(item.get("poster_url") or bgm_poster),
                }
                for item in raw_seasons
            ]
        else:
            seasons = [
                {
                    "season_number": target_season,
                    "name": str(b.get("name") or b.get("original_name") or ""),
                    "episode_count": len(mapped_eps),
                    "poster_url": bgm_poster,
                }
            ]
        return {
            **b,
            "tmdb_id": None,
            "seasons": seasons,
            "episodes": mapped_eps,
        }
    if bgm_meta is None:
        return dict(tmdb_meta)

    sources = (
        {
            key: _normalize_field_source(field_sources.get(key), default)
            for key, default in DEFAULT_FIELD_SOURCES.items()
        }
        if field_sources is not None
        else _sources_for_legacy_mode(source_mode)
    )

    t = tmdb_meta
    b = bgm_meta

    # 把 Bangumi 单集索引映射到对应季号
    bgm_eps_mapped: dict[str, dict] = {}
    target_season = int(season_for_bgm) if season_for_bgm is not None else 1
    for key, ep in (b.get("episodes") or {}).items():
        if not isinstance(ep, dict):
            continue
        s_str, _, e_str = str(key).partition(":")
        try:
            s_num = int(s_str)
            e_num = int(e_str)
        except ValueError:
            continue
        mapped_s = 0 if s_num == 0 else target_season
        bgm_eps_mapped[f"{mapped_s}:{e_num}"] = {**ep, "season": mapped_s, "episode": e_num}

    ep_policy = sources["episodes"]
    all_ep_keys = set((t.get("episodes") or {}).keys()) | (
        set(bgm_eps_mapped.keys()) if ep_policy != "tmdb" else set()
    )
    merged_eps = {
        key: _merge_episode((t.get("episodes") or {}).get(key), bgm_eps_mapped.get(key), ep_policy)
        for key in all_ep_keys
    }

    # 季海报来源
    season_poster_policy = sources["season_poster"]
    seasons = [dict(item) for item in (t.get("seasons") or []) if isinstance(item, dict)]
    bgm_poster = str(b.get("poster_url") or "").strip()
    for item in seasons:
        if int(item.get("season_number") or 0) == target_season:
            item["poster_url"] = _pick_text(
                item.get("poster_url"), bgm_poster, season_poster_policy, prefer_cjk=False
            )

    # 类型与标签
    tag_policy = sources["tags"]
    genres = _pick_list(list(t.get("genres") or []), list(b.get("genres") or []), tag_policy)
    tags = _pick_list(list(t.get("tags") or []), list(b.get("tags") or []), tag_policy)

    # 标题与简介
    name = _pick_text(t.get("name"), b.get("name"), sources["title"], prefer_cjk=True)
    overview = _pick_text(t.get("overview"), b.get("overview"), sources["overview"], prefer_cjk=True)

    # 评分与投票数
    rating_policy = sources["rating"]
    t_rating, t_votes = float(t.get("rating") or 0), int(t.get("votes") or 0)
    b_rating, b_votes = float(b.get("rating") or 0), int(b.get("votes") or 0)
    if rating_policy == "tmdb":
        rating, votes = t_rating, t_votes
    elif rating_policy == "bangumi":
        rating, votes = b_rating, b_votes
    elif rating_policy == "bangumi_first":
        rating, votes = (b_rating, b_votes) if b_rating > 0 else (t_rating, t_votes)
    else:
        rating, votes = (t_rating, t_votes) if t_rating > 0 else (b_rating, b_votes)

    # 声优 / 制作人员
    credits_policy = sources["credits"]
    studios = _pick_list(list(t.get("studios") or []), list(b.get("studios") or []), credits_policy)
    actors = _pick_list(list(t.get("actors") or []), list(b.get("actors") or []), credits_policy)
    directors = _pick_list(list(t.get("directors") or []), list(b.get("directors") or []), credits_policy)
    writers = _pick_list(list(t.get("writers") or []), list(b.get("writers") or []), credits_policy)

    # 主海报来源（背景图始终取 TMDB）
    poster_url = _pick_text(t.get("poster_url"), b.get("poster_url"), sources["poster"], prefer_cjk=False)

    return {
        **t,
        "bangumi_id": b.get("bangumi_id"),
        "name": name,
        "original_name": str(t.get("original_name") or b.get("original_name") or "").strip(),
        "year": t.get("year") or b.get("year"),
        "premiered": str(t.get("premiered") or b.get("premiered") or "").strip(),
        "overview": overview,
        "rating": rating,
        "votes": votes,
        "genres": genres,
        "tags": tags,
        "studios": studios,
        "actors": actors,
        "directors": directors,
        "writers": writers,
        "poster_url": poster_url,
        "fanart_url": str(t.get("fanart_url") or "").strip(),
        "seasons": seasons,
        "episodes": merged_eps,
    }


def _add_text(parent: ET.Element, tag: str, value: object) -> ET.Element | None:
    text = str(value if value is not None else "").strip()
    if not text:
        return None
    el = ET.SubElement(parent, tag)
    el.text = text
    return el


def _add_ids(root: ET.Element, meta: dict) -> None:
    tmdb_id = meta.get("tmdb_id")
    bgm_id = meta.get("bangumi_id")
    imdb_id = str(meta.get("imdb_id") or "").strip()
    tvdb_id = str(meta.get("tvdb_id") or "").strip()
    default_set = False
    if tmdb_id:
        _add_text(root, "tmdbid", tmdb_id)
        el = ET.SubElement(root, "uniqueid", {"type": "tmdb", "default": "true"})
        el.text = str(tmdb_id)
        default_set = True
    if bgm_id:
        _add_text(root, "bangumiid", bgm_id)
        attrs = {"type": "bangumi"}
        if not default_set:
            attrs["default"] = "true"
            default_set = True
        el = ET.SubElement(root, "uniqueid", attrs)
        el.text = str(bgm_id)
    if imdb_id:
        _add_text(root, "imdbid", imdb_id)
        el = ET.SubElement(root, "uniqueid", {"type": "imdb"})
        el.text = imdb_id
    if tvdb_id:
        _add_text(root, "tvdbid", tvdb_id)
        el = ET.SubElement(root, "uniqueid", {"type": "tvdb"})
        el.text = tvdb_id


def _add_ratings(root: ET.Element, meta: dict) -> None:
    rating = float(meta.get("rating") or 0)
    votes = int(meta.get("votes") or 0)
    if rating <= 0:
        return
    _add_text(root, "rating", f"{rating:.1f}")
    if votes > 0:
        _add_text(root, "votes", votes)
    ratings = ET.SubElement(root, "ratings")
    source_name = "bangumi" if meta.get("source") == "bangumi" and not meta.get("tmdb_id") else "themoviedb"
    item = ET.SubElement(ratings, "rating", {"name": source_name, "max": "10", "default": "true"})
    _add_text(item, "value", f"{rating:.1f}")
    if votes > 0:
        _add_text(item, "votes", votes)


def _add_people(root: ET.Element, meta: dict) -> None:
    for director in meta.get("directors") or []:
        _add_text(root, "director", director)
    for writer in meta.get("writers") or []:
        _add_text(root, "credits", writer)
    for actor in (meta.get("actors") or [])[:20]:
        if not isinstance(actor, dict) or not actor.get("name"):
            continue
        el = ET.SubElement(root, "actor")
        _add_text(el, "name", actor.get("name"))
        _add_text(el, "role", actor.get("role"))
        _add_text(el, "thumb", actor.get("thumb"))


def _serialize_xml(root: ET.Element) -> str:
    ET.indent(root, space="  ")
    body = ET.tostring(root, encoding="unicode", xml_declaration=False)
    return '<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n' + body + "\n"


def render_tvshow_nfo(meta: dict) -> str:
    root = ET.Element("tvshow")
    _add_text(root, "title", meta.get("name") or meta.get("original_name"))
    _add_text(root, "originaltitle", meta.get("original_name"))
    _add_text(root, "plot", meta.get("overview"))
    _add_text(root, "tagline", meta.get("tagline"))
    _add_text(root, "year", meta.get("year"))
    _add_text(root, "premiered", meta.get("premiered"))
    _add_text(root, "status", meta.get("status"))
    _add_ratings(root, meta)
    _add_ids(root, meta)
    for genre in meta.get("genres") or []:
        _add_text(root, "genre", genre)
    for tag in meta.get("tags") or []:
        _add_text(root, "tag", tag)
    for studio in meta.get("studios") or []:
        _add_text(root, "studio", studio)
    _add_people(root, meta)
    return _serialize_xml(root)


def render_movie_nfo(meta: dict) -> str:
    root = ET.Element("movie")
    _add_text(root, "title", meta.get("name") or meta.get("original_name"))
    _add_text(root, "originaltitle", meta.get("original_name"))
    _add_text(root, "plot", meta.get("overview"))
    _add_text(root, "tagline", meta.get("tagline"))
    _add_text(root, "year", meta.get("year"))
    _add_text(root, "premiered", meta.get("premiered") or meta.get("release_date"))
    if int(meta.get("runtime") or 0) > 0:
        _add_text(root, "runtime", int(meta["runtime"]))
    _add_ratings(root, meta)
    _add_ids(root, meta)
    for genre in meta.get("genres") or []:
        _add_text(root, "genre", genre)
    for tag in meta.get("tags") or []:
        _add_text(root, "tag", tag)
    for studio in meta.get("studios") or []:
        _add_text(root, "studio", studio)
    _add_people(root, meta)
    return _serialize_xml(root)


def render_episode_nfo(
    meta: dict,
    season: int,
    episode: int,
    ep_meta: dict | None = None,
    fallback_title: str = "",
) -> str:
    ep = ep_meta or {}
    root = ET.Element("episodedetails")
    ep_title = str(ep.get("name") or fallback_title or f"第 {episode} 集").strip()
    _add_text(root, "title", ep_title)
    _add_text(root, "showtitle", meta.get("name") or meta.get("original_name"))
    _add_text(root, "season", season)
    _add_text(root, "episode", episode)
    _add_text(root, "aired", ep.get("air_date"))
    _add_text(root, "plot", ep.get("overview"))
    if int(ep.get("runtime") or 0) > 0:
        _add_text(root, "runtime", int(ep["runtime"]))
    if float(ep.get("rating") or 0) > 0:
        _add_text(root, "rating", f"{float(ep['rating']):.1f}")
    if meta.get("tmdb_id"):
        el = ET.SubElement(root, "uniqueid", {"type": "tmdb", "default": "true"})
        el.text = f"{meta['tmdb_id']}:S{season:02d}E{episode:02d}"
    elif meta.get("bangumi_id"):
        el = ET.SubElement(root, "uniqueid", {"type": "bangumi", "default": "true"})
        el.text = f"{meta['bangumi_id']}:S{season:02d}E{episode:02d}"
    return _serialize_xml(root)


def infer_show_root(
    video_path: Path,
    group_target: Path,
    media_type: str,
    settings: dict[str, Any] | None = None,
) -> Path:
    """从落盘后的视频路径反推出作品根目录（跳过 Season xx / Specials / 自定义季目录）。"""
    parent = video_path.parent
    if media_type == "movie":
        return parent
    specials_dir = str((settings or {}).get("naming.specials_dir") or "Season 00")
    if (
        parent != group_target
        and (
            parent.name.lower() in SPECIAL_SEASON_FOLDER_NAMES
            or bool(_SEASON_DIR_RE.match(parent.name.strip()))
            or is_season_folder_name(parent.name, specials_dir, settings)
        )
        and is_within(parent.parent, group_target)
        and parent.parent != group_target
    ):
        return parent.parent
    return parent


def _write_text_if_needed(
    path: Path,
    content: str,
    overwrite: bool,
    boundary: Path | None,
    write_concurrency: int = 1,
    write_delay_ms: int = 0,
) -> tuple[str, str]:
    if boundary is not None and not is_within(path, boundary):
        return "failed", f"刮削写入越界：{path}"
    if path.exists() and not overwrite:
        return "skipped", ""
    try:
        with _SCRAPE_WRITE_GATE.slot(write_concurrency):
            if path.exists() and not overwrite:
                return "skipped", ""
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            if write_delay_ms > 0:
                sleep_jitter_ms(write_delay_ms)
        return "written", ""
    except OSError as exc:
        return "failed", f"写入 {path.name} 失败：{exc}"


def _download_image_if_needed(
    path: Path,
    url: str,
    overwrite: bool,
    boundary: Path | None,
    downloader: Callable[[str], bytes],
    write_concurrency: int = 1,
    write_delay_ms: int = 0,
) -> tuple[str, str]:
    if not url:
        return "skipped", ""
    if boundary is not None and not is_within(path, boundary):
        return "failed", f"刮削图片越界：{path}"
    if path.exists() and not overwrite:
        return "skipped", ""
    try:
        data = downloader(url)
        with _SCRAPE_WRITE_GATE.slot(write_concurrency):
            if path.exists() and not overwrite:
                return "skipped", ""
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            if write_delay_ms > 0:
                sleep_jitter_ms(write_delay_ms)
        return "written", ""
    except (MetadataError, OSError) as exc:
        return "failed", f"下载 {path.name} 失败：{exc}"


def scrape_work(
    show_root: Path,
    meta: dict,
    video_entries: list[dict],
    settings: dict[str, Any],
    boundary: Path | None = None,
    downloader: Callable[[str], bytes] = download_binary,
    step_callback: Callable[[str, str, str], None] | None = None,
) -> dict[str, Any]:
    """为单个作品目录写出 NFO 与图片，返回统计与实际写出的文件列表。"""
    write_nfo = bool(settings.get("scraper.write_nfo", True))
    dl_poster = bool(settings.get("scraper.download_poster", True))
    dl_fanart = bool(settings.get("scraper.download_fanart", True))
    dl_season_poster = bool(settings.get("scraper.download_season_poster", True))
    dl_ep_thumb = bool(settings.get("scraper.download_episode_thumb", True))
    overwrite = bool(settings.get("scraper.overwrite_existing", False))
    throttled = should_throttle_paths(settings, show_root)
    explicit_write_delay = configured_write_delay_ms(settings)
    per_write_delay = (
        (explicit_write_delay if explicit_write_delay > 0 else configured_item_delay_ms(settings))
        if throttled
        else 0
    )
    write_concurrency = configured_write_concurrency(settings) if throttled else 8
    media_type = str(meta.get("media_type") or "tv")

    stats = {
        "nfo_written": 0,
        "images_downloaded": 0,
        "skipped": 0,
        "failed": 0,
        "files_written": [],
        "errors": [],
    }

    def record(kind: str, path: Path, status: str, err: str) -> None:
        if status == "written":
            stats["files_written"].append(str(path))
            if kind == "nfo":
                stats["nfo_written"] += 1
            else:
                stats["images_downloaded"] += 1
        elif status == "skipped":
            stats["skipped"] += 1
        else:
            stats["failed"] += 1
            if err:
                stats["errors"].append(err)
        if step_callback is not None:
            try:
                step_callback(kind, path.name, status)
            except Exception:
                pass

    if dl_poster and meta.get("poster_url"):
        p = show_root / "poster.jpg"
        st, err = _download_image_if_needed(
            p, str(meta["poster_url"]), overwrite, boundary, downloader, write_concurrency, per_write_delay
        )
        record("image", p, st, err)

    if dl_fanart and meta.get("fanart_url"):
        p = show_root / "fanart.jpg"
        st, err = _download_image_if_needed(
            p, str(meta["fanart_url"]), overwrite, boundary, downloader, write_concurrency, per_write_delay
        )
        record("image", p, st, err)

    if media_type == "movie":
        nfo_xml = render_movie_nfo(meta)
        if write_nfo:
            # 写 <视频名>.nfo（Jellyfin/Emby 最稳）；若目录里只有一个电影视频也兼容 movie.nfo
            for entry in video_entries:
                vpath = Path(str(entry["target_path"]))
                nfo_path = vpath.with_suffix(".nfo")
                st, err = _write_text_if_needed(
                    nfo_path, nfo_xml, overwrite, boundary, write_concurrency, per_write_delay
                )
                record("nfo", nfo_path, st, err)
            if not video_entries:
                nfo_path = show_root / "movie.nfo"
                st, err = _write_text_if_needed(
                    nfo_path, nfo_xml, overwrite, boundary, write_concurrency, per_write_delay
                )
                record("nfo", nfo_path, st, err)
        return stats

    # TV 剧集：tvshow.nfo + 季海报 + 每集 .nfo + 单集剧照
    if write_nfo:
        tv_nfo = show_root / "tvshow.nfo"
        st, err = _write_text_if_needed(
            tv_nfo, render_tvshow_nfo(meta), overwrite, boundary, write_concurrency, per_write_delay
        )
        record("nfo", tv_nfo, st, err)

    season_posters: dict[int, str] = {}
    for item in meta.get("seasons") or []:
        if isinstance(item, dict) and item.get("poster_url"):
            season_posters[int(item.get("season_number") or 0)] = str(item["poster_url"])

    seen_seasons: set[int] = set()
    episodes_map = meta.get("episodes") if isinstance(meta.get("episodes"), dict) else {}

    for entry in video_entries:
        vpath = Path(str(entry["target_path"]))
        kind = str(entry.get("kind") or "episode")
        season_int = _to_int(entry.get("season"))
        if season_int is None:
            season_int = 0 if kind == "special" else 1
        seen_seasons.add(season_int)

        ep_int = _to_int(entry.get("episode"))
        if ep_int is None:
            continue
        ep_meta = episodes_map.get(f"{season_int}:{ep_int}")
        if write_nfo:
            nfo_path = vpath.with_suffix(".nfo")
            fallback = str(entry.get("ep_title") or "")
            xml = render_episode_nfo(meta, season_int, ep_int, ep_meta, fallback)
            st, err = _write_text_if_needed(
                nfo_path, xml, overwrite, boundary, write_concurrency, per_write_delay
            )
            record("nfo", nfo_path, st, err)
        if dl_ep_thumb and isinstance(ep_meta, dict) and ep_meta.get("still_url"):
            thumb_path = vpath.with_name(f"{vpath.stem}-thumb.jpg")
            st, err = _download_image_if_needed(
                thumb_path,
                str(ep_meta["still_url"]),
                overwrite,
                boundary,
                downloader,
                write_concurrency,
                per_write_delay,
            )
            record("image", thumb_path, st, err)

    if dl_season_poster:
        for season_int in sorted(seen_seasons):
            url = season_posters.get(season_int)
            if not url:
                continue
            fname = (
                "season-specials-poster.jpg"
                if season_int == 0
                else f"season{season_int:02d}-poster.jpg"
            )
            p = show_root / fname
            st, err = _download_image_if_needed(
                p, url, overwrite, boundary, downloader, write_concurrency, per_write_delay
            )
            record("image", p, st, err)

    return stats


def fetch_merged_metadata(
    tmdb_id: int | None,
    bangumi_id: int | None,
    media_type: str,
    seasons: list[int],
    settings: dict[str, Any],
    season_for_bgm: int | None = None,
) -> dict:
    """按逐项来源配置拉取并合并 TMDB / Bangumi 完整元数据；支持只传其中任意一个 ID。"""
    api_key = str(settings.get("providers.tmdb_api_key") or "").strip()
    language = str(settings.get("providers.tmdb_lang") or "zh-CN").strip() or "zh-CN"
    bgm_token = str(settings.get("providers.bangumi_token") or "").strip()
    sources = field_sources_from_settings(settings)
    wants_bangumi = any(policy != "tmdb" for policy in sources.values())
    wants_tmdb = any(policy != "bangumi" for policy in sources.values()) or bool(
        settings.get("scraper.download_fanart", True)
        or settings.get("scraper.download_episode_thumb", True)
    )

    bgm_meta: dict | None = None
    if bangumi_id:
        bgm_meta = fetch_bangumi_subject(int(bangumi_id), bgm_token)
        if not media_type:
            media_type = str(bgm_meta.get("media_type") or "tv")

    explicit_tmdb = bool(tmdb_id)
    resolved_tmdb_id = int(tmdb_id) if tmdb_id else None
    resolved_media_type = media_type or "tv"

    # 只传了 Bangumi ID 时，如果需要 TMDB 字段或图片且配置了 API Key，尝试自动映射 TMDB（未命中或异常均安全回退纯 Bangumi）
    if not resolved_tmdb_id and bgm_meta is not None and api_key and wants_tmdb:
        try:
            mapped = resolve_tmdb_from_bangumi(bgm_meta, api_key, language)
        except MetadataError:
            mapped = None
        if mapped is not None:
            resolved_tmdb_id = int(mapped["id"])
            resolved_media_type = str(mapped.get("media_type") or resolved_media_type)

    tmdb_meta: dict | None = None
    if resolved_tmdb_id and api_key:
        try:
            if resolved_media_type == "movie":
                tmdb_meta = fetch_movie_full(resolved_tmdb_id, api_key, language)
            else:
                tmdb_meta = fetch_tv_full(resolved_tmdb_id, api_key, language, seasons or [1])
            tmdb_meta = resolve_display_name(
                tmdb_meta, api_key, name_language_order(settings), language
            )
        except MetadataError:
            # 纯 bangumi_id 模式自动反查到的 TMDB 详情拉取失败时，降级为纯 Bangumi 元数据，不让整次入库 400 失败
            if explicit_tmdb or bgm_meta is None:
                raise
            tmdb_meta = None
            resolved_tmdb_id = None

    # 只匹配了 TMDB 时，如果用户有任意字段选了 Bangumi，尝试自动反查 Bangumi 补齐（查不到静默回退）
    if bgm_meta is None and tmdb_meta is not None and wants_bangumi:
        auto_bgm_id = resolve_bangumi_from_tmdb(tmdb_meta, bgm_token)
        if auto_bgm_id:
            try:
                bgm_meta = fetch_bangumi_subject(auto_bgm_id, bgm_token)
            except MetadataError:
                bgm_meta = None

    if tmdb_meta is None and bgm_meta is None:
        if resolved_tmdb_id and not api_key:
            raise MetadataError("请先在设置页填写 TMDB API Key")
        raise MetadataError("缺少可用的 TMDB ID 或 Bangumi ID，无法刮削")

    return merge_metadata(
        tmdb_meta,
        bgm_meta,
        season_for_bgm=season_for_bgm,
        field_sources=sources,
    )


def _estimate_work_steps(bucket: dict, settings: dict[str, Any]) -> int:
    """预估单个作品的刮削步骤数（拉元数据 + NFO + 海报/背景图/季海报/剧照），供进度条计算百分比。"""
    write_nfo = bool(settings.get("scraper.write_nfo", True))
    dl_poster = bool(settings.get("scraper.download_poster", True))
    dl_fanart = bool(settings.get("scraper.download_fanart", True))
    dl_season_poster = bool(settings.get("scraper.download_season_poster", True))
    dl_ep_thumb = bool(settings.get("scraper.download_episode_thumb", True))
    entries = bucket.get("entries") or []
    steps = 1  # 拉取元数据
    if dl_poster:
        steps += 1
    if dl_fanart:
        steps += 1
    if bucket.get("media_type") == "movie":
        if write_nfo:
            steps += max(1, len(entries))
        return steps
    if write_nfo:
        steps += 1  # tvshow.nfo
    ep_entries = [e for e in entries if _to_int(e.get("episode")) is not None]
    if write_nfo:
        steps += len(ep_entries)
    if dl_ep_thumb:
        steps += len(ep_entries)
    if dl_season_poster:
        steps += len(bucket.get("seasons") or set())
    return max(steps, 1)


def scrape_operation(
    operation: dict,
    scan: dict | None,
    settings: dict[str, Any],
    media_root: Path,
    downloader: Callable[[str], bytes] | None = None,
    meta_fetcher: Callable[..., dict] | None = None,
    progress_callback: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """对一次已完成的执行记录里已落盘的视频条目进行本地刮削。"""
    fetcher = meta_fetcher or fetch_merged_metadata
    dl = downloader or download_binary
    files_by_id = {
        str(row.get("id") or ""): row
        for row in ((scan or {}).get("files") or [])
        if isinstance(row, dict)
    }
    group_targets = {
        str(g.get("id") or ""): Path(str(g.get("target") or g.get("source") or media_root))
        for g in ((operation.get("summary") or {}).get("groups") or [])
        if isinstance(g, dict)
    }

    season_state = (scan or {}).get("season_state")
    season_state = season_state if isinstance(season_state, dict) else {}

    # 按 (show_root, media_type, tmdb_id, bangumi_id) 聚合本次执行落盘的视频文件
    buckets: dict[tuple, dict] = {}
    for item in operation.get("items") or []:
        if item.get("status") != "done":
            continue
        if item.get("category") != "video":
            continue
        target_text = str(item.get("target_path") or "")
        if not target_text:
            continue
        target_path = Path(target_text)
        if not target_path.is_file():
            continue
        row = files_by_id.get(str(item.get("file_id") or "")) or {}
        match = row.get("match") if isinstance(row.get("match"), dict) else {}
        fields = row.get("fields") if isinstance(row.get("fields"), dict) else {}
        tmdb_id = _to_int(match.get("tmdb_id") or fields.get("tmdb_id"))
        bgm_id = _to_int(match.get("bangumi_id") or fields.get("bangumi_id"))
        if not tmdb_id and not bgm_id:
            continue
        kind = str(row.get("kind") or "episode")
        media_type = str(
            match.get("media_type")
            or fields.get("media_type")
            or ("movie" if kind == "movie" else "tv")
        )
        gid = str(item.get("group_id") or "")
        boundary = group_targets.get(gid, media_root)
        show_root = infer_show_root(target_path, boundary, media_type, settings)
        key = (str(show_root), media_type, tmdb_id or 0, bgm_id or 0)
        bucket = buckets.setdefault(
            key,
            {
                "show_root": show_root,
                "boundary": boundary,
                "media_type": media_type,
                "tmdb_id": tmdb_id,
                "bangumi_id": bgm_id,
                "seasons": set(),
                "entries": [],
            },
        )
        override_season = _season_override_for(row, season_state) if kind == "episode" else None
        season_val = (
            override_season
            if isinstance(override_season, int)
            else _to_int(fields.get("season"))
        )
        if season_val is None:
            season_val = _to_int(row.get("season"))
        if season_val is None:
            season_val = 0 if kind == "special" else 1
        ep_val = _to_int(fields.get("episode"))
        if ep_val is None:
            ep_val = _to_int(row.get("episode"))
        if ep_val is None and kind == "special":
            ep_val = _to_int(fields.get("special_no")) or _to_int(row.get("special_no"))
        bucket["seasons"].add(season_val)
        bucket["entries"].append(
            {
                "target_path": str(target_path),
                "season": season_val,
                "episode": ep_val,
                "kind": kind,
                "ep_title": str(fields.get("ep_title") or ""),
            }
        )

    total = {
        "works_scraped": 0,
        "nfo_written": 0,
        "images_downloaded": 0,
        "skipped": 0,
        "failed": 0,
        "files_written": [],
        "errors": [],
    }
    if not buckets:
        if progress_callback is not None:
            progress_callback(
                {
                    "status": "skipped",
                    "total_works": 0,
                    "done_works": 0,
                    "total_steps": 0,
                    "done_steps": 0,
                    "nfo_written": 0,
                    "images_downloaded": 0,
                    "skipped": 0,
                    "failed": 0,
                    "current_work": "",
                    "current_item": "没有已匹配作品需要刮削",
                }
            )
        return total

    bucket_list = list(buckets.values())
    work_estimates = [_estimate_work_steps(b, settings) for b in bucket_list]
    total_works = len(bucket_list)
    total_steps = sum(work_estimates)
    done_works = 0
    done_steps = 0
    live_nfo = 0
    live_img = 0
    live_skip = 0
    live_fail = 0
    last_emit = 0.0

    def emit(status: str, current_work: str, current_item: str, force: bool = False) -> None:
        nonlocal last_emit
        if progress_callback is None:
            return
        now = time.monotonic()
        if not force and (now - last_emit) < 0.25:
            return
        last_emit = now
        try:
            progress_callback(
                {
                    "status": status,
                    "total_works": total_works,
                    "done_works": done_works,
                    "total_steps": total_steps,
                    "done_steps": min(done_steps, total_steps),
                    "nfo_written": live_nfo,
                    "images_downloaded": live_img,
                    "skipped": live_skip,
                    "failed": live_fail,
                    "current_work": current_work,
                    "current_item": current_item,
                }
            )
        except Exception:
            pass

    emit("running", bucket_list[0]["show_root"].name, "开始刮削…", force=True)

    for bucket, est_steps in zip(bucket_list, work_estimates):
        work_name = bucket["show_root"].name
        work_start_steps = done_steps
        seasons = sorted(bucket["seasons"])
        non_zero = [s for s in seasons if s > 0]
        season_for_bgm = non_zero[0] if len(non_zero) == 1 else (seasons[0] if seasons else 1)
        emit("running", work_name, f"拉取元数据：{work_name}", force=True)
        try:
            meta = fetcher(
                tmdb_id=bucket["tmdb_id"],
                bangumi_id=bucket["bangumi_id"],
                media_type=bucket["media_type"],
                seasons=seasons,
                settings=settings,
                season_for_bgm=season_for_bgm,
            )
            done_steps += 1
            emit("running", work_name, f"元数据已获取，写入 NFO 与图片…")

            def on_step(kind: str, filename: str, st: str) -> None:
                nonlocal done_steps, live_nfo, live_img, live_skip, live_fail
                done_steps = min(work_start_steps + est_steps, done_steps + 1)
                if st == "written":
                    if kind == "nfo":
                        live_nfo += 1
                    else:
                        live_img += 1
                elif st == "skipped":
                    live_skip += 1
                else:
                    live_fail += 1
                emit("running", work_name, filename)

            res = scrape_work(
                show_root=bucket["show_root"],
                meta=meta,
                video_entries=bucket["entries"],
                settings=settings,
                boundary=bucket["boundary"],
                downloader=dl,
                step_callback=on_step,
            )
            total["works_scraped"] += 1
            total["nfo_written"] += res["nfo_written"]
            total["images_downloaded"] += res["images_downloaded"]
            total["skipped"] += res["skipped"]
            total["failed"] += res["failed"]
            total["files_written"].extend(res["files_written"])
            total["errors"].extend(res["errors"])
        except (MetadataError, OSError) as exc:
            total["failed"] += 1
            live_fail += 1
            total["errors"].append(f"{work_name} 刮削失败：{exc}")
        done_works += 1
        # 本作品结束后对齐预估步数，避免某些图片缺失 URL 导致进度条停在 95%
        done_steps = max(done_steps, work_start_steps + est_steps)
        emit("running", work_name, f"已完成：{work_name}", force=True)

    final_status = (
        "failed"
        if total["works_scraped"] == 0 and total["failed"] > 0
        else "done"
    )
    emit(final_status, "", "", force=True)
    return total


def cleanup_scraped_files(files: list[str], groups: list[dict], media_root: Path) -> list[str]:
    """撤销执行时，顺手清理本次执行自动生成的 NFO 和图片文件（绝不删视频或越界文件）。"""
    allowed_ext = {".nfo", ".jpg", ".jpeg", ".png", ".webp"}
    boundaries = [
        Path(str(g.get("target") or g.get("source") or media_root))
        for g in groups
        if isinstance(g, dict)
    ] or [media_root]
    removed: list[str] = []
    for text in files:
        path = Path(str(text or ""))
        if path.suffix.lower() not in allowed_ext or not path.is_file():
            continue
        if not any(is_within(path, root) for root in boundaries):
            continue
        try:
            path.unlink()
            removed.append(str(path))
        except OSError:
            continue
    return removed
