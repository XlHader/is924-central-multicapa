"""Vista en vivo del servidor con Textual: conexiones, eventos y estado del cierre.

El servidor no conoce esta vista. Sus hilos emiten registros de logging; `ManejadorPanel`
los convierte en mensajes y los encola en el bucle de la interfaz (`post_message` es
seguro entre hilos). Solo el hilo de la interfaz modifica la vista.
"""

import logging
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from rich.console import Group
from rich.panel import Panel
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.message import Message
from textual.widgets import DataTable, Footer, Header, Static

from central.estilos import AMARILLO, CIAN, MAGENTA, ROJO, VERDE

MAX_EVENTOS = 1000  # shortcut: descarta los más antiguos; suficiente para demostraciones
COLUMNAS = ("hilo", "cliente", "estado", "atencion", "duracion")
GIRO = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

ESTADOS = {  # evento → (estado de la conexión, estilo)
    "aceptada": ("esperando solicitud", AMARILLO),
    "atendiendo": ("atendiendo", CIAN),
    "respondido": ("✔ respondido", VERDE),
    "timeout": ("⏱ timeout: cerrada", ROJO),
    "desconectado": ("✘ cliente desconectado", ROJO),
    "invalida": ("✘ solicitud inválida", ROJO),
    "error": ("✘ error inesperado", f"bold {ROJO}"),
}
EVENTOS = {  # evento → (nombre en la tabla de eventos, estilo)
    "listo": ("Servidor listo", "bold"),
    "aceptada": ("Conexión aceptada", AMARILLO),
    "atendiendo": ("Solicitud recibida", CIAN),
    "respondido": ("Atención completada", VERDE),
    "timeout": ("Timeout", ROJO),
    "desconectado": ("Cliente desconectado", ROJO),
    "invalida": ("Solicitud inválida", ROJO),
    "error": ("Error inesperado", f"bold {ROJO}"),
    "cierre": ("Cierre ordenado", MAGENTA),
    "detenido": ("Servidor detenido", f"bold {MAGENTA}"),
}


class Evento(Message):
    """Un registro de logging del servidor, entregado al hilo de la interfaz."""

    def __init__(self, registro: logging.LogRecord) -> None:
        super().__init__()
        self.registro = registro


class ManejadorPanel(logging.Handler):
    """Handler de logging que reenvía cada registro al panel."""

    def __init__(self, panel: "PanelServidor") -> None:
        super().__init__()
        self.panel = panel

    def emit(self, record: logging.LogRecord) -> None:
        if self.panel.is_running:
            self.panel.post_message(Evento(record))


@dataclass
class Conexion:
    hilo: str
    cliente: str
    inicio: float  # marca de tiempo del registro (time.time)
    estado: str = "aceptada"
    atencion: int | None = None
    fin: float | None = None


