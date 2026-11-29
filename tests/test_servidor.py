"""Servidor de sockets con TCP y SQLite reales: concurrencia, servicios, datos y fallas."""

import socket
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from conftest import CLAVE, HOST

from central import datos
from central.cliente import ErrorCliente, solicitar


def productos(puerto: int):
    return solicitar(HOST, puerto, "consultar_productos", {"categoria": "perifericos"})


def pedir(puerto: int, producto_id: int, cantidad: int, clave: str | None = CLAVE):
    parametros = {"producto_id": producto_id, "cantidad": cantidad}
    return solicitar(HOST, puerto, "registrar_pedido", parametros, clave=clave)


def en_paralelo(funcion, cantidad: int) -> list:
    """Ejecuta `funcion` en `cantidad` clientes simultáneos; devuelve respuestas o errores."""

    def intentar(_):
        try:
            return funcion()
        except ErrorCliente as error:
            return error

    with ThreadPoolExecutor(max_workers=cantidad) as grupo:
        return list(grupo.map(intentar, range(cantidad)))


def test_clientes_simultaneos_se_atienden_en_paralelo(iniciar):
    servidor = iniciar(demora=0.5)
    inicio = time.perf_counter()
    respuestas = en_paralelo(lambda: productos(servidor.puerto), 8)
    assert all(len(r.datos) == 3 for r in respuestas)
    # Un servidor iterativo tardaría 8 × 0,5 s = 4 s.
    assert time.perf_counter() - inicio < 1.5


def test_cada_servicio_responde_segun_la_solicitud(iniciar):
    servidor = iniciar()
    assert [p["nombre"] for p in productos(servidor.puerto).datos] == [
        "Teclado USB",
        "Ratón óptico",
        "Monitor de 24 pulgadas",
    ]
    pedido = pedir(servidor.puerto, 5, 4).datos
    assert (pedido["cantidad"], pedido["existencias_restantes"], pedido["canal"]) == (
        4,
        5,
        "socket",
    )
    historial = solicitar(HOST, servidor.puerto, "consultar_historial", {"limite": 5}).datos
    assert [a["servicio"] for a in historial] == ["registrar_pedido", "consultar_productos"]
    with pytest.raises(ErrorCliente) as error:
        solicitar(HOST, servidor.puerto, "borrar_todo")
    assert error.value.codigo == "servicio_desconocido"
    assert error.value.atencion is not None  # el rechazo también queda registrado


def test_atenciones_concurrentes_reciben_numeros_unicos_y_persistidos(iniciar, bd: Path):
    servidor = iniciar()
    numeros = [r.atencion for r in en_paralelo(lambda: productos(servidor.puerto), 50)]
    assert len(set(numeros)) == 50
    assert {a["id"] for a in datos.listar_atenciones(bd, 100)} == set(numeros)


def test_pedidos_simultaneos_no_venden_mas_existencias_de_las_que_hay(iniciar, bd: Path):
    servidor = iniciar()
    resultados = en_paralelo(lambda: pedir(servidor.puerto, 3, 1), 20)  # el producto 3 tiene 7
    confirmados = [r.datos for r in resultados if not isinstance(r, ErrorCliente)]
    rechazados = [r.codigo for r in resultados if isinstance(r, ErrorCliente)]
    assert len(confirmados) == 7
    assert rechazados == ["existencias_insuficientes"] * 13
    # Cada pedido vio un saldo distinto: ninguna actualización se perdió.
    assert sorted(p["existencias_restantes"] for p in confirmados) == list(range(7))
    assert datos.obtener_producto(bd, 3)["existencias"] == 0


def test_escritura_sin_clave_valida_se_rechaza_sin_modificar_datos(iniciar, bd: Path):
    servidor = iniciar()
    for clave in (None, "clave-incorrecta"):
        with pytest.raises(ErrorCliente) as error:
            pedir(servidor.puerto, 1, 1, clave=clave)
        assert error.value.codigo == "no_autorizado"
    assert datos.obtener_producto(bd, 1)["existencias"] == 12


@pytest.mark.parametrize(
    ("servicio", "parametros"),
    [
        ("registrar_pedido", {"producto_id": 1, "cantidad": 0}),
        ("registrar_pedido", {"producto_id": 1, "cantidad": True}),
        ("consultar_productos", {"categoria": "x" * 81}),
        ("consultar_historial", {"limite": 5, "extra": 1}),
    ],
)
def test_parametros_fuera_de_rango_se_rechazan(iniciar, servicio, parametros):
    servidor = iniciar()
    with pytest.raises(ErrorCliente) as error:
        solicitar(HOST, servidor.puerto, servicio, parametros, clave=CLAVE)
    assert error.value.codigo == "parametros_invalidos"


def test_base_no_disponible_se_informa_y_el_servidor_sigue_atendiendo(iniciar, bd: Path):
    servidor = iniciar()
    respaldo = bd.with_name("respaldo.sqlite")
    bd.rename(respaldo)  # la base "se cae" con el servidor en marcha
    with pytest.raises(ErrorCliente) as error:
        productos(servidor.puerto)
    assert error.value.codigo == "datos_no_disponibles"
    assert not bd.exists()  # no se creó una base vacía en su lugar
    respaldo.rename(bd)
    assert len(productos(servidor.puerto).datos) == 3
    assert servidor.hilo.is_alive()


def test_cliente_inactivo_no_bloquea_y_se_cierra_solo_su_conexion(iniciar):
    servidor = iniciar(timeout=1.0)
    with socket.create_connection((HOST, servidor.puerto)) as inactivo:
        inicio = time.perf_counter()
        assert len(productos(servidor.puerto).datos) == 3
        assert time.perf_counter() - inicio < 0.5
        inactivo.settimeout(5)
        assert inactivo.recv(1) == b""  # el servidor cerró la conexión por timeout
    assert servidor.hilo.is_alive()


def test_cierre_abrupto_de_un_cliente_no_afecta_al_servicio(iniciar):
    servidor = iniciar()
    abrupto = socket.create_connection((HOST, servidor.puerto))
    abrupto.sendall(b'{"servicio":')
    abrupto.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    abrupto.close()  # RST real, sin fin de mensaje
    assert len(productos(servidor.puerto).datos) == 3


def test_cierre_ordenado_espera_las_atenciones_en_curso(iniciar):
    servidor = iniciar(demora=0.5)
    with ThreadPoolExecutor(max_workers=1) as grupo:
        en_curso = grupo.submit(productos, servidor.puerto)
        time.sleep(0.2)
        servidor.detener.set()
        assert len(en_curso.result().datos) == 3
    servidor.hilo.join(timeout=5)
    assert not servidor.hilo.is_alive()
