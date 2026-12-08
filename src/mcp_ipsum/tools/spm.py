"""[SPM] Herramientas de Strategic Portfolio Management / Agile Development.

Requieren el plugin "Agile Development 2.0" (com.snc.sdlc.agile.2.0) en la instancia.
Tablas: rm_epic (épicas), rm_story (historias), rm_scrum_task (tareas),
rm_sprint (sprints).

Los campos de referencia aceptan el sys_id o un valor legible (número, nombre,
usuario) y la herramienta busca el sys_id. Los campos de opción (tipo, prioridad...)
aceptan el valor interno o la etiqueta que se ve en pantalla.
"""

from __future__ import annotations

import html
from typing import Any

from mcp.types import ToolAnnotations

from ..app import (
    MAX_LIMIT,
    SYS_ID,
    mcp,
    record_url,
    resolve,
    resolve_writable,
    sn_client,
)
from ..servicenow import ServiceNowClient, ServiceNowError

T_EPICA = "rm_epic"
T_HISTORIA = "rm_story"
T_TAREA = "rm_scrum_task"
T_SPRINT = "rm_sprint"

# Campos por los que se busca un registro cuando no se recibe un sys_id.
BUSQUEDA = {
    T_EPICA: ("number", "short_description"),
    T_HISTORIA: ("number", "short_description"),
    T_SPRINT: ("number", "short_description"),
    "sys_user": ("user_name", "email", "name"),
    "sys_user_group": ("name",),
    "cmdb_application_product_model": ("name",),
}

SIN_PLUGIN = (
    "Las tablas de Agile/SPM ({tabla} y relacionadas) no existen en la instancia. "
    "Activa el plugin 'Agile Development 2.0' (com.snc.sdlc.agile.2.0)."
)


class _ErrorSPM(Exception):
    """Error de validación o búsqueda que se devuelve tal cual al modelo."""


def _valor_seguro(valor: str) -> str:
    valor = valor.strip()
    if not valor or "^" in valor or "\n" in valor:
        raise _ErrorSPM(f"Valor de búsqueda inválido: '{valor}'")
    return valor


def _error(exc: Exception, tabla: str | None = None) -> dict[str, Any]:
    msg = str(exc)
    if tabla and "HTTP 400" in msg and "Invalid table" in msg:
        msg = SIN_PLUGIN.format(tabla=tabla)
    return {"ok": False, "error": msg}


async def _ref(client: ServiceNowClient, tabla: str, valor: str) -> str:
    """Devuelve el sys_id de un registro a partir de su sys_id, número o nombre."""
    valor = _valor_seguro(valor)
    if SYS_ID.match(valor):
        return valor
    for campo in BUSQUEDA[tabla]:
        rows = await client.query(
            tabla, query=f"{campo}={valor}", fields=["sys_id", campo], limit=2, display_value=False
        )
        if len(rows) == 1:
            return rows[0]["sys_id"]
        if len(rows) > 1:
            raise _ErrorSPM(f"'{valor}' es ambiguo en {tabla} (varios registros con {campo}={valor}).")
    raise _ErrorSPM(f"No se encontró '{valor}' en {tabla} (buscado por {', '.join(BUSQUEDA[tabla])}).")


_jerarquias: dict[tuple[str, str], list[str]] = {}


async def _jerarquia(client: ServiceNowClient, tabla: str) -> list[str]:
    """Tabla y sus padres, de la más específica a la base (rm_story, rm_task, planned_task, task)."""
    clave = (client.instance.alias, tabla)
    if clave not in _jerarquias:
        cadena, actual = [], tabla
        while actual and len(cadena) < 10:
            cadena.append(actual)
            rows = await client.query(
                "sys_db_object", query=f"name={actual}", fields=["super_class.name"],
                limit=1, display_value=False,
            )
            actual = rows[0].get("super_class.name") if rows else ""
        _jerarquias[clave] = cadena
    return _jerarquias[clave]


