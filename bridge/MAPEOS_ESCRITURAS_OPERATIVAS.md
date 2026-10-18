# Mapeos de escrituras operativas → puente Neon (evidencia: código real)

Fuente de encabezados (verificable en el proyecto GAS):
`SMARTVIAL_ESTRUCTURAS` (Código.js), `SMARTVIAL_FASE0_ESTRUCTURA` (PESV.js:50)
y `PASO5_ESTRUCTURAS` (PESV.js:1452). Los encabezados se listan **en el orden
real de columnas**. No se inventó ningún campo.

Estados: **MAPEADO** (todo respaldado por evidencia) · **PARCIAL** (faltan
orígenes de algunos valores) · **BLOQUEADO** (sin contrato seguro).

## Tabla resumen por escritor

| Módulo | Escritor(es) | Hoja | Estado | Nota |
|---|---|---|---|---|
| Vehículos | `guardarVehiculo` | Vehiculos | **MAPEADO + INTEGRADO** | payload explícito; 17 pruebas |
| Inspecciones | `guardarInspeccion` → `guardarRegistroOperacion_` | Inspecciones | **MAPEADO + INTEGRADO** | payload = `campos` del helper + ID/ID_EMPRESA; propagación en la respuesta |
| Mantenimientos | `guardarMantenimiento` → helper | Mantenimientos | **MAPEADO + INTEGRADO** | ídem |
| Siniestros | `guardarSiniestro` → helper | Siniestros | **MAPEADO + INTEGRADO** | ídem |
| Conductores | `guardarConductor` | Conductores | **MAPEADO + INTEGRADO** | mapeo 1:1 extraído del código real (`DOCUMENTO`←`datos.documento`, `APELLIDOS`←`datos.apellidos`, `LICENCIA`←`datos.licencia`, `LICENCIA_VENCE`←`convertirFechaEntradaOperacion_(datos.licenciaVence)`, `CORREO`←`normalizarCorreo_(datos.correo)`, `ESTADO`←`normalizarEstadoConductor_`); propagación en la respuesta; 7 pruebas (encabezados exactos sin campos extra, empresa de sesión, confirmed, pending+outbox) |
| Actividades | `guardarActividad` | Actividades | **PARCIAL** | encabezados verificados; falta leer el bloque `campos` del escritor |
| Documentos | `registrarDocumento_` | Documentos | **MAPEADO + INTEGRADO (inserción)** | 23 encabezados reales de `SMARTVIAL_DOCUMENTOS_HEADERS` (incluye DOC_SOURCE_FILE_ID/PDF_FILE_ID/PDF_URL); payload = objeto `campos` 1:1; defaults reales (APROBADO_POR "", PORCENTAJE_IA 0, ES_VERSION_ACTUAL "SI"); solo inserción (cada versión es fila nueva). `actualizarDocumento_`/`marcarVersionesPrevias_` **DISPONIBLES vía PATCH** (implementado y probado localmente: op `patch` con merge por claves, `expected_revision` obligatorio, null explícito sobrescribe; lote multi-fila no atómico) — transporte `expected_revision` ya implementado en GAS (outbox con columna REVISION_ESPERADA, `obtenerRevisionFilaPuente_` con coincidencia única y patch sin revisión rechazado; 16 pruebas); **adaptadores GAS integrados y verificados (fixtures)**: `actualizarDocumento_` envia `patch` solo con campos escritos y revision real; `marcarVersionesPrevias_` envia `patch` por fila con revision real y reporta resultado mixto (no atomico): ambas hacen **actualización PARCIAL** de filas (solo los campos enviados, o solo `ES_VERSION_ACTUAL="NO"` por fila). El contrato actual de `/writes` (`update`) **reemplaza el payload completo**, por lo que representarlas fielmente exige read-merge-write (leer la fila unificada, fusionar campos, enviar update con `expected_revision`) o ampliar el puente con semántica de merge (PATCH). No se simula confirmación. `marcarVersionesPrevias_` además actualiza **varias filas** (lote no atómico, documentado). |
| EvaluacionesIA | `guardarEvaluacionIA_` | EvaluacionesIA | **MAPEADO + INTEGRADO** | append por criterio (13 columnas en orden real); `row_id` compuesto documentado `ID_EVALUACION:CRITERIO_ID` (ID_EVALUACION compartido por lote); 1 request por criterio; resultados por criterio (mixto, no atomico); `EvaluacionesIA` añadida a la whitelist de escritura GAS (defecto real corregido); 31/31 en 3 repeticiones |
| PESV | `guardarPasoPESV(token, paso, estado, observacion, responsable, fechaLimite)` | PESV | **MAPEADO + INTEGRADO (patch)** | escritor real del estado; 7 campos reales (condicionales VALIDADO_POR/FECHA_VALIDACION); row_id=ID_REGISTRO; patch con revision real; disabled sin red; 43/43 en 3 repeticiones |
| Fase 0 | `guardarCaracterizacionFase0`, `guardarEvaluacionFase0`, `guardarRespuestasFase0Lote_` | Diagnosticos | **BLOQUEADO** | hoja multi-tipo (`INICIAL` + `INICIAL_ITEM` por criterio); requiere leer los tres escritores antes de mapear |
| Paso 5 | `guardarGeneralPaso5`, `guardarLineaBasePaso5`, `guardarEmergenciasPaso5`, `guardarContratistaPaso5`, `guardarColaboradorPaso5`, `guardarRutaPaso5`, `guardarDetalleVehiculoPaso5`, `consolidarPaso5Diagnostico`, `crearNuevaVersionPaso5` | Paso5Diagnostico y 4 hojas más | **PARCIAL / COMPUESTO** | versiones + consolidación escriben varias filas/hojas |
| Historial | `registrarHistorial_` | Historial | **APPEND-ONLY (decisión abajo)** | auditoría |

