"""Servicio de inventario en SQLite, heredado del Taller 1."""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

DATOS = [
    (1, "Teclado USB", "perifericos", 12),
    (2, "Ratón óptico", "perifericos", 18),
    (3, "Monitor de 24 pulgadas", "perifericos", 7),
    (4, "Cable USB-C", "accesorios", 25),
    (5, "Adaptador HDMI", "accesorios", 9),
]


def inicializar_bd(ruta: Path) -> None:
    """Crea y puebla la base sin duplicar filas ni reemplazar datos existentes."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(ruta)) as bd, bd:
        bd.execute(
            "CREATE TABLE IF NOT EXISTS productos ("
            "id INTEGER PRIMARY KEY, nombre TEXT NOT NULL, "
            "categoria TEXT NOT NULL, existencias INTEGER NOT NULL)"
        )
        bd.executemany("INSERT OR IGNORE INTO productos VALUES (?, ?, ?, ?)", DATOS)


def productos_por_categoria(ruta: Path, categoria: str) -> list[dict[str, Any]]:
    """Consulta los productos de una categoría.

    Cada llamada abre su propia conexión: sqlite3 no permite compartir una conexión
    entre hilos, y SQLite coordina por sí mismo los lectores concurrentes del archivo.
    """
    with closing(sqlite3.connect(ruta)) as bd:
        bd.row_factory = sqlite3.Row
        filas = bd.execute(
            "SELECT id, nombre, categoria, existencias FROM productos "
            "WHERE categoria = ? ORDER BY id",
            (categoria,),
        ).fetchall()
    return [dict(fila) for fila in filas]
