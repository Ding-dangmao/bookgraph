# BookGraph 接口文档

BookGraph 是书籍解析与知识图谱平台。本文档面向接入方（前端、TOPC 学习端、脚本），
描述 HTTP 契约、鉴权方式、异步任务模型与全部接口。

- **服务地址**：`http://<host>:8088`
- **API 前缀**：`/api`
- **在线文档**：`GET /docs`（Swagger UI）、`GET /openapi.json`
- **内容类型**：除文件下载外均为 `application/json`

---

## 1. 约定

### 1.1 统一响应包

除 `GET /health` 与文件下载外，所有接口返回统一结构：

```json
{ "code": 0, "message": "ok", "data": {} }
```

| 字段 | 说明 |
|---|---|
| `code` | `0` 表示成功；非 0 为业务/系统错误码（与 HTTP 状态码一致） |
| `message` | 人类可读信息 |
| `data` | 业务数据，形态见各接口 |

失败示例（HTTP 状态码同时为 4xx/5xx）：

```json
{ "code": 404, "message": "任务不存在", "data": null }
```

### 1.2 鉴权

| 范围 | 方式 |
|---|---|
| `/api/auth/*` | `POST /login` 获取 token；`GET/PATCH /me`、`POST /logout` 需 `Authorization: Bearer <token>` |
| `/api/bridge/*` | 服务端密钥 `X-Bridge-Key: <BRIDGE_API_KEY>`；**服务端未配置该环境变量时不校验** |
| 其余接口 | 无鉴权（内网服务，由网关/网络层隔离） |

```http
Authorization: Bearer 3f1c...
X-Bridge-Key: 6c2a...
```

### 1.3 异步任务模型

解析、图谱抽取、视觉标注等耗时操作都是**异步任务**：接口立即返回 `task_id`，
客户端轮询 `GET /api/tasks/{task_id}` 获取进度。

```text
PENDING → PARSING → PARSED → EXTRACTING → COMPLETED
                                     ↘ FAILED / CANCELLED
```

`GET /api/tasks/{task_id}` 返回的 `data` 包含 `status`、`progress`、`logs`、`params`、
`error` 等字段（`logs` 仅在详情接口返回）。

### 1.4 书籍生命周期

```text
上传(POST /api/books) → 解析(POST /parse) → 目录校准(/toc/*) →
章节确认(/chapters/confirm) → 摘要(/summarize) → 图谱(/extract-graph, /extract-relations) →
分块索引(/index-embeddings) → 对外桥接(/bridge/*)
```

`books.status` 取值：`DRAFT` / `READY` / `PROCESSING` / `FAILED` / `DELETED`。
`blocks.block_type` 取值：`heading` / `paragraph` / `formula` / `table` / `image` / `caption` / `list` / `code` / `footnote`。

### 1.5 分页与限制

多数列表接口使用 `limit` 查询参数（如 `GET /api/tasks?limit=50`，范围 1–200），
默认 50。全书级列表（chapters / blocks / entities）默认全量返回，请按需自行裁剪。

---

## 2. 典型调用流程

### 2.1 上传并解析一本书

```bash
# 1) 上传（multipart，单文件字段名为 file）
curl -X POST http://host:8088/api/books \
  -F "file=@book.pdf" \
  -F "title=示例书" \
  -F "author=某作者" \
  -F "chapter_split_mode=heading"   # heading | toc_guided

# 2) 触发解析，拿到 task_id
curl -X POST http://host:8088/api/books/{book_id}/parse

# 3) 轮询任务
curl http://host:8088/api/tasks/{task_id}
```

### 2.2 校准目录后重建章节

```bash
curl -X POST http://host:8088/api/books/{book_id}/toc/analyze   # 生成目录草案
curl -X PUT  http://host:8088/api/books/{book_id}/toc/draft -H 'Content-Type: application/json' -d '{...}'
curl -X POST http://host:8088/api/books/{book_id}/toc/apply     # 应用目录
curl -X POST http://host:8088/api/books/{book_id}/chapters/confirm
```

### 2.3 学习端只读桥接（TOPC）

```bash
curl http://host:8088/api/bridge/catalog
curl http://host:8088/api/bridge/books/{book_id}/overview
curl http://host:8088/api/bridge/books/{book_id}/toc
curl -X POST http://host:8088/api/bridge/books/{book_id}/knowledge-pack -d '{"chapter_ids":[...]}'
curl -X POST http://host:8088/api/bridge/books/{book_id}/retrieve -d '{"query":"...","top_k":8}'
```

---

