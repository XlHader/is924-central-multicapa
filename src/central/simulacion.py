"""Simulación de clientes concurrentes: ejecución, informe y su representación con rich.

- Concurrencia: con una demora de atención D, N clientes deben tardar cerca de D, no N·D.
  La línea de tiempo lo muestra: barras apiladas (concurrente) o en escalera (iterativo).
- Sincronización: el servidor entrega a cada cliente un número de atención tomado de su
  contador compartido. Si dos clientes reciben el mismo número, el contador perdió cuentas.
"""

import socket
import time
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from rich.console import Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from central.cliente import ErrorCliente, consultar
from central.estilos import ROJO, VERDE

ANCHO = 40  # columnas de la línea de tiempo; la tabla completa cabe en 80 columnas
LENTO = 0  # número de cliente reservado para la conexión que nunca envía su solicitud
COLUMNAS_SOLICITUD = ("Cliente", "Categoría", "Estado", "Productos", "N.º atención", "Duración")
CAUSAS = {  # código de error → causa visible, breve para que quepa en la tabla
    "cerrado_por_servidor": "cerrada por inactividad",
    "sin_cierre": "sin cierre en 30 s",
    "timeout": "tiempo de espera agotado",
    "conexion_rechazada": "conexión rechazada",
    "respuesta_incompleta": "respuesta incompleta",
    "respuesta_invalida": "respuesta inválida",
    "solicitud_invalida": "solicitud rechazada",
    "error_conexion": "error de conexión",
}


@dataclass(frozen=True)
class Resultado:
    cliente: int
    categoria: str | None  # lo que se pidió; None si el cliente nunca envió su solicitud
    inicio: float  # segundos desde el arranque de la simulación
    fin: float
    atencion: int | None = None  # número de atención asignado por el servidor
    productos: tuple[dict[str, Any], ...] = ()  # respuesta real del servidor
    error: str | None = None

    @property
    def nombre(self) -> str:
        return "lento" if self.cliente == LENTO else f"c{self.cliente:02d}"

    @property
    def causa(self) -> str:
        return CAUSAS.get(self.error or "", self.error or "")


@dataclass(frozen=True)
class Informe:
    resultados: list[Resultado]  # incluye al cliente lento, si lo hubo
    duracion: float  # hasta que respondió el último cliente normal

    @property
    def repetidos(self) -> dict[int, list[str]]:
        """Número de atención → clientes que lo recibieron, solo si fueron varios."""
        clientes = defaultdict(list)
        for r in self.resultados:
            if r.atencion is not None:
                clientes[r.atencion].append(r.nombre)
        return {n: nombres for n, nombres in sorted(clientes.items()) if len(nombres) > 1}

    @property
    def fallidos(self) -> list[Resultado]:
        return [r for r in self.resultados if r.error is not None]

    @property
    def correcto(self) -> bool:
        return not self.repetidos and not self.fallidos


def simular(
    host: str,
    puerto: int,
    categoria: str,
    clientes: int,
    timeout: float,
    *,
    lento: socket.socket | None = None,
    al_responder: Callable[[Resultado], None] = lambda _: None,
    avisar: Callable[[str], None] = lambda _: None,
) -> Informe:
    """Lanza los clientes en paralelo; si hay cliente lento, espera a que el servidor lo cierre."""
    inicio = time.perf_counter()

    def cliente(numero: int) -> Resultado:
        desde = time.perf_counter() - inicio
        try:
            respuesta = consultar(host, puerto, categoria, timeout)
        except ErrorCliente as fallo:
            fin = time.perf_counter() - inicio
            resultado = Resultado(numero, categoria, desde, fin, error=fallo.codigo)
        else:
            fin = time.perf_counter() - inicio
            productos = tuple(respuesta.productos)
            resultado = Resultado(numero, categoria, desde, fin, respuesta.atencion, productos)
        al_responder(resultado)
        return resultado

    with ThreadPoolExecutor(max_workers=clientes) as grupo:
        resultados = list(grupo.map(cliente, range(1, clientes + 1)))
    duracion = time.perf_counter() - inicio

    if lento:
        avisar("Clientes respondidos. Esperando a que el servidor cierre al cliente lento…")
        with lento:
            lento.settimeout(30)
            try:
                cerrado = lento.recv(1) == b""
            except TimeoutError:
                cerrado = False
        error = "cerrado_por_servidor" if cerrado else "sin_cierre"
        lento_final = Resultado(LENTO, None, 0.0, time.perf_counter() - inicio, error=error)
        resultados.append(lento_final)
        al_responder(lento_final)
    return Informe(resultados, duracion)


