# Practical MinerU 4.x API image for BookGraph P2.
# Uses flash tier by default (works without full vLLM stack). Switch compose
# command/tier to standard when a heavier official image is available.
FROM nvidia/cuda:12.4.0-base-ubuntu22.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MINERU_MODEL_SOURCE=local \
    MINERU_MODEL_SMALL_BACKEND=torch

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    python3-pip \
    python3-venv \
    curl \
    ca-certificates \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/* \
    && ln -sf /usr/bin/python3 /usr/bin/python

RUN python3 -m pip install -U pip -i https://mirrors.aliyun.com/pypi/simple \
    && python3 -m pip install -U 'mineru>=4.0,<5' -i https://mirrors.aliyun.com/pypi/simple

# Best-effort model prefetch; runtime can still download if needed.
RUN mineru-kit models download --tier flash -s modelscope \
    || mineru-kit models download --tier flash \
    || true

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --retries=5 --start-period=60s \
    CMD curl -f http://localhost:8000/v1/health || exit 1

ENTRYPOINT ["mineru-kit"]
CMD ["api-server", "--host", "0.0.0.0", "--port", "8000", "--tier", "flash"]
