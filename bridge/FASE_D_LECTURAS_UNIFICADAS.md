# Fase D — Lecturas unificadas (snapshot + escrituras)

Rama `fase-c-test`, sin commit ni push. Nada desplegado, ninguna base tocada.

## 1. Diseño elegido y justificación

**Vista lógica unificada calculada en el puente** (`src/unified.py`), combinando
`legacy_sheet_rows` (snapshot) y `operational_rows` (escrituras):

- Se eligió composición en Python (no una `VIEW`/CTE en SQL) porque:
  permite probar la semántica **sin base de datos** (requisito de esta fase),
  evita DDL nuevo y mantiene una única implementación usada por el repositorio
  real y el fake de pruebas.
- Las consultas siguen siendo simples y parametrizadas; la unión ocurre después
  de leer ambas fuentes. `operational_rows` es pequeño (solo filas escritas) y
  tiene índice por `(sheet_name, company_id)`.
- **Riesgo/limitación documentada:** con volúmenes de escrituras muy altos la
  composición en memoria debería empujarse a SQL (CTE `UNION ALL` con
  `NOT EXISTS`); queda como migración pendiente.

## 2. Precedencia e identidad

- Clave lógica: **(sheet_name, company_id, row_id)**.
  - Snapshot: `row_id = legacy_sheet_rows.record_id` (lo asigna el importador).
  - Escrituras: `operational_rows.row_id`.
- **Precedencia**: si hay fila operativa ACTIVA con la misma clave, reemplaza al
  registro del snapshot (sin duplicarlo). Si la fila operativa tiene
  `deleted_at`, la clave queda **oculta**: el snapshot no la resucita.
- **Filas históricas sin `record_id`**: no emparejables; se conservan visibles
  (solo-snapshot) y no admiten reemplazo ni borrado (limitación consciente).
- **Orden**: snapshot por `source_row_number`; luego filas operativas nuevas por
  `row_id` (plataforma: por `company_id`, snapshot antes que operativas).
- **Revisiones**: snapshot = 1 (no revisable); la primera edición de una fila del
  snapshot crea la fila operativa con revisión 2; las siguientes incrementan.
  `expected_revision` se compara contra la revisión vigente (1 para snapshot).

## 3. Cambios implementados

- **`src/unified.py`** (nuevo): `vista_unificada()` y `paginar()`.
- **`src/repository.py`**:
  - Helpers `_filas_snapshot` / `_filas_operativas`.
  - `leer_filas_empresa`, `leer_filas_plataforma` y `resumen_empresa` usan la
    vista unificada; respuestas añaden `vista: "unificada"`, y cada fila lleva
    `row_id`, `revision`, `origin` (`snapshot` | `operational`).
  - `resumen_empresa`: metadata pasa a `vista: "unificada"` y
    `escrituras_reflejadas: true` (ya no declara snapshot puro).
  - `aplicar_escrituras`: **update/delete sobre filas del snapshot** admitidos
    (verifican existencia en el lote activo; crean la fila operativa con
    revisión 2), lo que resuelve el caso real del outbox editando registros
    históricos.
- **`tests/conftest.py`**: fake repo con la misma semántica (usa `unified`).
- **`tests/test_unified_reads.py`** (nuevo): 10 casos de la fase.

## 4. Riesgos y casos no resueltos

1. Composiciones grandes en memoria (ver §1) → mover a SQL en la migración.
2. Filas históricas sin `record_id`: no editables/borrables desde operativas.
3. El snapshot puede contener `record_id` duplicado dentro de la misma
   empresa/hoja (datos reales): gana la última fila leída; conviene auditar con
   el informe de carga.
4. `resumen_empresa` no incluye PESV (sigue viniendo de Sheets en GAS); las
   reglas equivalentes a Apps Script no cambiaron (validador GAS intacto).
5. Nada de esto está validado contra PostgreSQL real (ver §6).

## 5. Resultados de pruebas (reales)

- `python -m pytest` → **120 passed** (111 previos + 9 nuevos de Fase D).
- `python scripts\validar_summary_gas.py` → **EQUIVALENTE (12/12)**, es decir,
  los 12 casos de equivalencia con las funciones reales de Apps Script siguen
  pasando con la vista unificada.
- Casos cubiertos por `test_unified_reads.py`: snapshot sin modificaciones,
  inserción nueva, actualización sin duplicar (revisión 2), borrado lógico sin
  resurrección, reintento idempotente, conflicto de revisión sin efectos,
  paginación/conteos unificados (orden estable), aislamiento entre empresas y
  resumen consistente con las lecturas.

## 6. Distinción fixtures vs PostgreSQL real

- **Probado con fixtures/emulación**: toda la Fase D (repo en memoria).
- **No probado contra PostgreSQL real**: sin base aislada (bloqueo de C.1).
  Queda pendiente ejecutar el mismo guion sobre la base de prueba: DDL, carga,
  reconciliación y los 120 casos contra el repositorio real.

## 7. Migraciones o cambios de esquema pendientes

- **Ningún cambio de DDL es necesario para esta fase**: la vista usa columnas ya
  declaradas (`operational_rows`: `row_id`, `payload`, `revision`, `deleted_at`;
  `legacy_sheet_rows`: `record_id`, `payload`).
- Recomendado (no incluido aún): índice parcial
  `operational_rows (sheet_name, company_id) WHERE deleted_at IS NULL` y evaluar
  la unión en SQL para grandes volúmenes.
