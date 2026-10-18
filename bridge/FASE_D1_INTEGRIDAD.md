# Fase D.1 — Auditoría de integridad de la vista unificada

Rama `fase-c-test`, sin commit/push. Nada desplegado, ninguna base tocada.
Todo lo de abajo es **probado con fixtures/emulación**; la validación contra
PostgreSQL real sigue **pendiente** (ver §5).

## 1. Identidad (hallazgos y cambios)

- `row_id` ya lo asigna el importador (`legacy_sheet_rows.record_id`); las
  escrituras usan `operational_rows.row_id`. **No se inventan identificadores
  ni se fusionan registros.**
- Nuevo informe `scripts/auditoria_identidad.py` (modo `--desde-json` local y
  modo DB con guardián): detecta por (sheet, company, row_id) registros sin
  identificador, **colisiones** (clave con >1 fila) y claves editables.
- `plan_de_carga` ahora clasifica: `editables` (clave única), `colisiones_filas`
  / `colisiones_claves`, `sin_row_id`, `hoja_no_permitida`. **Las colisiones no
  se cargan** (`claves_editables` las excluye también en `--apply`).
- Regla: **editables** = clave única con identificador; **solo lectura** = sin
  identificador, colisión, o hoja no habilitada. La actualización/borrado de una
  fila del snapshot con `record_id` duplicado se rechaza con
  `conflict: "Identificador ambiguo en el snapshot (duplicado): solo lectura."`
  (repositorio real y fake).

## 2. Revisiones (semántica exacta y verificada)

- Snapshot: revisión implícita **1** (no revisable).
- Primera edición de una fila del snapshot ⇒ fila operativa con revisión **2**.
- Actualizaciones sucesivas ⇒ revisión +1 (con `expected_revision` igual a la
  vigente).
- Borrado lógico ⇒ revisión +1, `deleted_at`, oculta la clave (el snapshot no
  la resucita).
- **`expected_revision` incorrecto**: no modifica el registro **ni escribe en
  `write_log`** (cambio implementado: solo las operaciones `applied` entran al
  log; un conflicto es reintentable con el mismo `operation_id`).
- `operation_id` repetido tras `applied` ⇒ `duplicate`, sin reejecutar
  (el log conserva una sola entrada y la revisión no cambia).

## 3. Consistencia

- Empresa, plataforma y resumen usan la **misma** `vista_unificada()`.
- Filtros por empresa, orden estable (snapshot por fila; operativas nuevas
  después; plataforma por empresa) y paginación determinista verificados:
  recorrer con `limit=1` reconstruye exactamente la vista y `total` es estable.
- **Fuente mixta documentada**: el resumen **no incluye PESV** (sigue en Sheets
  vía GAS); el resumen operativo (5 módulos + alertas) es el único migrado. No
  se declara el resumen completamente migrado.

## 4. Pruebas de integración y guardián de seguridad

- `tests/test_integracion_postgres.py`: se **omite** salvo
  `SMARTVIAL_TEST_DSN` **y** `SMARTVIAL_PERMITIR_PRUEBA_REAL=1`; comprueba que
  existan `operational_rows`/`write_log` y lee con el repositorio real.
- Guardián en scripts de carga/auditoría: el DSN debe coincidir exactamente con
  `SMARTVIAL_TEST_DSN`; `--apply` exige además `--si-es-prueba`. Sin
  autorización explícita **no se ejecuta nada** contra ninguna base.
- Infraestructura local: sin Docker ni PostgreSQL instalados (verificado). La
  base aislada sigue siendo el prerrequisito manual de C.1.

## 5. Resultados reales

- `python -m pytest` → **129 passed, 2 skipped** (los 2 son las pruebas de
  integración sin base). Nuevas pruebas: revisiones/conflictos/log (5),
  consistencia empresa/plataforma/resumen y paginación (3), identidad y guardián
  de DSN (3).
- `python scripts\validar_summary_gas.py` → **EQUIVALENTE (12/12)**.
- Demostración del informe de identidad con fixture local (colisión V1, fila sin
  ID, hoja no permitida): clasificación correcta, 0 editables, 2 filas en
  colisión, 1 sin identificador.
- DDL: **sin cambios**; la vista y la ambigüedad usan columnas ya declaradas.

## 6. Limitaciones y criterios para autorizar la prueba real

1. Sin base aislada no hay validación real; prerrequisitos en
   `FASE_C1_PREPARACION.md`.
2. Auditar los datos reales con `auditoria_identidad.py --desde-json` (export del
   snapshot) antes de cualquier carga: si hay colisiones, resolverlas en origen
   (no se corrigen solas).
3. `record_id` duplicados ⇒ solo lectura hasta depuración.
4. PESV y paneles de plataforma (parte documental) siguen en Sheets.
5. Unión en memoria: mover a SQL si el volumen de escrituras crece.

**Criterio de autorización**: DSN de prueba autorizado, informe de identidad sin
colisiones (o documentadas y aceptadas), dry-run con reconciliación esperada, y
las 129 pruebas + integración en verde contra la base aislada.