class PanelServidor(App[None]):
    TITLE = "Central de atención"
    CSS = """
    #resumen { height: auto; padding: 0 1; }
    DataTable { border: round $primary; }
    #conexiones { height: 1fr; }
    #eventos { height: 14; }
    #estado { height: auto; padding: 0 1; border: round $accent; }
    """
    BINDINGS = [
        Binding("ctrl+c", "cerrar", "Cierre ordenado", priority=True),
        Binding("q", "salir", "Salir"),
    ]

    def __init__(self, subtitulo: str, iniciar: Callable[[], None], detener: threading.Event):
        super().__init__()
        self.sub_title = subtitulo
        self._iniciar = iniciar
        self._detener = detener
        self.conexiones: dict[str, Conexion] = {}
        self.total: int | None = None  # contador final del servidor, al detenerse
        self.estado = Text()

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(id="resumen")
        yield DataTable(id="conexiones", cursor_type="none", zebra_stripes=True)
        yield DataTable(id="eventos", cursor_type="none")
        yield Static(id="estado")
        yield Footer()

    def on_mount(self) -> None:
        conexiones = self.query_one("#conexiones", DataTable)
        conexiones.border_title = "Conexiones · una fila por cliente"
        conexiones.add_column("Hilo", key="hilo", width=10)
        conexiones.add_column("Cliente", key="cliente", width=16)
        conexiones.add_column("Estado", key="estado", width=24)
        conexiones.add_column("N.º de atención", key="atencion", width=15)
        conexiones.add_column("Duración", key="duracion", width=9)
        eventos = self.query_one("#eventos", DataTable)
        eventos.border_title = "Eventos · en orden de llegada"
        eventos.add_column("Hora", width=12)
        eventos.add_column("Hilo", width=10)
        eventos.add_column("Evento", width=20)
        eventos.add_column("Detalle")
        self._mostrar_estado("● Atendiendo clientes. Ctrl+C inicia el cierre ordenado.", VERDE)
        self._mostrar_resumen()
        self.set_interval(0.2, self._animar)
        self._iniciar()

    def on_evento(self, mensaje: Evento) -> None:
        registro = mensaje.registro
        nombre = getattr(registro, "evento", None)
        self._agregar_evento(registro, nombre)
        conexiones = self.query_one("#conexiones", DataTable)
        if nombre == "aceptada":
            conexion = Conexion(registro.hilo, registro.cliente, registro.created)
            self.conexiones[conexion.cliente] = conexion
            conexiones.add_row(*self._celdas(conexion, self._repetidos()), key=conexion.cliente)
            conexiones.scroll_end(animate=False)
        elif nombre in ESTADOS and (conexion := self.conexiones.get(registro.cliente)):
            conexion.estado = nombre
            if nombre != "atendiendo":
                conexion.fin = registro.created
                conexion.atencion = getattr(registro, "atencion", None)
            repetidos = self._repetidos()
            # La fila que cambió y las que comparten un número repetido (para marcarlas en rojo).
            afectadas = [c for c in self.conexiones.values() if c.atencion in repetidos]
            self._refrescar_filas(conexiones, [conexion, *afectadas])
        elif nombre == "cierre":
            self._mostrar_estado(
                "◌ Cierre ordenado: el servidor ya no acepta conexiones y espera "
                f"{registro.en_curso} atenciones en curso…",
                AMARILLO,
            )
        elif nombre == "detenido":
            self.total = registro.total
            texto, estilo = self._balance_final()
            self._mostrar_estado(f"{texto} Pulse q para salir.", estilo)
        self._mostrar_resumen()

    def action_cerrar(self) -> None:
        if self._detener.is_set():
            self.exit()
            return
        self._detener.set()
        self._mostrar_estado("◌ Cierre ordenado solicitado…", AMARILLO)

    def action_salir(self) -> None:
        self._detener.set()
        self.exit()

    def informe_final(self) -> Panel:
        """Resumen que queda en la terminal al cerrar la interfaz."""
        estado = Text(*self._balance_final()) if self.total is not None else self.estado
        return Panel(Group(self._resumen(), estado), title=f"{self.title} · {self.sub_title}")

    # Construcción de la vista

    def _repetidos(self) -> set[int]:
        numeros = Counter(c.atencion for c in self.conexiones.values() if c.atencion is not None)
        return {n for n, veces in numeros.items() if veces > 1}

    def _respondidas(self) -> int:
        return sum(c.atencion is not None for c in self.conexiones.values())

    def _resumen(self) -> Text:
        repetidos = self._repetidos()
        return Text.assemble(
            ("Hilos atendiendo: ", "bold"),
            str(sum(c.fin is None for c in self.conexiones.values())),
            ("   Conexiones aceptadas: ", "bold"),
            str(len(self.conexiones)),
            ("   Respondidas: ", "bold"),
            str(self._respondidas()),
            ("   N.º de atención repetidos: ", "bold"),
            (", ".join(f"#{n}" for n in sorted(repetidos)), f"bold {ROJO}")
            if repetidos
            else ("ninguno", VERDE),
        )

    def _balance_final(self) -> tuple[str, str]:
        respondidas = self._respondidas()
        if self.total == respondidas:
            return (
                f"■ Servidor detenido. El contador registró {self.total} atenciones, las mismas "
                f"que se respondieron: no se perdió ninguna cuenta.",
                VERDE,
            )
        return (
            f"■ Servidor detenido. El contador registró {self.total} atenciones, pero se "
            f"respondieron {respondidas}: se perdieron {respondidas - (self.total or 0)} "
            "cuentas por la condición de carrera.",
            f"bold {ROJO}",
        )

    def _mostrar_resumen(self) -> None:
        self.query_one("#resumen", Static).update(self._resumen())

    def _mostrar_estado(self, texto: str, estilo: str) -> None:
        self.estado = Text(texto, style=estilo)
        self.query_one("#estado", Static).update(self.estado)

    def _celdas(self, conexion: Conexion, repetidos: set[int]) -> tuple[Text, ...]:
        texto, estilo = ESTADOS[conexion.estado]
        if conexion.fin is None:
            texto = f"{GIRO[int(time.time() * 10) % len(GIRO)]} {texto}"
        repetido = conexion.atencion in repetidos
        atencion = f"#{conexion.atencion}" if conexion.atencion is not None else ""
        duracion = (conexion.fin or time.time()) - conexion.inicio
        return (
            Text(conexion.hilo),
            Text(conexion.cliente),
            Text(texto, style=estilo),
            Text(atencion, style=f"bold {ROJO}" if repetido else VERDE, justify="right"),
            Text(f"{duracion:.2f} s", justify="right"),
        )

    def _refrescar_filas(self, tabla: DataTable, conexiones: list[Conexion]) -> None:
        repetidos = self._repetidos()
        for conexion in conexiones:
            celdas = self._celdas(conexion, repetidos)
            for clave, celda in zip(COLUMNAS, celdas, strict=True):
                tabla.update_cell(conexion.cliente, clave, celda)

    def _animar(self) -> None:
        activas = [c for c in self.conexiones.values() if c.fin is None]
        if activas:
            self._refrescar_filas(self.query_one("#conexiones", DataTable), activas)

    def _agregar_evento(self, registro: logging.LogRecord, nombre: str | None) -> None:
        eventos = self.query_one("#eventos", DataTable)
        etiqueta, estilo = EVENTOS.get(nombre or "", (registro.levelname.capitalize(), ""))
        hora = datetime.fromtimestamp(registro.created).strftime("%H:%M:%S.%f")[:-3]
        eventos.add_row(
            Text(hora, style="dim"),
            Text(registro.threadName or ""),
            Text(etiqueta, style=estilo),
            Text(registro.getMessage()),
        )
        if eventos.row_count > MAX_EVENTOS:
            eventos.remove_row(next(iter(eventos.rows)))
        eventos.scroll_end(animate=False)