## 3. 健康检查

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/health` | 存活检查，返回 `{"status":"ok"}` 风格，非统一响应包 |
| `GET` | `/api/ready` | 依赖就绪检查（DB / Redis 等） |
| `GET` | `/api/ping` | 轻量连通性检查，返回统一响应包 |

---

## 4. 接口目录

<details>
<summary><b>auth</b>（4）</summary>


- `POST` `/api/auth/login` — Login
- `POST` `/api/auth/logout` — Logout
- `GET` `/api/auth/me` — Me
- `PATCH` `/api/auth/me` — Patch Me

</details>

<details>
<summary><b>books</b>（39）</summary>


- `POST` `/api/books` — Create Book
- `GET` `/api/books` — Get Books
- `POST` `/api/books/batch-extract` — Batch Extract
- `POST` `/api/books/batch-parse` — Batch Parse
- `POST` `/api/books/batch-restructure` — Batch Restructure
- `POST` `/api/books/batch-summarize` — Batch Summarize
- `GET` `/api/books/categories` — Get Book Categories
- `GET` `/api/books/restructure-status` — Restructure Status
- `GET` `/api/books/{book_id}` — Get Book Detail
- `PATCH` `/api/books/{book_id}` — Patch Book
- `DELETE` `/api/books/{book_id}` — Remove Book
- `GET` `/api/books/{book_id}/blocks` — Get Book Blocks
- `GET` `/api/books/{book_id}/blocks/{block_id}` — Get Book Block
- `POST` `/api/books/{book_id}/chapters/confirm` — Confirm Book Chapter Split
- `GET` `/api/books/{book_id}/document` — Get Book Document
- `GET` `/api/books/{book_id}/entities` — Get Book Entities
- `POST` `/api/books/{book_id}/extract-graph` — Start Extract Graph
- `POST` `/api/books/{book_id}/extract-relations` — Start Extract Relations
- `GET` `/api/books/{book_id}/file` — Download Book File
- `GET` `/api/books/{book_id}/graph` — Get Book Knowledge Graph
- `GET` `/api/books/{book_id}/images` — List Book Figure Images
- `POST` `/api/books/{book_id}/images/annotate` — Annotate Book Figures
- `POST` `/api/books/{book_id}/images/confirm` — Confirm Book Images Extract
- `GET` `/api/books/{book_id}/images/search` — Search Book Figure Images
- `DELETE` `/api/books/{book_id}/images/{block_id}` — Delete Book Figure Image
- `GET` `/api/books/{book_id}/images/{block_id}` — Get Book Figure Image
- `POST` `/api/books/{book_id}/images/{block_id}/annotate` — Annotate One Figure
- `POST` `/api/books/{book_id}/index-embeddings` — Start Index Embeddings
- `POST` `/api/books/{book_id}/parse` — Start Parse
- `POST` `/api/books/{book_id}/rebuild-chapters` — Rebuild Chapters
- `GET` `/api/books/{book_id}/relations` — Get Book Relations
- `POST` `/api/books/{book_id}/restructure` — Restructure One
- `POST` `/api/books/{book_id}/summarize` — Summarize Chapters
- `POST` `/api/books/{book_id}/summarize-chapters` — Summarize Chapters
- `GET` `/api/books/{book_id}/toc` — Get Book Toc Draft
- `POST` `/api/books/{book_id}/toc/analyze` — Analyze Book Toc
- `POST` `/api/books/{book_id}/toc/apply` — Apply Book Toc
- `POST` `/api/books/{book_id}/toc/calibrate` — Calibrate Book Toc
- `PUT` `/api/books/{book_id}/toc/draft` — Put Book Toc Draft

</details>

<details>
<summary><b>bridge</b>（8）</summary>


- `POST` `/api/bridge/books/{book_id}/knowledge-pack` — Bridge Knowledge Pack
- `GET` `/api/bridge/books/{book_id}/overview` — Bridge Overview
- `POST` `/api/bridge/books/{book_id}/retrieve` — Bridge Retrieve
- `GET` `/api/bridge/books/{book_id}/toc` — Bridge Toc
- `GET` `/api/bridge/catalog` — Bridge Catalog
- `POST` `/api/bridge/knowledge/knowledge-coverage` — Bridge Knowledge Coverage
- `POST` `/api/bridge/knowledge/prerequisite-analysis` — Bridge Prerequisite Analysis
- `POST` `/api/bridge/knowledge/resolve-skills` — Bridge Resolve Skills

</details>

<details>
<summary><b>chapters</b>（2）</summary>


- `GET` `/api/books/{book_id}/chapters` — Get Book Chapters
- `GET` `/api/chapters/{chapter_id}/blocks` — Get Chapter Blocks

</details>

<details>
<summary><b>default</b>（1）</summary>


- `GET` `/api/ping` — Ping

</details>

<details>
<summary><b>entities</b>（3）</summary>


- `GET` `/api/entities/{entity_id}` — Entity Detail
- `PATCH` `/api/entities/{entity_id}/review` — Entity Review
- `PATCH` `/api/learning-dependencies/{dep_id}/review` — Learning Dependency Review

</details>

<details>
<summary><b>explore</b>（1）</summary>


- `POST` `/api/explore` — Post Explore

</details>

<details>
<summary><b>health</b>（2）</summary>


- `GET` `/api/ready` — Ready
- `GET` `/health` — Health

</details>

<details>
<summary><b>model-routes</b>（4）</summary>


- `GET` `/api/model-routes` — Get Routes
- `PUT` `/api/model-routes` — Put Routes
- `POST` `/api/model-routes/apply-recommended` — Apply Recommended
- `POST` `/api/model-routes/reset` — Reset Routes

</details>

<details>
<summary><b>search</b>（2）</summary>


- `POST` `/api/search/hybrid` — Post Hybrid Search
- `POST` `/api/search/images` — Post Image Search

</details>

<details>
<summary><b>tasks</b>（3）</summary>


- `GET` `/api/tasks` — List Tasks
- `GET` `/api/tasks/{task_id}` — Get Task Detail
- `POST` `/api/tasks/{task_id}/cancel` — Cancel Task

</details>

<details>
<summary><b>vision</b>（2）</summary>


- `GET` `/api/vision/missing` — List Missing Vision Images
- `POST` `/api/vision/missing/{book_id}/{block_id}/annotate` — Annotate Missing Figure

</details>


## 5. 接口明细


### auth

#### `POST` `/api/auth/login`

**Login**

请求体（`application/json`）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `username` | string | ✓ | 账号 （长度≥ 1，长度≤ 64） |
| `password` | string | ✓ | 密码 （长度≥ 1，长度≤ 1024） |

响应状态：`200`, `422`

#### `POST` `/api/auth/logout`

**Logout**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `authorization` | header | string \| null |  |  |

响应状态：`200`, `422`

#### `GET` `/api/auth/me`

**Me**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `authorization` | header | string \| null |  |  |

响应状态：`200`, `422`

#### `PATCH` `/api/auth/me`

**Patch Me**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `authorization` | header | string \| null |  |  |

请求体（`application/json`）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `display_name` | string \| null |  |  |
| `bio` | string \| null |  |  |
| `timezone` | string \| null |  |  |
| `learning_style` | string \| null |  |  |
| `preferred_pace` | string \| null |  |  |
| `content_complexity` | string \| null |  |  |
| `learning_goals` | string \| null |  |  |
| `preferred_formats` | string[] \| null |  |  |
| `notification_prefs` | object \| null |  |  |
| `extra_attrs` | object \| null |  |  |

响应状态：`200`, `422`


### books

#### `POST` `/api/books`

**Create Book**

请求体（`multipart/form-data`）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `title` | string | ✓ | 书名 |
| `author` | string \| null |  | 作者 |
| `category` | string \| null |  | 分类 |
| `description` | string \| null |  | 简介 |
| `force_create` | boolean |  | 内容重复（sha256 命中）时是否仍然创建 （默认 `False`） |
| `chapter_split_mode` | string | ✓ | 划章方式：heading（按标题层级）或 toc_guided（目录引导） |
| `file` | string | ✓ | 书籍文件（PDF/EPUB） |

响应状态：`200`, `422`

#### `GET` `/api/books`

**Get Books**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `page` | query | integer |  | 页码，从 1 开始 |
| `page_size` | query | integer |  | 每页条数 |
| `q` | query | string \| null |  | 按书名/作者/简介模糊搜索 |
| `category` | query | string \| null |  | 按分类过滤 |

响应状态：`200`, `422`

#### `POST` `/api/books/batch-extract`

**Batch Extract**

Queue knowledge extract for parsed books that never completed extraction.

响应状态：`200`

#### `POST` `/api/books/batch-parse`

**Batch Parse**

Queue parse for all books that are PENDING/FAILED (never completed).

响应状态：`200`

#### `POST` `/api/books/batch-restructure`

**Batch Restructure**

Queue parallel knowledge restructure for COMPLETED books:
rebuild chapters → section/entity/chapter summarize → book overview.

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `force` | query | boolean |  |  |
| `reindex` | query | boolean |  |  |
| `only_missing` | query | boolean |  |  |

响应状态：`200`, `422`

#### `POST` `/api/books/batch-summarize`

**Batch Summarize**

Queue summarization for books with completed graph extraction.

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `sections` | query | boolean |  |  |
| `entities` | query | boolean |  |  |
| `chapters` | query | boolean |  |  |
| `force` | query | boolean |  |  |
| `reindex` | query | boolean |  |  |

响应状态：`200`, `422`

#### `GET` `/api/books/categories`

**Get Book Categories**

Canonical category labels for upload / filter dropdowns.

响应状态：`200`

#### `GET` `/api/books/restructure-status`

**Restructure Status**

Aggregate knowledge restructure progress for frontend visualization.

响应状态：`200`

#### `GET` `/api/books/{book_id}`

**Get Book Detail**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |

响应状态：`200`, `422`

#### `PATCH` `/api/books/{book_id}`

**Patch Book**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |

请求体（`application/json`）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `title` | string \| null |  | 书名 |
| `author` | string \| null |  | 作者 |
| `category` | string \| null |  | 分类 |
| `description` | string \| null |  | 简介 |

响应状态：`200`, `422`

#### `DELETE` `/api/books/{book_id}`

**Remove Book**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |

响应状态：`200`, `422`

#### `GET` `/api/books/{book_id}/blocks`

**Get Book Blocks**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `chapter_id` | query | string \| null |  |  |
| `limit` | query | integer |  |  |
| `offset` | query | integer |  |  |

响应状态：`200`, `422`

#### `GET` `/api/books/{book_id}/blocks/{block_id}`

**Get Book Block**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `block_id` | path | string | ✓ |  |

响应状态：`200`, `422`

#### `POST` `/api/books/{book_id}/chapters/confirm`

**Confirm Book Chapter Split**

Manual gate: user confirms chapter split is correct.

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |

响应状态：`200`, `422`

#### `GET` `/api/books/{book_id}/document`

**Get Book Document**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `include_blocks` | query | boolean |  | 是否内嵌全部正文块；大书请保持 false，再按章节分页拉 /blocks |

响应状态：`200`, `422`

#### `GET` `/api/books/{book_id}/entities`

**Get Book Entities**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |

响应状态：`200`, `422`

#### `POST` `/api/books/{book_id}/extract-graph`

**Start Extract Graph**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |

响应状态：`200`, `422`

#### `POST` `/api/books/{book_id}/extract-relations`

**Start Extract Relations**

Re-run relation extract only, keeping existing entities.

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |

响应状态：`200`, `422`

#### `GET` `/api/books/{book_id}/file`

**Download Book File**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |

响应状态：`200`, `422`

#### `GET` `/api/books/{book_id}/graph`

**Get Book Knowledge Graph**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `q` | query | string \| null |  | 按实体名/别名过滤 |
| `entity_types` | query | string \| null |  | 实体类型过滤，逗号分隔，如 Concept,Algorithm |
| `relation_types` | query | string \| null |  | 关系类型过滤，逗号分隔 |

响应状态：`200`, `422`

#### `GET` `/api/books/{book_id}/images`

**List Book Figure Images**

List IMAGE blocks bound to a book, each with an ``image_url`` access path.

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `limit` | query | integer |  |  |
| `offset` | query | integer |  |  |
| `chapter_id` | query | string \| null |  | Filter figures to one chapter |

响应状态：`200`, `422`

#### `POST` `/api/books/{book_id}/images/annotate`

**Annotate Book Figures**

Queue or run local VLM annotation for book figures (Ollama Qwen).

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |

请求体（`application/json`）：

类型：`object \| null`

响应状态：`200`, `422`

#### `POST` `/api/books/{book_id}/images/confirm`

**Confirm Book Images Extract**

Confirm DocLayout/MinerU extracted figures, then queue Vision annotate.

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `tier` | query | string |  |  |
| `force` | query | boolean |  |  |

响应状态：`200`, `422`

#### `GET` `/api/books/{book_id}/images/search`

**Search Book Figure Images**

词义搜图（单书）：向量 + caption/vision 关键词混合检索。

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `q` | query | string | ✓ | 语义/关键词搜图 |
| `limit` | query | integer |  |  |

响应状态：`200`, `422`

#### `DELETE` `/api/books/{book_id}/images/{block_id}`

**Delete Book Figure Image**

删除（废弃）教材插图：此后不参与列表/搜图/embedding/vision/教程创作。

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `block_id` | path | string | ✓ |  |
| `reason` | query | string |  | 可选：废图原因 |

响应状态：`200`, `422`

#### `GET` `/api/books/{book_id}/images/{block_id}`

**Get Book Figure Image**

Stream a single book figure image (MinIO or parse ZIP fallback).

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `block_id` | path | string | ✓ |  |

响应状态：`200`, `422`

#### `POST` `/api/books/{book_id}/images/{block_id}/annotate`

**Annotate One Figure**

Annotate a single figure with the local VLM.

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `block_id` | path | string | ✓ |  |

请求体（`application/json`）：

类型：`object \| null`

响应状态：`200`, `422`

#### `POST` `/api/books/{book_id}/index-embeddings`

**Start Index Embeddings**

Rebuild vector/tsvector index chunks for a book (Celery async).

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `include_blocks` | query | boolean |  | 是否同时索引正文块（否则只索引实体/摘要） |

响应状态：`200`, `422`

#### `POST` `/api/books/{book_id}/parse`

**Start Parse**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |

请求体（`application/json`）：

类型：`object \| null`

响应状态：`200`, `422`

#### `POST` `/api/books/{book_id}/rebuild-chapters`

**Rebuild Chapters**

Rebuild chapter tree from blocks (promote markdown/EPUB headings).

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |

响应状态：`200`, `422`

#### `GET` `/api/books/{book_id}/relations`

**Get Book Relations**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |

响应状态：`200`, `422`

#### `POST` `/api/books/{book_id}/restructure`

**Restructure One**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `force` | query | boolean |  |  |
| `reindex` | query | boolean |  |  |
| `async` | query | boolean |  |  |

响应状态：`200`, `422`

#### `POST` `/api/books/{book_id}/summarize`

**Summarize Chapters**

Generate/refresh section, entity-text, and chapter summaries.

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `sections` | query | boolean |  |  |
| `entities` | query | boolean |  |  |
| `chapters` | query | boolean |  |  |
| `force` | query | boolean |  |  |
| `reindex` | query | boolean |  |  |
| `async` | query | boolean |  |  |

响应状态：`200`, `422`

#### `POST` `/api/books/{book_id}/summarize-chapters`

**Summarize Chapters**

Generate/refresh section, entity-text, and chapter summaries.

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `sections` | query | boolean |  |  |
| `entities` | query | boolean |  |  |
| `chapters` | query | boolean |  |  |
| `force` | query | boolean |  |  |
| `reindex` | query | boolean |  |  |
| `async` | query | boolean |  |  |

响应状态：`200`, `422`

#### `GET` `/api/books/{book_id}/toc`

**Get Book Toc Draft**

Return saved TOC-guide draft from knowledge_meta.

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |

响应状态：`200`, `422`

#### `POST` `/api/books/{book_id}/toc/analyze`

**Analyze Book Toc**

OCR + structure TOC pages into editable chapter entries.

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |

请求体（`application/json`）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `toc_pdf_pages` | string | ✓ | PDF page range for TOC, 1-based, e.g. "5-12" or "5,6,7" |

响应状态：`200`, `422`

#### `POST` `/api/books/{book_id}/toc/apply`

**Apply Book Toc**

Rebuild chapters from confirmed TOC ranges; hang blocks if present; else queue parse.

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `parse_profile` | query | string |  | code\|normal |

响应状态：`200`, `422`

#### `POST` `/api/books/{book_id}/toc/calibrate`

**Calibrate Book Toc**

Match TOC titles in body blocks and compute PDF page offset.

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |

响应状态：`200`, `422`

#### `PUT` `/api/books/{book_id}/toc/draft`

**Put Book Toc Draft**

Save user-edited TOC draft before apply.

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |

请求体（`application/json`）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `toc_pdf_pages` | string \| null |  |  |
| `entries` | object[] \| null |  |  |
| `offset` | integer \| null |  |  |
| `anchors` | object[] \| null |  |  |
| `status` | enum(`draft`, `calibrated`, `applied`) \| null |  |  |

响应状态：`200`, `422`


### bridge

#### `POST` `/api/bridge/books/{book_id}/knowledge-pack`

**Bridge Knowledge Pack**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `X-Bridge-Key` | header | string \| null |  |  |

请求体（`application/json`）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `page` | integer |  | 实体分页页码，从 1 开始 （最小 1，默认 `1`） |
| `page_size` | integer |  | 每页实体数 （最小 1，最大 200，默认 `50`） |
| `focus_entity_ids` | string[] |  | 优先返回的实体 ID（置顶，不改变分页） |
| `chapter_ids` | string[] |  | 只取这些章节下的实体；空表示全书 |
| `selected_chapter_titles` | string[] |  | 按章节标题过滤（与 chapter_ids 取并集） |
| `max_entities` | integer \| null |  | 本次最多返回的实体数；null 表示不额外限制 |
| `include_evidence` | boolean |  | 是否附带原文证据引用 （默认 `True`） |
| `evidence_per_entity` | integer |  | 每个实体附带的最大证据条数 （最小 0，最大 10，默认 `3`） |
| `units_per_entity` | integer |  | 每个实体附带的最大知识单元条数 （最小 0，最大 20，默认 `6`） |
| `include_code_snippets` | boolean |  | 附带原文代码块（教程类书籍需要，用于还原示例） （默认 `True`） |
| `code_snippets_max` | integer |  | 最多附带多少个代码片段 （最小 0，最大 40，默认 `12`） |
| `code_snippets_max_chars` | integer |  | 单个代码片段的最大字符数 （最小 0，最大 12000，默认 `4000`） |
| `include_images` | boolean |  | 附带章节插图目录（用于教程配图引用） （默认 `True`） |
| `images_max` | integer |  | 最多附带多少张插图 （最小 0，最大 200，默认 `80`） |

响应状态：`200`, `422`

#### `GET` `/api/bridge/books/{book_id}/overview`

**Bridge Overview**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `top_n` | query | integer |  |  |
| `X-Bridge-Key` | header | string \| null |  |  |

响应状态：`200`, `422`

#### `POST` `/api/bridge/books/{book_id}/retrieve`

**Bridge Retrieve**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `X-Bridge-Key` | header | string \| null |  |  |

请求体（`application/json`）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `query` | string | ✓ | 自然语言检索问题 （长度≥ 1，长度≤ 1000） |
| `include_graph` | boolean |  | 是否返回关系图谱子图 （默认 `True`） |
| `include_evidence` | boolean |  | 是否返回原文证据 （默认 `True`） |
| `expand_relations` | boolean |  | 是否按关系扩展邻居节点 （默认 `True`） |
| `max_nodes` | integer |  | 子图最大节点数 （最小 5，最大 100，默认 `40`） |
| `include_code_snippets` | boolean |  | 是否附带相关代码块 （默认 `True`） |
| `include_images` | boolean |  | 是否附带相关插图 （默认 `True`） |
| `images_max` | integer |  | 插图上限 （最小 0，最大 200，默认 `40`） |
| `chapter_ids` | string[] |  | 限定检索范围到这些章节；空表示全书 |
| `compose_with_llm` | boolean |  | 是否额外调用 LLM 生成教学式回答；只取结构化依据时关闭（默认关，该项主导延迟） （默认 `False`） |
| `image_limit` | integer |  | 最终答案中实际引用的插图数 （最小 0，最大 16，默认 `6`） |

响应状态：`200`, `422`

#### `GET` `/api/bridge/books/{book_id}/toc`

**Bridge Toc**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `X-Bridge-Key` | header | string \| null |  |  |

响应状态：`200`, `422`

#### `GET` `/api/bridge/catalog`

**Bridge Catalog**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `X-Bridge-Key` | header | string \| null |  |  |

响应状态：`200`, `422`

#### `POST` `/api/bridge/knowledge/knowledge-coverage`

**Bridge Knowledge Coverage**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `X-Bridge-Key` | header | string \| null |  |  |

请求体（`application/json`）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `skills` | string[] |  | 待评估覆盖度的技能 （条数≥ 1，条数≤ 40） |
| `book_id` | string \| null |  | 限定在某本书内评估 |

响应状态：`200`, `422`

#### `POST` `/api/bridge/knowledge/prerequisite-analysis`

**Bridge Prerequisite Analysis**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `X-Bridge-Key` | header | string \| null |  |  |

请求体（`application/json`）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `entity_ids` | string[] |  | 目标实体 ID （条数≥ 1，条数≤ 40） |
| `max_depth` | integer |  | 前置依赖向上追溯的最大层数 （最小 1，最大 4，默认 `2`） |

响应状态：`200`, `422`

#### `POST` `/api/bridge/knowledge/resolve-skills`

**Bridge Resolve Skills**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `X-Bridge-Key` | header | string \| null |  |  |

请求体（`application/json`）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `skills` | string[] |  | 待解析的技能名列表 （条数≥ 1，条数≤ 40） |
| `book_id` | string \| null |  | 限定在某本书内解析 |
| `limit_per_skill` | integer |  | 每个技能返回的最大匹配实体数 （最小 1，最大 20，默认 `5`） |

响应状态：`200`, `422`


### chapters

#### `GET` `/api/books/{book_id}/chapters`

**Get Book Chapters**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |

响应状态：`200`, `422`

#### `GET` `/api/chapters/{chapter_id}/blocks`

**Get Chapter Blocks**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `chapter_id` | path | string | ✓ |  |
| `limit` | query | integer |  | 每页条数 |
| `offset` | query | integer |  | 偏移量 |

响应状态：`200`, `422`


### 系统（default）

#### `GET` `/api/ping`

**Ping**

响应状态：`200`


### entities

#### `GET` `/api/entities/{entity_id}`

**Entity Detail**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `entity_id` | path | string | ✓ |  |

响应状态：`200`, `422`

#### `PATCH` `/api/entities/{entity_id}/review`

**Entity Review**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `entity_id` | path | string | ✓ |  |

请求体（`application/json`）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `review_status` | string | ✓ | pending \| verified \| rejected |

响应状态：`200`, `422`

#### `PATCH` `/api/learning-dependencies/{dep_id}/review`

**Learning Dependency Review**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `dep_id` | path | string | ✓ |  |

请求体（`application/json`）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `review_status` | string | ✓ | pending \| verified \| rejected |

响应状态：`200`, `422`


### explore

#### `POST` `/api/explore`

**Post Explore**

请求体（`application/json`）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `query` | string | ✓ | 自然语言问题 （长度≥ 1，长度≤ 1000） |
| `book_ids` | string[] |  | 限定范围到这些书；空表示全部 |
| `options` | object |  | 检索与生成开关 |
| `options.include_graph` | boolean |  | 是否返回关系图谱 （默认 `True`） |
| `options.include_evidence` | boolean |  | 是否返回原文证据 （默认 `True`） |
| `options.expand_relations` | boolean |  | 是否按关系扩展邻居实体 （默认 `True`） |
| `options.max_hops` | integer |  | 图谱扩展跳数 （最小 0，最大 2，默认 `2`） |
| `options.max_nodes` | integer |  | 图谱最大节点数 （最小 5，最大 100，默认 `40`） |
| `options.include_images` | boolean |  | 是否做插图检索 （默认 `True`） |
| `options.compose_with_llm` | boolean |  | 是否用 LLM 组织回答（关闭则用模板拼装） （默认 `True`） |
| `options.image_limit` | integer |  | 返回插图上限 （最小 0，最大 16，默认 `6`） |

响应状态：`200`, `422`


### health

#### `GET` `/api/ready`

**Ready**

响应状态：`200`

#### `GET` `/health`

**Health**

响应状态：`200`


### model-routes

#### `GET` `/api/model-routes`

**Get Routes**

响应状态：`200`

#### `PUT` `/api/model-routes`

**Put Routes**

请求体（`application/json`）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `slots` | object | ✓ |  |

响应状态：`200`, `422`

#### `POST` `/api/model-routes/apply-recommended`

**Apply Recommended**

Apply free OmniRoute-first chains with local DeepSeek API key as last resort.

响应状态：`200`

#### `POST` `/api/model-routes/reset`

**Reset Routes**

响应状态：`200`


### search

#### `POST` `/api/search/hybrid`

**Post Hybrid Search**

请求体（`application/json`）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `query` | string | ✓ | （长度≥ 1，长度≤ 1000） |
| `book_ids` | string[] |  |  |
| `expand_relations` | boolean |  | （默认 `True`） |
| `max_nodes` | integer |  | （最小 5，最大 100，默认 `40`） |

响应状态：`200`, `422`

#### `POST` `/api/search/images`

**Post Image Search**

词义搜图：按 caption / vision 摘要做向量+关键词混合检索 IMAGE 块。

请求体（`application/json`）：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `query` | string | ✓ | （长度≥ 1，长度≤ 1000） |
| `book_ids` | string[] |  |  |
| `limit` | integer |  | （最小 1，最大 100，默认 `24`） |
| `context` | string[] |  | Optional context phrases (entity names, chapter hints) used to split/embed |
| `split_query` | boolean |  | Split user utterance into sub-queries before hybrid image search （默认 `True`） |

响应状态：`200`, `422`


### tasks

#### `GET` `/api/tasks`

**List Tasks**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `limit` | query | integer |  | 返回最近多少条任务 |

响应状态：`200`, `422`

#### `GET` `/api/tasks/{task_id}`

**Get Task Detail**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `task_id` | path | string | ✓ |  |

响应状态：`200`, `422`

#### `POST` `/api/tasks/{task_id}/cancel`

**Cancel Task**

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `task_id` | path | string | ✓ |  |

响应状态：`200`, `422`


### vision

#### `GET` `/api/vision/missing`

**List Missing Vision Images**

List IMAGE blocks that still need vision annotation (ops queue UI).

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `limit` | query | integer |  |  |
| `offset` | query | integer |  |  |

响应状态：`200`, `422`

#### `POST` `/api/vision/missing/{book_id}/{block_id}/annotate`

**Annotate Missing Figure**

Convenience wrapper: queue/run annotate for one backlog figure.

| 参数 | 位置 | 类型 | 必填 | 说明 |
|---|---|---|---|---|
| `book_id` | path | string | ✓ |  |
| `block_id` | path | string | ✓ |  |
| `tier` | query | string |  |  |
| `force` | query | boolean |  |  |
| `async_mode` | query | boolean |  |  |

响应状态：`200`, `422`

## 6. 响应示例

以下取自真实运行实例，长列表与长文本已截断，仅示意结构。


#### 书籍列表

`GET /api/books` — `data.items` 为书籍数组，`page/page_size/total` 为分页。

```json
{
  "id": "926b641c-05f7-4076-b163-4331e17804e2",
  "title": "pathology",
  "author": null,
  "status": "READY",
  "parse_status": "PARSED",
  "graph_status": "COMPLETED"
}
```

#### 桥接目录

`GET /api/bridge/catalog` — 学习端选书用，字段比 `/api/books` 更精简。

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "items": [
      {
        "id": "f6eb1896-9a06-43d8-bc14-cfb4edc26765",
        "title": "Hello-Agents-V1.0.3-20260717",
        "author": null,
        "category": "系统架构",
        "status": "READY",
        "graph_status": "COMPLETED",
        "entity_count": 145,
        "relation_count": 141,
        "unit_count": 204,
        "updated_at": "2026-12-07T09:16:51.521281Z"
      },
      "…（共 38 项）"
    ],
    "total": 38
  }
}
```

