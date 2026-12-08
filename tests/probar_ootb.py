"""Prueba sin conexión de las herramientas [Modo OOTB] con un ServiceNow simulado.

Uso:  python tests/probar_ootb.py
"""

import asyncio
import os
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ["MCP_IPSUM_OOTB_DIR"] = tempfile.mkdtemp(prefix="ootb_test_")

from mcp_ipsum.config import Instance  # noqa: E402
from mcp_ipsum.tools import ootb  # noqa: E402

SID = "a" * 32
INST = Instance("demo", "https://x.service-now.com", "dev", "", "u", "p")
INST2 = Instance("demo2", "https://z.service-now.com", "dev", "", "u", "p")
PROD = Instance("prod", "https://y.service-now.com", "prod", "", "u", "p")


class FakeClient:
    def __init__(self, db):
        self.db = db

    async def query(self, table, query="", fields=None, limit=10, display_value=True):
        sid = query.split("=", 1)[1]
        rec = self.db.get(sid)
        if rec is None or table not in ("sysauto", rec["sys_class_name"]):
            return []
        return [{f: rec[f] for f in (fields or rec) if f in rec}]

    async def update(self, table, sys_id, values):
        self.db[sys_id].update(values)
        return dict(self.db[sys_id])


def nuevo_db():
    return {
        SID: {
            "sys_id": SID,
            "sys_class_name": "sysauto_script",
            "sys_scope": "x",
            "name": "Job de prueba",
            "active": "true",
            "run_type": "periodically",
            "run_period": "1970-01-01 03:00:00",
            "run_time": "1970-01-01 00:00:00",
            "run_dayofweek": "",
            "run_dayofmonth": "",
            "run_start": "2026-01-01 00:00:00",
            "conditional": "false",
            "condition": "",
            "script": "gs.info('x')",
        }
    }


def preparar(db):
    @asynccontextmanager
    async def fake_sn_client(inst):
        yield FakeClient(db)

    ootb.sn_client = fake_sn_client
    ootb.resolve = lambda a: {"demo": INST, "demo2": INST2, "prod": PROD}[a]

    def writable(a):
        i = ootb.resolve(a)
        if not i.can_write:
            raise ValueError("escritura no permitida")
        return i

    ootb.resolve_writable = writable


def check(cond, msg):
    print(("[OK]   " if cond else "[FAIL] ") + msg)
    if not cond:
        raise SystemExit(1)


async def main():
    # Duraciones
    check(ootb.normalizar_duracion("12h") == "1970-01-01 12:00:00", "12h -> 1970-01-01 12:00:00")
    check(ootb.normalizar_duracion("1d") == "1970-01-02 00:00:00", "1d -> 1970-01-02 00:00:00")
    check(ootb.normalizar_duracion("1h30m") == "1970-01-01 01:30:00", "1h30m")
    check(ootb.duracion_legible("1970-01-02 01:30:00") == "1d1h30m", "duración legible")
    for malo in ("", "abc", "0h"):
        try:
            ootb.normalizar_duracion(malo)
            check(False, f"rechaza duración '{malo}'")
        except ValueError:
            check(True, f"rechaza duración '{malo}'")

    db = nuevo_db()
    preparar(db)

    # Validaciones
    r = await ootb.ootb_cambiar_job("demo", SID, {"script": "malo"})
    check(not r["ok"] and "no permitidos" in r["error"], "no deja cambiar el script")
    r = await ootb.ootb_cambiar_job("prod", SID, {"active": False})
    check(not r["ok"], "rechaza cambios en prod")
    r = await ootb.ootb_cambiar_job("demo", "b" * 32, {"active": False})
    check(not r["ok"] and "No existe" in r["error"], "job inexistente")

    # Primer cambio: guarda el original
    r = await ootb.ootb_cambiar_job("demo", SID, {"run_period": "12h"}, motivo="menos carga")
    check(r["ok"] and db[SID]["run_period"] == "1970-01-01 12:00:00", "cambia run_period a 12h")
    check(r["cambios"]["run_period"]["original_ootb"] == "3h", "original OOTB = 3h")

    # Segundo cambio del mismo campo: el original NO se pisa
    r = await ootb.ootb_cambiar_job("demo", SID, {"run_period": "1d", "active": False})
    data = ootb.cargar_respaldo("demo")
    reg = data["registros"][f"sysauto_script:{SID}"]
    check(reg["original"]["run_period"] == "1970-01-01 03:00:00", "segundo cambio no pisa el original")
    check(reg["original"]["active"] == "true", "guarda original de un campo nuevo")
    check(db[SID]["active"] == "false", "desactiva el job")

    # Listar
    r = await ootb.ootb_listar_cambios("demo")
    campos = r["jobs"][0]["campos"]
    check(r["total"] == 1 and campos["run_period"]["actual"] == "1d" and not campos["run_period"]["igual_a_ootb"], "listar compara con la instancia")

    # Restaurar
    r = await ootb.ootb_restaurar("demo")
    check(not r["ok"], "restaurar exige sys_id o todos")
    r = await ootb.ootb_restaurar("demo", todos=True)
    check(r["ok"] and r["restaurados"] == 1, "restaura todos")
    check(db[SID]["run_period"] == "1970-01-01 03:00:00" and db[SID]["active"] == "true", "valores OOTB de vuelta")
    check(ootb.cargar_respaldo("demo")["registros"][f"sysauto_script:{SID}"]["estado"] == "restaurado", "estado = restaurado")
    r = await ootb.ootb_restaurar("demo", todos=True)
    check(r["ok"] and r["resultados"] == [], "nada pendiente tras restaurar")

    # Perfiles
    r = await ootb.ootb_guardar_perfil("demo")
    check(not r["ok"], "no guarda perfil si no hay jobs modificados")
    await ootb.ootb_cambiar_job("demo", SID, {"run_period": "1h"})
    r = await ootb.ootb_guardar_perfil("demo")
    check(r["ok"] and r["perfil"] == "instancia optimizada" and r["total_jobs"] == 1, "guarda perfil 'instancia optimizada'")
    check(r["jobs"][0]["valores"] == {"run_period": "1h"}, "el perfil solo guarda lo que difiere de OOTB")
    check(ootb.ootb_ver_perfiles()["perfiles"][0]["perfil"] == "instancia optimizada", "ver perfiles")

    # Aplicar el perfil en otra instancia (mismos sys_id OOTB)
    db2 = nuevo_db()
    preparar(db2)
    r = await ootb.ootb_aplicar_perfil("demo2")
    check(r["ok"] and r["aplicados"] == 1 and db2[SID]["run_period"] == "1970-01-01 01:00:00", "aplica perfil en otra instancia")
    reg2 = ootb.cargar_respaldo("demo2")["registros"][f"sysauto_script:{SID}"]
    check(reg2["original"]["run_period"] == "1970-01-01 03:00:00", "al aplicar perfil se respalda el OOTB")
    r = await ootb.ootb_aplicar_perfil("demo2")
    check(r["ok"] and r["aplicados"] == 0, "aplicar dos veces no cambia nada")
    r = await ootb.ootb_aplicar_perfil("prod")
    check(not r["ok"], "no aplica perfiles en prod")
    r = await ootb.ootb_aplicar_perfil("demo2", "no existe")
    check(not r["ok"], "perfil inexistente")
    r = await ootb.ootb_restaurar("demo2", sys_id=SID)
    check(r["ok"] and db2[SID]["run_period"] == "1970-01-01 03:00:00", "restaura OOTB tras aplicar perfil")

    print("\nTodas las pruebas pasaron.")


asyncio.run(main())
