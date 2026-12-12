"""Desktop client configuration loaded from `.env` and environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class ClientSettings(BaseSettings):
    """Configuration for the PySide6 thin client."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    client_api_base_url: str = Field(default="https://localhost:8443")
    client_ws_base_url: str = Field(default="wss://localhost:8443")
    tls_ca_bundle: str = Field(default="certs/server.crt")
    tls_verify: bool = Field(default=True)
    min_text_length: int = Field(default=300)
    max_text_length: int = Field(default=500_000)
    max_file_size_bytes: int = Field(default=52_428_800)

    def resolve_ca_verify(self) -> bool | str:
        """Return `verify` argument for httpx and SSL verification."""
        if not self.tls_verify:
            return False
        ca_path = Path(self.tls_ca_bundle)
        if not ca_path.is_absolute():
            ca_path = PROJECT_ROOT / ca_path
        if ca_path.exists():
            return str(ca_path)
        return True


@lru_cache(maxsize=1)
def get_client_settings() -> ClientSettings:
    """Return cached client settings."""
    return ClientSettings()
