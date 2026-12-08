"""Servidor MCP de IPSUM: punto de entrada.

Las herramientas viven en `tools/`, una sección por producto de ServiceNow:
- tools/general.py  [General] cualquier tabla
- tools/itsm.py     [ITSM]    IT Service Management
- tools/spm.py      [SPM]     Strategic Portfolio Management / Agile
- tools/ootb.py     [Modo OOTB] cambios a jobs con respaldo para restaurar
"""

from __future__ import annotations

from . import tools  # noqa: F401  (registra las herramientas en app.mcp)
from .app import mcp


def main() -> None:
    mcp.run()  # transporte stdio, el que usan Claude Desktop y Claude Code


if __name__ == "__main__":
    main()
