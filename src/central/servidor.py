"""Servidor TCP concurrente y multiservicio: un hilo por conexión.

Ciclo: configuración (bind, listen) → aceptación → hilo por conexión → despacho del servicio
→ registro de la atención en la base de datos → respuesta → cierre ordenado.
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

from central import datos, migraciones, protocolo, servicios
from central.panel_servidor import ManejadorPanel, PanelServidor

log = logging.getLogger(__name__)


def evento(nombre: str, cliente: str, **valores: Any) -> dict[str, Any]:
    """Datos estructurados de un evento; viajan en el LogRecord para la vista en vivo."""
    return {"extra": {"evento": nombre, "cliente": cliente, **valores}}


def enviar_error(conexion: socket.socket, cliente: str, codigo: str, detalle: str) -> None:
    """Informa un error al cliente; si ya se desconectó, solo se registra."""
    try:
        protocolo.enviar(conexion, {"tipo": "error", "codigo": codigo, "detalle": detalle})
    except OSError:
        log.warning("%s se desconectó antes de recibir el error", cliente)


def atender(
    conexion: socket.socket,
    cliente: str,
    ruta_bd: Path,
    clave: str,
    demora: float,
) -> None:
    """Ciclo de servicio de un cliente. Cualquier error cierra solo esta conexión."""
    inicio = time.perf_counter()
    hilo = threading.current_thread().name
    with conexion:
        try:
            with conexion.makefile("rb") as entrada:
                servicio, parametros, credencial = protocolo.validar_solicitud(
                    protocolo.recibir(entrada)
                )
            log.info(
                "Solicitud de %s: servicio '%s'",
                cliente,
                servicio,
                **evento("atendiendo", cliente, servicio=servicio),
            )
            time.sleep(demora)  # tiempo de atención simulado
            try:
                respuesta = {
                    "tipo": "ok",
                    "datos": servicios.despachar(ruta_bd, servicio, parametros, credencial, clave),
                }
                resultado = "ok"
            except servicios.ErrorServicio as error:
                respuesta = {"tipo": "error", "codigo": error.codigo, "detalle": str(error)}
                resultado = error.codigo
            numero = datos.registrar_atencion(ruta_bd, cliente, hilo, servicio, resultado)
            protocolo.enviar(conexion, {**respuesta, "atencion": numero})
            if resultado == "ok":
                log.info(
                    "Atención #%d completada para %s en %.2f s",
                    numero,
                    cliente,
                    time.perf_counter() - inicio,
                    **evento("respondido", cliente, atencion=numero),
                )
            else:
                log.warning(
                    "Atención #%d para %s rechazada: %s",
                    numero,
                    cliente,
                    resultado,
                    **evento("rechazado", cliente, atencion=numero),
                )
        except ValueError as error:
            log.warning(
                "Solicitud inválida de %s: %s", cliente, error, **evento("invalida", cliente)
            )
            enviar_error(conexion, cliente, "solicitud_invalida", str(error))
        except datos.DatosNoDisponibles as error:
            log.error(
                "Capa de datos no disponible atendiendo a %s: %s",
                cliente,
                error,
                **evento("sin_datos", cliente),
            )
            enviar_error(
                conexion, cliente, "datos_no_disponibles", "La base de datos no está disponible"
            )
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
    clave: str,
    detener: threading.Event,
    *,
    timeout: float = 2.0,
    demora: float = 0.0,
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
        hilo = threading.Thread(
            target=atender,
            args=(conexion, cliente, ruta_bd, clave, demora),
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
    clave = servicios.clave_configurada()
    if clave is None:
        log.error("Defina la clave de API en la variable de entorno %s", servicios.VARIABLE_CLAVE)
        return 1
    if faltantes := migraciones.pendientes(args.bd):
        log.error(
            "La base %s no está al día (%s). Ejecute: uv run central-migrar --bd %s",
            args.bd,
            ", ".join(faltantes),
            args.bd,
        )
        return 1
    try:
        servidor = socket.create_server((args.host, args.puerto))
    except OSError as error:
        motivo = error.strerror or error
        log.error("No se pudo escuchar en %s:%d: %s", args.host, args.puerto, motivo)
        return 1
    detener = threading.Event()
    host, puerto = servidor.getsockname()[:2]

    def aceptar() -> None:
        log.info(
            "Servidor listo en %s:%d · servicios: %s",
            host,
            puerto,
            ", ".join(servicios.SERVICIOS),
            extra={"evento": "listo"},
        )
        servir(servidor, args.bd, clave, detener, timeout=args.timeout, demora=args.demora)
        log.info("Servidor detenido", extra={"evento": "detenido"})

    # El hilo principal del proceso queda libre para la interfaz; acepta el hilo `aceptador`.
    aceptador = threading.Thread(target=aceptar, name="aceptador")
    signal.signal(signal.SIGTERM, lambda *_: detener.set())
    with servidor:
        if args.texto or not sys.stdout.isatty():
            signal.signal(signal.SIGINT, lambda *_: detener.set())
            aceptador.start()
            aceptador.join()
            return 0
        panel = PanelServidor(f"{host}:{puerto} · {args.bd}", aceptador.start, detener)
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
