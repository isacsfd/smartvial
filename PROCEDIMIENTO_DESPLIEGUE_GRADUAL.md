# Procedimiento de despliegue gradual — fase C a producción (borrador de revisión)

> Estado: PREPARADO, NO EJECUTADO. Este documento define la promoción de la
> fase C al puente compartido y la operación de escritura dual con Sheets
> como fuente de verdad. Nada de este procedimiento se ha ejecutado contra
> producción o el servicio compartido.

## 0. Estado de partida verificado

| Componente | Estado |
|---|---|
| Apps Script producción | v33 (despliegue original intacto) |
| Apps Script pruebas | v71 (piloto de ruta real, despliegue @68) |
| Puente compartido `smartvial-neon-bridge` | v0.5.0, rama `main`, commit `381be15` — sin fase C |
| Base Neon compartida | Sin tablas de fase C activadas para escrituras (`operational_rows`/`write_log` deben crearse antes del despliegue) |
| Rama de revisión | `revision-fase-c` (= `main` + `fase-c-test`, fusión fast-forward sin conflictos) |
| Suite del puente en la rama de revisión | **152 passed, 2 skipped** (pytest 2.79 s) |
| Interruptores globales de Apps Script | Apagados (registro del diagnóstico: lecturaActivada=false, escrituraActivada=false) |
| Propiedades estándar `SMARTVIAL_BRIDGE_URL/TOKEN` | Ausentes en producción (la app compartida aún no apunta a ningún puente) |

## 1. Promoción de fase C al servicio compartido (sin activar escrituras)

**Principio:** añadir los endpoints `/writes` no escribe nada por sí solo. El
puente solo responde a peticiones autenticadas; Apps Script no las hace
mientras `configuracionEscrituraPuenteSmartVial_()` devuelva `null`
(interruptor `SMARTVIAL_PG_WRITES_ENABLED` apagado) y las hojas no estén en
la lista de corte. Evidencia de diseño: `main.py` valida token + hoja +
payload antes de tocar la base; `repository.py` solo escribe `operational_rows`
al recibir operaciones.

Pasos:
1. **Esquema primero** (en la base compartida, antes del despliegue):
   ejecutar `bridge/sql/fase_c_writes.sql` (tablas `operational_rows`,
   `write_log` — vacías). Verificación: `information_schema.tables` +
   `COUNT(*) = 0` en ambas.
2. **Despliegue del código**: fusionar `revision-fase-c` → `main`
   (fast-forward) en GitHub y pulsar *Manual Deploy* en el servicio
   compartido (o esperar auto-deploy). Alternativa sin tocar `main`:
   desplegar el commit de revisión manualmente y revertir si algo falla.
3. **Verificación post-despliegue** (criterios de aceptación):
   - `GET /health` → 200, `version` 0.6.0.
   - `GET /openapi.json` (solo si `ENVIRONMENT != production`) o la lista de
     rutas incluye `/writes/{sheet_name}`.
   - `operational_rows` y `write_log` siguen en **0 filas** tras 24 h de
     tráfico real de la web app — demuestra que añadir los endpoints no
     activa escrituras por sí solo.
   - Las apps (producción y pruebas) siguen funcionando igual (no dependen
     de la fase C hasta activar interruptores).

**Rollback del paso 1:** el código anterior se recupera con
*Rollback Deploy* del despliegue previo (Render guarda cada deploy);
las tablas nuevas se dejan (inofensivas) o se eliminan con `DROP TABLE`.

## 2. Escritura dual con reconciliación (por hoja, una a la vez)

Para cada hoja piloto (empezando por `Vehiculos`):

