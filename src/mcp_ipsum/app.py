"""Instancia compartida del servidor MCP y utilidades comunes a todas las secciones."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from mcp.server.mcpserver import MCPServer

from .config import Instance, load_instances
from .servicenow import ServiceNowClient

mcp = MCPServer(
    "mcp-ipsum",
    instructions=(
        "Herramientas para operar instancias ServiceNow de IPSUM, agrupadas por producto: "
        "[General] sirven para cualquier tabla; [SPM] (prefijo spm_) para Agile/SPM "
        "(épicas, historias, tareas, sprints); [Modo OOTB] (prefijo ootb_) para cambiar "
        "jobs programados guardando antes sus valores originales y poder restaurarlos. "
        "Para cambiar un job usa siempre ootb_cambiar_job, no actualizar_registro. "
        "Usa listar_instancias para conocer los alias y si permiten escritura."
    ),
)

TABLE_NAME = re.compile(r"^[a-z0-9_]+$")
SYS_ID = re.compile(r"^[0-9a-f]{32}$")
MAX_LIMIT = 100

_instances: dict[str, Instance] | None = None


def get_instances() -> dict[str, Instance]:
    global _instances
    if _instances is None:
        _instances = load_instances()
    return _instances


def resolve(alias: str) -> Instance:
    instances = get_instances()
    if alias not in instances:
        raise ValueError(
            f"Instancia '{alias}' no registrada. Disponibles: {', '.join(instances) or 'ninguna'}"
        )
    return instances[alias]


def resolve_writable(alias: str) -> Instance:
    """Como resolve(), pero además exige que la instancia permita escritura."""
    inst = resolve(alias)
    if not inst.can_write:
        raise ValueError(
            f"La instancia '{alias}' es de entorno '{inst.environment}': escritura no permitida."
        )
    return inst


def check_table(table: str) -> None:
    if not TABLE_NAME.match(table):
        raise ValueError(f"Nombre de tabla inválido: '{table}'")


def check_sys_id(sys_id: str) -> None:
    if not SYS_ID.match(sys_id):
        raise ValueError(f"sys_id inválido: '{sys_id}'. Debe tener 32 caracteres hexadecimales.")


def record_url(inst: Instance, table: str, sys_id: str | None) -> str:
    return f"{inst.url}/{table}.do?sys_id={sys_id}"


@asynccontextmanager
async def sn_client(inst: Instance) -> AsyncIterator[ServiceNowClient]:
    client = ServiceNowClient(inst)
    try:
        yield client
    finally:
        await client.close()