#### 书籍总览

`GET /api/bridge/books/{book_id}/overview` — 总览文本 + 核心实体 + 关系统计 + 目录树。

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "book_id": "f6eb1896-9a06-43d8-bc14-cfb4edc26765",
    "title": "Hello-Agents-V1.0.3-20260717",
    "overview_summary": "一本从零开始、理论与实战并重的智能体系统构建开源教材，系统覆盖智能体核心概念、经典范式、框架开发、记忆检索与上下文工程等关键技术。",
    "content_scope": "本书系统讲解智能体（AI Agent）的构建知识体系，涵盖智能体概念与分类、发展历史、大语言模型基础、经典范式（ReAct、Plan-and-Solve、Reflection）、低代码平台搭建、主流框架开发实践、自研框架构建、记忆与检索（RAG）、上下文工程，以及Agentic …",
    "goals": "面向对智能体开发感兴趣的开发者与技术爱好者，旨在填补系统性Agent知识缺口，帮助读者从原理到实践全面掌握智能体构建技能。学习目标包括：理解智能体核心概念与演进脉络，掌握低代码平台与代码框架的使用，学会上下文工程、记忆系统、协议与评估等关键技术，最终具备独立构建多智能体应用的能力…",
    "core_entities": [
      {
        "id": "7d7e88b6-eadd-4069-8c10-43f3ab01fc97",
        "name": "HelloAgents",
        "canonical_name": "helloagents",
        "entity_type": "Technology",
        "description": "本书自建的教学型智能体框架，强调功能完整性与学习友好性的平衡。",
        "degree": 11,
        "confidence": 0.9,
        "has_evidence": true,
        "aliases": [
          "HelloAgents 框架",
          "…（共 2 项）"
        ]
      },
      "…（共 24 项）"
    ],
    "relation_type_stats": [
      {
        "relation_type": "USES",
        "count": 70
      },
      "…（共 10 项）"
    ],
    "chapter_titles": [
      "根目录",
      "…（共 40 项）"
    ],
    "toc": [
      {
        "id": "37097dfd-f798-4919-9ede-91581e493320",
        "title": "第一章 初识智能体",
        "level": 1,
        "order_index": 22,
        "page_start": 10,
        "page_end": 29,
        "parent_id": null,
        "entity_count": 4,
        "block_count": 177,
        "summary": "本章为\"初识智能体\"，旨在帮助读者建立对智能体的系统认知。学习目标与核心要点如下：首先界定智能体的基本概念——通过传感器感知环境、通过执行器施加影响，\"感知—行动—反馈\"构成其行为基础。传统视角依次介绍简单反射智能体（条件—动作规则）、效用智能体（最大化期望效用）与学习智能体（通…",
        "sample_entities": [
          {
            "id": "fc1c3492-f38d-44f6-addb-51bc8e1d8788",
            "name": "PEAS 模型"
          },
          "…（共 4 项）"
        ],
        "children": [
          {
            "id": "7056bf36-9a54-4435-acd2-607fed0a6c4f",
            "title": "1.1 什么是智能体?",
            "level": 2,
            "order_index": 23,
            "page_start": 10,
            "page_end": 14,
            "parent_id": "37097dfd-f798-4919-9ede-91581e493320",
            "entity_count": 1,
            "block_count": 35,
            "summary": "本节\"什么是智能体？\"围绕智能体的本质定义、架构分类与新兴范式展开，旨在帮助学习者掌握智能体核心概念，理解传统智能体架构，为认识更前沿的智能体范式打下基础。首先，智能体的行为基础是\"感知—行动\"循环：通过传感器持续感知环境状态，通过执行器改变环境状态。传统视角下，简单反射智能体依…",
            "sample_entities": [
              "…"
            ],
            "children": []
          },
          "…（共 4 项）"
        ]
      },
      "…（共 16 项）"
    ],
    "thumbnail_edges": [
      {
        "id": "08663e5a-f2fb-4eec-93c6-7a72fcd3703d",
        "source_id": "fd1acf89-a869-4556-86ea-291c07fae066",
        "target_id": "6e4c28ab-5bd9-476e-b502-64acc2cf4745",
        "source_name": "NPC",
        "target_name": "SimpleAgent",
        "relation_type": "IS_A"
      },
      "…（共 18 项）"
    ],
    "stats": {
      "entity_count": 145,
      "relation_count": 141,
      "core_count": 24,
      "total_chapters": 423,
      "chapters_with_knowledge": 16,
      "has_overview": true
    }
  }
}
```

#### 目录树

`GET /api/bridge/books/{book_id}/toc` — `chapters` 为嵌套树，节点含实体/块计数与摘要。

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "book_id": "f6eb1896-9a06-43d8-bc14-cfb4edc26765",
    "title": "Hello-Agents-V1.0.3-20260717",
    "chapters": [
      {
        "id": "37097dfd-f798-4919-9ede-91581e493320",
        "title": "第一章 初识智能体",
        "level": 1,
        "order_index": 22,
        "page_start": 10,
        "page_end": 29,
        "parent_id": null,
        "entity_count": 4,
        "block_count": 177,
        "summary": "本章为\"初识智能体\"，旨在帮助读者建立对智能体的系统认知。学习目标与核心要点如下：首先界定智能体的基本概念——通过传感器感知环境、通过执行器施加影响，\"感知—行动—反馈\"构成其行为基础。传统视角依次介绍简单反射智能体（条件—动作规则）、效用智能体（最大化期望效用）与学习智能体（通…",
        "sample_entities": [
          {
            "id": "fc1c3492-f38d-44f6-addb-51bc8e1d8788",
            "name": "PEAS 模型"
          },
          "…（共 4 项）"
        ],
        "children": [
          {
            "id": "7056bf36-9a54-4435-acd2-607fed0a6c4f",
            "title": "1.1 什么是智能体?",
            "level": 2,
            "order_index": 23,
            "page_start": 10,
            "page_end": 14,
            "parent_id": "37097dfd-f798-4919-9ede-91581e493320",
            "entity_count": 1,
            "block_count": 35,
            "summary": "本节\"什么是智能体？\"围绕智能体的本质定义、架构分类与新兴范式展开，旨在帮助学习者掌握智能体核心概念，理解传统智能体架构，为认识更前沿的智能体范式打下基础。首先，智能体的行为基础是\"感知—行动\"循环：通过传感器持续感知环境状态，通过执行器改变环境状态。传统视角下，简单反射智能体依…",
            "sample_entities": [
              "…"
            ],
            "children": []
          },
          "…（共 4 项）"
        ]
      },
      "…（共 16 项）"
    ],
    "total_chapters": 423,
    "chapters_with_knowledge": 16,
    "stats": {
      "entity_linked": 142,
      "root_count": 16,
      "mode": "db_chapter_tree"
    }
  }
}
```

