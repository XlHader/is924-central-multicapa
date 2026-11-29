"""Pruebas de integración con TCP y SQLite reales: una por requisito del enunciado."""

import socket
import struct
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import pytest

from central.cliente import consultar
from central.inventario import inicializar_bd
from central.registro import RegistroAtenciones
from central.servidor import servir

HOST = "127.0.0.1"


@dataclass
class Servidor:
    puerto: int
    registro: RegistroAtenciones
    ruta_log: Path
    detener: threading.Event
    hilo: threading.Thread


@pytest.fixture
def iniciar(tmp_path: Path) -> Iterator[Callable[..., Servidor]]:
    activos: list[tuple[socket.socket, Servidor]] = []

    def _iniciar(*, demora: float = 0.0, timeout: float = 2.0) -> Servidor:
        ruta_bd, ruta_log = tmp_path / "inventario.sqlite", tmp_path / "conexiones.log"
        inicializar_bd(ruta_bd)
        registro = RegistroAtenciones(ruta_log)
        detener = threading.Event()
        escucha = socket.create_server((HOST, 0))
        hilo = threading.Thread(
            target=servir,
            args=(escucha, ruta_bd, registro, detener),
            kwargs={"timeout": timeout, "demora": demora},
        )
        hilo.start()
        servidor = Servidor(escucha.getsockname()[1], registro, ruta_log, detener, hilo)
        activos.append((escucha, servidor))
        return servidor

    yield _iniciar
    for escucha, servidor in activos:
        servidor.detener.set()
        servidor.hilo.join(timeout=10)
        escucha.close()


def consultar_en_paralelo(puerto: int, cantidad: int) -> list[int]:
    with ThreadPoolExecutor(max_workers=cantidad) as grupo:
        respuestas = grupo.map(lambda _: consultar(HOST, puerto, "perifericos"), range(cantidad))
        return [respuesta.atencion for respuesta in respuestas]


def test_clientes_simultaneos_se_atienden_en_paralelo(iniciar):
    servidor = iniciar(demora=0.5)
    inicio = time.perf_counter()
    consultar_en_paralelo(servidor.puerto, 8)
    # Un servidor iterativo tardaría 8 × 0,5 s = 4 s.
    assert time.perf_counter() - inicio < 1.5


def test_contador_y_log_sin_condicion_de_carrera(iniciar):
    servidor = iniciar()
    atenciones = consultar_en_paralelo(servidor.puerto, 50)
    assert sorted(atenciones) == list(range(1, 51))
    assert servidor.registro.total == 50
    lineas = [x for x in servidor.ruta_log.read_text().splitlines() if not x.startswith("#")]
    assert sorted(int(linea.split()[1].lstrip("#")) for linea in lineas) == list(range(1, 51))


def test_cliente_inactivo_no_bloquea_y_se_cierra_solo_su_conexion(iniciar):
    servidor = iniciar(timeout=1.0)
    with socket.create_connection((HOST, servidor.puerto)) as inactivo:
        inicio = time.perf_counter()
        assert len(consultar(HOST, servidor.puerto, "perifericos").productos) == 3
        assert time.perf_counter() - inicio < 0.5
        inactivo.settimeout(5)
        assert inactivo.recv(1) == b""  # el servidor cerró la conexión por timeout
    assert servidor.hilo.is_alive()


def test_cierre_abrupto_de_un_cliente_no_afecta_al_servicio(iniciar):
    servidor = iniciar()
    abrupto = socket.create_connection((HOST, servidor.puerto))
    abrupto.sendall(b'{"categoria":')
    abrupto.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    abrupto.close()  # RST real, sin fin de mensaje
    assert consultar(HOST, servidor.puerto, "perifericos").atencion == 1
    assert servidor.registro.total == 1


def test_cierre_ordenado_espera_las_atenciones_en_curso(iniciar):
    servidor = iniciar(demora=0.5)
    with ThreadPoolExecutor(max_workers=1) as grupo:
        en_curso = grupo.submit(consultar, HOST, servidor.puerto, "perifericos")
        time.sleep(0.2)
        servidor.detener.set()
        assert en_curso.result().atencion == 1
    servidor.hilo.join(timeout=5)
    assert not servidor.hilo.is_alive()
