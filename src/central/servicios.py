"""Capa de servicios: reglas de negocio comunes a los dos puntos de entrada (socket y REST).

No conoce sockets ni HTTP. Cada punto de entrada valida sus entradas en su propia frontera
y luego llama a estas funciones, que aplican las reglas y usan la capa de datos.
"""

import hmac
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from central import datos

MAX_CATEGORIA = 80
MAX_ID = 2**31 - 1  # cota de identificadores; evita desbordar los enteros de SQLite
MAX_CANTIDAD = 100  # unidades por pedido
MAX_LIMITE = 100  # filas por consulta de historial
LIMITE_POR_DEFECTO = 20
VARIABLE_CLAVE = "CENTRAL_API_KEY"


class ErrorServicio(Exception):
    """Rechazo previsto de una solicitud, identificado por un código estable."""

    def __init__(self, codigo: str, detalle: str) -> None:
        super().__init__(detalle)
        self.codigo = codigo


def clave_configurada() -> str | None:
    """Clave de API del despliegue; nunca se escribe en el código ni en el repositorio."""
    return os.environ.get(VARIABLE_CLAVE) or None


def autorizar(recibida: str | None, esperada: str) -> None:
    """Exige la clave de API; la comparación en tiempo constante no revela prefijos válidos."""
    if recibida is None or not hmac.compare_digest(recibida.encode(), esperada.encode()):
        raise ErrorServicio("no_autorizado", "Se requiere una clave de API válida")


def consultar_productos(ruta: Path, categoria: str | None = None) -> list[dict[str, Any]]:
    return datos.listar_productos(ruta, categoria)


def obtener_producto(ruta: Path, producto_id: int) -> dict[str, Any]:
    producto = datos.obtener_producto(ruta, producto_id)
    if producto is None:
        raise ErrorServicio("producto_inexistente", f"No existe el producto {producto_id}")
    return producto


def registrar_pedido(ruta: Path, producto_id: int, cantidad: int, canal: str) -> dict[str, Any]:
    try:
        return datos.registrar_pedido(ruta, producto_id, cantidad, canal)
    except datos.ProductoInexistente:
        raise ErrorServicio(
            "producto_inexistente", f"No existe el producto {producto_id}"
        ) from None
    except datos.ExistenciasInsuficientes as error:
        raise ErrorServicio(
            "existencias_insuficientes",
            f"Se pidieron {cantidad} unidades y solo hay {error.disponibles}",
        ) from None


def consultar_pedidos(ruta: Path, limite: int = LIMITE_POR_DEFECTO) -> list[dict[str, Any]]:
    return datos.listar_pedidos(ruta, limite)


def consultar_historial(ruta: Path, limite: int = LIMITE_POR_DEFECTO) -> list[dict[str, Any]]:
    return datos.listar_atenciones(ruta, limite)


# Despachador del servidor de sockets


def _texto(parametros: dict[str, Any], nombre: str, maximo: int) -> str:
    valor = parametros.get(nombre)
    if not isinstance(valor, str) or not 1 <= len(valor) <= maximo:
        raise ErrorServicio(
            "parametros_invalidos", f"'{nombre}' debe ser un texto de 1 a {maximo} caracteres"
        )
    return valor


def _entero(
    parametros: dict[str, Any], nombre: str, maximo: int, defecto: int | None = None
) -> int:
    valor = parametros.get(nombre, defecto)
    if type(valor) is not int or not 1 <= valor <= maximo:  # excluye bool, subclase de int
        raise ErrorServicio(
            "parametros_invalidos", f"'{nombre}' debe ser un entero entre 1 y {maximo}"
        )
    return valor


@dataclass(frozen=True)
class Servicio:
    ejecutar: Callable[[Path, dict[str, Any]], Any]
    parametros: frozenset[str]
    requiere_clave: bool = False


SERVICIOS: dict[str, Servicio] = {
    "consultar_productos": Servicio(
        lambda ruta, p: consultar_productos(ruta, _texto(p, "categoria", MAX_CATEGORIA)),
        frozenset({"categoria"}),
    ),
    "registrar_pedido": Servicio(
        lambda ruta, p: registrar_pedido(
            ruta,
            _entero(p, "producto_id", MAX_ID),
            _entero(p, "cantidad", MAX_CANTIDAD),
            "socket",
        ),
        frozenset({"producto_id", "cantidad"}),
        requiere_clave=True,
    ),
    "consultar_historial": Servicio(
        lambda ruta, p: consultar_historial(
            ruta, _entero(p, "limite", MAX_LIMITE, LIMITE_POR_DEFECTO)
        ),
        frozenset({"limite"}),
    ),
}


def despachar(
    ruta: Path,
    servicio: str,
    parametros: dict[str, Any],
    clave: str | None,
    clave_esperada: str,
) -> Any:
    """Elige el servicio por su nombre, aplica la autorización y lo ejecuta."""
    definicion = SERVICIOS.get(servicio)
    if definicion is None:
        raise ErrorServicio(
            "servicio_desconocido", f"Servicios disponibles: {', '.join(SERVICIOS)}"
        )
    if definicion.requiere_clave:
        autorizar(clave, clave_esperada)
    if sobrantes := set(parametros) - definicion.parametros:
        raise ErrorServicio(
            "parametros_invalidos", f"Parámetros no admitidos: {', '.join(sorted(sobrantes))}"
        )
    return definicion.ejecutar(ruta, parametros)
