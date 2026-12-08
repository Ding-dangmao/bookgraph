# BookGraph

AI Book Parsing & Knowledge Graph Platform

将 PDF / EPUB 书籍解析为章节结构、知识实体、关系图谱，并支持原文溯源。

核心引擎：

- **MinerU**：文档解析
- **Docling-Graph**：实体关系抽取

第一版图谱数据持久化在 PostgreSQL，前端用 Cytoscape.js 展示（无 Neo4j）。

## 架构

模块化单体：`Vue3 前端` → `FastAPI` → `PostgreSQL / Redis / MinIO`，异步任务由 `Celery Worker` 执行，通过 Adapter 接入 MinerU 与 Docling-Graph。

## 端口（避开本机已占用端口）

| 服务 | 端口 |
|------|------|
| Frontend | 5180 |
| Backend API | 8088 |
| MinIO API / Console | 9000 / 9001 |
| MinerU API（profile） | 18000 |

本机已有 PostgreSQL `:5432` 与 Redis `:6379`，Compose **不**再启动这两个服务。  
若 Redis 启用了 `requirepass`，请在 `.env` 中写成 `redis://:密码@host.docker.internal:6379/0`。

## 快速启动（P0）

```bash
cp .env.example .env   # 已有 .env 可跳过，填入本机 DB 密码
docker compose up -d --build
docker compose exec backend alembic upgrade head
curl http://127.0.0.1:8088/health
# 前端: http://127.0.0.1:5180
```

MinerU：

```bash
docker compose --profile mineru up -d --build
curl http://127.0.0.1:18000/v1/health
```

当前默认 `flash` + `ocr_mode=txt`。解析完成后若配置了 `DEEPSEEK_API_KEY`，会再用 DeepSeek OCR 补回被 Flash 丢掉的行内公式（如 `$A^{*}$`）。书籍管理页可点击「解析」。

## 阶段计划

| 阶段 | 内容 |
|------|------|
| P0 | 项目骨架、Docker、数据库 |
| P1 | 上传与书籍管理 |
| P2 | MinerU 接入（当前） |
| P3 | 章节与原文展示 |
| P4 | Docling-Graph 接入 |
| P5 | 原文溯源 |
| P6 | 图谱可视化 |
| P7 | 多书知识融合 |
| P8 | AI 阅读问答 |
| P9 | 知识增强 V1+V2（模型分层、抽取标准化、知识单元、审核） |
| P10 | Knowledge Explorer 交互原型（listen/accept 标杆页） |
| P11 | V3 真实知识检索：POST /api/explore + Explorer 接入 |
| P12 | 混合检索：本地 BGE-M3 + pgvector + RRF |
| P13 | TOPC 转义层：`/api/bridge` catalog / overview / knowledge-pack / retrieve（见 `docs/design/P13_TOPC_Bridge.md`） |
| P14 | TOPC 统一账号登录 + 本地扩展属性 + Nacos 注册 `bookgraph-api`（见 `docs/design/P14_TOPC_Auth_Nacos.md`） |

## 目录结构

```
book/
├── backend/              # FastAPI + Celery（api / services / models / schemas / adapters / workers）
├── frontend/             # Vue 3 + TypeScript
├── migrations/           # Alembic 迁移
├── docker/               # 容器构建与配置
├── embedding_service/    # BGE-M3 embedding 服务
├── scripts/              # 脚本（见 scripts/README.md）
│   ├── ops/              # 宿主机运维脚本（含绝对路径）
│   └── scratch/          # 一次性诊断脚本（历史留档，非运行必需）
├── tests/                # pytest
│   ├── api/              # 接口测试
│   └── unit/             # 单元测试
├── storage/              # 运行期存储挂载点（内容不入库）
├── docs/                 # 文档（见 docs/README.md）
│   ├── API.md
│   ├── architecture/
│   ├── design/
│   ├── operations/
│   └── acceptance/
├── docker-compose.yml
├── alembic.ini
└── .env.example
```

本地克隆后不入库的目录（`.gitignore`）：`data/`（模型/实验数据）、`_refs/`、
`node_modules/`、`.venv/`、`.env`、`config.yaml`。

## 文档

文档入口：[`docs/README.md`](docs/README.md)（按 接口 / 架构 / 设计 / 运维 / 验收 分类）。

| 文档 | 内容 |
|---|---|
| [`docs/API.md`](docs/API.md) | **完整接口文档**：鉴权、异步任务模型、接口明细与真实响应示例 |
| [`docs/architecture/部署架构与拓扑.md`](docs/architecture/部署架构与拓扑.md) | 部署拓扑与服务依赖 |
| [`docs/operations/服务重启与恢复记录.md`](docs/operations/服务重启与恢复记录.md) | 重启/恢复操作记录 |
| [`docs/operations/P17_辅助GPU部署.md`](docs/operations/P17_辅助GPU部署.md) | 辅助 GPU 节点部署 |
| [`docs/design/DocLayout优化.md`](docs/design/DocLayout优化.md) | DocLayout 版面优化 |
| [`docs/design/TOC目录引导划章.md`](docs/design/TOC目录引导划章.md) | 目录引导划章设计 |
| [`docs/architecture/nacos/`](docs/architecture/nacos/) | Nacos 配置样例 |

在线接口文档：服务启动后访问 `http://<host>:8088/docs`（Swagger UI）。

## 测试

```bash
pip install -r backend/requirements.txt -r backend/requirements-dev.txt
python -m pytest tests -q
```

## 开发纪律


- 不要把项目做成普通 RAG 聊天框。
- 业务代码不直接依赖 MinerU 原始 JSON；经 Unified Document Adapter。
- 知识点必须保留证据；禁止伪造出处。
- 按阶段验收，先跑通解析→统一模型→图谱→溯源再做复杂 UI。

## 许可证

本项目以 **Apache License 2.0** 发布，详见 [`LICENSE`](LICENSE)。

```
Copyright 2026 Ding-dangmao

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
```

第三方组件、模型与服务的来源及许可，见 [`NOTICE`](NOTICE) 与
[`docs/资源来源与许可.md`](docs/资源来源与许可.md)。

### 关于 DocLayout-YOLO（AGPL-3.0）

本项目运行时通过 HTTP 调用独立的 DocLayout-YOLO 服务，其服务端脚本依赖
AGPL-3.0 的 `ultralytics`，**已移出本仓库**（单独部署于 GPU 节点），因此
本仓库源码本身不含 AGPL 组件。

若将该服务对外提供，需按 AGPL-3.0 第 13 条履行源码提供义务，或向
Ultralytics 购买商业授权。详见文档中的风险说明。
