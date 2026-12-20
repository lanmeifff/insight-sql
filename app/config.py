"""应用配置：环境变量统一使用 INSIGHTSQL_ 前缀，默认零配置可跑（mock provider）。"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    """运行期配置。相对路径统一按仓库根目录解析，避免从其他目录启动时找不到文件。"""

    model_config = SettingsConfigDict(
        env_prefix="INSIGHTSQL_",
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "InsightSQL"
    app_version: str = "0.1.0"
    llm_provider: Literal["mock", "openai"] = "mock"

    openai_base_url: str = "https://api.openai.com/v1"
    openai_api_key: SecretStr = SecretStr("")
    model: str = "gpt-4o-mini"
    temperature: float = 0.0
    llm_timeout_seconds: float = 30.0

    business_db_path: Path = Path("data/demo.db")
    meta_db_path: Path = Path("data/meta.db")
    semantic_config_path: Path = Path("config/semantic.yml")

    max_rows: int = Field(default=200, ge=1, le=10_000)
    query_timeout_seconds: float = Field(default=3.0, gt=0.0)
    max_retries: int = Field(default=2, ge=0, le=5)
    cors_origins: str = "*"

    @field_validator("business_db_path", "meta_db_path", "semantic_config_path", mode="after")
    @classmethod
    def _resolve_path(cls, value: Path) -> Path:
        return value if value.is_absolute() else (ROOT_DIR / value).resolve()

    @property
    def api_key(self) -> str:
        return self.openai_api_key.get_secret_value()

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """进程级默认配置（uvicorn 启动时使用）。"""
    return Settings()