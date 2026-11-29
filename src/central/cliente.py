"""Cliente de la central por sockets: invoca cualquiera de los servicios del servidor.

Ejemplos:
    central-cliente productos --categoria perifericos
    central-cliente pedido --producto 3 --cantidad 2     (clave en CENTRAL_API_KEY)
    central-cliente historial --limite 10
"""

import argparse
import socket
import sys
from dataclasses import dataclass
from typing import Any

from rich.console import Console
from rich.table import Table

from central import protocolo, servicios


class ErrorCliente(Exception):
    """Error controlado, identificable por su código sin interpretar una traza."""

    def __init__(self, codigo: str, detalle: str, atencion: int | None = None) -> None:
        super().__init__(detalle)
        self.codigo = codigo
        self.atencion = atencion


@dataclass(frozen=True)
class Respuesta:
    atencion: int
    datos: Any


def solicitar(
    host: str,
    puerto: int,
    servicio: str,
    parametros: dict[str, Any] | None = None,
    *,
    clave: str | None = None,
    timeout: float = 5.0,
) -> Respuesta:
    """Envía una solicitud y devuelve la respuesta, o lanza `ErrorCliente`."""
    solicitud: dict[str, Any] = {"servicio": servicio, "parametros": parametros or {}}
    if clave is not None:
        solicitud["clave"] = clave
    try:
        with socket.create_connection((host, puerto), timeout=timeout) as conexion:
            protocolo.enviar(conexion, solicitud)
            with conexion.makefile("rb") as entrada:
                mensaje = protocolo.recibir(entrada, protocolo.MAX_RESPUESTA)
    except ValueError as error:
        raise ErrorCliente("respuesta_invalida", str(error)) from None
    except ConnectionRefusedError:
        raise ErrorCliente(
            "conexion_rechazada", "No hay un servidor escuchando en el destino"
        ) from None
    except ConnectionError:
        raise ErrorCliente(
            "respuesta_incompleta", "La conexión se interrumpió antes de completar la respuesta"
        ) from None
    except TimeoutError:
        raise ErrorCliente("timeout", "Se agotó el tiempo de conexión o de respuesta") from None
    except OSError as error:
        raise ErrorCliente("error_conexion", str(error)) from None

    atencion = mensaje.get("atencion")
    atencion = atencion if type(atencion) is int else None
    match mensaje.get("tipo"):
        case "ok" if atencion is not None and "datos" in mensaje:
            return Respuesta(atencion, mensaje["datos"])
        case "error":
            detalle = str(mensaje.get("detalle") or "El servidor rechazó la solicitud")
            raise ErrorCliente(str(mensaje.get("codigo")), detalle, atencion)
        case _:
            raise ErrorCliente("respuesta_invalida", "Respuesta con un formato desconocido")


def tabla(filas: list[dict[str, Any]], columnas: dict[str, str]) -> Table:
    """Tabla con las columnas indicadas (clave → título), tal como llegaron del servidor."""
    resultado = Table(header_style="bold")
    for titulo in columnas.values():
        resultado.add_column(titulo)
    for fila in filas:
        resultado.add_row(*(str(fila[clave]) for clave in columnas))
    return resultado


COLUMNAS_PRODUCTOS = {
    "id": "ID",
    "nombre": "Producto",
    "categoria": "Categoría",
    "existencias": "Existencias",
}
COLUMNAS_HISTORIAL = {
    "id": "N.º",
    "registrada_en": "Fecha (UTC)",
    "cliente": "Cliente",
    "hilo": "Hilo",
    "servicio": "Servicio",
    "resultado": "Resultado",
}


def mostrar(consola: Console, servicio: str, respuesta: Respuesta) -> None:
    datos = respuesta.datos
    if servicio == "registrar_pedido":
        consola.print(
            f"Pedido #{datos['id']} registrado: {datos['cantidad']} unidades del producto "
            f"{datos['producto_id']}. Existencias restantes: {datos['existencias_restantes']}."
        )
    elif not datos:
        consola.print("No hay registros que coincidan.")
    else:
        columnas = COLUMNAS_PRODUCTOS if servicio == "consultar_productos" else COLUMNAS_HISTORIAL
        consola.print(tabla(datos, columnas))
    consola.print(f"Número de atención asignado por el servidor: #{respuesta.atencion}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0], formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--puerto", type=int, default=5050)
    parser.add_argument("--timeout", type=float, default=5.0)
    subcomandos = parser.add_subparsers(dest="comando", required=True)
    productos = subcomandos.add_parser("productos", help="consultar productos por categoría")
    productos.add_argument("--categoria", required=True)
    pedido = subcomandos.add_parser("pedido", help="registrar un pedido (requiere clave)")
    pedido.add_argument("--producto", type=int, required=True)
    pedido.add_argument("--cantidad", type=int, required=True)
    pedido.add_argument(
        "--clave",
        default=servicios.clave_configurada(),
        help=f"clave de API; por defecto, la variable {servicios.VARIABLE_CLAVE}",
    )
    historial = subcomandos.add_parser("historial", help="consultar las últimas atenciones")
    historial.add_argument("--limite", type=int, default=servicios.LIMITE_POR_DEFECTO)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error("--timeout debe ser mayor que 0")

    clave = None
    match args.comando:
        case "productos":
            servicio, parametros = "consultar_productos", {"categoria": args.categoria}
        case "pedido":
            servicio = "registrar_pedido"
            parametros = {"producto_id": args.producto, "cantidad": args.cantidad}
            clave = args.clave
        case _:
            servicio, parametros = "consultar_historial", {"limite": args.limite}
    try:
        respuesta = solicitar(
            args.host, args.puerto, servicio, parametros, clave=clave, timeout=args.timeout
        )
    except ErrorCliente as error:
        numero = f" · atención #{error.atencion}" if error.atencion is not None else ""
        print(f"Solicitud rechazada: {error} [código: {error.codigo}{numero}]", file=sys.stderr)
        return 2
    mostrar(Console(), servicio, respuesta)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
