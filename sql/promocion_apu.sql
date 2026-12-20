-- ============================================================================
-- sql/promocion_apu.sql
-- Plantilla de promocion controlada de un APU aprobado del laboratorio
-- (PU_LAB / canonico_lab.db) hacia la base canonica de produccion
-- (costeo / costos_canonico.db).
--
-- NUNCA ejecutar automaticamente sin filtro: un revisor debe confirmar que el
-- borrador esta en estado 'aprobado' y que paso las guardias de vigilancia.
-- ============================================================================

-- Paso 0: configurar (una sola vez por sesion)
PRAGMA foreign_keys = ON;
ATTACH DATABASE 'C:\Pontem_dev\costeo\costos_canonico.db' AS produccion;

-- Paso 1: leer el borrador aprobado desde data/borradores/<clave>.json
--   (este paso se hace desde scripts/promocionar_apu.py, que parsea el JSON
--    y ejecuta los INSERT/UPDATE siguientes con los valores del borrador).

-- Paso 2: insertar/actualizar el concepto en produccion si no existe
INSERT OR IGNORE INTO produccion.conceptos
    (clave, descripcion, unidad, paquete, nivel_1, nivel_2, nivel_3, nivel_4,
     aplicacion, procedencia, precio_unitario_manual, moneda, region, activo,
     notas, creado_en, actualizado_en)
VALUES
    (:clave, :descripcion, :unidad, :paquete, :nivel_1, :nivel_2, :nivel_3, :nivel_4,
     :aplicacion, :procedencia, :precio_unitario_manual, 'MXN', 'CHIHUAHUA', 1,
     :notas, datetime('now'), datetime('now'));

-- Paso 3: crear el APU vigente en produccion (una sola version vigente por concepto)
INSERT INTO produccion.apus
    (codigo, nombre, concepto_id, version, es_vigente, region, moneda,
     pct_indirecto_campo, pct_indirecto_oficina, pct_financiamiento, pct_utilidad,
     fecha_vigencia_desde, notas, creado_en)
VALUES
    (:apu_codigo, :apu_nombre,
     (SELECT id FROM produccion.conceptos WHERE clave = :clave),
     1, 1, 'CHIHUAHUA', 'MXN',
     :pct_indirecto_campo, :pct_indirecto_oficina, :pct_financiamiento, :pct_utilidad,
     date('now'), :notas_apu, datetime('now'));

-- Paso 4: insertar las lineas del APU (desglose: materiales, MO/cuadrilla, equipo, herramienta, etc.)
INSERT INTO produccion.apu_lineas
    (apu_id, orden, insumo_id, descripcion, modo_cantidad, cantidad, rendimiento,
     unidad_rendimiento, factor_desperdicio, precio_unitario_override, motivo_override, notas)
VALUES
    ((SELECT id FROM produccion.apus WHERE concepto_id = (SELECT id FROM produccion.conceptos WHERE clave = :clave) AND es_vigente = 1),
     :orden, :insumo_id, :descripcion, :modo_cantidad, :cantidad, :rendimiento,
     :unidad_rendimiento, :factor_desperdicio, :precio_unitario_override, :motivo_override, :notas_linea);

-- Paso 5: marcar el borrador como promovido (en el JSON del lab, no en esta SQL)
--   borrador.estado = 'promovido'
--   borrador.promovido_en = datetime('now')
--   borrador.promovido_a = 'produccion.costos_canonico.db'

-- Paso 6: verificar (solo lectura)
--   SELECT clave, descripcion, origen_precio, precio_unitario
--   FROM produccion.v_concepto_pu
--   WHERE clave = :clave;

-- ============================================================================
-- Fin de plantilla
-- ============================================================================
