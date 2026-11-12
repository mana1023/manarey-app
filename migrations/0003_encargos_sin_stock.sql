-- Migración 0003 — encargos sin stock (PostgreSQL / Supabase)
-- Aditiva e idempotente. Mismo cambio que aplica la app sola con ensure_encargos_schema().
-- Las filas existentes quedan con encargado = 0 y encargo_estado = NULL (sin cambios).
--
-- Cómo aplicarla a mano: Supabase > SQL Editor > pegar y ejecutar (una sola vez).
-- Cómo deshacerla (solo si NO hay encargos cargados): ver el bloque ROLLBACK de abajo.

BEGIN;
SET LOCAL lock_timeout = '4s';

ALTER TABLE detalle_ventas ADD COLUMN IF NOT EXISTS encargado INTEGER DEFAULT 0;
ALTER TABLE detalle_ventas ADD COLUMN IF NOT EXISTS encargo_estado TEXT;            -- pendiente | ingresado | entregado | cancelado
ALTER TABLE detalle_ventas ADD COLUMN IF NOT EXISTS encargo_ingreso_fecha TIMESTAMP; -- cuándo ingresó la mercadería
ALTER TABLE detalle_ventas ADD COLUMN IF NOT EXISTS encargo_cierre_fecha TIMESTAMP;  -- cuándo se entregó / canceló

CREATE INDEX IF NOT EXISTS idx_detalle_ventas_encargo_abierto
    ON detalle_ventas (encargo_estado)
    WHERE encargo_estado IN ('pendiente','ingresado');

COMMIT;

-- ROLLBACK (manual; perdería la marca de los encargos que existan):
-- DROP INDEX IF EXISTS idx_detalle_ventas_encargo_abierto;
-- ALTER TABLE detalle_ventas DROP COLUMN IF EXISTS encargo_cierre_fecha;
-- ALTER TABLE detalle_ventas DROP COLUMN IF EXISTS encargo_ingreso_fecha;
-- ALTER TABLE detalle_ventas DROP COLUMN IF EXISTS encargo_estado;
-- ALTER TABLE detalle_ventas DROP COLUMN IF EXISTS encargado;
