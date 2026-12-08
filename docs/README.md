# BookGraph 文档

本目录按用途分层。入口是 [`API.md`](API.md)。

## 接口

| 文档 | 内容 |
|---|---|
| [`API.md`](API.md) | **完整接口文档**：鉴权、统一响应包、异步任务模型、65 个路径 / 71 个方法明细、真实响应示例 |
| [`资源来源与许可.md`](资源来源与许可.md) | 模型权重、开源软件、外部服务与数据来源，含许可义务与风险 |

## 架构 `architecture/`

部署形态、服务拓扑、注册中心与统一账号接入。

| 文档 | 内容 |
|---|---|
| [`部署架构与拓扑.md`](architecture/部署架构与拓扑.md) | 主机、容器、网络与端口的全景拓扑 |
| [`Nacos3统一接入.md`](architecture/Nacos3统一接入.md) | Nacos 3.3.0 统一接入（命名空间 `topc_service`） |
| [`Nacos每服务独立配置.md`](architecture/Nacos每服务独立配置.md) | 每服务独立配置文件方案 |
| [`TOPC统一账号与66恢复.md`](architecture/TOPC统一账号与66恢复.md) | 统一账号 API 与 .66 节点恢复流程 |
| [`nacos/`](architecture/nacos/) | Nacos 配置样例（bookgraph-api / study-web） |

## 设计 `design/`

按阶段（P）记录的方案与实现说明。

| 文档 | 内容 |
|---|---|
| [`TOC目录引导划章.md`](design/TOC目录引导划章.md) | 用目录页校准章节边界 |
| [`DocLayout优化.md`](design/DocLayout优化.md) | 版面模型常驻、批量检测、图注提取 |
| [`P10_KnowledgeExplorer原型.md`](design/P10_KnowledgeExplorer原型.md) | Knowledge Explorer 交互原型 |
| [`P11_V3开发报告.md`](design/P11_V3开发报告.md) | V3 真实知识检索开发记录 |
| [`P11_V3检索审计.md`](design/P11_V3检索审计.md) | 检索质量审计 |
| [`P12_混合检索BGE_pgvector.md`](design/P12_混合检索BGE_pgvector.md) | BGE-M3 + pgvector + RRF 混合检索 |
| [`P13_TOPC_Bridge.md`](design/P13_TOPC_Bridge.md) | `/api/bridge` 转义层设计 |
| [`P14_TOPC_Auth_Nacos.md`](design/P14_TOPC_Auth_Nacos.md) | 统一账号登录 + Nacos 注册 |
| [`P14_Vision_Annotate.md`](design/P14_Vision_Annotate.md) | 插图 VLM 批注 |
| [`P15_DocLayout_Figures.md`](design/P15_DocLayout_Figures.md) | 整图提取 |
| [`P16_词块PDF页与跨章挂载.md`](design/P16_词块PDF页与跨章挂载.md) | 词块页码与跨章挂载规则 |

## 运维 `operations/`

| 文档 | 内容 |
|---|---|
| [`服务重启与恢复记录.md`](operations/服务重启与恢复记录.md) | 历次重启与恢复操作记录 |
| [`重启前运行清单.md`](operations/重启前运行清单.md) | 重启前的完整运行状态快照 |
| [`工程规范与已知风险.md`](operations/工程规范与已知风险.md) | 规范审计结论、主动接受的偏离项与性能修复记录 |
| [`P17_辅助GPU部署.md`](operations/P17_辅助GPU部署.md) | 辅助 GPU 节点（2060）部署 |

重启后拉起脚本：[`../scripts/ops/restart_after_reboot.sh`](../scripts/ops/restart_after_reboot.sh)

## 验收 `acceptance/`

按阶段（P）的验收记录：`P0`–`P6`、`P9`（知识增强 V1+V2）。

## 在线文档

后端启动后访问 `http://<host>:8088/docs`（Swagger UI）或 `/openapi.json`。
