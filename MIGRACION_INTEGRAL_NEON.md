# Migración integral SmartVial → Neon (estado y plan ejecutable)

Rama `fase-c-test` (commit local `dfd5bef`, **sin push**). Versión local del
puente: **0.6.0**. Servicio Render desplegado: **0.5.0** (intacto).

> Honestidad de estado: **la migración NO está completa**. Todo lo verificado
> aquí es con **fixtures/emulación**; **nada** está validado contra PostgreSQL
> real, no hay despliegue de prueba y el **outbox de Apps Script todavía no
> está conectado a los escritores GAS**.

## 1. Arquitectura final y flujo de datos

```
Apps Script (frontend actual)
  ├─ Auth/credenciales  ─────────────► Google Sheets (Empresas, Usuarios)   [SE CONSERVA]
  ├─ Módulos operativos ──┐
  │  (lecturas/escrituras)│
  │                       ▼
  │               LecturaPuenteNeon.js / EscrituraPuenteNeon.js (cliente HTTP)
  │                       │  X-Bridge-Token
  │                       ▼
  │            FastAPI "smartvial-neon-bridge" (Render)
  │              ├─ GET  /reads/{sheet}?company_id=        (unificada)
  │              ├─ GET  /reads/{sheet}?scope=platform     (paginada)
  │              ├─ GET  /summary/company/{company_id}
  │              └─ POST /writes/{sheet}                   (idempotente)
  │                       │
  └─ Outbox (hoja OutboxNeon) ──► /writes (worker; PENDIENTE de conectar)
                          │
                          ▼
                  Neon PostgreSQL
                    ├─ legacy_sheet_rows   (snapshot importado; solo lectura)
                    ├─ migration_batches   (lotes/validación/checksum)
                    ├─ active_migration    (lote activo)
                    ├─ operational_rows    (escrituras; fuente de verdad operativa)
                    └─ write_log           (idempotencia/auditoría)
```

Vista lógica unificada: `legacy_sheet_rows` + `operational_rows` con clave
`(sheet, company_id, row_id)` y precedencia operativa (ver §5).

## 2. Matriz por módulo

| Módulo | Lectura hoy | Escritura hoy | Destino | Estado |
|---|---|---|---|---|
| Login/sesión/permisos | Sheets `Empresas`/`Usuarios` | Sheets | Sheets (se conserva) | OK |
| Vehículos, Conductores, Inspecciones, Mantenimientos, Siniestros, Actividades | Sheets (corte Neon vacío) | Sheets | Neon (0.6.0) | Implementado; **sin activar** |
| PESV | Sheets | Sheets | Neon | **Resumen ya incluye agregados PESV**; lectura de módulo sin activar |
| Documentos / EvaluacionesIA | Sheets (acotadas por empresa) | Sheets | Neon | Pendiente de carga+activación |
| Fase 0 (`Diagnosticos`) / Paso 5 / Historial | Sheets | Sheets | Neon | Pendiente |
| Paneles de plataforma | Sheets | — | `scope=platform` (0.6.0) | Implementado; sin validar |
| Resumen operativo | Unificado (snapshot+operational) | — | Neon | Equivalencia GAS 12/12 (fixtures) |
| Importador Sheets→Neon | Sheets | Neon (snapshot) | mantenido | OK |

## 3. Archivos y decisiones técnicas

- **Puente (0.6.0)**: `src/main.py` (rutas + límites + validación), `src/models.py`
  (escrituras), `src/sheets.py` (`HOJAS_ESCRITURA`), `src/repository.py`
  (`resumen_empresa`, `leer_filas_empresa/plataforma`, `aplicar_escrituras`),
  `src/unified.py` (vista + paginación), `src/summary.py` (agregados + PESV).
- **DDL aditivo**: `sql/fase_c_writes.sql` (`operational_rows`, `write_log`).
- **Scripts**: `cargar_operational_rows.py` (dry-run/apply+reconciliación),
  `auditoria_identidad.py`, `verificar_lote.py`, `smoke_endpoints.py`,
  `validar_summary_gas.py/.mjs`.
- **Tests**: 129 aprobadas, 2 de integración omitidas.
- **Apps Script**: `S-Y-smartvial-copia` sincronizado con la copia de trabajo
  (13/13 idénticos) y respaldo en `_respaldo_pre_migracion/` (excluido de clasp).

Decisiones: composición en Python (probable sin BD; mover a SQL si crece);
`operation_id` como idempotencia; solo `applied` entra a `write_log`
(conflictos reintentables); identidad ambigua ⇒ solo lectura; PESV `nivel` se
resuelve en GAS (Sheets), agregados en Neon.

## 4. Esquema e importación