def linea_de_tiempo(informe: Informe) -> Table:
    """Una barra por cliente, desde su conexión hasta su respuesta, en una escala común."""
    total = max(r.fin for r in informe.resultados)  # incluye la espera del cliente lento
    escala = ANCHO / total
    repetidos = informe.repetidos
    tabla = Table(
        title="Línea de tiempo · una barra por cliente, de la conexión a la respuesta",
        header_style="bold",
    )
    tabla.add_column("Cliente", no_wrap=True, min_width=7)
    tabla.add_column("N.º de atención", justify="right", no_wrap=True)
    tabla.add_column(f"0 s{f'{total:.2f} s':>{ANCHO - 3}}", no_wrap=True, min_width=ANCHO)
    tabla.add_column("Duración", justify="right", no_wrap=True, min_width=8)
    for r in sorted(informe.resultados, key=lambda r: r.fin):  # por hora de respuesta
        desde = min(int(r.inicio * escala), ANCHO - 1)
        hasta = min(max(desde + 1, round(r.fin * escala)), ANCHO)
        if r.atencion is None:
            etiqueta, estilo = Text("sin respuesta", style=ROJO), ROJO
        elif r.atencion in repetidos:
            etiqueta, estilo = Text(f"#{r.atencion} repetido", style=f"bold {ROJO}"), ROJO
        else:
            etiqueta, estilo = Text(f"#{r.atencion}", style=VERDE), VERDE
        barra = Text(" " * desde) + Text("█" * (hasta - desde), style=estilo)
        tabla.add_row(r.nombre, etiqueta, barra, f"{r.fin - r.inicio:.2f} s")
    return tabla


def celdas_solicitud(r: Resultado, repetidos: set[int] | dict[int, Any]) -> tuple[Text, ...]:
    """Fila de la tabla de solicitudes: qué pidió el cliente y qué le respondió el servidor."""
    if r.error is not None:
        estado = Text(f"✘ {r.causa}", style=ROJO)
        numero = Text("sin respuesta", style=ROJO, justify="right")
    else:
        estado = Text("✔ respondido", style=VERDE)
        repetido = r.atencion in repetidos
        numero = Text(
            f"#{r.atencion} repetido" if repetido else f"#{r.atencion}",
            style=f"bold {ROJO}" if repetido else VERDE,
            justify="right",
        )
    return (
        Text(r.nombre),
        Text(r.categoria or "—", style="" if r.categoria else "dim"),
        estado,
        Text("—" if r.error else str(len(r.productos)), justify="right"),
        numero,
        Text(f"{r.fin - r.inicio:.2f} s", justify="right"),
    )


def tabla_solicitudes(informe: Informe) -> Table:
    """Las solicitudes de todos los clientes, para la salida en texto."""
    tabla = Table(
        title="Solicitudes · lo que pidió cada cliente y lo que recibió", header_style="bold"
    )
    for columna in COLUMNAS_SOLICITUD:
        # Solo el estado puede partirse en dos líneas si la terminal es estrecha.
        tabla.add_column(columna, no_wrap=columna != "Estado")
    repetidos = informe.repetidos
    for r in informe.resultados:
        tabla.add_row(*celdas_solicitud(r, repetidos))
    return tabla


def resumen(informe: Informe) -> Panel:
    """Resultado de la verificación, en lenguaje explícito."""
    normales = [r for r in informe.resultados if r.cliente != LENTO]
    atendidos = [r for r in informe.resultados if r.atencion is not None]
    distintos = len({r.atencion for r in atendidos})
    lento = next((r for r in informe.resultados if r.cliente == LENTO), None)
    lineas = [
        Text.assemble(
            ("Clientes lanzados: ", "bold"),
            f"{len(normales)}" + (" + 1 lento" if lento else ""),
            ("   Respondidos: ", "bold"),
            f"{len(atendidos)} de {len(informe.resultados)}",
            ("   Tiempo de los clientes normales: ", "bold"),
            f"{informe.duracion:.2f} s",
        ),
        Text(
            "Cada cliente recibe del servidor un número de atención, tomado del contador "
            "compartido. Si el contador funciona, todos los números son distintos.",
            style="dim",
        ),
        Text.assemble(
            ("Números de atención distintos: ", "bold"), f"{distintos} de {len(atendidos)}"
        ),
    ]
    if informe.repetidos:
        detalle = " · ".join(f"#{n} → {', '.join(c)}" for n, c in informe.repetidos.items())
        lineas.append(Text.assemble(("Repetidos: ", "bold"), (detalle, f"bold {ROJO}")))
        lineas.append(
            Text(
                f"✘ Condición de carrera: {len(atendidos) - distintos} clientes recibieron un "
                "número que ya tenía otro cliente.",
                style=f"bold {ROJO}",
            )
        )
    else:
        lineas.append(
            Text("✔ Ningún número se repitió: el contador no perdió cuentas.", style=VERDE)
        )
    for r in informe.fallidos:
        if r.cliente != LENTO:
            lineas.append(Text(f"✘ {r.nombre} no recibió respuesta: {r.causa}.", style=ROJO))
    if lento and lento.error == "cerrado_por_servidor":
        lineas.append(
            Text(
                "✘ Cliente lento: no recibió respuesta. Nunca envió su solicitud y el servidor "
                f"cerró su conexión por inactividad a los {lento.fin:.2f} s.",
                style=f"bold {ROJO}",
            )
        )
        if all(r.error is None for r in normales):
            lineas.append(
                Text(
                    f"✔ Los otros {len(normales)} clientes no lo esperaron: terminaron en "
                    f"{informe.duracion:.2f} s.",
                    style=VERDE,
                )
            )
    elif lento:
        lineas.append(
            Text("✘ Cliente lento: el servidor no cerró su conexión en 30 s.", style=f"bold {ROJO}")
        )
    return Panel(
        Group(*lineas), title="Resultado", border_style=VERDE if informe.correcto else ROJO
    )