async def _opcion(client: ServiceNowClient, tabla: str, campo: str, valor: str | int) -> str:
    """Traduce la etiqueta de una opción (p. ej. 'Coding', '2 - High') a su valor interno.
    Las opciones pueden estar definidas en una tabla padre (p. ej. priority en task)."""
    valor = _valor_seguro(str(valor))
    opciones: list[dict] = []
    for t in await _jerarquia(client, tabla):
        opciones = await client.query(
            "sys_choice",
            query=f"name={t}^element={campo}^inactive=false",
            fields=["value", "label", "language"],
            limit=MAX_LIMIT,
            display_value=False,
        )
        if opciones:
            break
    for o in opciones:
        if valor in (o["value"], o["label"]):
            return o["value"]
    opciones = [o for o in opciones if o.get("language") == "en"] or opciones
    validas = ", ".join(f"{o['value']} ({o['label']})" for o in opciones) or "ninguna registrada"
    raise _ErrorSPM(f"'{valor}' no es una opción válida de {tabla}.{campo}. Opciones: {validas}")


async def _formato_criterios(client: ServiceNowClient, criterios: list[str]) -> str:
    """Arma el texto de criterios de aceptación según el tipo del campo en la instancia."""
    tipo = await client.query(
        "sys_dictionary",
        query=f"name={T_HISTORIA}^element=acceptance_criteria",
        fields=["internal_type"],
        limit=1,
        display_value=False,
    )
    es_html = bool(tipo) and tipo[0].get("internal_type") in {"html", "translated_html"}
    if es_html:
        items = "".join(f"<li>{html.escape(c, quote=False)}</li>" for c in criterios)
        return f"<ol>{items}</ol>"
    return "\n".join(f"{i}. {c}" for i, c in enumerate(criterios, start=1))


def _historia_usuario(rol: str | None, objetivo: str | None, beneficio: str | None) -> str:
    if not (rol and objetivo):
        return ""
    texto = f"Como {rol}, quiero {objetivo}"
    return f"{texto} para {beneficio}." if beneficio else f"{texto}."


async def _asignacion(
    client: ServiceNowClient, valores: dict[str, Any], grupo: str | None, asignado_a: str | None
) -> None:
    if grupo:
        valores["assignment_group"] = await _ref(client, "sys_user_group", grupo)
    if asignado_a:
        valores["assigned_to"] = await _ref(client, "sys_user", asignado_a)


def _resultado(inst, tabla: str, record: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        "ok": True,
        "tabla": tabla,
        "sys_id": record.get("sys_id"),
        "numero": record.get("number"),
        "url": record_url(inst, tabla, record.get("sys_id")),
        **extra,
    }


