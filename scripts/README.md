# 脚本

分三层，按「可移植性」区分。根目录下的脚本是项目工具，`ops/` 与 `scratch/`
带有部署环境或某次排查的上下文，克隆到别处通常需要改路径。

## 根目录（可移植工具）

被 `docker-compose.yml` 或文档直接引用的数据处理 / 维护脚本，例如
`repair_book_summaries.py`、`reindex_embeddings_queue.py`、
`batch_toc_doclayout_vision.py`。

> `doclayout_server.py` 与 `doclayout_extract_figures.py` 依赖 AGPL-3.0 的
> `ultralytics`，已移出本仓库，单独部署于 GPU 节点。

## `ops/`（宿主机运维脚本）

依赖部署环境，仓库里的版本**只保留通用逻辑**，主机路径与地址一律由环境变量传入
（`BOOK_ROOT`、`STUDY_DIR`、`DOCLAYOUT_BASE_URL`、`COMPOSE_DIR`）。

| 脚本 | 用途 |
|---|---|
| `restart_after_reboot.sh` | 重启后按顺序拉起各服务（book / study），`STUDY_DIR` 为空则跳过 |
| `ensure_vision_filler.sh` | 保证视觉标注队列有常驻消费者 |

## `scratch/`（一次性诊断）

针对某本书或某次故障写的一次性脚本，见 [`scratch/README.md`](scratch/README.md)。
可直接删除。
