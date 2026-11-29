# Taller 2 — Servidor concurrente con hilos

IS924 — Arquitectura Cliente-Servidor · Universidad Tecnológica de Pereira

**Integrantes:** Hader Rincon · Sandra Rodas

Servidor TCP multicliente y monoservicio que atiende cada conexión en un hilo dedicado. Conserva el servicio de consulta de inventario del Taller 1 (una categoría de entrada, n productos de salida, SQLite) y añade un recurso compartido sincronizado: un contador global de atenciones y un log de conexiones con marca de tiempo.

## Diagrama de capas

![Diagrama de capas: cliente, servidor (hilo principal), hilo por conexión y recurso compartido](docs/diagrama-capas.png)

La fuente editable está en `docs/diagrama-capas.drawio`.

## Requisitos

- Python 3.12 o superior.
- [uv](https://docs.astral.sh/uv/).
- Dependencias de ejecución: [`textual`](https://textual.textualize.io/) y [`rich`](https://github.com/Textualize/rich), solo para las interfaces de terminal. `pytest` y `ruff` se usan únicamente en desarrollo.

```bash
uv sync
```

## Estructura

```text
src/central/
├── protocolo.py    Tramas JSON delimitadas por salto de línea, compartidas por cliente y servidor
├── inventario.py   Servicio de datos en SQLite (heredado del Taller 1)
├── registro.py     Recurso compartido: contador y log protegidos por threading.Lock
├── servidor.py     Hilo aceptador y un hilo por conexión
├── cliente.py      Cliente con errores clasificados
├── simulacion.py   Lanza N clientes en paralelo, mide cada uno y detecta números de atención repetidos
├── simulador.py    Comando central-simulador
├── panel_servidor.py    Interfaz del servidor (Textual), alimentada por los eventos de logging
├── panel_simulador.py   Interfaz del simulador (Textual)
└── estilos.py      Colores comunes de las interfaces
tests/
└── test_servidor.py
docs/
├── diagrama-capas.png       Diagrama de capas (imagen)
└── diagrama-capas.drawio    Fuente editable del diagrama
```

## Ejecución

Terminal 1, servidor:

```bash
uv run central-servidor --demora 1
```

`--demora` simula el tiempo que tarda una atención; sin ella, las respuestas son tan rápidas que la concurrencia no se percibe.

Terminal 2, un cliente:

```bash
uv run central-cliente --categoria perifericos
```

Para detener el servidor se pulsa Ctrl+C: deja de aceptar conexiones, espera las atenciones en curso y muestra el balance final. Después, `q` cierra la interfaz.

## Qué se ve durante la ejecución

Cada vez que el servidor completa una atención, asigna al cliente un **número de atención** tomado del contador compartido. Si el contador funciona, todos los números son distintos; un número repetido indica una condición de carrera.

**Servidor.** En una terminal, el servidor muestra una interfaz que se actualiza en vivo. De arriba hacia abajo contiene:

- un resumen: hilos atendiendo, conexiones aceptadas, atenciones respondidas y números de atención repetidos;
- la tabla **Conexiones**, con una fila por cliente: hilo, estado, número de atención y duración;
- la tabla **Eventos**, con todo lo que ocurre en orden de llegada;
- la barra de estado, con el avance del cierre ordenado y el balance final (contador frente a atenciones respondidas).

Las dos tablas tienen scroll. Si la salida se redirige a un archivo, o si se usa `--texto`, el servidor escribe los mismos eventos como log plano.

**Simulador.** Muestra lo que vive cada cliente, en dos pestañas:

- **Solicitudes** (`s`): una fila por cliente con la categoría pedida, el estado (esperando, respondido o sin respuesta, con su causa), los productos recibidos, el número de atención y la duración. Debajo se muestra la respuesta real del cliente seleccionado, es decir, los productos que le envió el servidor.
- **Línea de tiempo** (`l`): una barra por cliente, desde su conexión hasta su respuesta.

El cliente lento de `--lento` aparece como una solicitud más, que termina sin respuesta cuando el servidor cierra su conexión por inactividad. Debajo de las pestañas está el resultado de la verificación. `q` cierra la interfaz y el resultado queda impreso en la terminal. Con `--texto` se imprimen la tabla de solicitudes, la línea de tiempo y el resultado.

Formas de la línea de tiempo según el modo del servidor:

- **concurrente:** las barras quedan apiladas y duran lo mismo;
- **iterativo:** las barras forman una escalera;
- **sin lock:** los números de atención repetidos aparecen en rojo, junto a los clientes que los recibieron.

## Prueba de concurrencia

### Varias instancias del cliente en paralelo

```bash
for i in $(seq 1 10); do uv run central-cliente --categoria perifericos & done; wait
```

### Simulador con verificación

```bash
uv run central-simulador -n 10
```

Informa el tiempo total, el número de atención que recibió cada cliente y los números repetidos. Termina con código 0 solo si no hubo errores ni repeticiones.

| Demostración | Servidor | Simulador | Resultado esperado |
|---|---|---|---|
| Concurrencia | `central-servidor --demora 1` | `central-simulador -n 10` | Cerca de 1 s en total |
| Comparación con el Taller 1 | `central-servidor --demora 1 --iterativo` | `central-simulador -n 10 --timeout 15` | Cerca de 10 s en total: un cliente tras otro. Con el timeout por defecto (5 s), la mitad de los clientes agota su espera en la cola de `listen()` |
| Cliente lento | `central-servidor --demora 1 --timeout 5` | `central-simulador -n 10 --lento` | Los 10 clientes terminan en cerca de 1 s; el servidor cierra al lento a los 5 s |
| Condición de carrera | `central-servidor --sin-lock` | `central-simulador -n 50` | Números repetidos y total menor que 50 |
| Sincronización correcta | `central-servidor` | `central-simulador -n 50` | Números del 1 al 50 sin repetir |

El log compartido queda en `conexiones.log`. Cada línea registra la marca de tiempo, el número de atención, el hilo que atendió y el cliente.

## Pruebas automáticas

```bash
uv run pytest
uv run ruff check
```

Las pruebas levantan el servidor real sobre un puerto libre y verifican estos comportamientos:

- la atención en paralelo;
- el contador y el log sin condición de carrera;
- el cierre de un cliente inactivo sin afectar a los demás;
- la tolerancia a un cierre abrupto;
- el cierre ordenado con atenciones en curso.
