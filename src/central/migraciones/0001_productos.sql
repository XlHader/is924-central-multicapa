-- Catálogo de productos, heredado del servicio de consulta del Parcial.
CREATE TABLE productos (
    id INTEGER PRIMARY KEY,
    nombre TEXT NOT NULL,
    categoria TEXT NOT NULL,
    existencias INTEGER NOT NULL CHECK (existencias >= 0)
);

CREATE INDEX idx_productos_categoria ON productos (categoria);
