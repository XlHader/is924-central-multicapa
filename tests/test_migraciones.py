"""Migraciones del esquema sobre archivos SQLite reales."""

from pathlib import Path

from central import datos
from central.migraciones import disponibles, migrar, pendientes


def test_migrar_crea_el_esquema_completo_y_no_repite_migraciones(tmp_path: Path):
    ruta = tmp_path / "nueva.sqlite"
    assert pendientes(ruta) == [nombre for _, nombre, _ in disponibles()]
    assert not ruta.exists()  # consultar las pendientes no crea la base

    assert migrar(ruta) == [nombre for _, nombre, _ in disponibles()]
    assert pendientes(ruta) == []
    assert migrar(ruta) == []  # una segunda ejecución no reaplica nada
    assert len(datos.listar_productos(ruta)) == 5  # los datos iniciales no se duplican
