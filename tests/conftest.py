import socket
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from central.migraciones import migrar
from central.servidor import servir

HOST = "127.0.0.1"
CLAVE = "clave-de-prueba"


@pytest.fixture
def bd(tmp_path: Path) -> Path:
    """Base de datos real, recién migrada, exclusiva de cada prueba."""
    ruta = tmp_path / "inventario.sqlite"
    migrar(ruta)
    return ruta


@dataclass
class Servidor:
    puerto: int
    detener: threading.Event
    hilo: threading.Thread


@pytest.fixture
def iniciar(bd: Path) -> Iterator[Callable[..., Servidor]]:
    activos: list[tuple[socket.socket, Servidor]] = []

    def _iniciar(*, demora: float = 0.0, timeout: float = 2.0) -> Servidor:
        escucha = socket.create_server((HOST, 0))
        detener = threading.Event()
        hilo = threading.Thread(
            target=servir,
            args=(escucha, bd, CLAVE, detener),
            kwargs={"timeout": timeout, "demora": demora},
        )
        hilo.start()
        servidor = Servidor(escucha.getsockname()[1], detener, hilo)
        activos.append((escucha, servidor))
        return servidor

    yield _iniciar
    for escucha, servidor in activos:
        servidor.detener.set()
        servidor.hilo.join(timeout=10)
        escucha.close()
