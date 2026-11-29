"""Cliente del servicio de inventario: conexión → solicitud → respuesta → fin."""

import argparse
import socket
import sys
from dataclasses import dataclass
from typing import Any

from rich.console import Console
from rich.table import Table

from central import protocolo


class ErrorCliente(Exception):
    """Error controlado, identificable por su código sin interpretar una traza."""

    def __init__(self, codigo: str, detalle: str) -> None:
        super().__init__(detalle)
        self.codigo = codigo


@dataclass(frozen=True)
class Respuesta:
    atencion: int
    productos: list[dict[str, Any]]


def consultar(host: str, puerto: int, categoria: str, timeout: float = 5.0) -> Respuesta:
    """Envía una categoría y recibe los productos hasta la trama de fin."""
    productos: list[dict[str, Any]] = []
    try:
        with socket.create_connection((host, puerto), timeout=timeout) as conexion:
            protocolo.enviar(conexion, {"categoria": categoria})
            with conexion.makefile("rb") as entrada:
                while True:
                    mensaje = protocolo.recibir(entrada)
                    match mensaje.get("tipo"):
                        case "registro" if isinstance(mensaje.get("dato"), dict):
                            productos.append(mensaje["dato"])
                        case "fin":
                            cantidad, atencion = mensaje.get("cantidad"), mensaje.get("atencion")
                            if type(cantidad) is not int or cantidad != len(productos):
                                raise ValueError("El conteo final no coincide con los registros")
                            if type(atencion) is not int:
                                raise ValueError("La trama de fin no incluye el número de atención")
                            return Respuesta(atencion, productos)
                        case "error":
                            raise ErrorCliente(
                                str(mensaje.get("codigo")), "El servidor rechazó la solicitud"
                            )
                        case _:
                            raise ValueError("Tipo de respuesta desconocido")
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


def tabla_productos(productos: list[dict[str, Any]]) -> Table:
    """Los productos recibidos del servidor, tal como llegaron en la respuesta."""
    tabla = Table(header_style="bold")
    tabla.add_column("ID", justify="right")
    tabla.add_column("Producto")
    tabla.add_column("Categoría")
    tabla.add_column("Existencias", justify="right")
    for producto in productos:
        tabla.add_row(
            str(producto["id"]),
            producto["nombre"],
            producto["categoria"],
            str(producto["existencias"]),
        )
    return tabla


def mostrar(respuesta: Respuesta) -> None:
    consola = Console()
    if respuesta.productos:
        consola.print(tabla_productos(respuesta.productos))
    else:
        consola.print("No hay productos que coincidan con la categoría.")
    consola.print(
        f"{len(respuesta.productos)} productos recibidos · "
        f"número de atención asignado por el servidor: #{respuesta.atencion}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--puerto", type=int, default=5050)
    parser.add_argument("--categoria", required=True)
    parser.add_argument("--timeout", type=float, default=5.0)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error("--timeout debe ser mayor que 0")
    try:
        respuesta = consultar(args.host, args.puerto, args.categoria, args.timeout)
    except ErrorCliente as error:
        print(f"Consulta no completada: {error} [código: {error.codigo}]", file=sys.stderr)
        return 2
    mostrar(respuesta)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
