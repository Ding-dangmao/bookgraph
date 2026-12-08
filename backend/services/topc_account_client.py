"""TOPC 统一账号 API 客户端：只调 /v1/auth/verify 与资料查询，不直连 .66 账号库。"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx
from fastapi import HTTPException, status

from backend.core.config import get_settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TopcAccount:
    source: str
    source_id: str
    username: str
    display_name: str
    email: str | None
    active: bool
    oj_role_id: int | None


def _base_url() -> str:
    return (get_settings().topc_account_base_url or "").rstrip("/")


def _api_key() -> str:
    return (get_settings().topc_account_api_key or "").strip()


def _headers() -> dict[str, str]:
    key = _api_key()
    if not key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="未配置统一账号 API 密钥（TOPC_ACCOUNT_API_KEY）",
        )
    return {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Cache-Control": "no-store",
    }


def _parse_account(raw: dict) -> TopcAccount:
    source_id = raw.get("source_id")
    username = raw.get("username")
    if source_id is None or not username:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="统一账号返回资料不完整",
        )
    return TopcAccount(
        source=str(raw.get("source") or "oj-user"),
        source_id=str(source_id),
        username=str(username),
        display_name=str(raw.get("display_name") or username),
        email=(str(raw["email"]) if raw.get("email") else None),
        active=bool(raw.get("active", True)),
        oj_role_id=int(raw["oj_role_id"]) if raw.get("oj_role_id") is not None else None,
    )


def verify_password(
    username: str,
    password: str,
    *,
    expected_source_id: str | None = None,
) -> TopcAccount:
    """POST /v1/auth/verify；成功返回账号资料。"""
    base = _base_url()
    if not base:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="未配置统一账号 API 地址（TOPC_ACCOUNT_BASE_URL）",
        )

    payload: dict[str, str] = {
        "username": username.strip(),
        "password": password,
    }
    if expected_source_id:
        payload["expected_source_id"] = str(expected_source_id)

    timeout = get_settings().topc_account_timeout_seconds
    try:
        with httpx.Client(timeout=timeout) as client:
            res = client.post(
                f"{base}/v1/auth/verify",
                headers=_headers(),
                json=payload,
            )
    except httpx.HTTPError as exc:
        logger.warning("统一账号 API 请求失败: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="统一账号服务不可用，请稍后重试",
        ) from exc

    if res.status_code == 503:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="统一账号源暂不可用",
        )
    if res.status_code == 429:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="登录尝试过于频繁，请稍后再试",
        )
    if res.status_code == 403:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="本系统无权调用统一账号认证",
        )
    if res.status_code == 401:
        detail = "用户名或密码错误"
        try:
            body = res.json()
            if body.get("detail") == "invalid_service_credential":
                logger.error("统一账号服务密钥无效")
                detail = "统一账号服务配置错误"
        except Exception:
            pass
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)
    if res.status_code != 200:
        logger.warning(
            "统一账号 verify 异常 status=%s body=%s",
            res.status_code,
            res.text[:200],
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
        )

    try:
        data = res.json()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="统一账号返回无法解析",
        ) from exc

    if not data.get("authenticated") or not isinstance(data.get("account"), dict):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
        )

    account = _parse_account(data["account"])
    if not account.active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="该账号已停用",
        )
    return account


def get_account(username: str) -> TopcAccount:
    """GET /v1/accounts/{username}"""
    base = _base_url()
    if not base:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="未配置统一账号 API 地址",
        )
    try:
        with httpx.Client(timeout=get_settings().topc_account_timeout_seconds) as client:
            res = client.get(
                f"{base}/v1/accounts/{username.strip()}",
                headers=_headers(),
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="统一账号服务不可用",
        ) from exc

    if res.status_code == 404:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="账号不存在")
    if res.status_code != 200:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="查询统一账号失败",
        )
    data = res.json()
    raw = data.get("account") if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        raw = data if isinstance(data, dict) else {}
    return _parse_account(raw)