## Encabezados reales (evidencia) y clave de identidad

| Hoja | Encabezados (orden real) | Clave | Empresa |
|---|---|---|---|
| Vehiculos | ID_VEHICULO, ID_EMPRESA, PLACA, TIPO_VEHICULO, MARCA, MODELO, ANIO, SERVICIO, PROPIEDAD, ESTADO, SOAT_VENCE, RTM_VENCE, FECHA_REGISTRO, FECHA_ACTUALIZACION (+ campos P5) | ID_VEHICULO | ID_EMPRESA |
| Conductores | ID_CONDUCTOR, ID_EMPRESA, DOCUMENTO, NOMBRES, APELLIDOS, TIPO_VINCULACION, LICENCIA, CATEGORIA_LICENCIA, LICENCIA_VENCE, TELEFONO, CORREO, ESTADO, FECHA_REGISTRO, FECHA_ACTUALIZACION | ID_CONDUCTOR | ID_EMPRESA |
| Actividades | ID_ACTIVIDAD, ID_EMPRESA, PASO_PESV, TIPO, TITULO, DESCRIPCION, RESPONSABLE, FECHA_INICIO, FECHA_LIMITE, ESTADO, EVIDENCIA_DOCUMENTO_ID, CREADO_POR, FECHA_REGISTRO, FECHA_ACTUALIZACION | ID_ACTIVIDAD | ID_EMPRESA |
| Inspecciones | ID_INSPECCION, ID_EMPRESA, ID_VEHICULO, PLACA, ID_CONDUCTOR, TIPO, FECHA, RESULTADO, HALLAZGOS, ACCION, ESTADO, REALIZADO_POR, DOCUMENTO_ID, FECHA_REGISTRO | ID_INSPECCION | ID_EMPRESA |
| Mantenimientos | ID_MANTENIMIENTO, ID_EMPRESA, ID_VEHICULO, PLACA, TIPO, DESCRIPCION, FECHA_PROGRAMADA, FECHA_REALIZADA, KILOMETRAJE, PROVEEDOR, COSTO, ESTADO, DOCUMENTO_ID, FECHA_REGISTRO, FECHA_ACTUALIZACION | ID_MANTENIMIENTO | ID_EMPRESA |
| Siniestros | ID_SINIESTRO, ID_EMPRESA, FECHA, HORA, UBICACION, TIPO, GRAVEDAD, ID_VEHICULO, PLACA, ID_CONDUCTOR, DESCRIPCION, CAUSAS, ACCIONES, INVESTIGADO_POR, ESTADO, DOCUMENTO_ID, FECHA_REGISTRO | ID_SINIESTRO | ID_EMPRESA |
| Documentos | ID_DOCUMENTO, ID_EMPRESA, PASO_PESV, TIPO_DOCUMENTO, NOMBRE_DOCUMENTO, VERSION, ORIGEN, ESTADO_DOCUMENTO, DRIVE_FILE_ID, DRIVE_URL, FECHA_DOCUMENTO, FECHA_VENCIMIENTO, CREADO_POR, APROBADO_POR, FECHA_APROBACION, PORCENTAJE_IA, RESULTADO_IA, FECHA_ANALISIS_IA, ESTADO_REVISION_NORMATIVA, PORCENTAJE_COBERTURA_NORMATIVA, CRITERIOS_REVISION_JSON, OBSERVACION_CONTROL_PLATAFORMA, REVISADO_POR_PLATAFORMA, FECHA_REVISION_PLATAFORMA, ES_VERSION_ACTUAL, FECHA_REGISTRO | ID_DOCUMENTO | ID_EMPRESA |
| EvaluacionesIA | ID_EVALUACION, ID_EMPRESA, ID_DOCUMENTO, PASO_PESV, CRITERIO_ID, CRITERIO, PESO, RESULTADO, PUNTAJE, OBSERVACION, EVIDENCIA_TEXTO, MODELO, FECHA_ANALISIS | ID_EVALUACION | ID_EMPRESA |
| PESV | ID_REGISTRO, ID_EMPRESA, PASO, FASE_PHVA, NOMBRE_PASO, NIVEL_EMPRESA, APLICA_ACTUAL, ESTADO, EVIDENCIA_URL, OBSERVACION, FECHA_ACTUALIZACION, RESPONSABLE, FECHA_LIMITE, PORCENTAJE_DOCUMENTAL_IA, RESULTADO_IA, VALIDADO_POR, FECHA_VALIDACION | ID_REGISTRO | ID_EMPRESA |
| Historial | ID_EVENTO, ID_EMPRESA, ID_USUARIO, CORREO, ROL, MODULO, ACCION, ENTIDAD, ID_ENTIDAD, DETALLE, FECHA | ID_EVENTO | ID_EMPRESA |
| Diagnosticos | SMARTVIAL_FASE0_ESTRUCTURA (ID_DIAGNOSTICO, ID_EMPRESA, TIPO, VERSION, ESTADO, …, CODIGO_CRITERIO, …, FECHA_FINALIZACION) | ID_DIAGNOSTICO (+`TIPO`) | ID_EMPRESA |
| Paso5Diagnostico | PASO5_ESTRUCTURAS.DIAGNOSTICO (ID_DIAGNOSTICO_P5, ID_EMPRESA, VERSION, ESTADO, …) | ID_DIAGNOSTICO_P5 | ID_EMPRESA |