| Elemento | Definición |
|---|---|
| **Activación de escritura** | `SMARTVIAL_PG_WRITES_ENABLED=true` + hoja en `SMARTVIAL_PUENTE_ESCRITURA_HOJAS` (solo esa hoja). Sheets sigue siendo la fuente de verdad: el flujo escribe en Sheets y luego sincroniza. |
| **Reconciliación** | Comparación diaria por hoja y empresa: `COUNT(*)` en Sheets vs `GET /summary/company/{id}` y `/reads` por empresa. Discrepancia → alerta y bloqueo de activación de lectura para esa hoja. |
| **Alertas** | (a) El resultado de cada sincronización queda en el historial de la app y en `SMARTVIAL_ULTIMA_SINCRONIZACION_`; (b) `write_log` permite detectar operaciones aplicadas que Sheets no conoce; (c) diferencias de conteo → alerta en el panel de superadministrador (pendiente de implementar: función de auditoría programada con activador diario). |
| **Pendientes (outbox)** | La outbox (`OutboxNeon`) retiene operaciones cuando el puente no responde; `drenarOutboxPuente_` las reintenta (máx. 5 intentos). Después de un incidente: ejecutar el drenado manualmente y reconciliar. Pendientes con error tras 5 intentos → revisión humana. |
| **Rollback por hoja** | Quitar la hoja de `SMARTVIAL_PUENTE_ESCRITURA_HOJAS` (o apagar el interruptor) → la escritura vuelve a ser solo Sheets; las operaciones ya aplicadas en Neon quedan en `operational_rows` con su historial en `write_log` (no se pierde nada). |
| **Criterio de éxito por hoja** | 7 días consecutivos de paridad por empresa (conteos iguales, 0 pendientes, 0 errores). |

## 3. Carga inicial de datos reales y activación de lectura (por hoja)

1. **Lote por hoja** con `importarSnapshotNeonPuente` (excluye siempre
   `Usuarios`): crea el lote, importa filas con `record_id` determinista,
   deja el lote en `validated` y **no** activa `active_migration`.
2. **Comparación por hoja y empresa** (obligatoria antes de activar):
   - Por empresa: `COUNT(*)` en Sheets vs conteos del lote
     (`GET /import/batches/{id}/rows` por hoja y el resumen del lote).
   - Resultado esperado: paridad 100 % por empresa; cualquier diferencia
     bloquea la activación.
3. **Activación de lectura**: solo cuando la paridad esté demostrada,
   añadir la hoja a `SMARTVIAL_PUENTE_LECTURA_ACTIVA`
   (`SQL: INSERT INTO active_migration ... singleton=true`) y vigilar 48 h.
4. **Rollback de lectura**: quitar la hoja de la lista de corte → las
   lecturas vuelven a Sheets al instante (el código del piloto ya probó
   este retorno).

## 4. Arranque en frío (Render Free) — decisión de coste

| Alternativa | Coste | Efecto medido |
|---|---|---|
| Free + outbox como red de seguridad | $0 | La escritura falla al primer intento (28.6 s) y la outbox la recupera al drenar; las lecturas fallan durante el arranque (error visible al usuario) — no aceptable para lecturas |
| Free + keep-alive (ping cada 10 min) | $0 + riesgo de contratos de uso | Mantendría caliente el servicio; **no mantiene caliente el cómputo de Neon Free** (también escala a cero) |
| **Starter ($7/mes) para el puente** | $7/mes | Instancia siempre activa; sin arranques en frío del puente. Requiere plan de Neon con cómputo siempre activo (scale to zero desactivado o plan pago) para latencias estables |

**Medición de referencia (piloto):** primera petición tras 16 min de reposo:
30–50 s (arranque en frío); peticiones calientes: 0.17–2.5 s. La medición
controlada (16 min de reposo + 3 peticiones cronometradas) está en
`medicion_frio_caliente.log`.

**Recomendación condicionada:** Starter para el puente + plan Neon con
cómputo siempre activo antes del corte de lecturas; mientras tanto, la
outbox cubre las escrituras y las lecturas de hojas no cortadas siguen en
Sheets.

## 5. Lo que permanece en Google (explícito)

- Documentos y binarios (Drive), Usuarios (login y seguridad), Empresas,
  PESV, Historial, Notificaciones y todas las hojas que no estén en la
  lista de corte. La migración completa exige por componente: transporte de
  archivos propio, esquema de usuarios, prueba y rollback independiente.

## 6. Qué NO se ha hecho (estado honesto)

- No se ha desplegado fase C al servicio compartido ni creado sus tablas
  en la base compartida.
- No se han activado interruptores globales ni publicado versiones nuevas
  de Apps Script (la v71 del entorno de pruebas ya estaba publicada para el
  piloto de ruta real).
- No se ha migrado ningún dato real.
