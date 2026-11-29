"""Protocolo de aplicación compartido: objetos JSON delimitados por salto de línea."""

import json
import socket
from typing import Any, BinaryIO

MAX_MENSAJE = 4096  # bytes por trama, incluido el salto de línea
MAX_CATEGORIA = 80


def enviar(conexion: socket.socket, mensaje: dict[str, Any]) -> None:
    """Serializa un objeto y lo envía como una trama terminada en salto de línea."""
    conexion.sendall((json.dumps(mensaje, ensure_ascii=False) + "\n").encode("utf-8"))


def recibir(entrada: BinaryIO) -> dict[str, Any]:
    """Lee una trama completa.

    Raises:
        ValueError: la trama excede el límite o no es un objeto JSON.
        ConnectionError: el par cerró antes de completar la trama.
    """
    linea = entrada.readline(MAX_MENSAJE + 1)
    if len(linea) > MAX_MENSAJE:
        raise ValueError("La trama excede el límite de mensaje")
    if not linea.endswith(b"\n"):
        raise ConnectionError("El par cerró antes de completar la trama")
    mensaje = json.loads(linea)  # JSONDecodeError es subclase de ValueError
    if not isinstance(mensaje, dict):
        raise ValueError("La trama no es un objeto JSON")
    return mensaje


def validar_solicitud(solicitud: dict[str, Any]) -> str:
    """Devuelve la categoría solicitada o lanza ValueError si la solicitud no es válida."""
    categoria = solicitud.get("categoria")
    if (
        set(solicitud) != {"categoria"}
        or not isinstance(categoria, str)
        or not 1 <= len(categoria) <= MAX_CATEGORIA
    ):
        raise ValueError("La solicitud debe contener una única categoría de texto")
    return categoria