## Ejemplos de payload (derivados de los escritores reales)

Vehículos (integrado):
```json
{"ID_VEHICULO":"VEH-…","ID_EMPRESA":"EMPRESA1","PLACA":"ABC123","TIPO_VEHICULO":"CAMION","MARCA":"M","MODELO":"X","ANIO":2020,"SERVICIO":"PRIVADO","PROPIEDAD":"PROPIA","ESTADO":"ACTIVO","SOAT_VENCE":"2026-12-01","RTM_VENCE":"2026-12-01"}
```
Inspecciones/Mantenimientos/Siniestros (integrado vía helper): el payload es
**exactamente** el objeto `campos` del llamador + `ID_*` + `ID_EMPRESA`; p. ej.
Inspecciones: `{TIPO, FECHA, RESULTADO, HALLAZGOS, ACCION, ESTADO, REALIZADO_POR,
DOCUMENTO_ID, FECHA_REGISTRO, ID_INSPECCION, ID_EMPRESA}`.

## Historial — estrategia (menor riesgo)

Es **auditoría append-only** (se escribe en cada acción, incluida la propia
sincronización). Decisión:
- **No incluirlo en el corte inicial de escrituras** (evita el efecto cascada de
  un evento por cada evento) y **mantenerlo en Sheets** durante la transición.
- Migración posterior como **append-only** con `row_id = ID_EVENTO` (idempotente
  por construcción: un `operation_id`/`ID_EVENTO` repetido devuelve `duplicate`).
- Impacto documentado: hasta su migración, el historial seguirá mostrando
  eventos también de hojas ya cortadas; no hay pérdida porque Sheets conserva
  el registro y la réplica a Neon puede hacerse después con el importador.

## Contrato de lote (compuestas: Paso 5, Fase 0, versiones de Documentos)

El contrato existente **ya es compatible sin cambios**: `POST /writes/{sheet}`
acepta N operaciones con `operation_id` propio y devuelve resultado individual
(`applied/duplicate/conflict/invalid`). Propuesta de uso local (sin DDL):
- `client.batch_id` (ya aceptado por el modelo) identifica el lote lógico.
- **Reanudación** = reenviar el lote completo: las operaciones ya aplicadas
  devuelven `duplicate` y las fallidas se reintentan; no se pierde ni duplica.
- **No hay atomicidad entre operaciones** (se documenta explícitamente). Para
  Paso 5/Documentos, los lotes se ordenan por dependencia (cabecera → hijos) y
  cada hijo referencia el id del padre; si un hijo falla, queda `pending` en el
  outbox y se reanuda sin tocar los ya aplicados.

## Pendiente para completar el mapeo (evidencia que falta)

1. Bloques `campos` completos de `guardarConductor`, `guardarActividad`,
   `guardarEvaluacionIA_`, `guardarPasoPESV` (1:1 campo→encabezado).
2. Los tres escritores de Fase 0 (composición `INICIAL`/`INICIAL_ITEM`).
3. Escritores de Paso 5 (por hoja) y su orden de dependencias.

Con eso, cada escritor pasa a MAPEADO y se le aplica el mismo patrón ya probado
(helper + `sincronizarEscrituraOperativa_` + propagación en la respuesta).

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