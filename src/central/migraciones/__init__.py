"""Migraciones versionadas del esquema de la base de datos.

Cada archivo `NNNN_descripcion.sql` de este paquete es una migración. Se aplican en orden de
versión, una sola vez, cada una en su propia transacción, y quedan registradas en la tabla
`esquema_migraciones`. Una migración aplicada no se edita: los cambios van en una nueva.
"""

import argparse
import re
import sqlite3
import sys
from contextlib import closing
from importlib import resources
from pathlib import Path

PATRON = re.compile(r"(\d{4})_([a-z0-9_]+)\.sql")
TABLA = """
CREATE TABLE IF NOT EXISTS esquema_migraciones (
    version INTEGER PRIMARY KEY,
    nombre TEXT NOT NULL,
    aplicada_en TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
)
"""


def disponibles() -> list[tuple[int, str, str]]:
    """(versión, nombre de archivo, SQL) de cada migración del paquete, en orden."""
    migraciones = []
    for archivo in resources.files(__package__).iterdir():
        if coincidencia := PATRON.fullmatch(archivo.name):
            sql = archivo.read_text(encoding="utf-8")
            migraciones.append((int(coincidencia[1]), archivo.name, sql))
    versiones = [version for version, _, _ in migraciones]
    if len(versiones) != len(set(versiones)):
        raise RuntimeError("Hay dos migraciones con el mismo número de versión")
    return sorted(migraciones)


def _aplicadas(bd: sqlite3.Connection) -> set[int]:
    existe = bd.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'esquema_migraciones'"
    ).fetchone()
    if existe is None:
        return set()
    return {version for (version,) in bd.execute("SELECT version FROM esquema_migraciones")}


def pendientes(ruta: Path) -> list[str]:
    """Nombres de las migraciones sin aplicar; todas si la base no existe. No modifica nada."""
    if not ruta.exists():
        return [nombre for _, nombre, _ in disponibles()]
    with closing(sqlite3.connect(f"{ruta.resolve().as_uri()}?mode=ro", uri=True)) as bd:
        aplicadas = _aplicadas(bd)
    return [nombre for version, nombre, _ in disponibles() if version not in aplicadas]


def migrar(ruta: Path) -> list[str]:
    """Crea la base si no existe y aplica las migraciones pendientes; devuelve sus nombres."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None: las transacciones se controlan explícitamente en cada script.
    with closing(sqlite3.connect(ruta, isolation_level=None)) as bd:
        bd.execute("PRAGMA journal_mode = WAL")  # lectores concurrentes con un escritor
        bd.execute(TABLA)
        aplicadas = _aplicadas(bd)
        nuevas = []
        for version, nombre, sql in disponibles():
            if version in aplicadas:
                continue
            # La versión y el nombre provienen de PATRON (dígitos y [a-z0-9_]): sin inyección.
            script = (
                f"BEGIN IMMEDIATE;\n{sql}\n;\n"
                "INSERT INTO esquema_migraciones (version, nombre) "
                f"VALUES ({version}, '{nombre}');\n"
                "COMMIT;"
            )
            try:
                bd.executescript(script)
            except sqlite3.Error:
                if bd.in_transaction:
                    bd.rollback()
                raise
            nuevas.append(nombre)
    return nuevas


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aplica las migraciones pendientes del esquema.")
    parser.add_argument("--bd", type=Path, default=Path("inventario.sqlite"))
    args = parser.parse_args(argv)
    try:
        nuevas = migrar(args.bd)
    except sqlite3.Error as error:
        print(f"La migración falló y se revirtió: {error}", file=sys.stderr)
        return 1
    for nombre in nuevas:
        print(f"Aplicada {nombre}")
    print(f"Base {args.bd} al día ({len(disponibles())} migraciones).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
