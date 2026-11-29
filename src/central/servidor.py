"""Servidor concurrente de consulta de inventario: un hilo por conexión.

Ciclo: configuración (bind, listen) → aceptación → hilo por conexión → cierre ordenado.
"""

import argparse
import logging
import signal
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any

from rich.console import Console

from central import protocolo
from central.inventario import inicializar_bd, productos_por_categoria
from central.panel_servidor import ManejadorPanel, PanelServidor
from central.registro import RegistroAtenciones

log = logging.getLogger(__name__)


def evento(nombre: str, cliente: str, **datos: Any) -> dict[str, Any]:
    """Datos estructurados de un evento; viajan en el LogRecord para la vista en vivo."""
    return {"extra": {"evento": nombre, "cliente": cliente, **datos}}


def atender(
    conexion: socket.socket,
    cliente: str,
    ruta_bd: Path,
    registro: RegistroAtenciones,
    demora: float,
) -> None:
    """Ciclo de servicio de un cliente. Cualquier error cierra solo esta conexión."""
    inicio = time.perf_counter()
    with conexion:
        try:
            with conexion.makefile("rb") as entrada:
                categoria = protocolo.validar_solicitud(protocolo.recibir(entrada))
            log.info(
                "Solicitud recibida de %s: categoría '%s'",
                cliente,
                categoria,
                **evento("atendiendo", cliente, categoria=categoria),
            )
            productos = productos_por_categoria(ruta_bd, categoria)
            time.sleep(demora)  # tiempo de atención simulado, fuera de la sección crítica
            for producto in productos:
                protocolo.enviar(conexion, {"tipo": "registro", "dato": producto})
            numero = registro.registrar(cliente, categoria, len(productos))
            protocolo.enviar(
                conexion, {"tipo": "fin", "cantidad": len(productos), "atencion": numero}
            )
            log.info(
                "Atención #%d completada para %s: %d productos en %.2f s",
                numero,
                cliente,
                len(productos),
                time.perf_counter() - inicio,
                **evento("respondido", cliente, atencion=numero),
            )
        except ValueError as error:
            log.warning(
                "Solicitud inválida de %s: %s", cliente, error, **evento("invalida", cliente)
            )
            try:
                protocolo.enviar(conexion, {"tipo": "error", "codigo": "solicitud_invalida"})
            except OSError:
                log.warning("%s se desconectó antes de recibir el error", cliente)
        except TimeoutError:
            log.warning(
                "Timeout: se cierra solo la conexión de %s", cliente, **evento("timeout", cliente)
            )
        except ConnectionError:
            log.warning(
                "%s se desconectó antes de completar la operación",
                cliente,
                **evento("desconectado", cliente),
            )
        except Exception:  # frontera del hilo: un fallo imprevisto no debe pasar inadvertido
            log.exception(
                "Error inesperado atendiendo a %s; se cierra solo esta conexión",
                cliente,
                **evento("error", cliente),
            )


