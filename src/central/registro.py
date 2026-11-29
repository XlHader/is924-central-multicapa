"""Recurso compartido: contador de atenciones y log de conexiones con marca de tiempo."""

import threading
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path


def _marca_tiempo() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


class RegistroAtenciones:
    """Contador global y log compartidos por todos los hilos del servidor.

    El contador y el log se actualizan en la misma sección crítica, de modo que el
    número asignado a cada atención y su línea en el log siempre coinciden.
    """

    def __init__(self, ruta_log: Path, *, sincronizado: bool = True) -> None:
        self._ruta_log = ruta_log
        self._total = 0
        # sincronizado=False existe únicamente para demostrar la condición de carrera.
        self._candado = threading.Lock() if sincronizado else nullcontext()
        with self._ruta_log.open("a", encoding="utf-8") as log:
            log.write(f"# sesión iniciada {_marca_tiempo()}\n")

    @property
    def total(self) -> int:
        return self._total

    def registrar(self, cliente: str, categoria: str, cantidad: int) -> int:
        """Asigna el siguiente número de atención, lo escribe en el log y lo devuelve."""
        with self._candado:
            numero = self._total + 1  # leer
            with self._ruta_log.open("a", encoding="utf-8") as log:
                log.write(
                    f"{_marca_tiempo()} #{numero} {threading.current_thread().name} "
                    f"{cliente} categoria={categoria} productos={cantidad}\n"
                )
            self._total = numero  # escribir
        return numero
