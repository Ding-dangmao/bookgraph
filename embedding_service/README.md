# Local BGE-M3 Embedding (TEI on RTX 4090)

BookGraph 不把 torch 打进 backend；4090 上单独跑 TEI。

```bash
# 推荐（需 nvidia-container-toolkit）
docker run --rm -d --name bookgraph-tei-bge-m3 --gpus all \
  -p 8089:80 \
  -v bookgraph_tei_cache:/data \
  ghcr.io/huggingface/text-embeddings-inference:1.6 \
  --model-id BAAI/bge-m3 --port 80

curl -s http://127.0.0.1:8089/health
curl -s http://127.0.0.1:8089/v1/embeddings \
  -H 'Content-Type: application/json' \
  -d '{"model":"BAAI/bge-m3","input":["TCP 可靠传输"]}'
```

BookGraph `.env`：

```
EMBEDDING_BASE_URL=http://host.docker.internal:8089
EMBEDDING_MODEL=BAAI/bge-m3
EMBEDDING_DIM=1024
HYBRID_SEARCH_ENABLED=true
```

服务不可用时 explore 自动降级为关键词检索。
