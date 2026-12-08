# MCP Ipsum — Fase 1

Servidor MCP en Python para que Claude opere varias instancias de ServiceNow.

## Herramientas

Agrupadas por producto de ServiceNow. Cada descripción empieza con la sección
(`[General]`, `[ITSM]`, `[SPM]`, `[Modo OOTB]`) y las de producto llevan prefijo en el nombre (`spm_`, `itsm_`, `ootb_`).
Las herramientas que escriben se rechazan en instancias `prod`.

### General (plataforma, cualquier tabla) — `tools/general.py`

| Herramienta | Qué hace | Escribe |
|---|---|---|
| `listar_instancias` | Lista los alias registrados, su entorno y si permiten escritura | No |
| `consultar_tabla` | Consulta registros con encoded query (Table API) | No |
| `describir_tabla` | Lista los campos de una tabla (tipo, obligatorio, referencia) | No |
| `crear_registro` | Crea un registro en cualquier tabla | Sí |
| `actualizar_registro` | Actualiza campos de un registro por sys_id | Sí |

### ITSM (IT Service Management) — `tools/itsm.py`

Todavía sin herramientas propias: incidentes, cambios y problemas se operan con las de **General**.

### SPM (Strategic Portfolio Management / Agile) — `tools/spm.py`

Requieren el plugin **Agile Development 2.0** (`com.snc.sdlc.agile.2.0`).
Las referencias aceptan sys_id o un valor legible (número, nombre, usuario) y las
opciones aceptan el valor o la etiqueta (`Coding`, `2 - High`).

| Herramienta | Qué hace | Tabla | Escribe |
|---|---|---|---|
| `spm_crear_epica` | Crea una épica con producto, equipo y prioridad | `rm_epic` | Sí |
| `spm_crear_historia` | Crea una historia "Como… quiero… para…" con criterios de aceptación numerados, épica, puntos y sprint | `rm_story` | Sí |
| `spm_crear_tarea` | Desglosa una historia en tareas (análisis, desarrollo, pruebas) con horas | `rm_scrum_task` | Sí |
| `spm_asignar_sprint` | Mete una o varias historias a un sprint | `rm_story` | Sí |
| `spm_consultar_backlog` | Historias de una épica/producto/sprint con totales de puntos por estado | `rm_story` | No |

### Modo OOTB (jobs programados con respaldo) — `tools/ootb.py`

Para cambiar la frecuencia o activación de jobs (`sysauto`) sin perder su configuración
de fábrica. Antes de cada cambio se guarda el valor original de cada campo en
`ootb_respaldos/<alias>.json`; el original de un campo se guarda solo la primera vez,
así que siempre se puede volver al estado OOTB.

| Herramienta | Qué hace | Escribe |
|---|---|---|
| `ootb_cambiar_job` | Respalda y cambia un job. Campos permitidos: `active`, `run_type`, `run_period`, `run_time`, `run_dayofweek`, `run_dayofmonth`, `run_start`, `conditional`, `condition`. `run_period` acepta `12h`, `30m`, `1d`, `1h30m` | Sí |
| `ootb_listar_cambios` | Lista los jobs cambiados con su valor OOTB y el valor actual en la instancia | No |
| `ootb_restaurar` | Devuelve un job (`sys_id`) o todos (`todos=true`) a sus valores OOTB | Sí |
| `ootb_guardar_perfil` | Guarda como perfil (por defecto **"instancia optimizada"**) los valores actuales de todos los jobs modificados | No (solo archivo local) |
| `ootb_ver_perfiles` | Lista los perfiles guardados con sus jobs y valores | No |
| `ootb_aplicar_perfil` | Aplica un perfil a una instancia (con respaldo OOTB de cada job); sirve en otras instancias porque los jobs de fábrica comparten sys_id | Sí |

Los perfiles viven en `ootb_respaldos/perfiles.json`.

Para cambiar jobs usa siempre `ootb_cambiar_job`, no `actualizar_registro`: esta última no guarda respaldo.
Prueba sin conexión: `python tests/probar_ootb.py`.

## Estructura

```
mcp-ipsum/
├── instances.yaml          # registro de instancias (sin contraseñas)
├── .env                    # credenciales (no se sube al repo)
├── src/mcp_ipsum/
│   ├── config.py           # carga instancias + credenciales, política por entorno
│   ├── servicenow.py       # cliente de la Table API
│   ├── app.py              # instancia del servidor MCP y utilidades comunes
│   ├── server.py           # punto de entrada (main)
│   └── tools/
│       ├── general.py      # [General] cualquier tabla
│       ├── itsm.py         # [ITSM]
│       ├── spm.py          # [SPM] épicas, historias, tareas, sprints
│       └── ootb.py         # [Modo OOTB] cambios a jobs con respaldo
├── ootb_respaldos/         # valores originales de los jobs cambiados, por instancia
└── tests/
    ├── probar_conexion.py
    └── probar_ootb.py      # prueba sin conexión de Modo OOTB
```

Para agregar una herramienta nueva, ponla en el módulo de su producto con el prefijo
y la etiqueta correspondientes; `tools/__init__.py` ya importa todos los módulos.

## Instalación (Windows / macOS / Linux)

Requiere Python 3.10 o superior.

```bash
cd mcp-ipsum
python -m venv .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -e .
```

Crea el archivo de credenciales:

```bash
cp .env.example .env      # en Windows: copy .env.example .env
```

y pon el usuario y la contraseña reales en `.env`.

## Paso 1 — Probar la conexión (sin Claude)

```bash
python tests/probar_conexion.py
```

Debe responder `[OK] pdi (dev) -> conectado como System Administrator`.
Si la PDI está dormida, despiértala desde developer.servicenow.com y vuelve a intentar.

## Paso 2 — Probar con MCP Inspector (opcional)

```bash
npx @modelcontextprotocol/inspector .venv/bin/mcp-ipsum
```

(En Windows: `.venv\Scripts\mcp-ipsum.exe`). Abre la URL que imprime, pulsa **Connect** y ejecuta las herramientas a mano.

## Paso 3 — Conectarlo a Claude Desktop

Edita `claude_desktop_config.json`
(Windows: `%APPDATA%\Claude\claude_desktop_config.json`;
macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "mcp-ipsum": {
      "command": "C:\\ruta\\a\\mcp-ipsum\\.venv\\Scripts\\mcp-ipsum.exe"
    }
  }
}
```

En macOS/Linux el `command` es `/ruta/a/mcp-ipsum/.venv/bin/mcp-ipsum`.
Reinicia Claude Desktop y prueba:

- "¿Qué instancias tengo disponibles?"
- "Muéstrame los 5 incidentes activos más recientes en pdi"
- "Crea un incidente en pdi con descripción corta 'Prueba desde MCP Ipsum'"

Para Claude Code: `claude mcp add mcp-ipsum -- /ruta/a/.venv/bin/mcp-ipsum`

## Agregar otra instancia

1. Agrega un bloque en `instances.yaml` con su alias, url, `environment` y los nombres de sus variables.
2. Agrega esas variables al `.env`.
3. Reinicia el cliente MCP.

## Seguridad

- Las contraseñas solo viven en `.env`; `instances.yaml` puede ir al repo.
- `prod` es solo lectura por diseño (`WRITABLE_ENVIRONMENTS` en `config.py`).
- Siguiente mejora: cambiar auth basic por OAuth (client credentials) por instancia.
