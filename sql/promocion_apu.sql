-- ============================================================================
-- sql/promocion_apu.sql
-- Plantilla de promocion controlada de un APU aprobado del laboratorio
-- (PU_LAB / laboratorio_apu.db) hacia la base canonica de produccion
-- (costeo / costos_canonico.db).
--
-- Se ejecuta desde scripts/promocionar_apu.py, que provee los valores
-- mediante parametros nombrados (:param). La ruta de la BD canonica se
-- pasa como variable de entorno o argumento; NO esta hardcodeada.
--
-- NUNCA ejecutar automaticamente sin filtro: un revisor debe confirmar que
-- el borrador esta en estado 'aprobado' y que paso las guardias de vigilancia.
-- ============================================================================

PRAGMA foreign_keys = ON;

-- Paso 0: adjuntar la BD canonica de produccion.
--   La ruta se pasa como parametro desde Python (no hardcodeada).
--   Ejemplo: ATTACH DATABASE :ruta_canonica AS produccion;
ATTACH DATABASE :ruta_canonica AS produccion;

-- Paso 1: insertar/actualizar el concepto en produccion si no existe.
--   NO se toca precio_unitario_manual ni precio_unitario_publicado: la fuente
--   de verdad de precios son las vistas deterministas (v_concepto_pu).
INSERT OR IGNORE INTO produccion.conceptos
    (clave, descripcion, unidad, paquete, nivel_1, nivel_2, nivel_3, nivel_4,
     aplicacion, procedencia, moneda, region, activo, notas,
     creado_en, actualizado_en)
VALUES
    (:clave, :descripcion, :unidad, :paquete, :nivel_1, :nivel_2, :nivel_3, :nivel_4,
     :aplicacion, :procedencia, 'MXN', 'CHIHUAHUA', 1,
     :notas, datetime('now'), datetime('now'));

-- Paso 2: obtener el concept_id de produccion (ya existe o acabamos de insertar).
--   Se resuelve en Python antes de ejecutar los inserts de apus/apu_lineas.

-- Paso 3: crear el APU vigente en produccion (una sola version vigente por concepto).
INSERT INTO produccion.apus
    (codigo, nombre, concepto_id, version, es_vigente, region, moneda,
     pct_indirecto_campo, pct_indirecto_oficina, pct_financiamiento, pct_utilidad,
     fecha_vigencia_desde, notas, creado_en)
VALUES
    (:apu_codigo, :apu_nombre, :concepto_id_produccion,
     1, 1, 'CHIHUAHUA', 'MXN',
     :pct_indirecto_campo, :pct_indirecto_oficina, :pct_financiamiento, :pct_utilidad,
     date('now'), :notas_apu, datetime('now'));

-- Paso 4: insertar las lineas del APU.
--   insumo_id se resuelve en Python buscando la clave en canonico_lab.db
--   (insumos, cuadrillas o equipos). modo_cantidad = 'cantidad' o 'rendimiento'.
--   es_porcentual no tiene columna en apu_lineas: se guarda en notas y la
--   cantidad va como el porcentaje decimal (ej. 0.03 = 3% sobre MO o equipo).
INSERT INTO produccion.apu_lineas
    (apu_id, orden, insumo_id, descripcion, modo_cantidad, cantidad, rendimiento,
     unidad_rendimiento, factor_desperdicio, precio_unitario_override, motivo_override, notas)
VALUES
    (:apu_id_produccion, :orden, :insumo_id_produccion, :descripcion, :modo_cantidad,
     :cantidad, :rendimiento, :unidad_rendimiento, :factor_desperdicio,
     NULL, NULL, :notas_linea);

-- Paso 5: verificar (solo lectura).
--   SELECT clave, descripcion, origen_precio, precio_unitario
--   FROM produccion.v_concepto_pu
--   WHERE clave = :clave;

-- ============================================================================
-- Fin de plantilla
-- ============================================================================
