from collections.abc import Callable

from conftest import CLAVE, HOST, Servidor
from rich.console import Console

from central.simulacion import Informe, Resultado, resumen, simular, tabla_solicitudes


def test_pedidos_concurrentes_no_pierden_actualizaciones(
    iniciar: Callable[..., Servidor],
) -> None:
    servidor = iniciar()
    informe = simular(HOST, servidor.puerto, "", 20, 5.0, producto_id=3, clave=CLAVE)

    assert len(informe.confirmados) == 7
    assert len(informe.rechazados) == 13
    assert {r.error for r in informe.rechazados} == {"existencias_insuficientes"}
    assert sorted(r.saldo for r in informe.confirmados) == [0, 1, 2, 3, 4, 5, 6]
    assert not informe.fallidos and not informe.saldos_repetidos and not informe.repetidos
    assert informe.correcto

    consola = Console(width=120, record=True)
    consola.print(tabla_solicitudes(informe))
    consola.print(resumen(informe))
    texto = consola.export_text()
    assert "Pedidos confirmados: 7" in texto
    assert "Rechazados por existencias insuficientes: 13" in texto
    assert "Ningún saldo se repitió" in texto
    assert "Los rechazos llegaron con el saldo en 0" in texto


def test_saldo_repetido_se_informa_como_actualizacion_perdida() -> None:
    def pedido(cliente: int, atencion: int, saldo: int) -> Resultado:
        datos = {"id": cliente, "existencias_restantes": saldo}
        return Resultado(cliente, None, 0.0, 0.1, atencion, producto_id=3, pedido=datos)

    informe = Informe([pedido(1, 1, 4), pedido(2, 2, 4)], 0.1)

    assert informe.saldos_repetidos == {4: ["c01", "c02"]}
    assert not informe.correcto
    consola = Console(width=120, record=True)
    consola.print(resumen(informe))
    assert "Actualización perdida: 1 pedidos" in consola.export_text()


def test_todos_los_pedidos_rechazados_no_se_declaran_correctos(
    iniciar: Callable[..., Servidor],
) -> None:
    servidor = iniciar()
    simular(HOST, servidor.puerto, "", 7, 5.0, producto_id=3, clave=CLAVE)  # agota el producto
    informe = simular(HOST, servidor.puerto, "", 5, 5.0, producto_id=3, clave=CLAVE)

    assert len(informe.rechazados) == 5 and not informe.confirmados
    assert not informe.concluyente and not informe.correcto
    consola = Console(width=120, record=True)
    consola.print(resumen(informe))
    texto = consola.export_text()
    assert "Prueba no concluyente" in texto
    assert "no hubo sobreventa" not in texto