# --------------------------------------------------------------------------- épicas


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
async def spm_crear_epica(
    instancia: str,
    titulo: str,
    descripcion: str = "",
    producto: str | None = None,
    grupo_asignacion: str | None = None,
    asignado_a: str | None = None,
    prioridad: str | None = None,
    campos_extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """[SPM] Crea una épica (rm_epic). Solo en instancias dev o test.

    Args:
        instancia: alias de la instancia (ver listar_instancias).
        titulo: descripción corta de la épica.
        descripcion: objetivo, alcance y valor de negocio de la épica.
        producto: nombre o sys_id del producto (cmdb_application_product_model).
        grupo_asignacion: nombre o sys_id del grupo (equipo) responsable.
        asignado_a: usuario (user_name, correo, nombre o sys_id).
        prioridad: valor o etiqueta, p. ej. '2' o '2 - High'.
        campos_extra: otros campos de rm_epic, p. ej. {"theme": "<sys_id>"}.
    """
    try:
        inst = resolve_writable(instancia)
        async with sn_client(inst) as client:
            valores: dict[str, Any] = {"short_description": titulo, "description": descripcion}
            if producto:
                valores["product"] = await _ref(client, "cmdb_application_product_model", producto)
            if prioridad:
                valores["priority"] = await _opcion(client, T_EPICA, "priority", prioridad)
            await _asignacion(client, valores, grupo_asignacion, asignado_a)
            valores.update(campos_extra or {})
            record = await client.create(T_EPICA, valores)
    except (ValueError, _ErrorSPM, ServiceNowError) as exc:
        return _error(exc, T_EPICA)
    return _resultado(inst, T_EPICA, record, instancia=instancia)


# --------------------------------------------------------------------------- historias


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
async def spm_crear_historia(
    instancia: str,
    titulo: str,
    criterios_aceptacion: list[str],
    rol: str | None = None,
    objetivo: str | None = None,
    beneficio: str | None = None,
    descripcion: str = "",
    epica: str | None = None,
    producto: str | None = None,
    puntos: int | None = None,
    sprint: str | None = None,
    grupo_asignacion: str | None = None,
    asignado_a: str | None = None,
    prioridad: str | None = None,
    campos_extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """[SPM] Crea una historia de usuario (rm_story) con sus criterios de aceptación.
    Solo en instancias dev o test.

    La descripción se arma con el formato "Como <rol>, quiero <objetivo> para
    <beneficio>." cuando se envían rol y objetivo; 'descripcion' se agrega debajo.

    Args:
        instancia: alias de la instancia (ver listar_instancias).
        titulo: descripción corta de la historia.
        criterios_aceptacion: un elemento por criterio; se guardan numerados en
            acceptance_criteria. Se recomienda el formato
            "Dado <contexto>, cuando <acción>, entonces <resultado>".
        rol: quién necesita la funcionalidad (p. ej. "agente de mesa de ayuda").
        objetivo: qué quiere hacer.
        beneficio: para qué lo necesita.
        descripcion: detalle adicional (notas técnicas, alcance, fuera de alcance).
        epica: número (EPIC0001001), título o sys_id de la épica padre.
        producto: nombre o sys_id del producto.
        puntos: story points.
        sprint: número (SPNT0001001), nombre o sys_id del sprint.
        grupo_asignacion: nombre o sys_id del equipo.
        asignado_a: usuario (user_name, correo, nombre o sys_id).
        prioridad: valor o etiqueta, p. ej. '3' o '3 - Moderate'.
        campos_extra: otros campos de rm_story, p. ej. {"classification": "Feature"}.
    """
    criterios = [c.strip() for c in criterios_aceptacion if c and c.strip()]
    if not criterios:
        return {"ok": False, "error": "La historia necesita al menos un criterio de aceptación."}
    try:
        inst = resolve_writable(instancia)
        async with sn_client(inst) as client:
            texto = "\n\n".join(p for p in (_historia_usuario(rol, objetivo, beneficio), descripcion) if p)
            valores: dict[str, Any] = {
                "short_description": titulo,
                "description": texto,
                "acceptance_criteria": await _formato_criterios(client, criterios),
            }
            if epica:
                valores["epic"] = await _ref(client, T_EPICA, epica)
            if producto:
                valores["product"] = await _ref(client, "cmdb_application_product_model", producto)
            if sprint:
                valores["sprint"] = await _ref(client, T_SPRINT, sprint)
            if puntos is not None:
                valores["story_points"] = puntos
            if prioridad:
                valores["priority"] = await _opcion(client, T_HISTORIA, "priority", prioridad)
            await _asignacion(client, valores, grupo_asignacion, asignado_a)
            valores.update(campos_extra or {})
            record = await client.create(T_HISTORIA, valores)
    except (ValueError, _ErrorSPM, ServiceNowError) as exc:
        return _error(exc, T_HISTORIA)
    return _resultado(
        inst, T_HISTORIA, record, instancia=instancia, epica=record.get("epic"),
        criterios_registrados=len(criterios),
    )


# --------------------------------------------------------------------------- tareas


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
async def spm_crear_tarea(
    instancia: str,
    historia: str,
    titulo: str,
    tipo: str | None = None,
    horas_planeadas: float | None = None,
    descripcion: str = "",
    asignado_a: str | None = None,
) -> dict[str, Any]:
    """[SPM] Crea una tarea scrum (rm_scrum_task) dentro de una historia, para
    desglosar el trabajo. Solo en instancias dev o test.

    Args:
        instancia: alias de la instancia (ver listar_instancias).
        historia: número (STRY0001001), título o sys_id de la historia.
        titulo: descripción corta de la tarea.
        tipo: valor o etiqueta del tipo, p. ej. 'Analysis', 'Coding', 'Testing', 'Documentation'.
        horas_planeadas: horas estimadas.
        descripcion: detalle de la tarea.
        asignado_a: usuario (user_name, correo, nombre o sys_id).
    """
    try:
        inst = resolve_writable(instancia)
        async with sn_client(inst) as client:
            valores: dict[str, Any] = {
                "story": await _ref(client, T_HISTORIA, historia),
                "short_description": titulo,
                "description": descripcion,
            }
            if tipo:
                valores["type"] = await _opcion(client, T_TAREA, "type", tipo)
            if horas_planeadas is not None:
                valores["planned_hours"] = horas_planeadas
            await _asignacion(client, valores, None, asignado_a)
            record = await client.create(T_TAREA, valores)
    except (ValueError, _ErrorSPM, ServiceNowError) as exc:
        return _error(exc, T_TAREA)
    return _resultado(inst, T_TAREA, record, instancia=instancia, historia=record.get("story"))


# --------------------------------------------------------------------------- sprints


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True))
async def spm_asignar_sprint(instancia: str, historias: list[str], sprint: str) -> dict[str, Any]:
    """[SPM] Asigna una o varias historias a un sprint (campo sprint de rm_story).
    Solo en instancias dev o test. Devuelve el resultado de cada historia por separado.

    Args:
        instancia: alias de la instancia (ver listar_instancias).
        historias: números (STRY0001001), títulos o sys_ids de las historias.
        sprint: número (SPNT0001001), nombre o sys_id del sprint.
    """
    if not historias:
        return {"ok": False, "error": "No se recibieron historias."}
    try:
        inst = resolve_writable(instancia)
        async with sn_client(inst) as client:
            sprint_id = await _ref(client, T_SPRINT, sprint)
            resultados = []
            for h in historias:
                try:
                    sys_id = await _ref(client, T_HISTORIA, h)
                    rec = await client.update(T_HISTORIA, sys_id, {"sprint": sprint_id})
                    resultados.append({"historia": rec.get("number", h), "ok": True})
                except (_ErrorSPM, ServiceNowError) as exc:
                    resultados.append({"historia": h, "ok": False, "error": str(exc)})
    except (ValueError, _ErrorSPM, ServiceNowError) as exc:
        return _error(exc, T_SPRINT)
    return {
        "ok": all(r["ok"] for r in resultados),
        "instancia": instancia,
        "sprint": sprint,
        "asignadas": sum(r["ok"] for r in resultados),
        "resultados": resultados,
    }


