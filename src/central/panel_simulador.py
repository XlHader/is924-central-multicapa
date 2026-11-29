"""Interfaz del simulador con Textual: solicitudes en vivo, respuesta recibida y línea de tiempo."""

import threading
import time
from collections import Counter
from collections.abc import Callable

from rich.console import Group
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.message import Message
from textual.widgets import (
    DataTable,
    Footer,
    Header,
    ProgressBar,
    Static,
    TabbedContent,
    TabPane,
)

from central.cliente import COLUMNAS_PRODUCTOS, tabla
from central.estilos import AMARILLO
from central.simulacion import (
    COLUMNAS_PEDIDO,
    COLUMNAS_SOLICITUD,
    LENTO,
    Informe,
    Resultado,
    celdas_solicitud,
    linea_de_tiempo,
    resumen,
)

Simulacion = Callable[[Callable[[Resultado], None], Callable[[str], None]], Informe]
GIRO = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


class ClienteRespondido(Message):
    def __init__(self, resultado: Resultado) -> None:
        super().__init__()
        self.resultado = resultado


class Aviso(Message):
    def __init__(self, texto: str) -> None:
        super().__init__()
        self.texto = texto


class SimulacionTerminada(Message):
    def __init__(self, informe: Informe) -> None:
        super().__init__()
        self.informe = informe


