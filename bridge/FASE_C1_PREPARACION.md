# Fase C.1 — Preparación del entorno aislado de pruebas (0.6.0)

Estado: **preparación local completada; validación contra base real BLOQUEADA**
por ausencia de base de datos aislada y de servicio Render de prueba.
No se creó ningún recurso facturable, no se aplicó DDL, no se cargaron datos y
no se tocó el servicio estable ni `active_migration`.

## 1. Rama de trabajo

- Rama creada: `fase-c-test` (desde `main`, **sin commit ni push**).
- `git status` en la rama: 5 archivos modificados + 12 nuevos (ver §6).
- Escaneo de secretos de los archivos nuevos/modificados: sin hallazgos
  (solo coincidencias benignas: lectura de `password` desde el DSN en
  `config`/`main` y el marcador de `.env.example`).
- `bridge/informe_c7e4582d.json` contiene únicamente `batchId`, `status`,
  `rowCounts`, `checksum`, `informePorHoja`, `limiteFilas`,
  `usersSheetImported`: no es sensible y puede versionarse con la rama.

## 2. Pruebas ejecutadas (resultados reales)

```powershell
cd C:\Users\USUARIO\Projects\smartvial\bridge
python -m pytest                    # 111 passed in 1.56s
python scripts\validar_summary_gas.py   # EQUIVALENTE (12/12)
python scripts\smoke_endpoints.py       # 200/200/200/200 + duplicate + Empresas 400
```

- Coherencia DDL ↔ repositorio (verificación estática):
  `operational_rows` y `write_log` no tienen columnas usadas por el
  repositorio que falten en el DDL. Sin discrepancias.

## 3. Requisitos para el entorno aislado (intervención manual)

### 3.1 Base de datos aislada (Neon o PostgreSQL)

Neon no permite ramas en todos los planes: **confirmar primero en el panel**
que el plan actual incluye *branching*; si no, usar un **proyecto Neon nuevo**
(gratuito) o un PostgreSQL local/Docker.

1. Crear la base/rama aislada (nombre sugerido `smartvial_test`).
2. Ejecutar el DDL **solo en esa base**: `bridge/sql/fase_c_writes.sql`.
3. Crear las tablas del snapuesto en esa base (las existentes del puente:
   `migration_batches`, `legacy_sheet_rows`, `active_migration`, etc.) —
   importar con `importarSnapshotNeonPuente` apuntando a la base de prueba o
   clonar el esquema vacío.
4. Definir variables independientes (no reutilizar las de producción):
   - `TEST_NEON_DATABASE_URL` (host y base de prueba)
   - `TEST_BRIDGE_TOKEN` (token nuevo, distinto del de producción)

### 3.2 Comprobaciones de seguridad del DSN (antes de ejecutar SQL)

```sql
SELECT current_database(), current_user, inet_server_addr(), now();
SELECT count(*) FROM migration_batches;  -- reconocible como base de prueba
```
Checklist obligatorio antes de cualquier `--apply`:
- [ ] El host del DSN **no** coincide con el host de producción (comparar
      contra el valor configurado en Render; nunca imprimir el DSN completo).
- [ ] El nombre de la base contiene `test` (p. ej. `smartvial_test`).
- [ ] `SELECT current_database()` devuelve la base de prueba.
- [ ] `active_migration` de la base de prueba apunta a un lote de staging
      (o está vacío); **jamás** al lote de producción.
- [ ] El informe del `--dry-run` es aceptable (ver §4).

### 3.3 Servicio Render de prueba (sin tocar el estable)

1. Render → **New > Web Service** con el mismo repositorio, nombre
   `smartvial-neon-bridge-test`, `rootDir: bridge`, mismo
   `buildCommand`/`startCommand`.
2. Variables del servicio de prueba: `ENVIRONMENT=production`,
   `PG_SSLMODE=verify-full`, `PG_SSLROOTCERT=certifi`,
   `NEON_DATABASE_URL=$TEST_NEON_DATABASE_URL`,
   `BRIDGE_TOKEN=$TEST_BRIDGE_TOKEN`.
3. No modificar ninguna variable del servicio estable ni su rama.
4. Alternativa sin coste: ejecutar el puente **localmente** contra la base de
   prueba: `uvicorn src.main:app --port 8001` con las variables de prueba.

## 4. Procedimiento de datos (dry-run primero)

