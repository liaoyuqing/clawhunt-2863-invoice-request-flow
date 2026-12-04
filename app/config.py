"""Runtime configuration. Every value comes from the process environment."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    database_url: str = ""
    timing_mode: str = "invoice_first"
    adapter_name: str = "local_sync"
    adapter_mode: str = "sync"
    default_tax_rate_bp: int = 600
    currency: str = "CNY"
    request_no_prefix: str = "INV"
    allow_cross_company: bool = False


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@lru_cache(maxsize=1)
def _build() -> Settings:
    return Settings(
        database_url=os.environ.get("FIN_DB_URL", ""),
        timing_mode=os.environ.get("FIN_TIMING_MODE", "invoice_first").strip().lower(),
        adapter_name=os.environ.get("FIN_ADAPTER_NAME", "local_sync").strip(),
        adapter_mode=os.environ.get("FIN_ADAPTER_MODE", "sync").strip().lower(),
        default_tax_rate_bp=int(os.environ.get("FIN_DEFAULT_TAX_RATE_BP", "600")),
        currency=os.environ.get("FIN_CURRENCY", "CNY").strip().upper(),
        request_no_prefix=os.environ.get("FIN_REQUEST_NO_PREFIX", "INV").strip(),
        allow_cross_company=_env_bool("FIN_ALLOW_CROSS_COMPANY", False),
    )


def get_settings() -> Settings:
    """Return the cached settings snapshot for this process."""

    return _build()


def reset_settings_cache() -> None:
    """Drop the cached snapshot; used by tests that vary the environment."""

    _build.cache_clear()