class PanelSimulador(App[Informe | None]):
    TITLE = "Simulador de clientes"
    CSS = """
    #progreso { height: auto; padding: 0 1; }
    TabbedContent, ContentSwitcher, TabPane { height: 1fr; }
    #solicitudes { height: 1fr; border: round $primary; }
    #respuesta { height: auto; max-height: 10; border: round $accent; }
    #desplazable { height: 1fr; }
    #resultado { height: auto; max-height: 12; }
    """
    BINDINGS = [
        Binding("s", "pestana('pestana-solicitudes')", "Solicitudes"),
        Binding("l", "pestana('pestana-linea')", "Línea de tiempo"),
        Binding("q", "salir", "Salir"),
        Binding("ctrl+c", "salir", "Salir", show=False, priority=True),
    ]

    def __init__(
        self,
        subtitulo: str,
        clientes: int,
        categoria: str,
        con_lento: bool,
        simulacion: Simulacion,
        *,
        producto_id: int | None = None,
    ) -> None:
        super().__init__()
        self.sub_title = subtitulo
        self._clientes = clientes
        self._categoria = categoria if producto_id is None else str(producto_id)
        self._columnas = COLUMNAS_SOLICITUD if producto_id is None else COLUMNAS_PEDIDO
        self._con_lento = con_lento
        self._simulacion = simulacion
        self._informe: Informe | None = None
        self._resultados: dict[str, Resultado] = {}  # nombre del cliente → resultado
        self._inicio = time.perf_counter()

    def compose(self) -> ComposeResult:
        yield Header()
        yield ProgressBar(total=self._clientes, show_eta=False, id="barra")
        yield Static(id="progreso")
        with TabbedContent(initial="pestana-solicitudes"):
            with TabPane("Solicitudes", id="pestana-solicitudes"):
                yield DataTable(id="solicitudes", cursor_type="row", zebra_stripes=True)
                yield Static(id="respuesta")
            with TabPane("Línea de tiempo", id="pestana-linea"), VerticalScroll(id="desplazable"):
                yield Static("La línea de tiempo aparece al terminar la simulación.", id="linea")
        yield Static(id="resultado")
        yield Footer()

    def on_mount(self) -> None:
        tabla = self.query_one("#solicitudes", DataTable)
        tabla.border_title = "Solicitudes · ↑↓ para ver la respuesta de cada cliente"
        for columna in self._columnas:
            tabla.add_column(columna, key=columna)
        nombres = [f"c{n:02d}" for n in range(1, self._clientes + 1)]
        if self._con_lento:
            nombres.insert(0, "lento")
        for nombre in nombres:
            tabla.add_row(*self._celdas_pendientes(nombre), key=nombre)
        self.query_one("#respuesta", Static).border_title = "Respuesta recibida"
        self._mostrar_respuesta(nombres[0])
        self._avisar(f"Esperando la respuesta de {self._clientes} clientes…")
        self.set_interval(0.2, self._animar)
        # Hilo de fondo: los clientes bloquean en la red y la interfaz debe seguir respondiendo.
        self._inicio = time.perf_counter()
        threading.Thread(target=self._ejecutar, daemon=True).start()

    def _ejecutar(self) -> None:
        informe = self._simulacion(
            lambda r: self.post_message(ClienteRespondido(r)),
            lambda texto: self.post_message(Aviso(texto)),
        )
        self.post_message(SimulacionTerminada(informe))

    def on_cliente_respondido(self, mensaje: ClienteRespondido) -> None:
        resultado = mensaje.resultado
        self._resultados[resultado.nombre] = resultado
        if resultado.cliente != LENTO:
            self.query_one("#barra", ProgressBar).advance(1)
            respondidos = sum(r.cliente != LENTO for r in self._resultados.values())
            self._avisar(f"Clientes respondidos: {respondidos} de {self._clientes}")
        self._refrescar_terminados()
        tabla = self.query_one("#solicitudes", DataTable)
        if tabla.row_count and tabla.coordinate_to_cell_key(tabla.cursor_coordinate).row_key == (
            resultado.nombre
        ):
            self._mostrar_respuesta(resultado.nombre)

    def on_aviso(self, mensaje: Aviso) -> None:
        self._avisar(mensaje.texto)

    def on_simulacion_terminada(self, mensaje: SimulacionTerminada) -> None:
        self._informe = mensaje.informe
        self.query_one("#linea", Static).update(linea_de_tiempo(mensaje.informe))
        self.query_one("#resultado", Static).update(resumen(mensaje.informe))
        self._avisar("Simulación terminada. s: solicitudes · l: línea de tiempo · q: salir.")

    def on_data_table_row_highlighted(self, evento: DataTable.RowHighlighted) -> None:
        if evento.row_key.value is not None:
            self._mostrar_respuesta(evento.row_key.value)

    def action_pestana(self, pestana: str) -> None:
        self.query_one(TabbedContent).active = pestana

    def action_salir(self) -> None:
        self.exit(self._informe)

    # Construcción de la vista

    def _celdas_pendientes(self, nombre: str) -> tuple[Text, ...]:
        giro = GIRO[int(time.time() * 10) % len(GIRO)]
        lento = nombre == "lento"
        estado = "conectado, no envía nada" if lento else "esperando respuesta"
        return (
            Text(nombre),
            Text("—", style="dim") if lento else Text(self._categoria),
            Text(f"{giro} {estado}", style=AMARILLO),
            Text(""),
            Text(""),
            Text(f"{time.perf_counter() - self._inicio:.2f} s", justify="right"),
        )

    def _actualizar_fila(self, nombre: str, celdas: tuple[Text, ...]) -> None:
        tabla = self.query_one("#solicitudes", DataTable)
        for columna, celda in zip(self._columnas, celdas, strict=True):
            tabla.update_cell(nombre, columna, celda, update_width=True)

    def _refrescar_terminados(self) -> None:
        numeros = Counter(r.atencion for r in self._resultados.values() if r.atencion is not None)
        repetidos = {n for n, veces in numeros.items() if veces > 1}
        for nombre, resultado in self._resultados.items():
            self._actualizar_fila(nombre, celdas_solicitud(resultado, repetidos))

    def _animar(self) -> None:
        tabla = self.query_one("#solicitudes", DataTable)
        for fila in tabla.rows:
            if fila.value not in self._resultados:
                self._actualizar_fila(fila.value, self._celdas_pendientes(fila.value))

    def _mostrar_respuesta(self, nombre: str) -> None:
        panel = self.query_one("#respuesta", Static)
        resultado = self._resultados.get(nombre)
        if resultado is None:
            panel.update(Text(f"{nombre}: todavía no hay respuesta del servidor.", style=AMARILLO))
        elif resultado.rechazado:
            panel.update(
                Text(
                    f"{nombre} pidió 1 unidad del producto {resultado.producto_id} y el servidor "
                    f"la rechazó por {resultado.causa} (atención #{resultado.atencion}).",
                    style="bold",
                )
            )
        elif resultado.error is not None:
            motivo = (
                "se conectó pero nunca envió su solicitud. " if resultado.cliente == LENTO else ""
            )
            panel.update(
                Text(
                    f"{nombre}: {motivo}No recibió respuesta del servidor. "
                    f"Causa: {resultado.causa}.",
                    style="bold",
                )
            )
        elif resultado.pedido is not None:
            panel.update(
                Text(
                    f"{nombre} pidió 1 unidad del producto {resultado.producto_id} y el servidor "
                    f"registró el pedido #{resultado.pedido['id']}: quedan "
                    f"{resultado.saldo} existencias (atención #{resultado.atencion}).",
                    style="bold",
                )
            )
        else:
            encabezado = Text(
                f"{nombre} pidió '{resultado.categoria}' y el servidor le respondió "
                f"{len(resultado.productos)} productos con el número de atención "
                f"#{resultado.atencion}:"
            )
            panel.update(Group(encabezado, tabla(list(resultado.productos), COLUMNAS_PRODUCTOS)))

    def _avisar(self, texto: str) -> None:
        self.query_one("#progreso", Static).update(Text(texto, style="bold"))