#### 知识包

`POST /api/bridge/books/{book_id}/knowledge-pack` — 分页返回实体及其知识单元/关系/证据。

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "book_id": "f6eb1896-9a06-43d8-bc14-cfb4edc26765",
    "title": "Hello-Agents-V1.0.3-20260717",
    "overview_summary": "一本从零开始、理论与实战并重的智能体系统构建开源教材，系统覆盖智能体核心概念、经典范式、框架开发、记忆检索与上下文工程等关键技术。",
    "content_scope": "本书系统讲解智能体（AI Agent）的构建知识体系，涵盖智能体概念与分类、发展历史、大语言模型基础、经典范式（ReAct、Plan-and-Solve、Reflection）、低代码平台搭建、主流框架开发实践、自研框架构建、记忆与检索（RAG）、上下文工程，以及Agentic …",
    "goals": "面向对智能体开发感兴趣的开发者与技术爱好者，旨在填补系统性Agent知识缺口，帮助读者从原理到实践全面掌握智能体构建技能。学习目标包括：理解智能体核心概念与演进脉络，掌握低代码平台与代码框架的使用，学会上下文工程、记忆系统、协议与评估等关键技术，最终具备独立构建多智能体应用的能力…",
    "page": 1,
    "page_size": 2,
    "total_entities": 145,
    "has_more": true,
    "pack_version": "305f49d3880e4799",
    "generated_at": "2026-12-08T09:14:20.199872Z",
    "entities": [
      {
        "id": "eb95f2d2-8ae5-4909-a4cd-23274d7b8038",
        "name": "AST 匹配",
        "canonical_name": "ast 匹配",
        "entity_type": "Algorithm",
        "description": "把函数调用解析为抽象语法树再比较结构与节点值，可容忍参数顺序和等价表达式差异。",
        "aliases": [
          "抽象语法树匹配",
          "…（共 3 项）"
        ],
        "domain": "评估方法",
        "origin": "source_based",
        "confidence": 0.9,
        "has_evidence": true,
        "text_summary": "该段以函数调用解析为抽象语法树为例，用符号表示语法树等价，并给出两个语法树等价的三个核心条件：函数名须完全一致（精确匹配）、参数键值对集合相等（忽略顺序）、每个参数值在语义上等价（如 2+3 等价于 5）。随后说明具体匹配过程：函数名要求字符串精确匹配，get_weather 与…",
        "units": [
          {
            "id": "ce2c89cd-e05f-4936-92c9-ba63b5d81d11",
            "unit_type": "definition",
            "title": "什么是 AST 匹配",
            "content": "AST 匹配是一种评估方法：将模型生成的函数调用解析为抽象语法树，再与参考答案的语法树在结构与节点值层面进行比较，从而判断调用是否正确。",
            "origin": "llm_supplemented",
            "confidence": 0.55
          },
          "…（共 6 项）"
        ],
        "…": "（另有 2 个字段）"
      },
      "…（共 2 项）"
    ],
    "…": "（另有 5 个字段）"
  }
}
```

#### 知识检索

`POST /api/bridge/books/{book_id}/retrieve` — `compose_with_llm=false` 时只有结构化依据。

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "query": {
      "original": "什么是 ReAct 范式",
      "intent": {
        "subject": "ReAct / 范式",
        "subjects": [
          "ReAct",
          "…（共 2 项）"
        ],
        "focus": "definition",
        "needs_evidence": true
      }
    },
    "status": "ok",
    "answer": {
      "summary": "围绕「什么是 ReAct 范式」，知识库匹配到：ReAct、ReActAgent、预训练-微调范式、Plan-and-Solve、Agentic RL。解释仅基于已检索到的知识单元、描述与证据。",
      "bullets": [
        "ReAct：将推理与行动交错的经典智能体范式，通过思考-行动-观察循环边想边做。",
        "…（共 7 项）"
      ],
      "grounded": true,
      "status": "ok",
      "composed_by": "template",
      "figure_refs": []
    },
    "knowledge": [
      {
        "entity": {
          "id": "78bc5eae-aa7c-43a3-8785-db86b41bf477",
          "name": "ReAct",
          "canonical_name": "react",
          "entity_type": "Method",
          "description": "将推理与行动交错的经典智能体范式，通过思考-行动-观察循环边想边做。",
          "confidence": 0.9,
          "has_evidence": true,
          "extraction_run_id": "53eba8e5-5730-47a6-9f28-9cdabe6ae6d8",
          "domain": "智能体",
          "aliases": [
            "Reasoning and Acting",
            "…（共 3 项）"
          ],
          "origin": "source_based",
          "review_status": "pending",
          "…": "（另有 1 个字段）"
        },
        "match_reasons": [
          "exact_name",
          "…（共 3 项）"
        ],
        "score": 27.5,
        "knowledge_units": [],
        "role": "core"
      },
      "…（共 40 项）"
    ],
    "graph": {
      "nodes": [
        {
          "id": "0742ac32-6c5c-43b9-86b6-72cc216b1391",
          "name": "好感度系统",
          "canonical_name": "好感度系统",
          "entity_type": "Concept",
          "description": "通过量化 NPC 与玩家的关系分数并映射为等级，使 NPC 回复风格随互动变化的机制。",
          "confidence": 0.9,
          "has_evidence": true,
          "extraction_run_id": "53eba8e5-5730-47a6-9f28-9cdabe6ae6d8",
          "domain": "游戏开发",
          "aliases": [
            "Affinity System",
            "…（共 3 项）"
          ],
          "origin": "source_based",
          "review_status": "pending",
          "…": "（另有 1 个字段）"
        },
        "…（共 40 项）"
      ],
      "edges": [
        {
          "id": "09ed4dc2-e328-4e53-bb71-30686af61372",
          "source_id": "4586cf33-f2c6-472b-8af2-b4616b1be0c8",
          "target_id": "2db171f7-0238-443a-8db0-73c67a17cc41",
          "source_name": "DeepSpeed ZeRO",
          "target_name": "Agentic RL",
          "relation_type": "USES",
          "description": "Agentic RL大模型训练可使用DeepSpeed ZeRO分片降低显存",
          "confidence": 0.9,
          "has_evidence": true,
          "origin": "source_based",
          "review_status": "pending"
        },
        "…（共 39 项）"
      ],
      "total_nodes": 40,
      "total_edges": 39
    },
    "evidence": [
      {
        "id": "01639037-cedd-4f88-9159-7362fbe4c74f",
        "book_id": "f6eb1896-9a06-43d8-bc14-cfb4edc26765",
        "chapter_id": "777217c7-77cd-4fcd-be65-d6341bd049b0",
        "block_id": "a6c5f40e-4f73-4c73-8343-629e18781da8",
        "entity_id": "249e5bcd-6618-403a-b8b2-7adfd0a8e44d",
        "relation_id": null,
        "page_number": 42,
        "quote": "强化学习（Reinforcement Learning, RL）正是专注于解决序贯决策问题的学习范式。",
        "source_type": "block_quote",
        "bbox": [
          0.117,
          "…（共 4 项）"
        ],
        "coord_system": "mineru"
      },
      "…（共 40 项）"
    ],
    "images": [],
    "related_questions": [
      "什么是ReAct？",
      "…（共 4 项）"
    ],
    "retrieval": {
      "modes": [
        "entity_name_alias",
        "…（共 5 项）"
      ],
      "entity_hits": 4,
      "unit_hits": 2,
      "block_hits": 62,
      "image_hits": 0,
      "image_queries": [],
      "expanded_nodes": 40,
      "evidence_count": 40,
      "book_scope": [
        "Hello-Agents-V1.0.3-20260717"
      ]
    },
    "entities": {
      "78bc5eae-aa7c-43a3-8785-db86b41bf477": {
        "id": "78bc5eae-aa7c-43a3-8785-db86b41bf477",
        "name": "ReAct",
        "canonical_name": "react",
        "entity_type": "Method",
        "description": "将推理与行动交错的经典智能体范式，通过思考-行动-观察循环边想边做。",
        "confidence": 0.9,
        "has_evidence": true,
        "extraction_run_id": "53eba8e5-5730-47a6-9f28-9cdabe6ae6d8",
        "domain": "智能体",
        "aliases": [
          "Reasoning and Acting",
          "…（共 3 项）"
        ],
        "origin": "source_based",
        "review_status": "pending",
        "…": "（另有 5 个字段）"
      },
      "20c8f0bd-02f4-4111-a89c-b4e9ba736cdb": {
        "id": "20c8f0bd-02f4-4111-a89c-b4e9ba736cdb",
        "name": "ReActAgent",
        "canonical_name": "reactagent",
        "entity_type": "Technology",
        "description": "将 ReAct 范式框架化的智能体类，执行思考-行动-观察循环并支持工具调用。",
        "confidence": 0.9,
        "has_evidence": true,
        "extraction_run_id": "53eba8e5-5730-47a6-9f28-9cdabe6ae6d8",
        "domain": "智能体框架",
        "aliases": [
          "框架化 ReAct 智能体",
          "…（共 2 项）"
        ],
        "origin": "source_based",
        "review_status": "pending",
        "…": "（另有 5 个字段）"
      },
      "7bd88922-8407-4cca-88bd-b0f76a6c6692": {
        "id": "7bd88922-8407-4cca-88bd-b0f76a6c6692",
        "name": "预训练-微调范式",
        "canonical_name": "预训练-微调范式",
        "entity_type": "Method",
        "description": "先在海量通用语料上自监督预训练，再针对下游任务微调的两阶段训练范式。",
        "confidence": 0.9,
        "has_evidence": true,
        "extraction_run_id": "53eba8e5-5730-47a6-9f28-9cdabe6ae6d8",
        "domain": "机器学习",
        "aliases": [
          "Pre-training, Fine-tuning",
          "…（共 3 项）"
        ],
        "origin": "source_based",
        "review_status": "pending",
        "…": "（另有 5 个字段）"
      },
      "d4b98df4-38da-4fd4-b2b2-89256c777851": {
        "id": "d4b98df4-38da-4fd4-b2b2-89256c777851",
        "name": "Plan-and-Solve",
        "canonical_name": "plan-and-solve",
        "entity_type": "Method",
        "description": "先规划后执行的范式：先生成完整行动计划，再逐步执行。",
        "confidence": 0.9,
        "has_evidence": true,
        "extraction_run_id": "53eba8e5-5730-47a6-9f28-9cdabe6ae6d8",
        "domain": "智能体",
        "aliases": [
          "Plan and Solve",
          "…（共 3 项）"
        ],
        "origin": "source_based",
        "review_status": "pending",
        "…": "（另有 5 个字段）"
      },
      "2db171f7-0238-443a-8db0-73c67a17cc41": {
        "id": "2db171f7-0238-443a-8db0-73c67a17cc41",
        "name": "Agentic RL",
        "canonical_name": "agentic rl",
        "entity_type": "Method",
        "description": "把 LLM 视为可学习策略并嵌入感知-决策-执行循环，用强化学习优化多步任务表现。",
        "confidence": 0.9,
        "has_evidence": true,
        "extraction_run_id": "53eba8e5-5730-47a6-9f28-9cdabe6ae6d8",
        "domain": "强化学习",
        "aliases": [
          "智能体强化学习",
          "…（共 3 项）"
        ],
        "origin": "source_based",
        "review_status": "pending",
        "…": "（另有 5 个字段）"
      },
      "75930b25-560f-4f2c-b99b-60cf6c780f34": {
        "id": "75930b25-560f-4f2c-b99b-60cf6c780f34",
        "name": "AgentScope",
        "canonical_name": "agentscope",
        "entity_type": "Technology",
        "description": "面向大规模、高可靠性多智能体应用的工程化平台，内置分布式部署与容错能力。",
        "confidence": 0.9,
        "has_evidence": true,
        "extraction_run_id": "53eba8e5-5730-47a6-9f28-9cdabe6ae6d8",
        "domain": "多智能体框架",
        "aliases": [
          "AgentScope 框架",
          "…（共 2 项）"
        ],
        "origin": "source_based",
        "review_status": "pending",
        "…": "（另有 5 个字段）"
      },
      "249e5bcd-6618-403a-b8b2-7adfd0a8e44d": {
        "id": "249e5bcd-6618-403a-b8b2-7adfd0a8e44d",
        "name": "强化学习",
        "canonical_name": "强化学习",
        "entity_type": "Theory",
        "description": "智能体通过与环境交互、在试错中最大化长期奖励来学习序贯决策的范式。",
        "confidence": 0.9,
        "has_evidence": true,
        "extraction_run_id": "53eba8e5-5730-47a6-9f28-9cdabe6ae6d8",
        "domain": "机器学习",
        "aliases": [
          "Reinforcement Learning",
          "…（共 3 项）"
        ],
        "origin": "source_based",
        "review_status": "pending",
        "…": "（另有 5 个字段）"
      },
      "3f4f08f4-95cb-4cf9-898d-52436a369baa": {
        "id": "3f4f08f4-95cb-4cf9-898d-52436a369baa",
        "name": "联结主义",
        "canonical_name": "联结主义",
        "entity_type": "Theory",
        "description": "以神经网络和从数据中学习权重为核心的 AI 流派，擅长感知但通常不透明。",
        "confidence": 0.9,
        "has_evidence": true,
        "extraction_run_id": "53eba8e5-5730-47a6-9f28-9cdabe6ae6d8",
        "domain": "人工智能",
        "aliases": [
          "Connectionism",
          "…（共 3 项）"
        ],
        "origin": "source_based",
        "review_status": "pending",
        "…": "（另有 5 个字段）"
      }
    },
    "book_id": "f6eb1896-9a06-43d8-bc14-cfb4edc26765",
    "title": "Hello-Agents-V1.0.3-20260717",
    "…": "（另有 1 个字段）"
  }
}
```

