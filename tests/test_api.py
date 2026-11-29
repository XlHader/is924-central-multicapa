"""API REST sobre una base SQLite real."""

from pathlib import Path

import pytest
from conftest import CLAVE
from fastapi.testclient import TestClient

from central.api import crear_app


@pytest.fixture
def api(bd: Path) -> TestClient:
    return TestClient(crear_app(bd, CLAVE))


def test_consulta_productos_desde_la_base_de_datos(api: TestClient):
    respuesta = api.get("/productos", params={"categoria": "accesorios"})
    assert respuesta.status_code == 200
    assert [p["nombre"] for p in respuesta.json()] == ["Cable USB-C", "Adaptador HDMI"]
    assert api.get("/productos/3").json()["existencias"] == 7


def test_producto_inexistente_responde_404_con_error_uniforme(api: TestClient):
    respuesta = api.get("/productos/999")
    assert respuesta.status_code == 404
    assert respuesta.json()["codigo"] == "producto_inexistente"
    assert api.get(f"/productos/{2**63}").status_code == 422  # fuera de rango, no error 500


def test_pedido_con_clave_descuenta_existencias_y_queda_registrado(api: TestClient):
    respuesta = api.post(
        "/pedidos", json={"producto_id": 3, "cantidad": 2}, headers={"X-API-Key": CLAVE}
    )
    assert respuesta.status_code == 201
    assert respuesta.json()["existencias_restantes"] == 5
    assert api.get("/productos/3").json()["existencias"] == 5
    pedidos = api.get("/pedidos").json()
    assert [(p["producto_id"], p["cantidad"], p["canal"]) for p in pedidos] == [(3, 2, "rest")]


@pytest.mark.parametrize("cabeceras", [{}, {"X-API-Key": "clave-incorrecta"}])
def test_pedido_sin_clave_valida_responde_401_y_no_modifica_datos(api: TestClient, cabeceras):
    respuesta = api.post("/pedidos", json={"producto_id": 3, "cantidad": 1}, headers=cabeceras)
    assert respuesta.status_code == 401
    assert respuesta.json()["codigo"] == "no_autorizado"
    assert api.get("/productos/3").json()["existencias"] == 7


def test_pedido_mayor_que_las_existencias_responde_409(api: TestClient):
    respuesta = api.post(
        "/pedidos", json={"producto_id": 3, "cantidad": 8}, headers={"X-API-Key": CLAVE}
    )
    assert respuesta.status_code == 409
    assert respuesta.json()["codigo"] == "existencias_insuficientes"


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"producto_id": 3, "cantidad": 0},
        {"producto_id": 3},
        {"producto_id": "tres"},
        {"producto_id": 2**63, "cantidad": 1},
    ],
)
def test_pedido_con_entrada_invalida_responde_422(api: TestClient, cuerpo):
    respuesta = api.post("/pedidos", json=cuerpo, headers={"X-API-Key": CLAVE})
    assert respuesta.status_code == 422
    assert respuesta.json()["codigo"] == "parametros_invalidos"


def test_base_no_disponible_responde_503(api: TestClient, bd: Path):
    assert api.get("/salud").status_code == 200
    bd.rename(bd.with_name("respaldo.sqlite"))
    for ruta in ("/salud", "/productos"):
        respuesta = api.get(ruta)
        assert respuesta.status_code == 503
        assert respuesta.json()["codigo"] == "datos_no_disponibles"
