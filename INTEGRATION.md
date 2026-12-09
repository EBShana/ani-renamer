# Anime Renamer 外部软件对接指南

本文档面向希望与 **Anime Renamer** 联动的外部系统（例如类 Radarr / Sonarr 的内容库管理软件、下载器回调脚本、定时任务等），说明双方如何通过 HTTP API 与 Webhook 协作完成 **下载完成 → 精准匹配 → 硬链接/移动重命名 → 本地刮削（NFO + 海报/背景图/剧照）** 全自动闭环。

---

## 1. 分工与协作模式

推荐两个软件保持独立部署，通过 **共享媒体卷 + HTTP JSON 接口 + Webhook 回调** 协作：

```
内容库管理软件（订阅 / 检索 / 发起下载 / 追踪进度）
        │  1. 下载完成，拿到本地文件路径 + TMDB/Bangumi ID
        ▼
  POST /api/integration/ingest  (推荐 async_mode=true + webhook_url)
        │
        ▼
Anime Renamer（扫描路径 → 合并 TMDB/Bangumi 元数据 → 按预设重命名并硬链接/移动 → 生成 NFO 与下载海报/剧照）
        │  2. 后台完成入库与刮削
        ▼
  POST <webhook_url>  (推送入库结果、目标路径、NFO/图片统计与 operation_id)
        │
        ▼
内容库管理软件更新入库状态，可选触发 Jellyfin / Emby 刷新媒体库
```

> **重要部署前提（Docker 场景）**
> 1. 两个容器对媒体根目录的**路径视图建议保持一致**（例如都挂载为 `/media`），或者外部软件统一传相对于 `MEDIA_ROOT` 的相对路径（如 `downloads/Frieren`）。
> 2. 如需使用**硬链接（`transfer_mode: "hardlink"`）保种不占双倍空间**，下载目录与目标媒体库目录必须在**同一个挂载卷 / 同一个文件系统**内（不要分成两个独立 `-v` 挂载）。

---

## 2. 鉴权方式（API Key）

在 Anime Renamer 网页端的 **「设置 → 外部联动 API」** 卡片中点击 **「生成 API Key」**。

启用 API Key 后，外部调用在 HTTP 请求头携带以下任一方式即可（即使网页端开启了访问密码，合法 API Key 也会自动通过全局鉴权中间件）：

```http
X-API-Key: <你的API_KEY>
```

或：

```http
Authorization: Bearer <你的API_KEY>
```

> 未生成 API Key 时，默认不校验 Key（仅限受信任内网使用）；对外或跨容器长期联动强烈建议生成 API Key。

---

## 3. 核心接口一：已知作品 ID 的精准入库（推荐类 Radarr 软件使用）

当内容管理软件已经知道下载内容对应的 **TMDB ID** 或 **Bangumi ID** 时，直接调用本接口。无需搜索猜测，精准度最高。

### 3.1 发起入库：`POST /api/integration/ingest`

