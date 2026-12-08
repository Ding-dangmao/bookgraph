"""Auth request / response schemas."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64, description="账号")
    password: str = Field(min_length=1, max_length=1024, description="密码")


class ProfilePatchIn(BaseModel):
    display_name: str | None = Field(default=None, max_length=128)
    bio: str | None = None
    timezone: str | None = Field(default=None, max_length=64)
    learning_style: str | None = Field(default=None, max_length=64)
    preferred_pace: str | None = Field(default=None, max_length=64)
    content_complexity: str | None = Field(default=None, max_length=64)
    learning_goals: str | None = None
    preferred_formats: list[str] | None = None
    notification_prefs: dict[str, Any] | None = None
    extra_attrs: dict[str, Any] | None = None