# --------------------------------------------------------------------------- backlog


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
async def spm_consultar_backlog(
    instancia: str,
    epica: str | None = None,
    producto: str | None = None,
    sprint: str | None = None,
    solo_activas: bool = True,
    limite: int = 50,
) -> dict[str, Any]:
    """[SPM] Lista las historias de una épica, producto o sprint con su estado y
    story points, y devuelve los totales por estado. Solo lectura.

    Args:
        instancia: alias de la instancia (ver listar_instancias).
        epica: número, título o sys_id de la épica.
        producto: nombre o sys_id del producto.
        sprint: número, nombre o sys_id del sprint.
        solo_activas: si es true, omite historias cerradas o canceladas.
        limite: máximo de historias (1-100).
    """
    limite = max(1, min(limite, MAX_LIMIT))
    try:
        inst = resolve(instancia)
        async with sn_client(inst) as client:
            filtros = []
            if epica:
                filtros.append(f"epic={await _ref(client, T_EPICA, epica)}")
            if producto:
                filtros.append(f"product={await _ref(client, 'cmdb_application_product_model', producto)}")
            if sprint:
                filtros.append(f"sprint={await _ref(client, T_SPRINT, sprint)}")
            if solo_activas:
                filtros.append("active=true")
            filtros.append("ORDERBYrank")
            rows = await client.query(
                T_HISTORIA,
                query="^".join(filtros),
                fields=[
                    "number", "short_description", "state", "story_points",
                    "epic", "sprint", "assigned_to", "priority",
                ],
                limit=limite,
            )
    except (ValueError, _ErrorSPM, ServiceNowError) as exc:
        return _error(exc, T_HISTORIA)

    por_estado: dict[str, dict[str, int]] = {}
    puntos_total = 0
    for r in rows:
        pts = int(float(r.get("story_points") or 0))
        puntos_total += pts
        e = por_estado.setdefault(r.get("state") or "(sin estado)", {"historias": 0, "puntos": 0})
        e["historias"] += 1
        e["puntos"] += pts
    return {
        "ok": True,
        "instancia": instancia,
        "total_historias": len(rows),
        "puntos_total": puntos_total,
        "por_estado": por_estado,
        "historias": rows,
    }