#### 请求体参数（JSON）

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---|---|---|
| `path` | string | **是** | - | 待整理的文件或文件夹路径（支持容器内绝对路径，或相对于 `MEDIA_ROOT` 的相对路径） |
| `id_type` | string | 否 | `"tmdb"` | 作品 ID 类型：`tmdb` 或 `bangumi`（兼容 `bgm`） |
| `work_id` | string \| int | 否* | - | 作品 ID（配合 `id_type` 使用）；也可直接传下面两个明确字段 |
| `tmdb_id` | int | 否* | - | TMDB 作品编号（TV 或 Movie） |
| `bangumi_id` | int | 否* | - | Bangumi 条目编号；若只传它且需要 TMDB 图/字段，会自动反查 TMDB 补齐；**反查未命中或 TMDB 异常时自动降级为纯 Bangumi 元数据完成重命名与入库** |
| `media_type` | string | 否 | `""` | `"tv"` 或 `"movie"`；留空时按文件特征或元数据自动推断 |
| `season` | int | 否 | `null` | 显式指定季号（如 `1`、`2`、`3`），特别适合只下了一季或 Bangumi 按季分条目的番剧 |
| `group_id` | string | 否 | `""` | 指定使用哪个已配置目录组的目标目录（优先于自动匹配） |
| `target_dir` | string | 否 | `""` | 显式指定目标媒体库根目录（需在 `MEDIA_ROOT` 边界内）；不传时自动匹配覆盖该路径的目录组 |
| `workflow_preset_id` | string | 否 | 读默认配置 | 指定本次任务使用的**工作流预设 ID**（可通过 `GET /api/workflow-presets` 获取）；自动带出该预设里的整理方式、刮削源、写盘间隔/并发、特典与空目录策略及其关联命名预设，**仅本次任务生效，不影响网页端全局设置** |
| `naming_preset_id` | string | 否 | 随工作流预设 | 显式覆盖本次任务的命名预设 ID；留空时使用工作流预设关联的命名预设（或默认命名预设） |
| `transfer_mode` | string | 否 | 随工作流预设 | `"hardlink"`（硬链接保种）或 `"move"`（移动）；留空沿用工作流预设 / 全局设置 |
| `scrape` | bool | 否 | 随工作流预设 | 是否在整理后立即本地刮削（NFO + 海报/背景图/季海报/剧照）；留空沿用工作流预设 / 全局设置 |
| `conflict_policy` | string | 否 | 随工作流预设 | 目标已存在时的处理策略：`"skip"` / `"overwrite"` / `"suffix"`；留空沿用工作流预设 / 全局设置 |
| `dry_run` | bool | 否 | `false` | `true` 时只计算预览落点，不移动/硬链接文件、不写 NFO、不下图片 |
| `async_mode` | bool | 否 | `false` | **`true` 强烈推荐**：完成前置校验并建单后立刻返回 `queued`，耗时重命名/刮削在后台线程跑，避免 HTTP 超时 |
| `webhook_url` | string | 否 | `""` | 完成后回调地址（仅支持 `http://` 或 `https://`），同步/异步模式均可配置 |
| `external_ref` | string | 否 | `""` | 外部系统的业务单号（如你的下载任务 ID / 请求 ID），原样落库并在 Webhook 中回传，方便关联追踪 |

> `*` `tmdb_id`、`bangumi_id`、`(id_type + work_id)` 至少传一组；如果两边 ID 都有，建议同时传 `tmdb_id` 和 `bangumi_id`，省去自动互查且刮削合并最准。
>
> **工作流预设与参数优先级（从高到低）**：
> 1. 单次请求里显式传的参数（`transfer_mode` / `scrape` / `conflict_policy` / `naming_preset_id`）
> 2. 请求里传的 `workflow_preset_id`
> 3. 网页端「设置 → 外部联动」里设置的「外部任务默认工作流预设」（`GET/PUT /api/integration/config`）
> 4. 网页端当前全局设置
>
> 以上叠加只在本次外部任务内存中生效，**不会改动**网页端手动整理使用的全局设置。

#### 请求示例（推荐：异步模式 + 硬链接 + 刮削 + Webhook）

```json
{
  "path": "downloads/[VCB-Studio] Sousou no Frieren",
  "tmdb_id": 209867,
  "bangumi_id": 400602,
  "media_type": "tv",
  "season": 1,
  "target_dir": "library/anime",
  "transfer_mode": "hardlink",
  "scrape": true,
  "conflict_policy": "skip",
  "async_mode": true,
  "webhook_url": "http://my-radarr:9000/api/hooks/ani-renamer",
  "external_ref": "req-20261208-001"
}
```

#### 异步模式即时返回（HTTP 200）

