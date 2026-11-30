# Paquete de evidencias para el cliente — piloto Neon/Render SmartVial

> **Naturaleza de este documento:** recopila resultados de un PILOTO en
> entornos AISLADOS de pruebas. **No es producción** y no debe interpretarse
> como migración completada. Producción sigue operando íntegramente en
> Google Apps Script + Sheets + Drive (v33).

## 1. Qué es el piloto

- Un **puente de servicios** (FastAPI en Render) que traduce operaciones de
  SmartVial hacia una base **PostgreSQL (Neon)**, con esquema versionado
  (`legacy_sheet_rows`, `operational_rows`, `write_log`, `migration_batches`,
  `active_migration`), autenticación por token (comparación en tiempo
  constante) y TLS obligatorio (`verify-full`).
- Un **entorno de pruebas aislado**: proyecto Neon nuevo y vacío
  (`smartvial-piloto`), servicio Render independiente
  (`smartvial-neon-bridge-piloto`) con token propio, y el proyecto de
  Apps Script de pruebas (v71). **Nada de esto toca producción, la base
  compartida ni el servicio compartido.**

## 2. Resultados verificados (con evidencia)

| # | Resultado | Evidencia |
|---|---|---|
| 1 | El puente conecta a Neon con TLS | `GET /health` → `{"connected": true, "tls_enabled": true}`, PostgreSQL 18.7 |
| 2 | **Escritura idempotente** en Neon vía `/writes` | 200 `applied` revisión 1; repetir la misma operación → 200 `duplicate` (sin duplicar); `write_log` registra solo las aplicadas |
| 3 | **Lectura** unificada desde Neon | 200, 1 fila devuelta y 7/7 campos idénticos a lo escrito |
| 4 | **Error controlado**: hoja no permitida | 400 «Hoja no permitida para escritura.» |
| 5 | **Ruta real de la aplicación** (web app de pruebas v71): lectura de `Vehiculos` desde Neon por el camino normal (`obtenerVehiculos`) | success, empresa `TEST_PILOTO`, datos devueltos desde Neon |
| 6 | **Ruta real de escritura** (`guardarVehiculo`): hoja de Sheets + sincronización al puente | fila en `operational_rows` (`VEH_…`, revisión 1) y registro en `write_log` (verificado por SQL) |
| 7 | **Outbox: ninguna escritura perdida** | Una escritura real falló por arranque en frío (28.6 s); la app la encoló como pendiente; el drenado la aplicó (1 enviada/1 aplicada/0 errores) y el reenvío con el mismo id no duplicó |
| 8 | **Aislamiento total del piloto** | Base Neon nueva y vacía (verificada por metadatos antes de escribir), token propio no compartido, interruptores globales de Apps Script apagados al inicio y al final |
| 9 | **Limpieza de datos de prueba** | 0 filas en las 5 tablas tras la limpieza (verificado con COUNT exacto) |
| 10 | **Suite del puente** | 152 passed, 2 skipped (pytest) en la rama de revisión |
| 11 | **Estado de producción** | v33 intacta (verificado por API al cierre de cada etapa) |

## 3. Qué NO está hecho (límites explícitos)

1. **Producción no migrada**: sigue leyendo/escribiendo en Sheets y
   guardando documentos en Drive. El piloto demuestra la vía, no el corte.
2. **El puente compartido no tiene fase C** (la rama con `/writes` está
   probada y preparada; su promoción es una decisión separada con
   procedimiento documentado).
3. **Documentos/Drive**: Neon no almacena binarios; se necesita un servicio
   de objetos (el plan Free de Render no tiene disco persistente).
4. **Usuarios y login**: siguen en Sheets (esquema y seguridad propios
   pendientes de diseño en Neon).
5. **Arranque en frío del plan Free**: medido (30–50 s tras reposo); exige
   plan pago (Starter $7/mes para el puente + cómputo Neon activo) antes de
   cortar lecturas, o depender de la outbox para escrituras.
6. **Ruta real de escritura y outbox probadas solo en el entorno de
   pruebas**: la activación en producción exige interruptores y la
   promoción de fase C (pasos 1-2 del procedimiento gradual).
7. **Migración de datos reales**: la carga inicial (snapshot por hoja con
   comparación por empresa) está diseñada y tiene herramienta
   (`importarSnapshotNeonPuente`), pero no se ha ejecutado con datos reales.

## 4. Estado de cada entorno al cierre

| Entorno | Versión/rama | Estado |
|---|---|---|
| Apps Script producción | v33 | Intacto, sin dependencias nuevas |
| Apps Script pruebas | v71 (despliegue @68) | Piloto de ruta real publicado (config aislada, desarmada al cierre) |
| Puente compartido (Render) | v0.5.0, rama `main` | Sin cambios; sin fase C |
| Base Neon compartida | — | Sin escrituras de esta etapa |
| Puente piloto (Render) | v0.6.0, rama `fase-c-test` | `/writes` operativo |
| Base Neon piloto | Esquema fase B+C | Vacía (solo esquema) tras limpieza |
| Rama de revisión | `revision-fase-c` | Fusión lista, 152 tests passed |
| Interruptores globales | — | Apagados (verificado) |

## 5. Próximo paso recomendado

Promover fase C al servicio compartido siguiendo el
`PROCEDIMIENTO_DESPLIEGUE_GRADUAL.md` (esquema → despliegue → verificación
de 24 h sin escrituras → dual-write de una hoja → reconciliación 7 días →
activación de lectura). Cada hoja es independiente y tiene rollback propio.
