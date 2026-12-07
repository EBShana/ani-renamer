"""元数据查询：TMDB（主）与 Bangumi（辅助找作品名）。

只用标准库 urllib，避免为一次 HTTP 查询引入额外依赖。
所有函数都是同步的，FastAPI 会把同步路由放进线程池执行。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from ..config import load_settings

TMDB_BASE = "https://api.themoviedb.org/3"
TMDB_IMAGE = "https://image.tmdb.org/t/p/w342"
TMDB_IMAGE_POSTER = "https://image.tmdb.org/t/p/w780"
TMDB_IMAGE_BACKDROP = "https://image.tmdb.org/t/p/w1280"
TMDB_IMAGE_STILL = "https://image.tmdb.org/t/p/w780"
BG_BASE = "https://api.bgm.tv"
TIMEOUT = 15
USER_AGENT = "AnimeRenamer/0.1 (self-hosted media tool)"


class MetadataError(Exception):
    """可以直接显示给用户的中文错误。"""


def _normalize_proxy(value: str) -> str:
    text = (value or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = f"http://{text}"
    scheme = urllib.parse.urlsplit(text).scheme.lower()
    if scheme not in ("http", "https"):
        raise MetadataError("代理地址只支持 http:// 或 https:// 开头的 HTTP 代理")
    return text


def _redact(text: str, proxy_url: str = "", api_key: str = "") -> str:
    """把密钥和代理密码从错误信息里抹掉，避免出现在界面 / 日志。"""
    value = str(text or "")
    if api_key:
        value = value.replace(api_key, "***")
    if proxy_url:
        parts = urllib.parse.urlsplit(proxy_url)
        if parts.username:
            value = value.replace(parts.username, "***")
        if parts.password:
            value = value.replace(parts.password, "***")
    return value


def _build_opener(proxy_url: str) -> urllib.request.OpenerDirector:
    proxy = _normalize_proxy(proxy_url)
    if proxy:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
    # 留空表示“直连”，显式忽略系统环境变量里的代理
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _current_proxy() -> str:
    try:
        return str(load_settings().get("providers.proxy_url") or "")
    except Exception:
        return ""


def _get_json(url: str, params: dict[str, str] | None = None, headers: dict[str, str] | None = None) -> dict:
    query = f"?{urllib.parse.urlencode(params)}" if params else ""
    request = urllib.request.Request(
        f"{url}{query}",
        headers={"Accept": "application/json", "User-Agent": USER_AGENT, **(headers or {})},
    )
    proxy = _current_proxy()
    api_key = str((params or {}).get("api_key") or "")
    try:
        opener = _build_opener(proxy)
        with opener.open(request, timeout=TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8"))
    except MetadataError:
        raise
    except urllib.error.HTTPError as exc:
        if exc.code == 407:
            raise MetadataError("代理需要认证或认证失败，请检查代理地址里的用户名和密码") from exc
        if exc.code in (502, 503, 504):
            raise MetadataError(f"代理或元数据源暂时不可用（HTTP {exc.code}），请稍后重试") from exc
        if exc.code in (401, 403):
            raise MetadataError("TMDB API Key 无效或权限不足，请到设置页检查") from exc
        if exc.code == 404:
            raise MetadataError("元数据源没有找到这条记录") from exc
        if exc.code == 429:
            raise MetadataError("请求过于频繁，请稍后再试") from exc
        raise MetadataError(f"元数据源返回错误（HTTP {exc.code}）") from exc
    except urllib.error.URLError as exc:
        reason = _redact(str(exc.reason), proxy, api_key)
        raise MetadataError(f"无法连接元数据源，请检查网络或代理设置（{reason}）") from exc
    except TimeoutError as exc:
        raise MetadataError("元数据源响应超时，请稍后重试") from exc
    except (ValueError, OSError) as exc:
        raise MetadataError(f"读取元数据失败：{_redact(str(exc), proxy, api_key)}") from exc


def _network_hint(reason: str) -> str:
    text = (reason or "").lower()
    if (
        "connection refused" in text
        or "errno 111" in text
        or "10061" in text
        or "积极拒绝" in text
        or "拒绝" in text
    ):
        return "连接被拒绝：代理软件没有启动，或者端口填错了"
    if "timed out" in text or "timeout" in text or "超时" in text:
        return "连接超时：检查代理地址、网络是否可用，或防火墙是否拦截"
    if (
        "name or service not known" in text
        or "nodename nor servname" in text
        or "找不到主机" in text
        or "未知的名称" in text
    ):
        return "找不到地址：检查代理地址拼写；容器里访问宿主机请用 host.docker.internal"
    if "certificate" in text or "ssl" in text or "证书" in text:
        return "证书校验失败：代理不支持 HTTPS，或证书有问题"
    if "proxy" in text or "代理" in text:
        return "代理连接失败：检查代理地址和端口"
    return reason or "未知网络错误"


def test_connectivity(proxy_url: str = "", api_key: str = "") -> dict:
    """测试 TMDB 连通性；返回可以直接显示给用户的中文结果。"""
    proxy = proxy_url
    key = (api_key or "").strip()
    params = _tmdb_params(key)
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT, **_tmdb_auth(key)}
    query = f"?{urllib.parse.urlencode(params)}" if params else ""
    request = urllib.request.Request(f"{TMDB_BASE}/configuration{query}", headers=headers)
    try:
        opener = _build_opener(proxy)
        with opener.open(request, timeout=TIMEOUT) as response:
            status = int(getattr(response, "status", 200))
            if status == 200:
                message = "连得通，TMDB API Key 有效" if key else "连得通（还没填 TMDB API Key）"
                return {"ok": True, "message": message, "detail": "", "proxy": bool(proxy)}
    except MetadataError as exc:
        return {"ok": False, "message": "连不通", "detail": str(exc), "proxy": bool(proxy)}
    except urllib.error.HTTPError as exc:
        if exc.code == 407:
            return {
                "ok": False,
                "message": "连不通",
                "detail": "代理需要认证或认证失败，请检查代理地址里的用户名和密码",
                "proxy": bool(proxy),
            }
        if exc.code in (502, 503, 504):
            return {
                "ok": False,
                "message": "连不通",
                "detail": f"代理或 TMDB 暂时不可用（HTTP {exc.code}），请稍后重试",
                "proxy": bool(proxy),
            }
        if exc.code == 401:
            message = "连得通，但 TMDB API Key 无效" if key else "连得通，但还没填 TMDB API Key"
            return {"ok": True, "message": message, "detail": "", "proxy": bool(proxy)}
        if exc.code == 429:
            return {"ok": True, "message": "连得通，但请求太频繁被限流", "detail": "", "proxy": bool(proxy)}
        return {
            "ok": True,
            "message": f"连得通，但 TMDB 返回错误（HTTP {exc.code}）",
            "detail": "",
            "proxy": bool(proxy),
        }
    except urllib.error.URLError as exc:
        reason = _redact(str(exc.reason), proxy, key)
        return {
            "ok": False,
            "message": "连不通",
            "detail": _network_hint(reason),
            "proxy": bool(proxy),
        }
    except TimeoutError:
        return {
            "ok": False,
            "message": "连不通",
            "detail": "连接超时：检查代理地址、网络是否可用，或防火墙是否拦截",
            "proxy": bool(proxy),
        }
    except (ValueError, OSError) as exc:
        return {
            "ok": False,
            "message": "连不通",
            "detail": _redact(str(exc), proxy, key),
            "proxy": bool(proxy),
        }
    return {"ok": False, "message": "连不通", "detail": "未知错误", "proxy": bool(proxy)}


def _year_of(text: str | None) -> int | None:
    if not text or not text[:4].isdigit():
        return None
    return int(text[:4])


def _poster(path: str | None) -> str:
    return f"{TMDB_IMAGE}{path}" if path else ""


def _image_url(base: str, path: str | None) -> str:
    text = str(path or "").strip()
    if not text:
        return ""
    if text.startswith("http://") or text.startswith("https://"):
        return text
    return f"{base}{text}"


def download_binary(url: str, timeout: int = 20) -> bytes:
    """复用代理设置下载图片等二进制内容，失败时抛出中文 MetadataError。"""
    target = str(url or "").strip()
    if not target:
        raise MetadataError("图片地址为空")
    request = urllib.request.Request(
        target,
        headers={"User-Agent": USER_AGENT, "Accept": "image/*,*/*;q=0.8"},
    )
    proxy = _current_proxy()
    try:
        opener = _build_opener(proxy)
        with opener.open(request, timeout=timeout) as response:
            data = response.read()
            if not data:
                raise MetadataError("下载到的图片内容为空")
            return data
    except MetadataError:
        raise
    except urllib.error.HTTPError as exc:
        raise MetadataError(f"下载图片失败（HTTP {exc.code}）") from exc
    except urllib.error.URLError as exc:
        raise MetadataError(f"下载图片网络失败：{_redact(str(exc.reason), proxy)}") from exc
    except TimeoutError as exc:
        raise MetadataError("下载图片超时") from exc
    except OSError as exc:
        raise MetadataError(f"下载图片失败：{_redact(str(exc), proxy)}") from exc


def _short(text: str | None, length: int = 140) -> str:
    value = (text or "").strip().replace("\n", " ")
    return value[:length] + "…" if len(value) > length else value


def _tmdb_auth(api_key: str) -> dict[str, str]:
    """支持 v3 key（参数）与 v4 token（Bearer）两种填写方式。"""
    if api_key.startswith("eyJ"):
        return {"Authorization": f"Bearer {api_key}"}
    return {}


def _tmdb_params(api_key: str) -> dict[str, str]:
    if api_key.startswith("eyJ"):
        return {}
    return {"api_key": api_key}


def search_tmdb(query: str, api_key: str, language: str = "zh-CN") -> list[dict]:
    """同时搜索剧集与电影，按热度排序返回候选。"""
    text = query.strip()
    if not text:
        raise MetadataError("搜索关键词为空")
    if not api_key:
        raise MetadataError("请先在设置页填写 TMDB API Key")

    headers = _tmdb_auth(api_key)
    common = {"query": text, "language": language, "include_adult": "false", **_tmdb_params(api_key)}
    results: list[dict] = []

    for media_type, path in (("tv", "/search/tv"), ("movie", "/search/movie")):
        data = _get_json(f"{TMDB_BASE}{path}", common, headers)
        for item in data.get("results", [])[:10]:
            if item.get("id") is None:
                continue
            if media_type == "tv":
                name = item.get("name") or item.get("original_name") or ""
                original = item.get("original_name") or ""
            else:
                name = item.get("title") or item.get("original_title") or ""
                original = item.get("original_title") or ""
            results.append(
                {
                    "source": "tmdb",
                    "media_type": media_type,
                    "id": int(item["id"]),
                    "name": name,
                    "original_name": original,
                    "year": _year_of(item.get("first_air_date") or item.get("release_date")),
                    "overview": _short(item.get("overview")),
                    "poster": _poster(item.get("poster_path")),
                    "popularity": float(item.get("popularity") or 0),
                }
            )

    results.sort(key=lambda item: item["popularity"], reverse=True)
    return results[:14]


def search_bangumi(query: str, token: str = "") -> list[dict]:
    """Bangumi 旧版搜索接口（免 key），用于找到更准确的中/日文标题。"""
    text = query.strip()
    if not text:
        raise MetadataError("搜索关键词为空")
    url = f"{BG_BASE}/search/subject/{urllib.parse.quote(text)}"
    params = {"type": "2", "responseGroup": "small", "max_results": "10"}
    headers = {"User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = _get_json(url, params, headers)
    results = []
    for item in data.get("list", [])[:10]:
        images = item.get("images") or {}
        results.append(
            {
                "source": "bangumi",
                "media_type": "tv",
                "id": int(item.get("id") or 0),
                "name": item.get("name_cn") or item.get("name") or "",
                "original_name": item.get("name") or "",
                "year": _year_of(item.get("air_date")),
                "overview": _short(item.get("summary")),
                "poster": images.get("large") or images.get("common") or "",
                "popularity": float(item.get("rank") or 0),
            }
        )
    return results


def fetch_tv(tv_id: int, api_key: str, language: str, seasons: list[int]) -> dict:
    """取剧集主信息 + 指定季的单集标题。"""
    if not api_key:
        raise MetadataError("请先在设置页填写 TMDB API Key")
    headers = _tmdb_auth(api_key)
    params = {"language": language, **_tmdb_params(api_key)}
    detail = _get_json(f"{TMDB_BASE}/tv/{tv_id}", params, headers)

    episodes: dict[str, dict] = {}
    season_numbers = sorted({int(number) for number in seasons})[:8]
    if not season_numbers:
        season_numbers = [1]
    for number in season_numbers:
        try:
            season = _get_json(f"{TMDB_BASE}/tv/{tv_id}/season/{number}", params, headers)
        except MetadataError:
            continue
        for episode in season.get("episodes", []):
            key = f"{number}:{int(episode.get('episode_number') or 0)}"
            episodes[key] = {
                "name": episode.get("name") or "",
                "air_date": episode.get("air_date") or "",
            }

    return {
        "tmdb_id": int(detail["id"]),
        "media_type": "tv",
        "name": detail.get("name") or "",
        "original_name": detail.get("original_name") or "",
        "year": _year_of(detail.get("first_air_date")),
        "overview": _short(detail.get("overview")),
        "poster": _poster(detail.get("poster_path")),
        "seasons": [
            {
                "season_number": int(item.get("season_number") or 0),
                "name": item.get("name") or "",
                "episode_count": int(item.get("episode_count") or 0),
            }
            for item in detail.get("seasons", [])
        ],
        "episodes": episodes,
    }


def fetch_movie(movie_id: int, api_key: str, language: str) -> dict:
    if not api_key:
        raise MetadataError("请先在设置页填写 TMDB API Key")
    headers = _tmdb_auth(api_key)
    params = {"language": language, **_tmdb_params(api_key)}
    detail = _get_json(f"{TMDB_BASE}/movie/{movie_id}", params, headers)
    return {
        "tmdb_id": int(detail["id"]),
        "media_type": "movie",
        "name": detail.get("title") or "",
        "original_name": detail.get("original_title") or "",
        "year": _year_of(detail.get("release_date")),
        "overview": _short(detail.get("overview")),
        "poster": _poster(detail.get("poster_path")),
        "release_date": detail.get("release_date") or "",
        "seasons": [],
        "episodes": {},
    }


# 作品名语言回退顺序：简体 → 繁体 → 日文原名 → 英文（可在设置页调整）
NAME_ORDERS: dict[str, tuple[str, ...]] = {
    "cn_tw_jp_en": ("zh-CN", "zh-TW", "original", "en-US"),
    "cn_jp_tw_en": ("zh-CN", "original", "zh-TW", "en-US"),
    "cn_tw_en_jp": ("zh-CN", "zh-TW", "en-US", "original"),
}

NAME_SOURCE_LABELS = {
    "zh-CN": "简体中文",
    "zh-TW": "繁体中文",
    "original": "日文原名",
    "en-US": "英文",
}


def name_language_order(settings: dict | None = None) -> tuple[str, ...]:
    """读设置里的语言顺序；没配或配错就用默认的简-繁-日-英。"""
    values = settings or load_settings()
    key = str(values.get("metadata.name_language_order") or "cn_tw_jp_en")
    return NAME_ORDERS.get(key, NAME_ORDERS["cn_tw_jp_en"])


def name_source_label(code: str) -> str:
    return NAME_SOURCE_LABELS.get(str(code or ""), "")


def _fetch_detail(media_type: str, tmdb_id: int, api_key: str, language: str) -> dict:
    """只取主信息（不发季请求），用于换语言再查一次名字。"""
    if not api_key:
        raise MetadataError("请先在设置页填写 TMDB API Key")
    path = "movie" if media_type == "movie" else "tv"
    params = {"language": language, **_tmdb_params(api_key)}
    return _get_json(f"{TMDB_BASE}/{path}/{tmdb_id}", params, _tmdb_auth(api_key))


def resolve_display_name(
    meta: dict,
    api_key: str,
    order: tuple[str, ...] | None = None,
    base_language: str = "zh-CN",
) -> dict:
    """按语言顺序确定作品名，并注明来源。

    判定「没有简体翻译」的标准：简体名称为空，或与原名完全相同。
    名字一律来自 TMDB 返回值，AI 不参与生成。
    base_language 是抓详情时用的语言：不是简体时会额外查一次简体。
    """
    sequence = order or NAME_ORDERS["cn_tw_jp_en"]
    name = str(meta.get("name") or "").strip()
    original = str(meta.get("original_name") or "").strip()
    media_type = str(meta.get("media_type") or "tv")
    base = str(base_language or "zh-CN").lower()
    try:
        tmdb_id = int(meta.get("tmdb_id") or 0)
    except (TypeError, ValueError):
        tmdb_id = 0

    for code in sequence:
        if code == "zh-CN":
            if base.startswith("zh-cn"):
                # 已经用简体抓过详情，直接看结果
                if name and name != original:
                    return {**meta, "name": name, "name_source": "zh-CN"}
                continue
            if not tmdb_id:
                continue
            try:
                detail = _fetch_detail(media_type, tmdb_id, api_key, "zh-CN")
            except MetadataError:
                continue
            candidate = str(detail.get("name") or detail.get("title") or "").strip()
            if not candidate or candidate == original:
                continue
            return {
                **meta,
                "name": candidate,
                "name_source": "zh-CN",
                "overview": _short(detail.get("overview")) or meta.get("overview"),
            }
        if code == "original":
            if original:
                return {**meta, "name": original, "name_source": "original"}
            continue
        if not tmdb_id:
            continue
        try:
            detail = _fetch_detail(media_type, tmdb_id, api_key, code)
        except MetadataError:
            continue
        candidate = str(detail.get("name") or detail.get("title") or "").strip()
        # TMDB 在没有该语言翻译时常回退成原名，这种不算“有该语言名称”
        if not candidate or candidate == original:
            continue
        return {
            **meta,
            "name": candidate,
            "name_source": code,
            "overview": _short(detail.get("overview")) or meta.get("overview"),
        }

    if name and name != original:
        return {**meta, "name": name, "name_source": "zh-CN" if base.startswith("zh-cn") else base}
    if original:
        return {**meta, "name": original, "name_source": "original"}
    return {**meta, "name": "", "name_source": ""}


def _parse_tmdb_credits(credits: dict | None) -> tuple[list[dict], list[str], list[str]]:
    data = credits if isinstance(credits, dict) else {}
    actors: list[dict] = []
    for person in (data.get("cast") or [])[:20]:
        if not isinstance(person, dict) or not person.get("name"):
            continue
        actors.append(
            {
                "name": str(person.get("name") or "").strip(),
                "role": str(person.get("character") or "").strip(),
                "thumb": _image_url(TMDB_IMAGE, person.get("profile_path")),
            }
        )
    directors: list[str] = []
    writers: list[str] = []
    for person in data.get("crew") or []:
        if not isinstance(person, dict):
            continue
        job = str(person.get("job") or "").strip().lower()
        person_name = str(person.get("name") or "").strip()
        if not person_name:
            continue
        if job in ("director", "series director") and person_name not in directors:
            directors.append(person_name)
        elif job in ("writer", "screenplay", "story", "original story", "series composition") and person_name not in writers:
            writers.append(person_name)
    return actors, directors[:6], writers[:6]


def fetch_tv_full(tv_id: int, api_key: str, language: str, seasons: list[int]) -> dict:
    """拉取剧集完整元数据（用于本地刮削：完整简介、标签、演员、高清海报/背景图/季图/单集剧照）。"""
    if not api_key:
        raise MetadataError("请先在设置页填写 TMDB API Key")
    headers = _tmdb_auth(api_key)
    params = {
        "language": language,
        "append_to_response": "credits,external_ids",
        **_tmdb_params(api_key),
    }
    detail = _get_json(f"{TMDB_BASE}/tv/{tv_id}", params, headers)
    season_params = {"language": language, **_tmdb_params(api_key)}

    episodes: dict[str, dict] = {}
    season_map: dict[int, dict] = {}
    for item in detail.get("seasons") or []:
        if not isinstance(item, dict):
            continue
        snum = int(item.get("season_number") or 0)
        season_map[snum] = {
            "season_number": snum,
            "name": str(item.get("name") or ""),
            "overview": str(item.get("overview") or "").strip(),
            "air_date": str(item.get("air_date") or ""),
            "episode_count": int(item.get("episode_count") or 0),
            "poster_url": _image_url(TMDB_IMAGE_POSTER, item.get("poster_path")),
        }

    season_numbers = sorted({int(number) for number in seasons if number is not None})[:12]
    if not season_numbers:
        season_numbers = [1]
    for number in season_numbers:
        try:
            season = _get_json(f"{TMDB_BASE}/tv/{tv_id}/season/{number}", season_params, headers)
        except MetadataError:
            continue
        if season.get("poster_path"):
            entry = season_map.setdefault(
                number,
                {"season_number": number, "name": "", "overview": "", "air_date": "", "episode_count": 0},
            )
            entry["poster_url"] = _image_url(TMDB_IMAGE_POSTER, season.get("poster_path"))
        for episode in season.get("episodes") or []:
            if not isinstance(episode, dict):
                continue
            ep_num = int(episode.get("episode_number") or 0)
            key = f"{number}:{ep_num}"
            episodes[key] = {
                "season": number,
                "episode": ep_num,
                "name": str(episode.get("name") or "").strip(),
                "overview": str(episode.get("overview") or "").strip(),
                "air_date": str(episode.get("air_date") or "").strip(),
                "rating": float(episode.get("vote_average") or 0),
                "votes": int(episode.get("vote_count") or 0),
                "runtime": int(episode.get("runtime") or 0),
                "still_url": _image_url(TMDB_IMAGE_STILL, episode.get("still_path")),
            }

    actors, directors, writers = _parse_tmdb_credits(detail.get("credits"))
    ext = detail.get("external_ids") if isinstance(detail.get("external_ids"), dict) else {}
    genres = [
        str(item.get("name") or "").strip()
        for item in detail.get("genres") or []
        if isinstance(item, dict) and item.get("name")
    ]
    studios = [
        str(item.get("name") or "").strip()
        for item in detail.get("production_companies") or []
        if isinstance(item, dict) and item.get("name")
    ]
    return {
        "source": "tmdb",
        "tmdb_id": int(detail["id"]),
        "imdb_id": str(ext.get("imdb_id") or "").strip(),
        "tvdb_id": str(ext.get("tvdb_id") or "").strip(),
        "media_type": "tv",
        "name": str(detail.get("name") or "").strip(),
        "original_name": str(detail.get("original_name") or "").strip(),
        "year": _year_of(detail.get("first_air_date")),
        "premiered": str(detail.get("first_air_date") or "").strip(),
        "status": str(detail.get("status") or "").strip(),
        "tagline": str(detail.get("tagline") or "").strip(),
        "overview": str(detail.get("overview") or "").strip(),
        "rating": float(detail.get("vote_average") or 0),
        "votes": int(detail.get("vote_count") or 0),
        "genres": genres,
        "tags": [],
        "studios": studios,
        "actors": actors,
        "directors": directors,
        "writers": writers,
        "poster": _poster(detail.get("poster_path")),
        "poster_url": _image_url(TMDB_IMAGE_POSTER, detail.get("poster_path")),
        "fanart_url": _image_url(TMDB_IMAGE_BACKDROP, detail.get("backdrop_path")),
        "seasons": list(season_map.values()),
        "episodes": episodes,
    }


def fetch_movie_full(movie_id: int, api_key: str, language: str) -> dict:
    """拉取电影/剧场版完整元数据（用于本地刮削）。"""
    if not api_key:
        raise MetadataError("请先在设置页填写 TMDB API Key")
    headers = _tmdb_auth(api_key)
    params = {
        "language": language,
        "append_to_response": "credits,external_ids",
        **_tmdb_params(api_key),
    }
    detail = _get_json(f"{TMDB_BASE}/movie/{movie_id}", params, headers)
    actors, directors, writers = _parse_tmdb_credits(detail.get("credits"))
    ext = detail.get("external_ids") if isinstance(detail.get("external_ids"), dict) else {}
    genres = [
        str(item.get("name") or "").strip()
        for item in detail.get("genres") or []
        if isinstance(item, dict) and item.get("name")
    ]
    studios = [
        str(item.get("name") or "").strip()
        for item in detail.get("production_companies") or []
        if isinstance(item, dict) and item.get("name")
    ]
    return {
        "source": "tmdb",
        "tmdb_id": int(detail["id"]),
        "imdb_id": str(ext.get("imdb_id") or "").strip(),
        "tvdb_id": "",
        "media_type": "movie",
        "name": str(detail.get("title") or "").strip(),
        "original_name": str(detail.get("original_title") or "").strip(),
        "year": _year_of(detail.get("release_date")),
        "premiered": str(detail.get("release_date") or "").strip(),
        "release_date": str(detail.get("release_date") or "").strip(),
        "runtime": int(detail.get("runtime") or 0),
        "status": str(detail.get("status") or "").strip(),
        "tagline": str(detail.get("tagline") or "").strip(),
        "overview": str(detail.get("overview") or "").strip(),
        "rating": float(detail.get("vote_average") or 0),
        "votes": int(detail.get("vote_count") or 0),
        "genres": genres,
        "tags": [],
        "studios": studios,
        "actors": actors,
        "directors": directors,
        "writers": writers,
        "poster": _poster(detail.get("poster_path")),
        "poster_url": _image_url(TMDB_IMAGE_POSTER, detail.get("poster_path")),
        "fanart_url": _image_url(TMDB_IMAGE_BACKDROP, detail.get("backdrop_path")),
        "seasons": [],
        "episodes": {},
    }


def _bgm_infobox_values(infobox: list | None, keys: tuple[str, ...]) -> list[str]:
    result: list[str] = []
    if not isinstance(infobox, list):
        return result
    wanted = set(keys)
    for item in infobox:
        if not isinstance(item, dict):
            continue
        if str(item.get("key") or "").strip() not in wanted:
            continue
        val = item.get("value")
        if isinstance(val, str):
            for part in val.replace("、", ",").replace("/", ",").split(","):
                text = part.strip()
                if text and text not in result:
                    result.append(text)
        elif isinstance(val, list):
            for sub in val:
                text = str(sub.get("v") if isinstance(sub, dict) else sub or "").strip()
                if text and text not in result:
                    result.append(text)
    return result


def fetch_bangumi_subject(subject_id: int, token: str = "", include_episodes: bool = True) -> dict:
    """拉取 Bangumi v0 条目详情 + 单集列表 + 主要角色声优。"""
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    detail = _get_json(f"{BG_BASE}/v0/subjects/{int(subject_id)}", None, headers)
    images = detail.get("images") if isinstance(detail.get("images"), dict) else {}
    rating_obj = detail.get("rating") if isinstance(detail.get("rating"), dict) else {}
    platform = str(detail.get("platform") or "").strip()
    media_type = "movie" if platform in ("剧场版", "电影") else "tv"

    tags: list[str] = []
    for item in (detail.get("tags") or [])[:12]:
        if isinstance(item, dict) and item.get("name"):
            tags.append(str(item["name"]).strip())

    infobox = detail.get("infobox") if isinstance(detail.get("infobox"), list) else []
    studios = _bgm_infobox_values(infobox, ("动画制作", "制作", "制作公司"))
    directors = _bgm_infobox_values(infobox, ("导演", "监督", "总导演", "总监督"))
    writers = _bgm_infobox_values(infobox, ("系列构成", "脚本", "原作"))

    episodes: dict[str, dict] = {}
    if include_episodes:
        try:
            ep_resp = _get_json(
                f"{BG_BASE}/v0/episodes",
                {"subject_id": str(int(subject_id)), "limit": "100", "offset": "0"},
                headers,
            )
            for ep in ep_resp.get("data") or []:
                if not isinstance(ep, dict):
                    continue
                ep_type = int(ep.get("type") or 0)  # 0=本篇 1=SP 2=OP 3=ED
                sort_val = ep.get("sort") or ep.get("ep") or 0
                try:
                    ep_num = int(float(sort_val))
                except (TypeError, ValueError):
                    continue
                if ep_num <= 0:
                    continue
                season_num = 0 if ep_type != 0 else 1
                key = f"{season_num}:{ep_num}"
                episodes[key] = {
                    "season": season_num,
                    "episode": ep_num,
                    "name": str(ep.get("name_cn") or ep.get("name") or "").strip(),
                    "original_name": str(ep.get("name") or "").strip(),
                    "overview": str(ep.get("desc") or "").strip(),
                    "air_date": str(ep.get("airdate") or "").strip(),
                    "rating": 0.0,
                    "votes": 0,
                    "runtime": 0,
                    "still_url": "",
                }
        except MetadataError:
            pass

    actors: list[dict] = []
    try:
        chars = _get_json(f"{BG_BASE}/v0/subjects/{int(subject_id)}/characters", None, headers)
        if isinstance(chars, list):
            for ch in chars[:16]:
                if not isinstance(ch, dict):
                    continue
                role_name = str(ch.get("name") or "").strip()
                cvs = ch.get("actors") or []
                for cv in cvs[:1]:
                    if not isinstance(cv, dict) or not cv.get("name"):
                        continue
                    cv_imgs = cv.get("images") if isinstance(cv.get("images"), dict) else {}
                    actors.append(
                        {
                            "name": str(cv.get("name") or "").strip(),
                            "role": role_name,
                            "thumb": str(cv_imgs.get("medium") or cv_imgs.get("grid") or ""),
                        }
                    )
    except MetadataError:
        pass

    name_cn = str(detail.get("name_cn") or "").strip()
    name_orig = str(detail.get("name") or "").strip()
    premiered = str(detail.get("date") or "").strip()
    return {
        "source": "bangumi",
        "bangumi_id": int(detail.get("id") or subject_id),
        "media_type": media_type,
        "name": name_cn or name_orig,
        "original_name": name_orig,
        "year": _year_of(premiered),
        "premiered": premiered,
        "tagline": "",
        "overview": str(detail.get("summary") or "").strip(),
        "rating": float(rating_obj.get("score") or 0),
        "votes": int(rating_obj.get("total") or 0),
        "genres": ["动画"] if "动画" not in tags else [],
        "tags": tags,
        "studios": studios,
        "actors": actors,
        "directors": directors,
        "writers": writers,
        "poster": str(images.get("common") or images.get("large") or ""),
        "poster_url": str(images.get("large") or images.get("common") or ""),
        "fanart_url": "",
        "seasons": [{"season_number": 1, "name": name_cn or name_orig, "episode_count": int(detail.get("eps") or 0)}],
        "episodes": episodes,
    }


def resolve_tmdb_from_bangumi(bgm_meta: dict, api_key: str, language: str = "zh-CN") -> dict | None:
    """用 Bangumi 条目信息在 TMDB 里找最匹配的对应条目（用于补分季和高清图）。"""
    if not api_key or not isinstance(bgm_meta, dict):
        return None
    queries: list[str] = []
    for candidate_q in (bgm_meta.get("original_name"), bgm_meta.get("name")):
        text = str(candidate_q or "").strip()
        if text and text not in queries:
            queries.append(text)
    if not queries:
        return None

    target_year = bgm_meta.get("year")
    target_type = str(bgm_meta.get("media_type") or "tv")
    best: dict | None = None
    best_score = -1

    for query in queries:
        try:
            candidates = search_tmdb(query, api_key, language)
        except MetadataError:
            continue
        for item in candidates:
            score = 0
            c_name = str(item.get("name") or "").strip().lower()
            c_orig = str(item.get("original_name") or "").strip().lower()
            q_low = query.lower()
            if c_name == q_low or c_orig == q_low:
                score += 6
            elif q_low in c_name or q_low in c_orig or (c_name and c_name in q_low):
                score += 3
            if str(item.get("media_type") or "") == target_type:
                score += 2
            c_year = item.get("year")
            if target_year and c_year:
                diff = abs(int(target_year) - int(c_year))
                if diff == 0:
                    score += 3
                elif diff <= 1:
                    score += 1
                else:
                    score -= 1
            if score > best_score:
                best_score = score
                best = item
        if best_score >= 9:
            break

    return best if best is not None and best_score >= 5 else None


def resolve_bangumi_from_tmdb(tmdb_meta: dict, token: str = "") -> int | None:
    """用 TMDB 条目信息自动反查最匹配的 Bangumi subject_id（用于补齐中文简介/单集/声优/评分）。"""
    if not isinstance(tmdb_meta, dict):
        return None
    queries: list[str] = []
    for candidate_q in (tmdb_meta.get("original_name"), tmdb_meta.get("name")):
        text = str(candidate_q or "").strip()
        if text and text not in queries:
            queries.append(text)
    if not queries:
        return None

    target_year = tmdb_meta.get("year")
    best_id: int | None = None
    best_score = -1
    for query in queries:
        try:
            candidates = search_bangumi(query, token)
        except MetadataError:
            continue
        q_low = query.lower()
        for item in candidates:
            cid = int(item.get("id") or 0)
            if cid <= 0:
                continue
            score = 0
            c_name = str(item.get("name") or "").strip().lower()
            c_orig = str(item.get("original_name") or "").strip().lower()
            if c_name == q_low or c_orig == q_low:
                score += 6
            elif q_low in c_name or q_low in c_orig or (c_orig and c_orig in q_low):
                score += 3
            c_year = item.get("year")
            if target_year and c_year:
                diff = abs(int(target_year) - int(c_year))
                if diff == 0:
                    score += 3
                elif diff <= 1:
                    score += 1
                else:
                    score -= 1
            if score > best_score:
                best_score = score
                best_id = cid
        if best_score >= 8:
            break
    return best_id if best_id is not None and best_score >= 6 else None
