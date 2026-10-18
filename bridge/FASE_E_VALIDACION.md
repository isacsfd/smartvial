# Fase E — Validación PostgreSQL aislada (resultado: BLOQUEADA, trabajo preparado)

Rama `fase-c-test`. Sin commit/push, sin despliegues, sin conexiones a bases.

## 1. Comprobación de prerrequisitos (real, ejecutada)

| Requisito | Resultado |
|---|---|
| `SMARTVIAL_TEST_DSN` | **No definido** |
| `TEST_NEON_DATABASE_URL` / `NEON_DATABASE_URL` / `DATABASE_URL` | **No definidos** |
| `SMARTVIAL_PERMITIR_PRUEBA_REAL` | **No definido** |
| `.env` local con credenciales | No existe (solo `.env.example`) |
| Herramientas locales (`psql`, `pg_isready`, `docker`, `neonctl`) | **Ninguna disponible** |
| Confirmación de *branching* del plan Neon | No verificable sin panel/credenciales |

⇒ **Paso 1 detenido**: no existe base PostgreSQL de prueba autorizada ni medio
local para levantar una. Los pasos 2–7 (verificación de DSN, DDL, carga,
reconciliación, integración) **no pueden ejecutarse** todavía.

## 2. Verificaciones de seguridad realizadas (reales)

Se probó que los guardianes impiden cualquier ejecución sin autorización,
usando un DSN de prueba ficticio no conectable (`…@host-de-prueba.invalido/…`):

```
python scripts\cargar_operational_rows.py --batch-id c7e4582d-… --dsn <ficticio>
→ "Falta SMARTVIAL_TEST_DSN (DSN de prueba autorizado). No se ejecuta nada
   contra bases no autorizadas."  (exit 2)

python scripts\auditoria_identidad.py --batch-id c7e4582d-… --dsn <ficticio>
→ mismo rechazo (exit 2)
```

No hubo intento de conexión: el guardián actúa antes de `psycopg.connect`.

## 3. Resultados ejecutables (reales)

- `python -m pytest` → **129 passed, 2 skipped** (los 2 son integración, omitidos
  por falta de base).
- `python scripts\validar_summary_gas.py` → **EQUIVALENTE (12/12)**.
- Informe de identidad con fixture local (Fase D.1): colisiones y no editables
  clasificadas correctamente (sin datos reales).

## 4. Pasos manuales exactos (para cuando exista base aislada)

### 4.1 Crear la base aislada (elegir una)
- **Neon**: confirmar en el panel que el plan permite *branches*; si no, crear
  un **proyecto Neon nuevo** (gratuito). Nunca usar el proyecto de producción.
- **PostgreSQL local/Docker** (si se instala): `docker run -d --name sv-test -e
  POSTGRES_PASSWORD=… -p 5433:5432 postgres:16` (recurso local, no facturable).

### 4.2 Variables (nunca sobrescribir las de producción)
```powershell
# Solo en la sesión de prueba. El DSN debe apuntar a la base de prueba.
$env:SMARTVIAL_TEST_DSN = "<DSN de prueba>"      # única fuente autorizada
$env:SMARTVIAL_PERMITIR_PRUEBA_REAL = "1"        # solo para integración
```

### 4.3 Verificar el DSN sin imprimir credenciales
```sql
SELECT current_database(), current_user, inet_server_addr(), now();
SELECT count(*) FROM migration_batches;
```
Checklist: host ≠ producción; base contiene `test`; `current_database()` es la de
prueba; `active_migration` apunta a un lote de staging.

### 4.4 Auditoría y dry-run (lote explícito)
```powershell
python scripts\auditoria_identidad.py --batch-id c7e4582d-ee07-4678-9f19-acde16465707 --dsn $env:SMARTVIAL_TEST_DSN
python scripts\cargar_operational_rows.py --batch-id c7e4582d-ee07-4678-9f19-acde16465707 --dsn $env:SMARTVIAL_TEST_DSN --report dryrun.json
```
Criterio de aceptación: sin colisiones no justificadas; `sin_row_id` y
`hoja_no_permitida` documentados; plan y claves editables coherentes con
`informe_c7e4582d.json`.

### 4.5 DDL, carga y reconciliación (solo con autorización explícita)
```powershell
psql $env:SMARTVIAL_TEST_DSN -f sql/fase_c_writes.sql
python scripts\cargar_operational_rows.py --batch-id c7e4582d-… --dsn $env:SMARTVIAL_TEST_DSN --apply --si-es-prueba --report apply.json
python scripts\cargar_operational_rows.py --batch-id c7e4582d-… --dsn $env:SMARTVIAL_TEST_DSN --report recon.json   # reejecución idempotente
python -m pytest
python scripts\validar_summary_gas.py
```

### 4.6 Limpieza
- Borrar la rama/proyecto/contenedor de prueba al terminar.
- `Remove-Item Env:SMARTVIAL_TEST_DSN, Env:SMARTVIAL_PERMITIR_PRUEBA_REAL`.

## 5. Bloqueos (todos manuales)

1. DSN de prueba autorizado (variable `SMARTVIAL_TEST_DSN`).
2. Confirmación de que el plan permite la rama (o creación de proyecto/DB local).
3. Autorización expresa para aplicar DDL y cargar datos.
4. Las pruebas de integración `test_integracion_postgres.py` quedarán activas
   solas al definir las dos variables.

## 6. Distinción fixtures vs PostgreSQL real

- **Probado con fixtures/emulación**: suite completa (129), equivalencia GAS
  (12/12), guardianes de seguridad, auditoría con datos de ejemplo.
- **Contra PostgreSQL real: NADA**. No se aplicó DDL, no se cargaron datos, no
  hubo conexión ni despliegue. La validación real sigue pendiente de §4 y §5.
