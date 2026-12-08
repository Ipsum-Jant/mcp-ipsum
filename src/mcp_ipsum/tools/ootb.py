"""[Modo OOTB] Cambios a jobs programados con respaldo de sus valores de fábrica (OOTB).

Antes de cambiar un job, `ootb_cambiar_job` guarda en un archivo local el valor que
tenía cada campo. Así se puede ver en todo momento qué se cambió y devolver la
instancia a su configuración original ("out of the box") con `ootb_restaurar`.

El respaldo vive en `ootb_respaldos/<alias>.json` dentro del proyecto (o en la carpeta
de la variable de entorno MCP_IPSUM_OOTB_DIR). El valor original de un campo se guarda
solo la primera vez que se cambia: los cambios posteriores no lo pisan.

Los perfiles (p. ej. "instancia optimizada") guardan los valores modificados de los jobs
para volver a aplicarlos en esta u otra instancia con `ootb_aplicar_perfil`.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mcp.types import ToolAnnotations

from ..app import check_sys_id, mcp, record_url, resolve, resolve_writable, sn_client
from ..config import PROJECT_ROOT
from ..servicenow import ServiceNowError

# Campos de programación que se pueden cambiar con estas herramientas. El script del job
# queda fuera a propósito: Modo OOTB es para frecuencia y activación, no para código.
CAMPOS_PERMITIDOS = (
    "active",
    "run_type",
    "run_period",
    "run_time",
    "run_dayofweek",
    "run_dayofmonth",
    "run_start",
    "conditional",
    "condition",
)
CAMPOS_FOTO = ("name", "sys_class_name", "sys_scope", *CAMPOS_PERMITIDOS)
CAMPOS_DURACION = ("run_period",)

_DURACION = re.compile(r"^\s*(?:(\d+)\s*d)?\s*(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?\s*(?:(\d+)\s*s)?\s*$", re.I)
_DURACION_RAW = re.compile(r"^1970-01-(\d{2}) (\d{2}):(\d{2}):(\d{2})$")


# ---------------------------------------------------------------- respaldo local


def carpeta_respaldos() -> Path:
    return Path(os.getenv("MCP_IPSUM_OOTB_DIR", PROJECT_ROOT / "ootb_respaldos"))


def _archivo(alias: str) -> Path:
    return carpeta_respaldos() / f"{alias}.json"


def cargar_respaldo(alias: str) -> dict[str, Any]:
    path = _archivo(alias)
    if not path.exists():
        return {"instancia": alias, "registros": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def guardar_respaldo(alias: str, data: dict[str, Any]) -> None:
    path = _archivo(alias)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Escritura atómica: si algo falla a medias, el respaldo anterior sigue intacto.
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{alias}.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------- duraciones


def normalizar_duracion(valor: Any) -> str:
    """Convierte '12h', '30m', '1d', '1h30m' o '90s' al formato de ServiceNow
    ('1970-01-01 12:00:00'). Si ya viene en ese formato, lo devuelve igual."""
    texto = str(valor).strip()
    if _DURACION_RAW.match(texto):
        return texto
    m = _DURACION.match(texto)
    if not texto or not m or not any(m.groups()):
        raise ValueError(
            f"Duración inválida: '{valor}'. Usa por ejemplo '12h', '30m', '1d', '1h30m' "
            "o el formato de ServiceNow '1970-01-01 12:00:00'."
        )
    d, h, mi, s = (int(x or 0) for x in m.groups())
    total = ((d * 24 + h) * 60 + mi) * 60 + s
    if total <= 0:
        raise ValueError("La duración debe ser mayor que cero.")
    dias, resto = divmod(total, 86400)
    horas, resto = divmod(resto, 3600)
    minutos, segundos = divmod(resto, 60)
    return f"1970-01-{dias + 1:02d} {horas:02d}:{minutos:02d}:{segundos:02d}"


def duracion_legible(valor: Any) -> str:
    """'1970-01-01 12:00:00' -> '12h'. Otros valores se devuelven tal cual."""
    m = _DURACION_RAW.match(str(valor or ""))
    if not m:
        return str(valor)
    dias, h, mi, s = int(m.group(1)) - 1, *(int(x) for x in m.groups()[1:])
    partes = [f"{n}{u}" for n, u in ((dias, "d"), (h, "h"), (mi, "m"), (s, "s")) if n]
    return "".join(partes) or "0s"


def _legible(campo: str, valor: Any) -> Any:
    return duracion_legible(valor) if campo in CAMPOS_DURACION else valor


# ---------------------------------------------------------------- ServiceNow


async def _leer_job(client, sys_id: str, campos: list[str]) -> dict[str, Any]:
    """Lee el job con valores crudos (no display) desde su tabla concreta."""
    base = await client.query("sysauto", query=f"sys_id={sys_id}", fields=["sys_class_name"], limit=1, display_value=False)
    if not base:
        raise ValueError(f"No existe un job programado (sysauto) con sys_id {sys_id}.")
    tabla = base[0]["sys_class_name"]
    rows = await client.query(tabla, query=f"sys_id={sys_id}", fields=list(dict.fromkeys(["sys_id", *campos])), limit=1, display_value=False)
    if not rows:
        raise ValueError(f"No se pudo leer el job {sys_id} en la tabla {tabla}.")
    return {"tabla": tabla, **rows[0]}


def _preparar_valores(valores: dict[str, Any]) -> dict[str, str]:
    if not valores:
        raise ValueError("No se recibieron valores para cambiar.")
    invalidos = [c for c in valores if c not in CAMPOS_PERMITIDOS]
    if invalidos:
        raise ValueError(
            f"Campos no permitidos en Modo OOTB: {', '.join(invalidos)}. "
            f"Permitidos: {', '.join(CAMPOS_PERMITIDOS)}."
        )
    limpios: dict[str, str] = {}
    for campo, valor in valores.items():
        if campo in CAMPOS_DURACION:
            limpios[campo] = normalizar_duracion(valor)
        elif isinstance(valor, bool):
            limpios[campo] = "true" if valor else "false"
        else:
            limpios[campo] = str(valor)
    return limpios


# ---------------------------------------------------------------- herramientas


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True))
async def ootb_cambiar_job(
    instancia: str, sys_id: str, valores: dict[str, Any], motivo: str = ""
) -> dict[str, Any]:
    """[Modo OOTB] Cambia la programación de un job (sysauto) guardando ANTES sus valores
    originales, para poder devolverlo a su configuración de fábrica con ootb_restaurar.
    Usa siempre esta herramienta (y no actualizar_registro) para cambiar jobs.
    Solo en instancias dev o test.

    Args:
        instancia: alias de la instancia (ver listar_instancias).
        sys_id: sys_id del job (búscalo en la tabla 'sysauto' con consultar_tabla).
        valores: campos a cambiar. Permitidos: active, run_type, run_period, run_time,
            run_dayofweek, run_dayofmonth, run_start, conditional, condition.
            run_period acepta '12h', '30m', '1d', '1h30m'. Ej.: {"run_period": "12h"}
            o {"active": false}.
        motivo: por qué se cambia (queda en el historial del respaldo).
    """
    try:
        inst = resolve_writable(instancia)
        check_sys_id(sys_id)
        cambios = _preparar_valores(valores)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    try:
        async with sn_client(inst) as client:
            res = await _cambiar_con_respaldo(client, instancia, sys_id, cambios, motivo)
    except (ValueError, ServiceNowError) as exc:
        return {"ok": False, "error": str(exc), "nota": "Si el respaldo alcanzó a guardarse, no se perdió nada."}
    return {"ok": True, "instancia": instancia, **res, "respaldo": str(_archivo(instancia)), "url": record_url(inst, res["tabla"], sys_id)}


async def _cambiar_con_respaldo(client, instancia: str, sys_id: str, cambios: dict[str, str], motivo: str) -> dict[str, Any]:
    """Respalda los valores actuales (solo la primera vez por campo) y aplica el cambio."""
    job = await _leer_job(client, sys_id, list(CAMPOS_FOTO))
    tabla = job["tabla"]
    faltan = [c for c in cambios if c not in job]
    if faltan:
        raise ValueError(f"El job no tiene los campos: {', '.join(faltan)}.")

    # 1) Respaldo antes de tocar nada.
    data = cargar_respaldo(instancia)
    reg = data["registros"].setdefault(
        f"{tabla}:{sys_id}",
        {
            "tabla": tabla,
            "sys_id": sys_id,
            "nombre": job.get("name"),
            "foto_inicial": {c: job.get(c) for c in CAMPOS_FOTO if c in job},
            "foto_inicial_en": _ahora(),
            "original": {},
            "historial": [],
        },
    )
    reg["original"].update({c: job[c] for c in cambios if c not in reg["original"]})
    reg["estado"] = "modificado"
    reg["historial"].append({"fecha": _ahora(), "accion": "respaldo", "antes": {c: job[c] for c in cambios}, "motivo": motivo})
    guardar_respaldo(instancia, data)

    # 2) Cambio en ServiceNow.
    await client.update(tabla, sys_id, cambios)
    despues = await _leer_job(client, sys_id, list(cambios))
    reg["historial"].append({"fecha": _ahora(), "accion": "cambio", "despues": {c: despues.get(c) for c in cambios}, "motivo": motivo})
    if all(despues.get(c) == v for c, v in reg["original"].items()):
        reg["estado"] = "restaurado"  # el cambio dejó el job igual que de fábrica
    guardar_respaldo(instancia, data)

    return {
        "job": reg["nombre"],
        "tabla": tabla,
        "sys_id": sys_id,
        "cambios": {
            c: {"original_ootb": _legible(c, reg["original"][c]), "antes": _legible(c, job[c]), "ahora": _legible(c, despues.get(c))}
            for c in cambios
        },
    }


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
async def ootb_listar_cambios(instancia: str, comparar_con_instancia: bool = True) -> dict[str, Any]:
    """[Modo OOTB] Lista los jobs cambiados en una instancia con su valor original (OOTB)
    y, si comparar_con_instancia es true, el valor que tienen ahora en ServiceNow.

    Args:
        instancia: alias de la instancia (ver listar_instancias).
        comparar_con_instancia: consulta el valor actual de cada campo en ServiceNow.
    """
    try:
        inst = resolve(instancia)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    data = cargar_respaldo(instancia)
    salida = []
    try:
        async with sn_client(inst) as client:
            for reg in data["registros"].values():
                item: dict[str, Any] = {
                    "job": reg.get("nombre"),
                    "tabla": reg["tabla"],
                    "sys_id": reg["sys_id"],
                    "estado": reg.get("estado"),
                    "ultimo_motivo": next((h.get("motivo") for h in reversed(reg["historial"]) if h.get("motivo")), ""),
                }
                actual: dict[str, Any] = {}
                if comparar_con_instancia:
                    try:
                        actual = await _leer_job(client, reg["sys_id"], list(reg["original"]))
                    except ValueError as exc:
                        item["error"] = str(exc)
                item["campos"] = {
                    c: {
                        "original_ootb": _legible(c, v),
                        **({"actual": _legible(c, actual.get(c)), "igual_a_ootb": actual.get(c) == v} if actual else {}),
                    }
                    for c, v in reg["original"].items()
                }
                salida.append(item)
    except ServiceNowError as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "instancia": instancia, "respaldo": str(_archivo(instancia)), "total": len(salida), "jobs": salida}


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True))
async def ootb_restaurar(instancia: str, sys_id: str = "", todos: bool = False) -> dict[str, Any]:
    """[Modo OOTB] Devuelve jobs a sus valores originales (OOTB) guardados por
    ootb_cambiar_job. Indica un sys_id para restaurar un job, o todos=true para
    restaurar todos los jobs modificados de la instancia. Solo en instancias dev o test.

    Args:
        instancia: alias de la instancia (ver listar_instancias).
        sys_id: sys_id del job a restaurar.
        todos: true para restaurar todos los jobs con estado 'modificado'.
    """
    try:
        inst = resolve_writable(instancia)
        if bool(sys_id) == bool(todos):
            raise ValueError("Indica un sys_id o todos=true (solo una de las dos opciones).")
        if sys_id:
            check_sys_id(sys_id)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    data = cargar_respaldo(instancia)
    if sys_id:
        objetivos = [r for r in data["registros"].values() if r["sys_id"] == sys_id]
        if not objetivos:
            return {"ok": False, "error": f"No hay respaldo OOTB del job {sys_id} en '{instancia}'."}
    else:
        objetivos = [r for r in data["registros"].values() if r.get("estado") == "modificado"]
        if not objetivos:
            return {"ok": True, "instancia": instancia, "mensaje": "No hay jobs modificados que restaurar.", "resultados": []}

    resultados = []
    async with sn_client(inst) as client:
        for reg in objetivos:
            res: dict[str, Any] = {"job": reg.get("nombre"), "sys_id": reg["sys_id"]}
            try:
                antes = await _leer_job(client, reg["sys_id"], list(reg["original"]))
                await client.update(reg["tabla"], reg["sys_id"], reg["original"])
                despues = await _leer_job(client, reg["sys_id"], list(reg["original"]))
            except (ValueError, ServiceNowError) as exc:
                res.update(ok=False, error=str(exc))
                resultados.append(res)
                continue
            iguales = all(despues.get(c) == v for c, v in reg["original"].items())
            reg["estado"] = "restaurado" if iguales else "modificado"
            reg["historial"].append(
                {"fecha": _ahora(), "accion": "restaurar", "antes": {c: antes.get(c) for c in reg["original"]}, "despues": {c: despues.get(c) for c in reg["original"]}}
            )
            res.update(
                ok=iguales,
                campos={c: {"antes": _legible(c, antes.get(c)), "ahora": _legible(c, despues.get(c))} for c in reg["original"]},
            )
            if not iguales:
                res["error"] = "ServiceNow no dejó todos los campos en su valor original."
            resultados.append(res)
    guardar_respaldo(instancia, data)
    return {
        "ok": all(r.get("ok") for r in resultados),
        "instancia": instancia,
        "restaurados": sum(1 for r in resultados if r.get("ok")),
        "resultados": resultados,
    }


# ---------------------------------------------------------------- perfiles

PERFIL_OPTIMIZADO = "instancia optimizada"


def _archivo_perfiles() -> Path:
    return carpeta_respaldos() / "perfiles.json"


def cargar_perfiles() -> dict[str, Any]:
    path = _archivo_perfiles()
    if not path.exists():
        return {"perfiles": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def guardar_perfiles(data: dict[str, Any]) -> None:
    path = _archivo_perfiles()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".perfiles.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True))
async def ootb_guardar_perfil(instancia: str, nombre: str = PERFIL_OPTIMIZADO) -> dict[str, Any]:
    """[Modo OOTB] Guarda como perfil (por defecto "instancia optimizada") los valores
    que tienen AHORA en la instancia todos los jobs modificados con ootb_cambiar_job.
    El perfil se puede volver a aplicar con ootb_aplicar_perfil, en esta u otra
    instancia (los jobs de fábrica tienen el mismo sys_id en todas). Si el perfil ya
    existe, se reemplaza. No cambia nada en ServiceNow.

    Args:
        instancia: alias de la instancia de donde se toman los valores.
        nombre: nombre del perfil.
    """
    try:
        inst = resolve(instancia)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    nombre = nombre.strip() or PERFIL_OPTIMIZADO
    modificados = [r for r in cargar_respaldo(instancia)["registros"].values() if r.get("estado") == "modificado"]
    if not modificados:
        return {"ok": False, "error": f"No hay jobs modificados en '{instancia}' para guardar en el perfil."}

    jobs: dict[str, Any] = {}
    try:
        async with sn_client(inst) as client:
            for reg in modificados:
                actual = await _leer_job(client, reg["sys_id"], list(reg["original"]))
                valores = {c: actual[c] for c in reg["original"] if c in actual and actual[c] != reg["original"][c]}
                if valores:
                    jobs[reg["sys_id"]] = {"tabla": reg["tabla"], "nombre": reg.get("nombre"), "valores": valores}
    except (ValueError, ServiceNowError) as exc:
        return {"ok": False, "error": str(exc)}

    data = cargar_perfiles()
    previo = data["perfiles"].get(nombre, {})
    data["perfiles"][nombre] = {
        "creado_en": previo.get("creado_en", _ahora()),
        "actualizado_en": _ahora(),
        "origen": instancia,
        "jobs": jobs,
    }
    guardar_perfiles(data)
    return {
        "ok": True,
        "perfil": nombre,
        "origen": instancia,
        "total_jobs": len(jobs),
        "jobs": [{"job": j["nombre"], "sys_id": s, "valores": {c: _legible(c, v) for c, v in j["valores"].items()}} for s, j in jobs.items()],
        "archivo": str(_archivo_perfiles()),
    }


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
def ootb_ver_perfiles() -> dict[str, Any]:
    """[Modo OOTB] Lista los perfiles guardados (p. ej. "instancia optimizada") con sus
    jobs y los valores que aplican."""
    data = cargar_perfiles()
    return {
        "ok": True,
        "archivo": str(_archivo_perfiles()),
        "perfiles": [
            {
                "perfil": n,
                "origen": p.get("origen"),
                "actualizado_en": p.get("actualizado_en"),
                "jobs": [{"job": j["nombre"], "sys_id": s, "valores": {c: _legible(c, v) for c, v in j["valores"].items()}} for s, j in p["jobs"].items()],
            }
            for n, p in data["perfiles"].items()
        ],
    }


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True))
async def ootb_aplicar_perfil(instancia: str, nombre: str = PERFIL_OPTIMIZADO) -> dict[str, Any]:
    """[Modo OOTB] Aplica un perfil guardado (por defecto "instancia optimizada") a una
    instancia. Cada job se cambia con respaldo de su valor original, igual que con
    ootb_cambiar_job, así que después se puede volver a OOTB con ootb_restaurar.
    Los jobs que ya tienen los valores del perfil no se tocan. Solo en dev o test.

    Args:
        instancia: alias de la instancia donde se aplica.
        nombre: nombre del perfil (ver ootb_ver_perfiles).
    """
    try:
        inst = resolve_writable(instancia)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    perfil = cargar_perfiles()["perfiles"].get(nombre)
    if not perfil:
        return {"ok": False, "error": f"No existe el perfil '{nombre}'. Usa ootb_ver_perfiles."}

    resultados = []
    async with sn_client(inst) as client:
        for sys_id, j in perfil["jobs"].items():
            res: dict[str, Any] = {"job": j["nombre"], "sys_id": sys_id}
            try:
                actual = await _leer_job(client, sys_id, list(j["valores"]))
                pendientes = {c: v for c, v in j["valores"].items() if actual.get(c) != v}
                if not pendientes:
                    res.update(ok=True, accion="sin cambios (ya tenía los valores del perfil)")
                else:
                    cambio = await _cambiar_con_respaldo(client, instancia, sys_id, pendientes, f"Perfil '{nombre}'")
                    res.update(ok=True, accion="aplicado", cambios=cambio["cambios"])
            except (ValueError, ServiceNowError) as exc:
                res.update(ok=False, error=str(exc))
            resultados.append(res)
    return {
        "ok": all(r["ok"] for r in resultados),
        "instancia": instancia,
        "perfil": nombre,
        "aplicados": sum(1 for r in resultados if r.get("accion") == "aplicado"),
        "resultados": resultados,
    }