Esquema snapshot: `migration_batches`, `legacy_sheet_rows` (batch_id, sheet_name,
source_row_number, record_id, company_id, payload), `active_migration`.
Esquema nuevas tablas: `operational_rows` (PK sheet,company,row_id; payload,
revision, deleted_at), `write_log` (PK operation_id).
Importación: DDL → carga idempotente (`ON CONFLICT DO NOTHING`, solo claves
únicas) → reconciliación (`fuente_cargable` vs `destino`). **No importar
contraseñas**: `Usuarios` está excluida en todas las rutas y scripts.

## 5. Identidad, revisiones, outbox e idempotencia

- Identidad: `record_id` (importador) / `row_id` (escrituras); sin IDs
  arbitrarios; colisiones ⇒ solo lectura (se rechaza editar).
- Revisiones: snapshot=1; primera edición=2; +1 sucesivo; borrado lógico oculta
  y no resucita. `expected_revision` incorrecto ⇒ conflicto **sin** modificar
  registro ni log.
- Outbox: `encolarOperacionPuente_` / `drenarOutboxPuente_` implementados
  (estados, intentos, errores, reintentos, aislamiento) pero **inertes**:
  `SMARTVIAL_PG_WRITES_ENABLED` desactivado y **ningún escritor GAS los llama
  aún** (pendiente de wiring por módulo).
- Transición propuesta: Sheets sigue siendo fuente de verdad hasta el corte por
  hoja; el outbox drena a Neon; se cambia la lectura por hoja **solo** cuando
  reconciliación da 0 discrepancias (3 corridas). Nunca doble escritura
  indefinida ni "guardado" sin confirmación de Neon tras el corte.

## 6. Comandos ejecutados y resultados verificables

```powershell
cd C:\Users\USUARIO\Projects\smartvial\bridge
python -m pytest                          # 129 passed, 2 skipped
python scripts\validar_summary_gas.py     # EQUIVALENTE (12/12)
python scripts\smoke_endpoints.py         # 200s + duplicate + Empresas 400
python scripts\auditoria_identidad.py --desde-json <fixture>   # colisiones OK
python scripts\cargar_operational_rows.py --batch-id c7e4582d-… --dsn <ficticio>  # guardián exit 2
```
Sincronización GAS: 13/13 idénticos; `clasp status` = 13 funcionales.

## 7. Configuración requerida (sin secretos)

- **Render (servicio de prueba, nuevo)**: `ENVIRONMENT=production`,
  `PG_SSLMODE=verify-full`, `PG_SSLROOTCERT=certifi`, `NEON_DATABASE_URL` (DSN
  de prueba), `BRIDGE_TOKEN` (nuevo). No tocar el servicio estable.
- **Neon (aislado)**: proyecto/rama de prueba, aplicar `sql/fase_c_writes.sql`,
  cargar snapshot de staging.
- **Apps Script**: `SMARTVIAL_BRIDGE_URL`, `SMARTVIAL_BRIDGE_TOKEN` (de prueba),
  `SMARTVIAL_PG_READS_ENABLED` y `SMARTVIAL_PG_WRITES_ENABLED` OFF hasta el corte.
- **Local**: `SMARTVIAL_TEST_DSN` (única fuente autorizada para scripts),
  `SMARTVIAL_PERMITIR_PRUEBA_REAL=1` (solo integración).

## 8. Despliegue coordinado (sin ejecutar)

1. Crear Neon aislado y aplicar DDL. 2. Cargar snapshot + reconciliar.
3. Desplegar **servicio Render de prueba** con 0.6.0 (rama `fase-c-test`; se
requiere confirmación para push). 4. Apuntar Apps Script de **prueba** (@26 o
nueva versión) a ese servicio. 5. Activar lectura por hoja cuando reconcilie.
6. Desplegar 0.6.0 al servicio estable **solo tras** validación completa.

## 9. Corte, comprobación y reversión

- Corte por hoja: `SMARTVIAL_PUENTE_LECTURA_ACTIVA.push("<hoja>")` tras 3
  reconciliaciones limpias.
- Comprobación: lecturas empresa/plataforma/summary coherentes + escritura de
  prueba reflejada + reinicio del servicio (persistencia).
- Reversión: quitar la hoja de la lista (lecturas vuelven a Sheets), el outbox
  conserva las operaciones pendientes; no se pierden escrituras confirmadas en
  `operational_rows`. Rollback de despliegue: repuntar a la versión anterior.

## 10. Bloqueos (requieren infraestructura/credenciales/autorización)

