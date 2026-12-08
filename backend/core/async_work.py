"""Offload blocking sync work off the asyncio event loop.

FastAPI already runs plain ``def`` routes in AnyIO's thread pool. Use
``run_in_thread`` inside ``async def`` handlers (or lifespan hooks) whenever
you call SQLAlchemy / MinIO / sync HTTP so the event loop stays free under load.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import ParamSpec, TypeVar

from backend.core.config import get_settings

P = ParamSpec("P")
R = TypeVar("R")

_executor: ThreadPoolExecutor | None = None


def get_executor() -> ThreadPoolExecutor:
    global _executor
    if _executor is None:
        workers = max(8, int(get_settings().api_thread_workers))
        _executor = ThreadPoolExecutor(
            max_workers=workers,
            thread_name_prefix="bookgraph-api",
        )
    return _executor


def start_executor() -> ThreadPoolExecutor:
    """Create pool and install as asyncio default executor."""
    executor = get_executor()
    try:
        loop = asyncio.get_running_loop()
        loop.set_default_executor(executor)
    except RuntimeError:
        pass
    return executor


def shutdown_executor() -> None:
    global _executor
    if _executor is not None:
        _executor.shutdown(wait=False, cancel_futures=False)
        _executor = None


async def run_in_thread(func: Callable[P, R], /, *args: P.args, **kwargs: P.kwargs) -> R:
    """Await ``func(*args, **kwargs)`` on the shared thread pool."""
    loop = asyncio.get_running_loop()
    bound = partial(func, *args, **kwargs) if kwargs else partial(func, *args)
    return await loop.run_in_executor(get_executor(), bound)