```json
{
  "job_id": "job-43c37d66bd",
  "external_ref": "req-20261208-001",
  "status": "queued",
  "async_mode": true,
  "transfer_mode": "hardlink",
  "scrape": true,
  "message": "任务已提交到后台执行，可通过 /api/integration/jobs/{job_id} 查询进度"
}
```

#### 同步模式返回（`async_mode: false`，HTTP 200）

```json
{
  "job_id": "job-43c37d66bd",
  "external_ref": "req-20261208-001",
  "status": "done",
  "work": {
    "title": "葬送的芙莉莲",
    "original_title": "葬送のフリーレン",
    "year": 2023,
    "media_type": "tv",
    "tmdb_id": 209867,
    "bangumi_id": 400602
  },
  "scan_id": "scan-6896f6e77dd8",
  "operation_id": "op-b95c88381f4b",
  "transfer_mode": "hardlink",
  "counts": {
    "done": 28,
    "skipped": 0,
    "failed": 0,
    "conflict": 0,
    "planned": 0,
    "merged": 0,
    "total": 28,
    "processed": 28
  },
  "scrape": {
    "works_scraped": 1,
    "nfo_written": 29,
    "images_downloaded": 31,
    "skipped": 0,
    "failed": 0,
    "errors": []
  },
  "targets": [
    {
      "original_path": "/media/downloads/[VCB-Studio] Sousou no Frieren/01.mkv",
      "target_path": "/media/library/anime/葬送的芙莉莲 (2023)/Season 01/葬送的芙莉莲 - S01E01 [1080p].mkv",
      "category": "video",
      "status": "done",
      "message": "",
      "season": 1,
      "episode": 1
    }
  ],
  "message": "入库完成（成功 28）"
}
```

> `targets` 中每个条目都带有解析出的数字 `season` 和 `episode`（剧场版或非视频文件如字幕/附件为 `null`）。外部软件可直接以 `targets` 作为入库后的唯一事实来源更新剧集状态，无需自行猜测原始下载文件名。

---

### 3.2 Webhook 回调格式与失败重试

任务结束（成功、部分失败、冲突或失败）时，Anime Renamer 会向 `webhook_url` 发送 `POST` JSON 请求（`Content-Type: application/json`，单次超时 15 秒）：
- **自动轻量重试**：目标返回非 2xx 或连接超时时，最多自动重试 **3 次**（间隔 **2s / 5s / 15s**），并将最后一次回调结果（`sent` / `status` / `attempts` / `error` / `last_attempt_at`）持久化记录到任务详情中。
- **完整返回 `targets`**：Webhook 回调体与同步模式、`GET /api/integration/jobs/{job_id}` 保持一致，完整携带 `targets` 数组（含 `season` / `episode`）。

```json
{
  "event": "integration.ingest.completed",
  "job_id": "job-43c37d66bd",
  "external_ref": "req-20261208-001",
  "status": "done",
  "work": {
    "title": "葬送的芙莉莲",
    "original_title": "葬送のフリーレン",
    "year": 2023,
    "media_type": "tv",
    "tmdb_id": 209867,
    "bangumi_id": 400602
  },
  "operation_id": "op-b95c88381f4b",
  "scan_id": "scan-6896f6e77dd8",
  "transfer_mode": "hardlink",
  "counts": {
    "done": 28,
    "skipped": 0,
    "failed": 0,
    "conflict": 0,
    "total": 28,
    "processed": 28
  },
  "scrape": {
    "works_scraped": 1,
    "nfo_written": 29,
    "images_downloaded": 31,
    "skipped": 0,
    "failed": 0,
    "errors": []
  },
  "targets": [
    {
      "original_path": "/media/downloads/[VCB-Studio] Sousou no Frieren/01.mkv",
      "target_path": "/media/library/anime/葬送的芙莉莲 (2023)/Season 01/葬送的芙莉莲 - S01E01 [1080p].mkv",
      "category": "video",
      "status": "done",
      "message": "",
      "season": 1,
      "episode": 1
    }
  ],
  "message": "入库完成（成功 28）"
}
```