1. DSN de prueba autorizado + confirmación de branching del plan Neon.
2. Servicio Render de prueba y autorización de push de `fase-c-test`.
3. Autorización expresa para aplicar DDL y cargar datos.
4. **Wiring del outbox en los escritores GAS** (implementación pendiente).
5. Validación real contra PostgreSQL (suite de integración lista, omitida).

## 11.bis Integración operativa de escrituras (esta iteración)

### Contrato de confirmación (única estrategia de consistencia)

`sincronizarEscrituraOperativa_(hoja, empresa, op, rowId, payload)` en
`EscrituraPuenteNeon.js`, invocado por el escritor **después** de guardar en
Sheets (fuente de verdad durante la transición):

| Resultado | Cuándo | Qué hace | Qué ve el usuario |
|---|---|---|---|
| `disabled` | interruptor OFF (producción actual) | nada | comportamiento actual |
| `confirmed` | `/writes` → applied/duplicate | no encola | "guardado" (Sheets+Neon) |
| `rejected` | conflict/invalid | **no encola** | detalle del conflicto (revisión) |
| `pending` | red caída / 5xx / 404/405/501 | encola con el **mismo `operation_id`** | "guardado en Sheets; sincronización pendiente" |

Reglas: nunca se declara guardado en Neon sin confirmación; el reintento es
idempotente (mismo `operation_id`); un conflicto no se encola (requiere
revisión humana); Sheets conserva el dato aunque Neon no confirme.

### Escritores integrados

- **Vehículos** (`guardarVehiculo`, Operacion.js): referencia completa —
  insert/update derivados (`id` presente ⇒ update), payload normalizado
  (`ESTADO`/fechas como los usa el mapper), `sincronizacion` en la respuesta.
  Pruebas: `escritura_integracion.test.mjs` **17/17** (disabled, confirmed,
  rejected, pending+reintento idempotente, insert vs update).

### Escritores pendientes (mismo patrón, inventario)

| Módulo | Funciones a conectar |
|---|---|
| Conductores | `guardarConductor` |
| Actividades | `guardarActividad` |
| Documentos / EvaluacionesIA | `registrarDocumento_`, `actualizarDocumento_`, `guardarEvaluacionIA_` |
| Paso 5 | `guardarGeneralPaso5`, `guardarLineaBasePaso5`, `guardarEmergenciasPaso5`, `guardarContratistaPaso5`, `guardarColaboradorPaso5`, `guardarRutaPaso5`, `guardarDetalleVehiculoPaso5`, `consolidarPaso5Diagnostico` |
| Fase 0 | `guardarCaracterizacionFase0`, `guardarEvaluacionFase0`, `guardarRespuestasFase0Lote_` |
| PESV | `guardarPasoPESV`, `inicializarPESVEmpresa_` |
| Inspecciones / Mantenimientos / Siniestros | `guardarRegistroOperacion_` (variantes) |
| Historial | `registrarHistorial_` (append-only; evaluar si se refleja) |

### Corte de lecturas (por hoja, sin excepciones ocultas)

1. Reconciliación de la hoja: 3 corridas con 0 discrepancias.
2. Escritores de esa hoja ya integrados (tabla anterior) y probados.
3. Activar en `SMARTVIAL_PUENTE_LECTURA_ACTIVA.push("<hoja>")`.
4. Reversión: quitar la hoja (lecturas vuelven a Sheets) — `operational_rows`
   conserva lo confirmado y el outbox lo pendiente.

### Verificación mínima antes de desplegar

- [ ] DSN de prueba autorizado + base aislada creada y DDL aplicado.
- [ ] Carga + reconciliación 0 discrepancias (por hoja/empresa).
- [ ] `pytest` (129+2) y `validar_summary_gas` (12/12) en verde.
- [ ] `escritura_integracion` y `escritura_puente` en verde.
- [ ] Escritores conectados de las hojas a cortar.
- [ ] Login/permisos verificados con la versión de prueba.
- [ ] Reversión probada en la base aislada.

## 11.ter Matriz de integración de escritores (esta iteración)

