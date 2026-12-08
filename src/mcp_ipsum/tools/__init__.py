"""Herramientas del MCP agrupadas por producto de ServiceNow.

- general.py: sirven para cualquier tabla (plataforma).
- itsm.py:    IT Service Management (incidentes, cambios, problemas...).
- spm.py:     Strategic Portfolio Management / Agile (épicas, historias, sprints...).
- ootb.py:    Modo OOTB: cambios a jobs con respaldo de sus valores de fábrica.

Al importar cada módulo sus herramientas se registran en `app.mcp`.
"""

from . import general, itsm, ootb, spm  # noqa: F401
