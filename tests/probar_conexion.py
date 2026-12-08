"""Prueba rápida sin Claude: valida credenciales y lectura contra cada instancia.

Uso:  python tests/probar_conexion.py
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mcp_ipsum.config import load_instances  # noqa: E402
from mcp_ipsum.servicenow import ServiceNowClient, ServiceNowError  # noqa: E402


async def main() -> None:
    for alias, inst in load_instances().items():
        client = ServiceNowClient(inst)
        try:
            rows = await client.query("sys_user", query=f"user_name={inst.user}", fields=["user_name", "name"], limit=1)
            print(f"[OK]    {alias} ({inst.environment}) -> conectado como {rows[0]['name'] if rows else inst.user}")
        except ServiceNowError as exc:
            print(f"[ERROR] {alias} -> {exc}")
        finally:
            await client.close()


asyncio.run(main())
