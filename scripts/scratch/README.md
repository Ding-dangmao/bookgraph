# 一次性诊断脚本（历史留档）

这些脚本是为特定书籍或特定故障写的一次性工具，**不属于常规运维流程**，
没有单元测试，随时可以删除。留在这里只为保留当时的排查思路。

| 脚本 | 用途 |
|---|---|
| `tmp_enrich_only_hello.py` | 仅对 Hello-Agents 做增强 |
| `tmp_persist_subq_graph.py` | 用 subq 提取结果替换 Hello-Agents 图谱 |
| `tmp_relation_backfill_compare.py` | deepseek 与 subq 关系抽取对比 |
| `tmp_rel_diag_pathology.py` | 诊断 pathology 关系抽取边数异常 |
| `tmp_subq_extract_120k.py` | 高 `max_tokens` 重试抽取（不落库） |
| `tmp_subq_extract_compare.py` | subq 抽取结果与库内图谱对比 |
| `tmp_subq_extract_full.py` | Hello-Agents 全书 subq 抽取 |
| `tmp_vlm_check.py` | 检查 Ollama 视觉模型（文本/图像/JSON）可用性 |

常规脚本在上一级目录 `scripts/`。
