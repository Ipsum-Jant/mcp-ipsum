"""[General] Herramientas de plataforma: funcionan con cualquier tabla y producto."""

from __future__ import annotations

from typing import Any

from mcp.types import ToolAnnotations

from ..app import (
    MAX_LIMIT,
    check_sys_id,
    check_table,
    get_instances,
    mcp,
    record_url,
    resolve,
    resolve_writable,
    sn_client,
)
from ..servicenow import ServiceNowError


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def listar_instancias() -> list[dict]:
    """[General] Lista las instancias ServiceNow registradas, su entorno (dev/test/prod)
    y si permiten escritura. Llama a esta herramienta primero para saber qué
    alias usar en las demás."""
    return [inst.public_info() for inst in get_instances().values()]


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
async def consultar_tabla(
    instancia: str,
    tabla: str,
    query: str = "",
    campos: list[str] | None = None,
    limite: int = 10,
) -> dict[str, Any]:
    """[General] Consulta registros de una tabla de ServiceNow (Table API).

    Args:
        instancia: alias de la instancia (ver listar_instancias).
        tabla: nombre técnico de la tabla, p. ej. 'incident', 'sys_user', 'sys_db_object'.
        query: encoded query de ServiceNow, p. ej. 'active=true^priority=1'.
        campos: lista de campos a devolver; vacío = todos.
        limite: máximo de registros (1-100).
    """
    try:
        inst = resolve(instancia)
        check_table(tabla)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    limite = max(1, min(limite, MAX_LIMIT))
    try:
        async with sn_client(inst) as client:
            rows = await client.query(tabla, query=query, fields=campos, limit=limite)
    except ServiceNowError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "instancia": instancia, "tabla": tabla, "total": len(rows), "registros": rows}


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
async def describir_tabla(instancia: str, tabla: str) -> dict[str, Any]:
    """[General] Devuelve los campos de una tabla de ServiceNow (nombre técnico, etiqueta,
    tipo, si es obligatorio y a qué tabla referencia). Úsala antes de consultar
    o crear registros en una tabla que no conoces.

    Args:
        instancia: alias de la instancia (ver listar_instancias).
        tabla: nombre técnico de la tabla, p. ej. 'incident'.
    """
    try:
        inst = resolve(instancia)
        check_table(tabla)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    try:
        async with sn_client(inst) as client:
            rows = await client.query(
                "sys_dictionary",
                query=f"name={tabla}^elementISNOTEMPTY",
                fields=["element", "column_label", "internal_type", "mandatory", "reference"],
                limit=MAX_LIMIT,
            )
    except ServiceNowError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "tabla": tabla, "total_campos": len(rows), "campos": rows}


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
async def crear_registro(instancia: str, tabla: str, valores: dict[str, Any]) -> dict[str, Any]:
    """[General] Crea un registro en una tabla de ServiceNow. Solo se permite en
    instancias dev o test; en prod se rechaza.

    Args:
        instancia: alias de la instancia (ver listar_instancias).
        tabla: nombre técnico de la tabla, p. ej. 'incident'.
        valores: campos y valores del registro, p. ej. {"short_description": "Prueba MCP"}.
    """
    try:
        inst = resolve_writable(instancia)
        check_table(tabla)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if not valores:
        return {"ok": False, "error": "No se recibieron valores para crear el registro."}
    try:
        async with sn_client(inst) as client:
            record = await client.create(tabla, valores)
    except ServiceNowError as exc:
        return {"ok": False, "error": str(exc)}
    return {
        "ok": True,
        "instancia": instancia,
        "tabla": tabla,
        "sys_id": record.get("sys_id"),
        "numero": record.get("number"),
        "url": record_url(inst, tabla, record.get("sys_id")),
    }


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True))
async def actualizar_registro(
    instancia: str, tabla: str, sys_id: str, valores: dict[str, Any]
) -> dict[str, Any]:
    """[General] Actualiza campos de un registro existente en ServiceNow. Solo modifica
    los campos enviados en 'valores'. Solo se permite en instancias dev o test.
    Si no conoces el sys_id, búscalo antes con consultar_tabla.

    Args:
        instancia: alias de la instancia (ver listar_instancias).
        tabla: nombre técnico de la tabla, p. ej. 'incident'.
        sys_id: sys_id del registro (32 caracteres hexadecimales).
        valores: campos a cambiar, p. ej. {"state": "2", "work_notes": "Actualizado desde MCP"}.
    """
    try:
        inst = resolve_writable(instancia)
        check_table(tabla)
        check_sys_id(sys_id)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if not valores:
        return {"ok": False, "error": "No se recibieron campos para actualizar."}
    try:
        async with sn_client(inst) as client:
            record = await client.update(tabla, sys_id, valores)
    except ServiceNowError as exc:
        return {"ok": False, "error": str(exc)}
    return {
        "ok": True,
        "instancia": instancia,
        "tabla": tabla,
        "sys_id": sys_id,
        "numero": record.get("number"),
        "campos_actualizados": list(valores.keys()),
        "url": record_url(inst, tabla, sys_id),
    }