Lote de prueba seleccionado: **`c7e4582d-ee07-4678-9f19-acde16465707`**
(importado y validado; 262 filas; checksum conocido). No usar lotes de
producción con `--apply`.

```powershell
$env:TEST_NEON_DATABASE_URL = "<DSN de prueba>"
python scripts\cargar_operational_rows.py --batch-id c7e4582d-ee07-4678-9f19-acde16465707 --dsn $env:TEST_NEON_DATABASE_URL --report dryrun.json
# Revisar dryrun.json: plan por hoja/empresa, sin_row_id, duplicadas, hoja_no_permitida
# Solo si el checklist 3.2 está completo y el informe es aceptable:
python scripts\cargar_operational_rows.py --batch-id c7e4582d-ee07-4678-9f19-acde16465707 --dsn $env:TEST_NEON_DATABASE_URL --apply --report apply.json
```

El script es idempotente (`ON CONFLICT DO NOTHING`), no sobrescribe filas
existentes y **no modifica lotes ni `active_migration`**.

## 5. Orden end-to-end (documentado; NO ejecutado)

1. Aplicar DDL en la base de prueba (`psql $TEST_NEON_DATABASE_URL -f sql/fase_c_writes.sql`).
2. Cargar snapshot (dry-run → apply) y verificar `reconciliacion.iguales=true`.
3. Levantar el puente de prueba con `TEST_*` y ejecutar `smoke_endpoints.py`.
4. Escenarios adicionales a verificar contra la base real de prueba:
   - insert → update (`expected_revision`) → delete lógico → reintento con el
     mismo `operation_id` (duplicado) → conflicto de revisión forzado.
   - aislamiento: misma `row_id` en `EMPRESA1` y `EMPRESA2` sin interferencia.
   - paginación de plataforma (`limit/offset`, `next_offset`, `total`).
   - `Empresas`/`Usuarios` rechazadas en lectura (400) y escritura (400).
   - **Nota de diseño:** `/reads` y `/summary` leen el **snapshot**; las
     escrituras van a `operational_rows`, por lo que **todavía no se reflejan
     en las lecturas**. Verificar el reflejo consultando `operational_rows`
     directamente; el cambio de lectores a `operational_rows` es la Fase D.

## 6. Archivos preparados (rama `fase-c-test`)

Modificados: `bridge/src/main.py`, `bridge/src/models.py`,
`bridge/src/repository.py`, `bridge/src/sheets.py`, `bridge/tests/conftest.py`,
`bridge/README.md`.
Nuevos: `bridge/src/summary.py`, `bridge/sql/fase_c_writes.sql`,
`bridge/scripts/cargar_operational_rows.py`,
`bridge/scripts/smoke_endpoints.py`,
`bridge/scripts/validar_summary_gas.py`,
`bridge/scripts/validar_summary_gas.mjs`,
`bridge/tests/test_writes.py`, `bridge/tests/test_platform_reads.py`,
`bridge/tests/test_summary.py`, `bridge/tests/test_carga_operational.py`.
(Además, sin relación con esta fase: `bridge/scripts/verificar_lote.py`,
`bridge/informe_c7e4582d.json`.)

## 7. Probado con fixtures vs base real

| Nivel | Qué | Estado |
|---|---|---|
| Implementado y probado con fixtures | Endpoints, DDL coherente, script de carga (funciones puras), equivalencia del resumen vs GAS real, humo con repo en memoria (111 pytest) | **Hecho** |
| Preparado para base real | Rama, comandos, checklist de seguridad, dry-run/apply, orden E2E | **Documentado** |
| Probado contra base real | DDL aplicado, carga, reconciliación, puente levantado, E2E | **PENDIENTE (bloqueado)** |

## 8. Bloqueos y requisitos pendientes

1. Base de datos aislada (Neon branch/proyecto nuevo o PostgreSQL local):
   **no existe**; sin ella no hay dry-run ni carga reales.
2. DSN y token de prueba: **no disponibles**.
3. Servicio Render de prueba: **no creado** (requiere intervención manual;
   prohibido tocar el estable).
4. Docker/PostgreSQL local: no instalados en esta máquina (verificado), por lo
   que tampoco puede hacerse la validación real en local.
5. Confirmar el plan de Neon para branching antes de crear recursos.

Con (1)–(3) resueltos, ejecutar §4 y §5; el resto del código y las pruebas ya
están listos. No se realizó ninguna modificación de infraestructura ni de base
de datos.
