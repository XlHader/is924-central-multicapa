"""Simulador de clientes concurrentes: verifica concurrencia, sincronización y consistencia."""

import argparse
import socket
import sys
from collections.abc import Callable

from rich.console import Console

from central.estilos import AMARILLO, ROJO
from central.panel_simulador import PanelSimulador
from central.servicios import clave_configurada
from central.simulacion import (
    Informe,
    Resultado,
    linea_de_tiempo,
    resumen,
    simular,
    tabla_solicitudes,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--puerto", type=int, default=5050)
    parser.add_argument("-n", "--clientes", type=int, default=10)
    parser.add_argument("--categoria", default="perifericos")
    parser.add_argument(
        "--pedido",
        type=int,
        metavar="PRODUCTO_ID",
        help="cada cliente registra un pedido de 1 unidad de este producto, en lugar de consultar",
    )
    parser.add_argument(
        "--clave",
        default=clave_configurada(),
        help="clave de API para registrar pedidos (por defecto, CENTRAL_API_KEY)",
    )
    parser.add_argument(
        "--timeout", type=float, default=5.0, help="espera máxima de cada cliente, en segundos"
    )
    parser.add_argument(
        "--lento",
        action="store_true",
        help="mantener abierta una conexión que nunca envía la solicitud",
    )
    parser.add_argument(
        "--texto", action="store_true", help="informe impreso en lugar de la interfaz interactiva"
    )
    args = parser.parse_args(argv)
    if args.clientes < 1:
        parser.error("-n debe ser al menos 1")
    if args.timeout <= 0:
        parser.error("--timeout debe ser mayor que 0")
    if args.pedido is not None and args.clave is None:
        parser.error("--pedido requiere --clave o la variable CENTRAL_API_KEY")

    consola = Console()
    # El cliente lento ocupa un hilo del servidor antes de que lleguen los demás.
    try:
        lento = socket.create_connection((args.host, args.puerto)) if args.lento else None
    except OSError:
        consola.print(f"Servidor no disponible en {args.host}:{args.puerto}", style=ROJO)
        return 2

    def ejecutar(
        al_responder: Callable[[Resultado], None], avisar: Callable[[str], None]
    ) -> Informe:
        return simular(
            args.host,
            args.puerto,
            args.categoria,
            args.clientes,
            args.timeout,
            producto_id=args.pedido,
            clave=args.clave,
            lento=lento,
            al_responder=al_responder,
            avisar=avisar,
        )

    if args.texto or not sys.stdout.isatty():
        informe = ejecutar(lambda _: None, lambda _: None)
        consola.print(tabla_solicitudes(informe))
        consola.print(linea_de_tiempo(informe))
    else:
        objeto = args.categoria if args.pedido is None else f"pedidos del producto {args.pedido}"
        subtitulo = f"{args.host}:{args.puerto} · {args.clientes} clientes · {objeto}"
        panel = PanelSimulador(
            subtitulo,
            args.clientes,
            args.categoria,
            lento is not None,
            ejecutar,
            producto_id=args.pedido,
        )
        informe = panel.run()
        if informe is None:
            consola.print("Simulación interrumpida antes de terminar.", style=AMARILLO)
            return 1
    consola.print(resumen(informe))  # queda en la terminal al cerrar la interfaz
    return 0 if informe.correcto else 1


if __name__ == "__main__":
    raise SystemExit(main())
