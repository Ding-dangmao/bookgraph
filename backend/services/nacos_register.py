"""Register BookGraph API into TOPC Nacos (namespace topc_service).

Uses Nacos Open API over httpx (ephemeral instance + heartbeat), so we do not
depend on nacos-sdk-python inside the FastAPI process. Disabled when
NACOS_ENABLED=false or server addr / credentials are missing.
"""

from __future__ import annotations

import json
import logging
import socket
import threading
from typing import Any

import httpx

from backend.core.config import get_settings

logger = logging.getLogger(__name__)

_stop = threading.Event()
_thread: threading.Thread | None = None
_state: dict[str, Any] = {"registered": False, "last_error": None}


def status() -> dict[str, Any]:
    return dict(_state)


def _guess_ip() -> str:
    settings = get_settings()
    if settings.nacos_ip.strip():
        return settings.nacos_ip.strip()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _base() -> str:
    addr = get_settings().nacos_server_addr.strip()
    if addr.startswith("http://") or addr.startswith("https://"):
        return addr.rstrip("/")
    return f"http://{addr}"


def _login(client: httpx.Client) -> str | None:
    settings = get_settings()
    if not settings.nacos_username or not settings.nacos_password:
        return None
    res = client.post(
        f"{_base()}/nacos/v1/auth/login",
        data={
            "username": settings.nacos_username,
            "password": settings.nacos_password,
        },
        timeout=8.0,
    )
    res.raise_for_status()
    data = res.json()
    token = data.get("accessToken")
    if not token:
        raise RuntimeError(f"nacos login missing accessToken: {data}")
    return str(token)


def _common_params(token: str | None) -> dict[str, str]:
    settings = get_settings()
    params: dict[str, str] = {
        "serviceName": settings.nacos_service_name,
        "groupName": settings.nacos_group,
        "namespaceId": settings.nacos_namespace,
        "ip": _guess_ip(),
        "port": str(settings.nacos_port),
        "ephemeral": "true",
        "healthy": "true",
        "enabled": "true",
        "weight": "1.0",
        "metadata": '{"app":"bookgraph","protocol":"http"}',
    }
    if token:
        params["accessToken"] = token
    return params


def _register(client: httpx.Client, token: str | None) -> None:
    params = _common_params(token)
    res = client.post(f"{_base()}/nacos/v1/ns/instance", params=params, timeout=8.0)
    if res.status_code >= 400:
        raise RuntimeError(f"nacos register {res.status_code}: {res.text[:300]}")
    body = (res.text or "").strip()
    if body and body.lower() not in ("ok", "true"):
        # Some builds return JSON; treat non-error HTTP as success.
        logger.debug("nacos register response: %s", body[:200])


def _beat(client: httpx.Client, token: str | None) -> float:
    settings = get_settings()
    beat = {
        "serviceName": settings.nacos_service_name,
        "groupName": settings.nacos_group,
        "ip": _guess_ip(),
        "port": settings.nacos_port,
        "ephemeral": True,
        "metadata": {"app": "bookgraph", "protocol": "http"},
    }
    params: dict[str, str] = {
        "serviceName": settings.nacos_service_name,
        "groupName": settings.nacos_group,
        "namespaceId": settings.nacos_namespace,
        "beat": json.dumps(beat, separators=(",", ":")),
    }
    if token:
        params["accessToken"] = token
    res = client.put(f"{_base()}/nacos/v1/ns/instance/beat", params=params, timeout=8.0)
    if res.status_code >= 400:
        raise RuntimeError(f"nacos beat {res.status_code}: {res.text[:200]}")
    try:
        data = res.json()
        interval_ms = float(data.get("clientBeatInterval") or 5000)
        return max(1.0, interval_ms / 1000.0)
    except Exception:
        return 5.0


def _deregister(client: httpx.Client, token: str | None) -> None:
    params = _common_params(token)
    try:
        client.delete(f"{_base()}/nacos/v1/ns/instance", params=params, timeout=5.0)
    except Exception as exc:
        logger.warning("nacos deregister failed: %s", exc)


def _loop() -> None:
    settings = get_settings()
    _state["service"] = settings.nacos_service_name
    _state["ip"] = _guess_ip()
    _state["port"] = settings.nacos_port
    backoff = 3.0
    while not _stop.is_set():
        try:
            with httpx.Client() as client:
                token = _login(client)
                _register(client, token)
                _state["registered"] = True
                _state["last_error"] = None
                logger.info(
                    "nacos registered %s@%s:%s ns=%s",
                    settings.nacos_service_name,
                    _state["ip"],
                    settings.nacos_port,
                    settings.nacos_namespace,
                )
                while not _stop.is_set():
                    interval = _beat(client, token)
                    if _stop.wait(interval):
                        break
                _deregister(client, token)
                _state["registered"] = False
                return
        except Exception as exc:
            _state["registered"] = False
            _state["last_error"] = str(exc)
            logger.warning("nacos register loop error: %s", exc)
            if _stop.wait(backoff):
                return
            backoff = min(60.0, backoff * 1.5)


def start() -> None:
    """Start background registration if enabled."""
    global _thread
    settings = get_settings()
    if not settings.nacos_enabled:
        logger.info("nacos registration disabled")
        return
    if not settings.nacos_server_addr.strip():
        logger.warning("nacos enabled but NACOS_SERVER_ADDR empty")
        return
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="nacos-register", daemon=True)
    _thread.start()


def stop() -> None:
    """Signal heartbeat loop to deregister and exit."""
    global _thread
    _stop.set()
    t = _thread
    if t and t.is_alive():
        t.join(timeout=12.0)
    _thread = None
