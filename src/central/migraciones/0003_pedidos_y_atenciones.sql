-- Pedidos: segundo servicio, que modifica las existencias.
CREATE TABLE pedidos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    producto_id INTEGER NOT NULL REFERENCES productos (id),
    cantidad INTEGER NOT NULL CHECK (cantidad > 0),
    canal TEXT NOT NULL CHECK (canal IN ('socket', 'rest')),
    creado_en TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX idx_pedidos_producto ON pedidos (producto_id);

-- Atenciones del servidor de sockets. Reemplaza el contador en memoria y el archivo de log
-- del Taller 1: el identificador es el número de atención entregado al cliente.
CREATE TABLE atenciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cliente TEXT NOT NULL,
    hilo TEXT NOT NULL,
    servicio TEXT NOT NULL,
    resultado TEXT NOT NULL,
    registrada_en TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
