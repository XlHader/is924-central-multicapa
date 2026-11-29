"""Capa de datos: el único módulo que conoce SQL y el archivo SQLite.

Cada operación abre su propia conexión y la cierra al terminar: una conexión de sqlite3 no se
comparte entre hilos. La base se abre en modo `rw`: si el archivo desaparece no se crea uno
vacío, sino que se informa `DatosNoDisponibles`. SQLite serializa las escrituras; la
operación que lee y modifica existencias es una sola sentencia condicional.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

ESPERA_BLOQUEO = 5.0  # segundos que una escritura espera si otra tiene la base bloqueada


class DatosNoDisponibles(Exception):
    """La base no se puede abrir o no responde (archivo ausente, dañado o bloqueado)."""


class ProductoInexistente(Exception):
    pass


class ExistenciasInsuficientes(Exception):
    def __init__(self, disponibles: int) -> None:
        super().__init__(f"Existencias disponibles: {disponibles}")
        self.disponibles = disponibles


@contextmanager
def conectar(ruta: Path) -> Iterator[sqlite3.Connection]:
    """Conexión de corta duración; traduce las fallas de la base a `DatosNoDisponibles`."""
    try:
        bd = sqlite3.connect(f"{ruta.resolve().as_uri()}?mode=rw", uri=True, timeout=ESPERA_BLOQUEO)
    except sqlite3.Error as error:
        raise DatosNoDisponibles(str(error)) from error
    try:
        bd.row_factory = sqlite3.Row
        bd.execute("PRAGMA foreign_keys = ON")
        yield bd
    except (sqlite3.IntegrityError, sqlite3.ProgrammingError):
        raise  # errores de programación, no de disponibilidad
    except sqlite3.DatabaseError as error:
        raise DatosNoDisponibles(str(error)) from error
    finally:
        bd.close()


def verificar(ruta: Path) -> None:
    """Comprueba que la base responde con el esquema esperado."""
    with conectar(ruta) as bd:
        bd.execute("SELECT 1 FROM productos LIMIT 1").fetchall()


def listar_productos(ruta: Path, categoria: str | None = None) -> list[dict[str, Any]]:
    consulta = "SELECT id, nombre, categoria, existencias FROM productos"
    parametros: tuple[str, ...] = ()
    if categoria is not None:
        consulta += " WHERE categoria = ?"
        parametros = (categoria,)
    with conectar(ruta) as bd:
        filas = bd.execute(consulta + " ORDER BY id", parametros).fetchall()
    return [dict(fila) for fila in filas]


def obtener_producto(ruta: Path, producto_id: int) -> dict[str, Any] | None:
    with conectar(ruta) as bd:
        fila = bd.execute(
            "SELECT id, nombre, categoria, existencias FROM productos WHERE id = ?",
            (producto_id,),
        ).fetchone()
    return dict(fila) if fila else None


def registrar_pedido(ruta: Path, producto_id: int, cantidad: int, canal: str) -> dict[str, Any]:
    """Descuenta las existencias y registra el pedido en una sola transacción.

    La comprobación y el descuento son una única sentencia condicional: dos pedidos
    simultáneos no pueden leer el mismo saldo y vender más unidades de las que hay.
    """
    with conectar(ruta) as bd, bd:  # el segundo `with` confirma o revierte la transacción
        saldo = bd.execute(
            "UPDATE productos SET existencias = existencias - ? "
            "WHERE id = ? AND existencias >= ? RETURNING existencias",
            (cantidad, producto_id, cantidad),
        ).fetchone()
        if saldo is None:
            fila = bd.execute(
                "SELECT existencias FROM productos WHERE id = ?", (producto_id,)
            ).fetchone()
            if fila is None:
                raise ProductoInexistente(producto_id)
            raise ExistenciasInsuficientes(fila["existencias"])
        pedido = bd.execute(
            "INSERT INTO pedidos (producto_id, cantidad, canal) VALUES (?, ?, ?) "
            "RETURNING id, producto_id, cantidad, canal, creado_en",
            (producto_id, cantidad, canal),
        ).fetchone()
    return {**dict(pedido), "existencias_restantes": saldo["existencias"]}


def listar_pedidos(ruta: Path, limite: int) -> list[dict[str, Any]]:
    with conectar(ruta) as bd:
        filas = bd.execute(
            "SELECT id, producto_id, cantidad, canal, creado_en FROM pedidos "
            "ORDER BY id DESC LIMIT ?",
            (limite,),
        ).fetchall()
    return [dict(fila) for fila in filas]


def registrar_atencion(ruta: Path, cliente: str, hilo: str, servicio: str, resultado: str) -> int:
    """Registra una atención del servidor de sockets y devuelve su número."""
    with conectar(ruta) as bd, bd:
        cursor = bd.execute(
            "INSERT INTO atenciones (cliente, hilo, servicio, resultado) VALUES (?, ?, ?, ?)",
            (cliente, hilo, servicio, resultado),
        )
        return cursor.lastrowid  # type: ignore[return-value]  # siempre definido tras INSERT


def listar_atenciones(ruta: Path, limite: int) -> list[dict[str, Any]]:
    with conectar(ruta) as bd:
        filas = bd.execute(
            "SELECT id, cliente, hilo, servicio, resultado, registrada_en FROM atenciones "
            "ORDER BY id DESC LIMIT ?",
            (limite,),
        ).fetchall()
    return [dict(fila) for fila in filas]
