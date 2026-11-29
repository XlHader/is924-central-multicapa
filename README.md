# Central de inventario multicapa

IS924 — Arquitectura Cliente-Servidor · Universidad Tecnológica de Pereira · 2026-2
Entrega integrada de las Notas 3 (Taller 2: multiservicio, capa de datos y API REST) y 4 (Proyecto final).

**Integrantes:** Hader Rincon · Sandra Rodas

Sistema cliente-servidor con dos puntos de entrada sobre una misma capa de servicios y de datos:

- un **servidor TCP concurrente** (un hilo por conexión) que atiende tres servicios con un protocolo JSON por línea;
- una **API REST** (FastAPI) para sistemas externos, documentada con OpenAPI;
- una **capa de datos** SQLite, con esquema versionado por migraciones y consistente ante acceso concurrente.

El hueco pendiente elegido es la **seguridad**: clave de API para las operaciones de escritura y validación de entradas en cada frontera.

## Arquitectura

![Diagrama de capas](docs/diagrama-capas.png)

| Capa | Módulo | Responsabilidad |
|---|---|---|
| Clientes | `cliente.py`, `simulador.py`, Postman | Invocan los servicios por socket o por HTTP |
| Puntos de entrada | `servidor.py` (TCP :5050), `api.py` (HTTP :8000) | Transporte, validación del formato, concurrencia |
| Servicios | `servicios.py` | Despachador, reglas de negocio y autorización, comunes a ambos puntos de entrada |
| Datos | `datos.py` | Único módulo con SQL; transacciones y manejo de fallas de la base |
| Persistencia | SQLite + `migraciones/` | Tablas `productos`, `pedidos`, `atenciones` y `esquema_migraciones` |

Los diagramas se editan con draw.io: `docs/diagrama-capas.drawio` (capas) y `docs/diagrama-flujo-pedido.drawio` (recorrido de un pedido); cada uno tiene su exportación en PNG. El documento de arquitectura, con las decisiones de diseño y las limitaciones conocidas, está en `docs/arquitectura.pdf` (fuente en `docs/arquitectura/arquitectura.tex`).

## Requisitos

