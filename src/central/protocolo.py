"""Protocolo de aplicación compartido: objetos JSON delimitados por salto de línea.

Solicitud: {"servicio": str, "parametros": {...}, "clave": str (solo servicios de escritura)}
Respuesta: {"tipo": "ok", "atencion": int, "datos": ...}
           {"tipo": "error", "codigo": str, "detalle": str, "atencion": int (si se registró)}
"""

import json
import socket
from typing import Any, BinaryIO

MAX_SOLICITUD = 4096  # bytes por trama de solicitud, incluido el salto de línea
MAX_RESPUESTA = 1024 * 1024  # las respuestas incluyen listas de hasta 100 filas
MAX_NOMBRE = 40
MAX_CLAVE = 256
CAMPOS = frozenset({"servicio", "parametros", "clave"})


def enviar(conexion: socket.socket, mensaje: dict[str, Any]) -> None:
    """Serializa un objeto y lo envía como una trama terminada en salto de línea."""
    conexion.sendall((json.dumps(mensaje, ensure_ascii=False) + "\n").encode("utf-8"))


def recibir(entrada: BinaryIO, limite: int = MAX_SOLICITUD) -> dict[str, Any]:
    """Lee una trama completa.

    Raises:
        ValueError: la trama excede el límite o no es un objeto JSON.
        ConnectionError: el par cerró antes de completar la trama.
    """
    linea = entrada.readline(limite + 1)
    if len(linea) > limite:
        raise ValueError("La trama excede el límite de mensaje")
    if not linea.endswith(b"\n"):
        raise ConnectionError("El par cerró antes de completar la trama")
    mensaje = json.loads(linea)  # JSONDecodeError es subclase de ValueError
    if not isinstance(mensaje, dict):
        raise ValueError("La trama no es un objeto JSON")
    return mensaje


def validar_solicitud(solicitud: dict[str, Any]) -> tuple[str, dict[str, Any], str | None]:
    """Valida el sobre de la solicitud y devuelve (servicio, parámetros, clave).

    Los parámetros de cada servicio los valida el despachador de servicios.
    """
    servicio = solicitud.get("servicio")
    parametros = solicitud.get("parametros", {})
    clave = solicitud.get("clave")
    if not set(solicitud) <= CAMPOS:
        raise ValueError(f"Campos admitidos: {', '.join(sorted(CAMPOS))}")
    if not isinstance(servicio, str) or not 1 <= len(servicio) <= MAX_NOMBRE:
        raise ValueError("'servicio' debe ser un nombre de servicio")
    if not isinstance(parametros, dict):
        raise ValueError("'parametros' debe ser un objeto JSON")
    if clave is not None and (not isinstance(clave, str) or len(clave) > MAX_CLAVE):
        raise ValueError("'clave' debe ser un texto")
    return servicio, parametros, clave