#### 知识探索

`POST /api/explore` — 交互式问答，含意图解析、关系子图、推荐追问。

```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "query": {
      "original": "什么是 ReAct 范式",
      "intent": {
        "subject": "ReAct / 范式",
        "subjects": [
          "ReAct",
          "…（共 2 项）"
        ],
        "focus": "definition",
        "needs_evidence": true
      }
    },
    "status": "ok",
    "answer": {
      "summary": "围绕「什么是 ReAct 范式」，知识库匹配到：BC范式、ReAct、范式、ReActAgent、预训练-微调范式。解释仅基于已检索到的知识单元、描述与证据。",
      "bullets": [
        "BC范式：BC范式（BCNF）通常被认为是第三范式（3NF）的改进形式。",
        "…（共 7 项）"
      ],
      "grounded": true,
      "status": "ok",
      "composed_by": "template",
      "figure_refs": []
    },
    "knowledge": [
      {
        "entity": {
          "id": "48bdea59-931d-437c-908b-3a387dc6834c",
          "name": "BC范式",
          "canonical_name": "bc范式",
          "entity_type": "Concept",
          "description": "第三范式的改进，要求每个函数依赖的决定因素都包含码。",
          "confidence": 0.9,
          "has_evidence": true,
          "extraction_run_id": "6f165f2d-be1f-4df6-a79d-ee2b4e88109d",
          "domain": "数据库",
          "aliases": [
            "BCNF",
            "…（共 2 项）"
          ],
          "origin": "source_based",
          "review_status": "pending",
          "…": "（另有 1 个字段）"
        },
        "match_reasons": [
          "name_contains",
          "…（共 4 项）"
        ],
        "score": 24.5,
        "knowledge_units": [
          {
            "id": "523b04fb-c3a0-4736-bdec-ca64bb0804f1",
            "entity_id": "48bdea59-931d-437c-908b-3a387dc6834c",
            "unit_type": "common_mistake",
            "title": "常见误区：把3NF等同于BCNF",
            "content": "不要把“满足3NF”直接等同于“满足BCNF”。BCNF是3NF的改进，两者并不等价；BCNF要求每个函数依赖的决定因素都包含码，判定条件比3NF更严格。",
            "difficulty": "中等",
            "origin": "llm_supplemented",
            "review_status": "pending",
            "confidence": 0.55
          },
          "…（共 6 项）"
        ],
        "role": "core"
      },
      "…（共 40 项）"
    ],
    "graph": {
      "nodes": [
        {
          "id": "0742ac32-6c5c-43b9-86b6-72cc216b1391",
          "name": "好感度系统",
          "canonical_name": "好感度系统",
          "entity_type": "Concept",
          "description": "通过量化 NPC 与玩家的关系分数并映射为等级，使 NPC 回复风格随互动变化的机制。",
          "confidence": 0.9,
          "has_evidence": true,
          "extraction_run_id": "53eba8e5-5730-47a6-9f28-9cdabe6ae6d8",
          "domain": "游戏开发",
          "aliases": [
            "Affinity System",
            "…（共 3 项）"
          ],
          "origin": "source_based",
          "review_status": "pending",
          "…": "（另有 1 个字段）"
        },
        "…（共 40 项）"
      ],
      "edges": [
        {
          "id": "319b42b1-4b4f-4628-8433-897cb8a0c90b",
          "source_id": "f23f7107-64a8-4ca3-85ee-6bc36c5d347b",
          "target_id": "1cd1a3e4-5db7-4be7-993c-a77eebb053aa",
          "source_name": "第三范式",
          "target_name": "范式",
          "relation_type": "IS_A",
          "description": "第三范式是范式级别之一。",
          "confidence": 0.9,
          "has_evidence": true,
          "origin": "source_based",
          "review_status": "pending"
        },
        "…（共 36 项）"
      ],
      "total_nodes": 40,
      "total_edges": 36
    },
    "evidence": [
      {
        "id": "2da85652-bdfc-49a5-8ffe-4a1322527773",
        "book_id": "81a95c9f-872d-46cc-97f0-f92bd10575d0",
        "chapter_id": "7f5f40fa-0ce3-4714-928a-138950ef168f",
        "block_id": "14db0302-944b-4f18-89a0-48c222f6677d",
        "entity_id": "f23f7107-64a8-4ca3-85ee-6bc36c5d347b",
        "relation_id": null,
        "page_number": 62,
        "quote": "这种关系是 3NF",
        "source_type": "block_quote",
        "bbox": [
          0.149,
          "…（共 4 项）"
        ],
        "coord_system": "mineru"
      },
      "…（共 40 项）"
    ],
    "images": [],
    "related_questions": [
      "什么是BC范式？",
      "…（共 5 项）"
    ],
    "retrieval": {
      "modes": [
        "entity_name_alias",
        "…（共 5 项）"
      ],
      "entity_hits": 10,
      "unit_hits": 20,
      "block_hits": 78,
      "image_hits": 0,
      "image_queries": [],
      "expanded_nodes": 40,
      "evidence_count": 40,
      "book_scope": []
    },
    "entities": {
      "48bdea59-931d-437c-908b-3a387dc6834c": {
        "id": "48bdea59-931d-437c-908b-3a387dc6834c",
        "name": "BC范式",
        "canonical_name": "bc范式",
        "entity_type": "Concept",
        "description": "第三范式的改进，要求每个函数依赖的决定因素都包含码。",
        "confidence": 0.9,
        "has_evidence": true,
        "extraction_run_id": "6f165f2d-be1f-4df6-a79d-ee2b4e88109d",
        "domain": "数据库",
        "aliases": [
          "BCNF",
          "…（共 2 项）"
        ],
        "origin": "source_based",
        "review_status": "pending",
        "…": "（另有 5 个字段）"
      },
      "78bc5eae-aa7c-43a3-8785-db86b41bf477": {
        "id": "78bc5eae-aa7c-43a3-8785-db86b41bf477",
        "name": "ReAct",
        "canonical_name": "react",
        "entity_type": "Method",
        "description": "将推理与行动交错的经典智能体范式，通过思考-行动-观察循环边想边做。",
        "confidence": 0.9,
        "has_evidence": true,
        "extraction_run_id": "53eba8e5-5730-47a6-9f28-9cdabe6ae6d8",
        "domain": "智能体",
        "aliases": [
          "Reasoning and Acting",
          "…（共 3 项）"
        ],
        "origin": "source_based",
        "review_status": "pending",
        "…": "（另有 5 个字段）"
      },
      "1cd1a3e4-5db7-4be7-993c-a77eebb053aa": {
        "id": "1cd1a3e4-5db7-4be7-993c-a77eebb053aa",
        "name": "范式",
        "canonical_name": "范式",
        "entity_type": "Concept",
        "description": "关系模型满足的确定约束条件，按级别可分为1NF、2NF、3NF、BCNF等。",
        "confidence": 0.9,
        "has_evidence": true,
        "extraction_run_id": "6f165f2d-be1f-4df6-a79d-ee2b4e88109d",
        "domain": "数据库",
        "aliases": [
          "NF",
          "…（共 2 项）"
        ],
        "origin": "source_based",
        "review_status": "pending",
        "…": "（另有 5 个字段）"
      },
      "20c8f0bd-02f4-4111-a89c-b4e9ba736cdb": {
        "id": "20c8f0bd-02f4-4111-a89c-b4e9ba736cdb",
        "name": "ReActAgent",
        "canonical_name": "reactagent",
        "entity_type": "Technology",
        "description": "将 ReAct 范式框架化的智能体类，执行思考-行动-观察循环并支持工具调用。",
        "confidence": 0.9,
        "has_evidence": true,
        "extraction_run_id": "53eba8e5-5730-47a6-9f28-9cdabe6ae6d8",
        "domain": "智能体框架",
        "aliases": [
          "框架化 ReAct 智能体",
          "…（共 2 项）"
        ],
        "origin": "source_based",
        "review_status": "pending",
        "…": "（另有 5 个字段）"
      },
      "7bd88922-8407-4cca-88bd-b0f76a6c6692": {
        "id": "7bd88922-8407-4cca-88bd-b0f76a6c6692",
        "name": "预训练-微调范式",
        "canonical_name": "预训练-微调范式",
        "entity_type": "Method",
        "description": "先在海量通用语料上自监督预训练，再针对下游任务微调的两阶段训练范式。",
        "confidence": 0.9,
        "has_evidence": true,
        "extraction_run_id": "53eba8e5-5730-47a6-9f28-9cdabe6ae6d8",
        "domain": "机器学习",
        "aliases": [
          "Pre-training, Fine-tuning",
          "…（共 3 项）"
        ],
        "origin": "source_based",
        "review_status": "pending",
        "…": "（另有 5 个字段）"
      },
      "eb24a861-70f6-48ff-842f-0d392ef22d70": {
        "id": "eb24a861-70f6-48ff-842f-0d392ef22d70",
        "name": "第一范式",
        "canonical_name": "第一范式",
        "entity_type": "Concept",
        "description": "最低的规范化要求，属性不可再分。",
        "confidence": 0.9,
        "has_evidence": true,
        "extraction_run_id": "6f165f2d-be1f-4df6-a79d-ee2b4e88109d",
        "domain": "数据库",
        "aliases": [
          "1NF",
          "…（共 2 项）"
        ],
        "origin": "source_based",
        "review_status": "pending",
        "…": "（另有 5 个字段）"
      },
      "c7eb33dc-d163-4182-ba96-467c2f652872": {
        "id": "c7eb33dc-d163-4182-ba96-467c2f652872",
        "name": "第二范式",
        "canonical_name": "第二范式",
        "entity_type": "Concept",
        "description": "属于1NF且所有非主属性都完全依赖于主属性的关系模式。",
        "confidence": 0.9,
        "has_evidence": true,
        "extraction_run_id": "6f165f2d-be1f-4df6-a79d-ee2b4e88109d",
        "domain": "数据库",
        "aliases": [
          "2NF",
          "…（共 2 项）"
        ],
        "origin": "source_based",
        "review_status": "pending",
        "…": "（另有 5 个字段）"
      },
      "f23f7107-64a8-4ca3-85ee-6bc36c5d347b": {
        "id": "f23f7107-64a8-4ca3-85ee-6bc36c5d347b",
        "name": "第三范式",
        "canonical_name": "第三范式",
        "entity_type": "Concept",
        "description": "属于2NF且每个非主属性不传递依赖于主属性的关系模式。",
        "confidence": 0.9,
        "has_evidence": true,
        "extraction_run_id": "6f165f2d-be1f-4df6-a79d-ee2b4e88109d",
        "domain": "数据库",
        "aliases": [
          "3NF",
          "…（共 2 项）"
        ],
        "origin": "source_based",
        "review_status": "pending",
        "…": "（另有 5 个字段）"
      }
    }
  }
}
```