def servir(
    servidor: socket.socket,
    ruta_bd: Path,
    registro: RegistroAtenciones,
    detener: threading.Event,
    *,
    timeout: float = 2.0,
    demora: float = 0.0,
    iterativo: bool = False,
) -> None:
    """Bucle de aceptación (hilo `aceptador`); termina cuando se activa `detener`."""
    servidor.settimeout(0.2)  # permite revisar `detener` sin bloquearse en accept()
    hilos: list[threading.Thread] = []
    aceptadas = 0
    while not detener.is_set():
        try:
            conexion, direccion = servidor.accept()
        except TimeoutError:
            continue
        aceptadas += 1
        cliente = f"{direccion[0]}:{direccion[1]}"
        conexion.settimeout(timeout)
        if iterativo:  # arquetipo del Taller 1: el mismo hilo que acepta atiende, y no acepta más
            hilo_actual = threading.current_thread().name
            log.info(
                "Conexión de %s: la atiende el propio %s, sin hilo nuevo",
                cliente,
                hilo_actual,
                **evento("aceptada", cliente, hilo=hilo_actual),
            )
            atender(conexion, cliente, ruta_bd, registro, demora)
            continue
        hilo = threading.Thread(
            target=atender,
            args=(conexion, cliente, ruta_bd, registro, demora),
            name=f"hilo-{aceptadas}",
        )
        hilos = [h for h in hilos if h.is_alive()]
        hilos.append(hilo)
        log.info(
            "Conexión de %s → se lanza %s (hilos activos: %d)",
            cliente,
            hilo.name,
            len(hilos),
            **evento("aceptada", cliente, hilo=hilo.name),
        )
        hilo.start()

    en_curso = [h for h in hilos if h.is_alive()]
    log.info(
        "Cierre ordenado: se esperan %d atenciones en curso",
        len(en_curso),
        extra={"evento": "cierre", "en_curso": len(en_curso)},
    )
    for hilo in en_curso:
        hilo.join()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--puerto", type=int, default=5050)
    parser.add_argument("--bd", type=Path, default=Path("inventario.sqlite"))
    parser.add_argument("--log", type=Path, default=Path("conexiones.log"))
    parser.add_argument(
        "--timeout", type=float, default=2.0, help="inactividad máxima de un cliente, en segundos"
    )
    parser.add_argument(
        "--demora",
        type=float,
        default=0.0,
        help="tiempo de atención simulado por solicitud, en segundos",
    )
    parser.add_argument(
        "--iterativo",
        action="store_true",
        help="atender un cliente a la vez (comparación con el Taller 1)",
    )
    parser.add_argument(
        "--sin-lock",
        action="store_true",
        help="omitir la sincronización (demostración de la condición de carrera)",
    )
    parser.add_argument(
        "--texto",
        action="store_true",
        help="log de texto plano en lugar del panel en vivo",
    )
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error("--timeout debe ser mayor que 0")
    if args.demora < 0:
        parser.error("--demora no puede ser negativa")

    configurar_log_texto()
    try:
        servidor = socket.create_server((args.host, args.puerto))
    except OSError as error:
        motivo = error.strerror or error
        log.error("No se pudo escuchar en %s:%d: %s", args.host, args.puerto, motivo)
        return 1
    inicializar_bd(args.bd)
    registro = RegistroAtenciones(args.log, sincronizado=not args.sin_lock)
    detener = threading.Event()
    modo = "iterativo" if args.iterativo else "concurrente"
    sincronia = "sin lock" if args.sin_lock else "con lock"
    host, puerto = servidor.getsockname()[:2]

    def aceptar() -> None:
        log.info(
            "Servidor listo en %s:%d · %s · %s",
            host,
            puerto,
            modo,
            sincronia,
            extra={"evento": "listo"},
        )
        servir(
            servidor,
            args.bd,
            registro,
            detener,
            timeout=args.timeout,
            demora=args.demora,
            iterativo=args.iterativo,
        )
        log.info(
            "Servidor detenido. Atenciones registradas: %d",
            registro.total,
            extra={"evento": "detenido", "total": registro.total},
        )

    # El hilo principal del proceso queda libre para la interfaz; acepta el hilo `aceptador`.
    aceptador = threading.Thread(target=aceptar, name="aceptador")
    signal.signal(signal.SIGTERM, lambda *_: detener.set())
    with servidor:
        if args.texto or not sys.stdout.isatty():
            signal.signal(signal.SIGINT, lambda *_: detener.set())
            aceptador.start()
            aceptador.join()
            return 0
        panel = PanelServidor(f"{host}:{puerto} · {modo} · {sincronia}", aceptador.start, detener)
        manejador = ManejadorPanel(panel)
        logging.getLogger().handlers = [manejador]
        try:
            panel.run()
        finally:
            detener.set()
            configurar_log_texto()  # lo que falte del cierre se informa como texto
            if aceptador.ident is not None:
                aceptador.join()
        Console().print(panel.informe_final())
    return 0


def configurar_log_texto() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s.%(msecs)03d %(threadName)-10s %(message)s",
        datefmt="%H:%M:%S",
        force=True,
    )


if __name__ == "__main__":
    raise SystemExit(main())
