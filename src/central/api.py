"""API REST de la central: segunda puerta de entrada a la misma capa de servicios y datos.

Permite que otros sistemas (una aplicación externa, un tablero) consulten y registren datos
sin hablar el protocolo de sockets. FastAPI valida las entradas y publica la documentación
OpenAPI en /docs. Uvicorn atiende cada petición síncrona en su propio grupo de hilos.
"""

import argparse
import logging
import sys
from pathlib import Path
from typing import Annotated

import uvicorn
from fastapi import FastAPI, Query, Request, Security, status
from fastapi import Path as FastPath
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field

from central import datos, migraciones, servicios
from central.servicios import (
    LIMITE_POR_DEFECTO,
    MAX_CANTIDAD,
    MAX_CATEGORIA,
    MAX_ID,
    MAX_LIMITE,
    ErrorServicio,
)

log = logging.getLogger(__name__)

ESTADOS_HTTP = {  # código de ErrorServicio → estado HTTP
    "no_autorizado": status.HTTP_401_UNAUTHORIZED,
    "producto_inexistente": status.HTTP_404_NOT_FOUND,
    "existencias_insuficientes": status.HTTP_409_CONFLICT,
}


class Error(BaseModel):
    codigo: str = Field(examples=["existencias_insuficientes"])
    detalle: str


class Salud(BaseModel):
    estado: str = Field(examples=["ok"])


class Producto(BaseModel):
    id: int
    nombre: str
    categoria: str
    existencias: int


class NuevoPedido(BaseModel):
    producto_id: int = Field(gt=0, le=MAX_ID, examples=[3])
    cantidad: int = Field(ge=1, le=MAX_CANTIDAD, examples=[2])


class Pedido(BaseModel):
    id: int
    producto_id: int
    cantidad: int
    canal: str = Field(description="Punto de entrada que registró el pedido: socket o rest")
    creado_en: str


class PedidoRegistrado(Pedido):
    existencias_restantes: int


class Atencion(BaseModel):
    id: int = Field(description="Número de atención entregado al cliente del socket")
    cliente: str
    hilo: str
    servicio: str
    resultado: str = Field(description="ok o el código de error con que se rechazó")
    registrada_en: str


def _error(estado: int, codigo: str, detalle: str) -> JSONResponse:
    return JSONResponse(status_code=estado, content={"codigo": codigo, "detalle": detalle})


def crear_app(ruta_bd: Path, clave: str) -> FastAPI:
    """Construye la aplicación sobre una base de datos y una clave de API concretas."""
    app = FastAPI(
        title="Central de inventario · API REST",
        version="1.0.0",
        description=__doc__,
        responses={503: {"model": Error, "description": "Base de datos no disponible"}},
    )
    esquema_clave = APIKeyHeader(name="X-API-Key", auto_error=False)

    def exigir_clave(recibida: Annotated[str | None, Security(esquema_clave)]) -> None:
        servicios.autorizar(recibida, clave)

    @app.exception_handler(ErrorServicio)
    def _error_servicio(_: Request, error: ErrorServicio) -> JSONResponse:
        estado = ESTADOS_HTTP.get(error.codigo, status.HTTP_422_UNPROCESSABLE_CONTENT)
        return _error(estado, error.codigo, str(error))

    @app.exception_handler(datos.DatosNoDisponibles)
    def _sin_datos(_: Request, error: datos.DatosNoDisponibles) -> JSONResponse:
        log.error("Capa de datos no disponible: %s", error)
        return _error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "datos_no_disponibles",
            "La base de datos no está disponible",
        )

    @app.exception_handler(RequestValidationError)
    def _entrada_invalida(_: Request, error: RequestValidationError) -> JSONResponse:
        detalle = "; ".join(
            f"{'.'.join(str(parte) for parte in e['loc'])}: {e['msg']}" for e in error.errors()
        )
        return _error(status.HTTP_422_UNPROCESSABLE_CONTENT, "parametros_invalidos", detalle)

    Limite = Annotated[int, Query(ge=1, le=MAX_LIMITE)]

    @app.get("/salud", tags=["sistema"], summary="Estado de la API y de la base de datos")
    def salud() -> Salud:
        datos.verificar(ruta_bd)
        return Salud(estado="ok")

    @app.get("/productos", tags=["productos"], summary="Productos, opcionalmente por categoría")
    def listar_productos(
        categoria: Annotated[str | None, Query(min_length=1, max_length=MAX_CATEGORIA)] = None,
    ) -> list[Producto]:
        return servicios.consultar_productos(ruta_bd, categoria)

    @app.get(
        "/productos/{producto_id}",
        tags=["productos"],
        summary="Un producto por su identificador",
        responses={404: {"model": Error}},
    )
    def obtener_producto(producto_id: Annotated[int, FastPath(ge=1, le=MAX_ID)]) -> Producto:
        return servicios.obtener_producto(ruta_bd, producto_id)

    @app.get("/pedidos", tags=["pedidos"], summary="Últimos pedidos, del más reciente")
    def listar_pedidos(limite: Limite = LIMITE_POR_DEFECTO) -> list[Pedido]:
        return servicios.consultar_pedidos(ruta_bd, limite)

    @app.post(
        "/pedidos",
        tags=["pedidos"],
        summary="Registrar un pedido y descontar existencias (requiere X-API-Key)",
        status_code=status.HTTP_201_CREATED,
        responses={401: {"model": Error}, 404: {"model": Error}, 409: {"model": Error}},
    )
    def registrar_pedido(
        pedido: NuevoPedido, _: Annotated[None, Security(exigir_clave)]
    ) -> PedidoRegistrado:
        return servicios.registrar_pedido(ruta_bd, pedido.producto_id, pedido.cantidad, "rest")

    @app.get(
        "/atenciones",
        tags=["atenciones"],
        summary="Historial de atenciones del servidor de sockets",
    )
    def listar_atenciones(limite: Limite = LIMITE_POR_DEFECTO) -> list[Atencion]:
        return servicios.consultar_historial(ruta_bd, limite)

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="API REST de la central de inventario.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--puerto", type=int, default=8000)
    parser.add_argument("--bd", type=Path, default=Path("inventario.sqlite"))
    args = parser.parse_args(argv)
    clave = servicios.clave_configurada()
    if clave is None:
        print(
            f"Defina la clave de API en la variable de entorno {servicios.VARIABLE_CLAVE}",
            file=sys.stderr,
        )
        return 1
    if faltantes := migraciones.pendientes(args.bd):
        print(
            f"La base {args.bd} no está al día ({', '.join(faltantes)}). "
            f"Ejecute: uv run central-migrar --bd {args.bd}",
            file=sys.stderr,
        )
        return 1
    uvicorn.run(crear_app(args.bd, clave), host=args.host, port=args.puerto)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