**`status` 字段可能的值**：
- `"done"`：全部整理成功
- `"conflict"`：有目标文件已存在冲突（需要人工在网页端冲突面板或改策略处理）
- `"partial"`：部分文件失败
- `"failed"`：任务失败（`message` 内有明确中文原因）

---

### 3.3 轮询查询与漏回调对账

如果不想搭 Webhook 接收端，或者外部软件漏收了回调，可随时通过任务查询接口完整对账：

- **查单条任务**：`GET /api/integration/jobs/{job_id}`（持久化返回 `external_ref`、完整的 `targets` 数组以及 `webhook` 最近一次回调状态）
- **查最近列表**：`GET /api/integration/jobs?limit=30`

任务记录持久化在 SQLite 中，重启容器后仍可查到；网页端「设置 → 外部联动 API」也会展示最近调用记录。

---

## 4. 核心接口二：未知作品 ID 的一键全流程（适合下载器/定时任务）

如果外部系统**不知道作品 ID**（例如 qBittorrent RSS 刚下完一批新番丢进目录组），可以调用一键全流程接口，让 Anime Renamer 自动完成 **扫描 → TMDB + AI 匹配与分季 → 安全分流 → 整理 → 刮削**（拿不准的作品会安全留在原地，不会误改）：

| 接口 | 方法 | 说明 |
|---|---|---|
| `/api/pipeline/run` | `POST` | 启动后台一键全流程，返回 `job_id` |
| `/api/pipeline/{job_id}` | `GET` | 查询实时阶段（`scan`/`match`/`filter`/`execute`/`scrape`/`done`）、匹配进度、跳过清单、整理与刮削双进度条 |
| `/api/pipeline/latest` | `GET` | 查询最近一次一键全流程任务 |
| `/api/pipeline/{job_id}/cancel` | `POST` | 取消正在运行的一键全流程任务 |

`POST /api/pipeline/run` 请求体示例：

```json
{
  "group_ids": ["group-074063ee54"],
  "transfer_mode": "hardlink",
  "scrape": true,
  "use_ai": true,
  "dry_run": false
}
```

> `group_ids` 留空时默认扫描全部已配置的目录组。

---

## 5. 其他常用辅助接口

所有联动入库都会生成标准的 `operation_id`，可以直接复用以下接口做监控、补刮削或回滚：

| 接口 | 方法 | 用途 |
|---|---|---|
| `/api/health` | `GET` | 健康检查（免鉴权），用于 Docker 探针或启动检测 |
| `/api/groups` | `GET` | 读取已配置的目录组列表，方便外部软件选择 `group_id` |
| `/api/workflow-presets` | `GET` | 读取可用的工作流预设 ID 与选项，方便外部软件按场景传 `workflow_preset_id` |
| `/api/naming-presets` | `GET` | 读取可用的命名预设 ID |
| `/api/integration/config` | `GET` / `PUT` | 读取或设置「外部任务默认工作流预设（`default_workflow_preset_id`）」 |
| `/api/history/{operation_id}/progress` | `GET` | 查询文件整理实时进度 + `summary.scrape_progress` 刮削实时进度 |
| `/api/history/{operation_id}/scrape` | `POST` | 对已完成的入库记录重新/补做一次本地刮削 |
| `/api/history/{operation_id}/undo` | `POST` | **一键撤销**：硬链接模式删除新建硬链接（保留源文件），移动模式逆序移回原处，并自动清理本次生成的 NFO 与图片 |

---

## 6. 对接代码示例

### 6.1 `curl` 快速测试（预演模式）

```bash
curl -X POST "http://localhost:8080/api/integration/ingest" \
  -H "Content-Type: application/json" \
  -H "X-API-Key: YOUR_API_KEY" \
  -d '{
    "path": "downloads/Frieren",
    "tmdb_id": 209867,
    "media_type": "tv",
    "season": 1,
    "target_dir": "library/anime",
    "transfer_mode": "hardlink",
    "scrape": true,
    "dry_run": true
  }'
```