| Estado | Módulo | Evidencia / nota |
|---|---|---|
| **Integrado y probado (fixtures)** | Vehículos (`guardarVehiculo`) | `escritura_integracion.test.mjs`: disabled/confirmed/rejected/pending/reintento/update |
| **Integrado y probado (fixtures)** | Inspecciones, Mantenimientos, Siniestros (vía `guardarRegistroOperacion_`) | Persistencia (7 pruebas) + **propagación `sincronizacion` en las tres respuestas** (contrato de retorno intacto; pruebas estáticas 33/33 en total). La mecánica disabled/confirmed/rejected/pending está probada en el helper y en Vehículos |
| **Parcial (depende de Sheets)** | Conductores, Actividades, Documentos, EvaluacionesIA, PESV, Fase 0, Paso 5, Diagnósticos | Escritores localizados; requieren mapear `datos`→headers para payload antes de conectar (no se fuerza contrato incompatible) |
| **Dependiente de Sheets por diseño** | `Empresas`, `Usuarios` (auth), paneles de plataforma | Excluidos del CRUD del puente; permanecen en Sheets |
| **Registro de mapeos (nuevo)** | Tabla completa por escritor, encabezados reales, estados MAPEADO/PARCIAL/BLOQUEADO y ejemplos de payload | Ver `bridge/MAPEOS_ESCRITURAS_OPERATIVAS.md` |
| **Historial (decisión)** | Auditoría append-only: fuera del corte inicial, migración posterior con `row_id=ID_EVENTO` idempotente | Impacto documentado en MAPEOS (§Historial) |
| **Lote (compuestas)** | Contrato existente ya soporta N operaciones con resultado individual; reanudación = reenviar lote (duplicados seguros); **sin atomicidad entre operaciones** | Sin cambios de esquema; ver MAPEOS (§Contrato de lote) |
| **Operaciones compuestas pendientes** | Paso 5 (`crearNuevaVersionPaso5`, `consolidarPaso5Diagnostico`, lotes de colaboradores), Fase 0 (`guardarRespuestasFase0Lote_`), Documentos (`marcarVersionesPrevias_`) | Escriben varias filas/hojas; requieren lote multi-operación y flujo recuperable (parciales registrados por operación) |
| **Requiere PostgreSQL real** | Todas las anteriores | La suite de integración sigue omitida sin DSN autorizado; nada validado contra Neon real |

Reglas respetadas: interruptor de escrituras **OFF** por defecto (producción intacta);
`Empresas`/`Usuarios` fuera del CRUD; empresa tomada de la sesión (no del cliente);
un rechazo nunca se presenta como confirmado; reintentos con el mismo `operation_id`.

## 11. Criterios objetivos para declarar la migración terminada

1. Todas las hojas operativas con lectura vía puente y **0 reconciliaciones
   discrepantes** durante 3 corridas por hoja.
2. Escrituras GAS pasando por outbox con confirmación de Neon antes de mostrar
   "guardado"; cero rutas que escriban solo en Sheets (fuera de auth).
3. `Empresas`/`Usuarios` solo para autenticación.
4. Integración PostgreSQL en verde (129 + integración) y equivalencia GAS vigente.
5. Corte verificado, persistencia tras reinicio y reversión documentada probada.
6. PESV completo (agregados + nivel) consistente entre lecturas y resumen.

## Fase 0 — identidad determinista de `Diagnosticos` (diseñada y probada; NO aplicada)

Contrato propuesto (especificación ejecutable en `bridge/src/identity_fase0.py`,
pruebas en `bridge/tests/test_identidad_fase0.py`, 10/10):

- `TIPO=INICIAL`      -> `record_id = ID_DIAGNOSTICO` (cabecera).
- `TIPO=INICIAL_ITEM` -> `record_id = ID_DIAGNOSTICO:CODIGO_CRITERIO` (hijo).
- Transformación **determinista e idempotente**; no se generan identificadores
  aleatorios ni se infiere identidad por posición.
- Se **rechazan para escritura** (quedan solo lectura) las filas con identidad
  incompleta (`ID_DIAGNOSTICO` ausente; `CODIGO_CRITERIO` ausente/vacío en
  ítems), empresa ausente o `TIPO` desconocido; el motivo se reporta.
- Las **colisiones** de la clave resultante se reportan; nunca se resuelven
  automáticamente.
- Clave lógica única por `(sheet_name, company_id, row_id)`.
- Las demás hojas mantienen su contrato actual.

Incompatibilidad encontrada: el importador actual asigna `record_id =
ID_DIAGNOSTICO` a **todas** las filas de `Diagnosticos` (cabecera e ítems
comparten valor) -> `row_id` no único; el `patch` de cabecera sería rechazado
como ambiguo y el `insert` colisionaría con la PK.

Reconciliación PENDIENTE (nada de esto se ha ejecutado):

1. Modificar el importador para aplicar la regla por `TIPO`.
2. Crear un lote nuevo exclusivo para `Diagnosticos` (nunca reescribir lotes
   históricos ni tocar `active_migration`).
3. Importar/reconciliar esa hoja y verificar unicidad, conteos y rechazadas.
4. Comparar contra `operational_rows` (posibles conflictos con escrituras ya
   existentes deben resolverse manualmente).
5. Validar con PostgreSQL real (hoy no existe; todo lo probado son fixtures).

Los adaptadores GAS de Fase 0 NO están integrados y no deben integrarse hasta
completar 1-5.