"""Health check schemas."""

from pydantic import BaseModel


class DependencyStatus(BaseModel):
    database: bool
    redis: bool
    minio: bool


class HealthData(BaseModel):
    status: str
    app: str
    env: str
    dependencies: DependencyStatus