### 6.2 Python 对接示例（给你的内容管理软件直接参考）

```python
import time
import urllib.request
import json

BASE_URL = "http://anime-renamer:8080/api"
API_KEY = "YOUR_API_KEY"


def api_call(method: str, path: str, payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        f"{BASE_URL}{path}",
        data=data,
        method=method,
        headers={
            "Content-Type": "application/json",
            "X-API-Key": API_KEY,
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def ingest_downloaded_anime(
    download_path: str,
    tmdb_id: int | None = None,
    bangumi_id: int | None = None,
    media_type: str = "tv",
    season: int | None = None,
    target_dir: str = "library/anime",
    external_ref: str = "",
    webhook_url: str = "",
) -> dict:
    # 1. 异步提交入库任务，立即拿到 job_id
    submitted = api_call(
        "POST",
        "/integration/ingest",
        {
            "path": download_path,
            "tmdb_id": tmdb_id,
            "bangumi_id": bangumi_id,
            "media_type": media_type,
            "season": season,
            "target_dir": target_dir,
            "transfer_mode": "hardlink",
            "scrape": True,
            "async_mode": True,
            "webhook_url": webhook_url,
            "external_ref": external_ref,
        },
    )
    job_id = submitted["job_id"]

    # 2. 若未配 Webhook，可轮询等待结束
    if not webhook_url:
        while True:
            job = api_call("GET", f"/integration/jobs/{job_id}")
            if job["status"] not in ("queued", "running"):
                return job
            time.sleep(2)

    return submitted
```

---

## 7. 对接最佳实践与常见排错

1. **优先用 `async_mode: true` + `webhook_url`**：长篇番剧（如 100+ 集）下载单集剧照和生成 NFO 可能需要数十秒到数分钟，走异步不会卡死你的内容管理软件请求线程。
2. **先用 `dry_run: true` 验证路径映射**：首次联调时开 `dry_run: true`，确认返回里的 `targets` 目标路径完全符合 Jellyfin / Emby 结构后再正式入库。
3. **保存 `operation_id` 方便回滚**：建议在你的内容管理软件数据库里记下本软件返回的 `operation_id`，如果发现下载错资源，直接调 `POST /api/history/{operation_id}/undo` 就能干净撤销硬链接、NFO 与图片。
4. **云端挂载盘（115 / CloudDrive2 / OpenList）使用 `transfer_mode: "move"` 建议**：
   - `move` 模式移动完文件后，会自动清理传入 `path` 下已变空的子目录（绝不删除非空目录，也不扫描外部兄弟任务目录；遇到云盘挂载权限或延迟报错会安全跳过，不中断入库主流程）。
   - 可在「设置 → 刮削」里配置 **「刮削写盘间隔（`scraper.write_delay_ms`）」**（如 `200`~`400`ms）和 **「刮削写盘并发上限（`scraper.write_concurrency`）」**（默认 `1`，全局串行写盘），避免长篇番剧或多任务并发刮削瞬间高频写盘触发 115 风控（开启「网盘模式」时也会自动填入推荐值）。
5. **纯 `bangumi_id` 兜底入库**：对于只有 Bangumi 条目、在 TMDB 搜不到的冷门 OVA / SP，只需传入 `bangumi_id`（可配合 `season`），反查 TMDB 未命中或 TMDB 异常时会自动按 Bangumi 元数据完成重命名、入库和 NFO/海报刮削。
6. **常见 HTTP 错误码**：
   - `401`：API Key 缺失或错误；
   - `400`：路径不在 `MEDIA_ROOT` 范围内、路径下无视频文件、未传有效作品 ID 或 `webhook_url` 协议非法；
   - `404`：指定的 `group_id` 或 `job_id` 不存在。