#### 任务列表

`GET /api/tasks` — 列表不含 `logs`；详情 `/api/tasks/{id}` 才带日志。

```json
{
  "code": 0,
  "message": "ok",
  "data": [
    {
      "id": "8e643264-3533-4574-8cda-51a3ac884425",
      "book_id": "926b641c-05f7-4076-b163-4331e17804e2",
      "task_type": "EXTRACT_GRAPH",
      "celery_task_id": "bcd48880-1d20-4530-8884-c6b8b69d45d3",
      "status": "COMPLETED",
      "stage": "done",
      "progress": 100,
      "engine_name": "docling-graph",
      "engine_version": null,
      "params": {
        "mode": "relations_only",
        "triggered_by": "extract_relations",
        "persist_stats": {
          "mode": "relations_only",
          "entities": 229,
          "evidence": 200,
          "relations": 200,
          "artifact_key": "graphs/926b641c-05f7-4076-b163-4331e17804e2/e7e12a03-546a-4c5f-80fa-c62333ce93c8/extract.json",
          "graph_run_id": "e7e12a03-546a-4c5f-80fa-c62333ce93c8",
          "entities_matched": 229,
          "related_to_count": 0,
          "learning_dependencies": 1
        }
      },
      "error_message": null,
      "started_at": null,
      "…": "（另有 3 个字段）"
    },
    "…（共 2 项）"
  ]
}
```
