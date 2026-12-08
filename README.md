# BookGraph

把 PDF / EPUB 教材解析成可检索、可溯源、可视化的知识图谱。

`上传 → 目录校对 → 正文解析 ∥ 抽图 → 视觉标注 → 知识抽取 → 体系重构 → 向量索引`

| 书籍管理 | 书籍阅读 |
|---|---|
| ![书籍管理](docs/screenshots/01-books.webp) | ![书籍阅读](docs/screenshots/02-reader.webp) |

| 知识探索 | 知识图谱 |
|---|---|
| ![知识探索](docs/screenshots/03-explore.webp) | ![知识图谱](docs/screenshots/04-graph.webp) |

| Vision 队列 | 模型浏览 |
|---|---|
| ![Vision 队列](docs/screenshots/05-vision.webp) | ![模型浏览](docs/screenshots/06-models.webp) |

更多说明见 [`docs/项目介绍.md`](docs/项目介绍.md)。

## 1. 准备

- 安装 Docker 与 Docker Compose。
- 在本机准备好 PostgreSQL（库名 `book`）与 Redis；Compose 不启动这两个服务。
- 需要 MinerU 解析时，再准备它的运行环境。

## 2. 配置

```bash
cp .env.example .env
```

改 `.env` 里这几项，其余保持默认即可：

| 变量 | 填法 |
|---|---|
| `DATABASE_URL` | `postgresql+psycopg://<用户>:<密码>@host.docker.internal:5432/book` |
| `REDIS_URL` | `redis://<密码>@host.docker.internal:6379/0`，无密码写 `redis://host.docker.internal:6379/0` |
| `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND` | 同上，末尾分别用 `/0`、`/1` |
| `MINIO_SECRET_KEY` | 换掉默认值 |
| `DEEPSEEK_API_KEY` | 需要补全行内公式时填 |
| `TOPC_ACCOUNT_BASE_URL` | 需要统一账号登录时填，不填则登录不可用 |
| `NACOS_*` | 需要服务注册时填；`NACOS_ENABLED=false` 时可全部留空 |

## 3. 启动

```bash
docker compose up -d --build
docker compose exec backend alembic upgrade head
```

## 4. 验证

```bash
curl http://127.0.0.1:8088/health
```

浏览器打开 `http://127.0.0.1:5180`。端口：

| 服务 | 端口 |
|---|---|
| 前端 | 5180 |
| 后端 | 8088 |
| MinIO API / 控制台 | 9000 / 9001 |
| MinerU | 18000 |

## 5. 启用 MinerU

```bash
docker compose --profile mineru up -d --build
curl http://127.0.0.1:18000/v1/health
```

## 6. 上传并解析

1. 打开 `http://127.0.0.1:5180`。
2. 进入书籍管理，上传 PDF / EPUB。
3. 点「解析」，任务完成后查看章节与图谱。

`AUTO_PARSE_ON_UPLOAD`、`AUTO_EXTRACT_ON_PARSE`、`AUTO_RESTRUCTURE_AFTER_EXTRACT`、
`AUTO_EMBED_ON_PARSE` 为 `true` 时自动串联，置 `false` 改为手动点按钮。

## 7. 接口调试

启动后端后访问 `http://127.0.0.1:8088/docs`。

## 8. 测试

```bash
pip install -r backend/requirements.txt -r backend/requirements-dev.txt
python -m pytest tests -q
```

## 9. 停止

```bash
docker compose down
```

## 文档

| 文档 | 内容 |
|---|---|
| [`docs/项目介绍.md`](docs/项目介绍.md) | 功能、截图、技术栈与设计取舍 |
| [`docs/API.md`](docs/API.md) | 接口明细与调用示例 |
| [`docs/资源来源与许可.md`](docs/资源来源与许可.md) | 资源下载、校验步骤与许可待办 |

## 许可

Apache License 2.0，见 [`LICENSE`](LICENSE)。第三方归属见 [`NOTICE`](NOTICE)。
对外提供服务前，按 [`docs/资源来源与许可.md`](docs/资源来源与许可.md) 第 5 节处理。
