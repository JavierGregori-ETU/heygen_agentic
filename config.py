"""
Configuration shared by the FastAPI/MCP server and the Streamlit learner app.

Both processes read the same `.streamlit/secrets.toml` (path overridable via
HEYGEN_AGENTIC_SECRETS) so there is one place for credentials, customer keys
and limits. Deliberately does not import streamlit: the server process must
not depend on it.
"""

import os
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Customer:
    id: str
    name: str
    key: str


@dataclass(frozen=True)
class Settings:
    heygen_api_key: str | None
    heygen_default_avatar_id: str
    aws_region: str
    public_api_url: str  # where server.py is reachable (MCP, REST, gallery)
    learner_app_url: str  # where app.py (Streamlit) is reachable
    data_dir: Path
    preview_sessions_per_day: int
    generation_calls_per_day: int
    customers: tuple[Customer, ...] = field(default_factory=tuple)

    def customer_by_key(self, key: str | None) -> Customer | None:
        if not key:
            return None
        return next((c for c in self.customers if c.key == key), None)


def _load_toml() -> dict:
    path = Path(os.environ.get("HEYGEN_AGENTIC_SECRETS", ROOT / ".streamlit" / "secrets.toml"))
    if not path.exists():
        return {}
    with open(path, "rb") as f:
        return tomllib.load(f)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    raw = _load_toml()
    heygen = raw.get("heygen", {})
    aws = raw.get("aws", {})
    server = raw.get("server", {})
    limits = raw.get("limits", {})
    customers = tuple(
        Customer(id=cid, name=c.get("name", cid), key=c["key"])
        for cid, c in raw.get("customers", {}).items()
        if c.get("key")
    )
    data_dir = Path(os.environ.get("HEYGEN_AGENTIC_DATA", server.get("data_dir", ROOT / "data")))
    return Settings(
        heygen_api_key=heygen.get("api_key"),
        heygen_default_avatar_id=heygen.get("avatar_id", "avatar_default"),
        aws_region=aws.get("region_name", "us-east-1"),
        public_api_url=server.get("public_api_url", "http://localhost:8000").rstrip("/"),
        learner_app_url=server.get("learner_app_url", "http://localhost:8501").rstrip("/"),
        data_dir=Path(data_dir),
        preview_sessions_per_day=int(limits.get("preview_sessions_per_day", 200)),
        generation_calls_per_day=int(limits.get("generation_calls_per_day", 500)),
        customers=customers,
    )
