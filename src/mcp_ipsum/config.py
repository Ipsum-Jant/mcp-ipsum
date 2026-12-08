"""Carga el registro de instancias (instances.yaml) y las credenciales (.env)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
WRITABLE_ENVIRONMENTS = {"dev", "test"}


@dataclass(frozen=True)
class Instance:
    alias: str
    url: str
    environment: str
    description: str
    user: str
    password: str

    @property
    def can_write(self) -> bool:
        return self.environment in WRITABLE_ENVIRONMENTS

    def public_info(self) -> dict:
        """Lo que se le puede mostrar al modelo (sin credenciales)."""
        return {
            "alias": self.alias,
            "url": self.url,
            "environment": self.environment,
            "description": self.description,
            "escritura_permitida": self.can_write,
        }


def load_instances(config_path: Path | None = None) -> dict[str, Instance]:
    load_dotenv(PROJECT_ROOT / ".env")
    path = config_path or Path(os.getenv("MCP_IPSUM_INSTANCES", PROJECT_ROOT / "instances.yaml"))
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}

    instances: dict[str, Instance] = {}
    for alias, cfg in (data.get("instances") or {}).items():
        auth = cfg.get("auth", {})
        if auth.get("type", "basic") != "basic":
            raise ValueError(f"[{alias}] por ahora solo se soporta auth basic")
        user = os.getenv(auth["user_env"], "")
        password = os.getenv(auth["password_env"], "")
        if not user or not password:
            raise ValueError(
                f"[{alias}] faltan credenciales: define {auth['user_env']} y "
                f"{auth['password_env']} en el .env"
            )
        instances[alias] = Instance(
            alias=alias,
            url=cfg["url"].rstrip("/"),
            environment=cfg.get("environment", "dev").lower(),
            description=cfg.get("description", ""),
            user=user,
            password=password,
        )
    return instances