- Python 3.12 o superior.
- [uv](https://docs.astral.sh/uv/).

```bash
uv sync
```

## Configuración

Las operaciones de escritura exigen una clave de API, que se lee de la variable de entorno `CENTRAL_API_KEY`. El servidor y la API no arrancan sin ella.

```bash
export CENTRAL_API_KEY="$(openssl rand -hex 24)"
```

## Base de datos

El esquema se crea y evoluciona con migraciones versionadas, en `src/central/migraciones/`:

| Migración | Contenido |
|---|---|
| `0001_productos.sql` | Catálogo de productos (heredado de las entregas anteriores) |
| `0002_productos_iniciales.sql` | Datos iniciales del catálogo |
| `0003_pedidos_y_atenciones.sql` | Pedidos y bitácora de atenciones (antes, un contador en memoria y un archivo de log) |

```bash
uv run central-migrar                  # crea inventario.sqlite o aplica las migraciones pendientes
uv run central-migrar --bd otra.sqlite
```

Cada migración se aplica una sola vez, en su propia transacción, y queda registrada en la tabla `esquema_migraciones`. El servidor y la API se niegan a arrancar si hay migraciones pendientes.

## Ejecución

Terminal 1, servidor de sockets (interfaz en vivo; `--texto` para log plano):

```bash
uv run central-servidor --demora 1
```

Terminal 2, API REST (documentación interactiva en <http://127.0.0.1:8000/docs>):

```bash
uv run central-api
```

Terminal 3, cliente por sockets:

```bash
uv run central-cliente productos --categoria perifericos
uv run central-cliente pedido --producto 3 --cantidad 2
uv run central-cliente historial --limite 10
```

Simulador de clientes concurrentes:

```bash
uv run central-simulador -n 10                 # consultas simultáneas: concurrencia
uv run central-simulador -n 20 --pedido 3      # pedidos simultáneos: consistencia de existencias
uv run central-simulador -n 10 --lento         # un cliente inactivo no bloquea a los demás
```

Ctrl+C detiene el servidor de forma ordenada: deja de aceptar conexiones y espera las atenciones en curso.

## Servicios por socket

Protocolo: un objeto JSON por línea (`protocolo.py`).

```text
→ {"servicio": "registrar_pedido", "parametros": {"producto_id": 3, "cantidad": 2}, "clave": "…"}
← {"tipo": "ok", "atencion": 12, "datos": {"id": 4, "existencias_restantes": 5, …}}
← {"tipo": "error", "codigo": "existencias_insuficientes", "detalle": "…", "atencion": 13}
```

| Servicio | Parámetros | Clave |
|---|---|---|
| `consultar_productos` | `categoria` | No |
| `registrar_pedido` | `producto_id`, `cantidad` (1 a 100) | Sí |
| `consultar_historial` | `limite` (1 a 100, opcional) | No |

Cada solicitud recibe un **número de atención**, que es el identificador de su registro en la tabla `atenciones`.

## API REST

| Método y ruta | Descripción | Respuestas |
|---|---|---|
| `GET /salud` | Estado de la API y de la base | 200, 503 |
| `GET /productos?categoria=` | Productos, opcionalmente por categoría | 200 |
| `GET /productos/{id}` | Un producto | 200, 404 |
| `GET /pedidos?limite=` | Últimos pedidos | 200 |
| `POST /pedidos` | Registra un pedido; cabecera `X-API-Key` | 201, 401, 404, 409, 422 |
| `GET /atenciones?limite=` | Historial de atenciones del servidor de sockets | 200 |

Los errores tienen un cuerpo uniforme: `{"codigo": "…", "detalle": "…"}`.

```bash
curl http://127.0.0.1:8000/productos?categoria=perifericos
curl -X POST http://127.0.0.1:8000/pedidos -H "X-API-Key: $CENTRAL_API_KEY" \
     -H "Content-Type: application/json" -d '{"producto_id": 3, "cantidad": 1}'
```

### Colección de Postman

`postman/central.postman_collection.json` y el entorno `postman/local.postman_environment.json` (variables `base_url` y `api_key`). En Postman: *Import*, seleccionar el entorno *Local* y asignar a `api_key` el valor de `CENTRAL_API_KEY`. Desde la terminal:

```bash
npx newman run postman/central.postman_collection.json \
    -e postman/local.postman_environment.json --env-var api_key="$CENTRAL_API_KEY"
```

## Pruebas

```bash
uv run pytest
```

Pruebas de integración con TCP, HTTP y SQLite reales: atención en paralelo, números de atención únicos, pedidos simultáneos sin sobreventa, rechazo de escrituras sin clave, validación de entradas, caída de la base con el servidor en marcha, cliente inactivo, cierre abrupto, cierre ordenado y migraciones.

## Estructura

```text
src/central/
├── protocolo.py         Tramas JSON por línea y validación del sobre de la solicitud
├── servidor.py          Hilo aceptador y un hilo por conexión
├── api.py               API REST (FastAPI)
├── servicios.py         Despachador, reglas de negocio y autorización
├── datos.py             Capa de datos (SQLite)
├── migraciones/         Runner y migraciones versionadas (.sql)
├── cliente.py           Cliente por sockets
├── simulacion.py        Clientes concurrentes y verificación de resultados
├── simulador.py         Comando central-simulador
├── panel_servidor.py    Interfaz del servidor (Textual), alimentada por logging
├── panel_simulador.py   Interfaz del simulador (Textual)
└── estilos.py           Colores de las interfaces
tests/                   Pruebas de integración
postman/                 Colección y entorno de Postman
docs/                    Diagramas (draw.io y PNG) y documento de arquitectura
```

## Origen de cada parte

| Entrega | Aporte |
|---|---|
| Parcial | Servicio de consulta de productos por categoría sobre SQLite; protocolo JSON por línea |
| Taller 1 (concurrencia) | Un hilo por conexión, timeout por cliente, cierre ordenado, número de atención |
| Taller 2 (Nota 3) | Tres servicios y despachador, capa de datos con migraciones, pedidos, API REST |
| Proyecto final (Nota 4) | Integración, consistencia concurrente de existencias, seguridad, documentación |
