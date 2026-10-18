"""Puente HTTPS para importar el snapshot de Apps Script hacia Neon.

Contrato (JSON):
  POST /import/batches            -> crea o reanuda un lote (idempotente)
  POST /import/rows               -> inserta/actualiza filas (upsert idempotente)
  POST /import/batches/{id}/finalize -> valida conteos y sella el lote
  GET  /import/batches/{id}       -> consulta el estado del lote
  GET  /neon-check                -> verifica la conexión con PostgreSQL
  GET  /health                    -> sonda sin autenticación

Todas las rutas de importación requieren la cabecera `X-Bridge-Token`.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from uuid import UUID

import asyncio
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse

from .body_limit import LimiteCuerpoMiddleware
from .config import Settings, cargar_settings, construir_dsn, docs_habilitados
from .models import (
    BatchRequest,
    FinalizeRequest,
    RowsRequest,
    WritesRequest,
    validar_payload,
)
from .neon import comprobar_conexion_neon
from .repository import (
    BatchConflict,
    BatchNotFound,
    CountMismatch,
    NoActiveMigration,
    PostgresRepository,
)
from .security import get_settings, requerir_token
from .sheets import es_empresas, es_hoja_escritura, es_hoja_permitida, es_usuarios
from .summary import normalizar_clave

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("smartvial.bridge")

VERSION = "0.6.0"

# Tope de filas de muestra para la lectura de diagnóstico (metadatos).
_MAX_FILAS_DIAGNOSTICO = 100

# Límites de las rutas nuevas (Fase C).
_MAX_LECTURA_PLATAFORMA = 500
_MAX_OPERACIONES_ESCRITURA = 200


def _validar_operacion_escritura(operacion, empresa: str) -> str | None:
    """Devuelve el detalle del error o None si la operación es válida."""
    if operacion.op in ("insert", "update", "patch"):
        if not operacion.payload:
            return "El payload de la operación está vacío."
        if normalizar_clave("ID_EMPRESA") in {
            normalizar_clave(k) for k in operacion.payload.keys()
        }:
            valor = ""
            for clave, dato in operacion.payload.items():
                if normalizar_clave(clave) == normalizar_clave("ID_EMPRESA"):
                    valor = str(dato or "").strip().upper()
                    break
            if valor and valor != empresa:
                return "La fila no pertenece a la empresa indicada."
    return None

# Estado de la última comprobación de Neon (sin secretos). Se expone en /health
# como sonda de preparación; no contiene host, usuario ni credenciales.
_estado_neon: dict = {"checked": False, "connected": False, "tls_enabled": None}


def _sanitizar_error(exc: Exception) -> str:
    """Mensaje de error sin secretos (oculta la URL y la contraseña)."""
    mensaje = f"{type(exc).__name__}: {exc}"
    settings = cargar_settings()
    secretos = [settings.bridge_token]
    if settings.database_url:
        secretos.append(settings.database_url)
        try:
            from psycopg.conninfo import conninfo_to_dict

            password = conninfo_to_dict(settings.database_url).get("password")
            if password:
                secretos.append(password)
        except Exception:
            pass
    for secreto in secretos:
        if secreto:
            mensaje = mensaje.replace(secreto, "[oculto]")
    return mensaje


@asynccontextmanager
async def lifespan(app: FastAPI):
    # En producción se hace una comprobación de arranque (con reintentos) para
    # detectar fallos de conexión/TLS sin depender de una llamada autenticada.
    if cargar_settings().produccion:
        ultimo: Exception | None = None
        for intento in range(3):
            try:
                resultado = comprobar_conexion_neon(construir_dsn(cargar_settings()))
                _estado_neon.update(
                    {
                        "checked": True,
                        "connected": bool(resultado.get("connected")),
                        "tls_enabled": resultado.get("tls_enabled"),
                    }
                )
                break
            except Exception as exc:  # noqa: BLE001
                ultimo = exc
                if intento < 2:
                    await asyncio.sleep(2)
        else:
            _estado_neon.update(
                {"checked": True, "connected": False, "tls_enabled": None}
            )
            logger.error(
                "Comprobación de arranque de Neon falló: %s", _sanitizar_error(ultimo)
            )
    yield


_settings_arranque = cargar_settings()
_docs = "/docs" if docs_habilitados(_settings_arranque) else None

app = FastAPI(
    title="SmartVial Neon Bridge",
    version=VERSION,
    docs_url=_docs,
    redoc_url="/redoc" if _docs else None,
    openapi_url="/openapi.json" if _docs else None,
    lifespan=lifespan,
)

# Limita los bytes reales del cuerpo (incluye transferencia fragmentada), no
# solo la cabecera Content-Length. Se evalúa por petición para respetar la
# configuración vigente.
app.add_middleware(
    LimiteCuerpoMiddleware,
    max_bytes_getter=lambda: cargar_settings().max_body_bytes,
)


def get_repo() -> PostgresRepository:
    return PostgresRepository(construir_dsn(cargar_settings()))


@app.exception_handler(Exception)
async def error_interno(request, exc):  # pragma: no cover - defensivo
    logger.exception("Error no controlado en el puente.")
    return JSONResponse(
        status_code=500, content={"detail": "Error interno del servidor."}
    )


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "smartvial-neon-bridge",
        "version": VERSION,
        "database": dict(_estado_neon),
    }


@app.get("/neon-check", dependencies=[Depends(requerir_token)])
def neon_check():
    try:
        resultado = comprobar_conexion_neon(construir_dsn(cargar_settings()))
        _estado_neon.update(
            {
                "checked": True,
                "connected": bool(resultado.get("connected")),
                "tls_enabled": resultado.get("tls_enabled"),
            }
        )
        return resultado
    except HTTPException:
        raise
    except Exception as exc:
        _estado_neon.update(
            {"checked": True, "connected": False, "tls_enabled": None}
        )
        # El detalle se registra en el servidor y queda saneado; el cliente
        # recibe un mensaje genérico sin credenciales ni trazas internas.
        logger.error("neon-check falló: %s", _sanitizar_error(exc))
        raise HTTPException(
            status_code=503,
            detail="No se pudo verificar la conexión con PostgreSQL.",
        )


@app.post("/import/batches", dependencies=[Depends(requerir_token)])
def crear_lote(payload: BatchRequest, repo: PostgresRepository = Depends(get_repo)):
    try:
        return repo.crear_o_reanudar_lote(
            payload.batch_id, payload.spreadsheet_id, payload.notes
        )
    except BatchNotFound:
        raise HTTPException(status_code=404, detail="El lote no existe.")
    except BatchConflict:
        raise HTTPException(status_code=409, detail="El lote no admite esta operación.")
    except Exception:
        logger.exception("Fallo al registrar el lote.")
        raise HTTPException(status_code=503, detail="No se pudo registrar el lote.")


@app.get("/import/batches/{batch_id}", dependencies=[Depends(requerir_token)])
def consultar_lote(batch_id: UUID, repo: PostgresRepository = Depends(get_repo)):
    try:
        return repo.obtener_lote(batch_id)
    except BatchNotFound:
        raise HTTPException(status_code=404, detail="El lote no existe.")
    except Exception:
        logger.exception("Fallo al consultar el lote.")
        raise HTTPException(status_code=503, detail="No se pudo consultar el lote.")


@app.get(
    "/import/batches/{batch_id}/rows",
    dependencies=[Depends(requerir_token)],
)
def leer_filas_lote(
    batch_id: UUID,
    sheet_name: str | None = None,
    limite: int = 5,
    repo: PostgresRepository = Depends(get_repo),
):
    # Ruta de diagnóstico de solo lectura: lee un lote por `batch_id` explícito,
    # sin depender de `active_migration`. Solo devuelve conteos por hoja de la
    # lista autorizada y, si se pide, una muestra mínima sin payloads.
    if sheet_name is not None:
        if es_usuarios(sheet_name):
            raise HTTPException(
                status_code=400, detail="La hoja Usuarios no se consulta."
            )
        if not es_hoja_permitida(sheet_name):
            raise HTTPException(status_code=400, detail="Hoja no permitida.")
    if limite < 1 or limite > _MAX_FILAS_DIAGNOSTICO:
        raise HTTPException(status_code=422, detail="Límite fuera de rango.")

    try:
        return repo.resumen_filas_lote(batch_id, sheet_name, limite)
    except BatchNotFound:
        raise HTTPException(status_code=404, detail="El lote no existe.")
    except Exception:
        logger.exception("Fallo al leer las filas del lote.")
        raise HTTPException(status_code=503, detail="No se pudieron leer las filas.")


@app.get("/reads/{sheet_name}", dependencies=[Depends(requerir_token)])
def leer_filas_empresa(
    sheet_name: str,
    company_id: str | None = None,
    batch_id: UUID | None = None,
    scope: str | None = None,
    limit: int = 100,
    offset: int = 0,
    repo: PostgresRepository = Depends(get_repo),
):
    # Lectura operativa autenticada. Usa el lote activo (`active_migration`);
    # `batch_id` permite pruebas de solo lectura sin activarlo. Mantiene el
    # filtro por empresa, el orden por fila y las hojas autorizadas.
    #
    # `scope=platform` habilita la lectura paginada multiempresa para los
    # paneles administrativos; la autorización por rol se valida en Apps
    # Script antes de llamar. Sin `scope`, esta ruta NUNCA devuelve datos de
    # otras empresas.
    if (
        es_usuarios(sheet_name)
        or es_empresas(sheet_name)
        or not es_hoja_permitida(sheet_name)
    ):
        raise HTTPException(status_code=400, detail="Hoja no permitida.")

    if scope == "platform":
        if limit < 1 or limit > _MAX_LECTURA_PLATAFORMA:
            raise HTTPException(status_code=422, detail="limit fuera de rango.")
        if offset < 0:
            raise HTTPException(status_code=422, detail="offset fuera de rango.")
        try:
            return repo.leer_filas_plataforma(sheet_name, batch_id, limit, offset)
        except BatchNotFound:
            raise HTTPException(status_code=404, detail="El lote no existe.")
        except NoActiveMigration:
            raise HTTPException(
                status_code=409, detail="No hay un lote activo para lectura."
            )
        except Exception:
            logger.exception("Fallo al leer filas de plataforma.")
            raise HTTPException(
                status_code=503, detail="No se pudieron leer las filas."
            )

    if scope is not None and scope != "platform":
        raise HTTPException(status_code=422, detail="scope no válido.")

    empresa = str(company_id or "").strip().upper()
    if not empresa:
        raise HTTPException(status_code=422, detail="company_id es obligatorio.")

    try:
        return repo.leer_filas_empresa(sheet_name, empresa, batch_id)
    except BatchNotFound:
        raise HTTPException(status_code=404, detail="El lote no existe.")
    except NoActiveMigration:
        raise HTTPException(
            status_code=409,
            detail="No hay un lote activo para lectura.",
        )
    except Exception:
        logger.exception("Fallo al leer filas operativas.")
        raise HTTPException(status_code=503, detail="No se pudieron leer las filas.")


@app.get("/summary/company/{company_id}", dependencies=[Depends(requerir_token)])
def resumen_empresa(
    company_id: str,
    batch_id: UUID | None = None,
    repo: PostgresRepository = Depends(get_repo),
):
    # Indicadores mínimos del dashboard para una empresa. Lee únicamente el
    # snapshot y lo declara como tal (`snapshot: true`,
    # `escrituras_reflejadas: false`): no asume que las escrituras de Sheets
    # ya estén en Neon.
    empresa = str(company_id or "").strip().upper()
    if not empresa:
        raise HTTPException(status_code=422, detail="company_id es obligatorio.")

    try:
        return repo.resumen_empresa(empresa, batch_id)
    except BatchNotFound:
        raise HTTPException(status_code=404, detail="El lote no existe.")
    except NoActiveMigration:
        raise HTTPException(
            status_code=409, detail="No hay un lote activo para lectura."
        )
    except Exception:
        logger.exception("Fallo al calcular el resumen de la empresa.")
        raise HTTPException(
            status_code=503, detail="No se pudo calcular el resumen."
        )


@app.post("/writes/{sheet_name}", dependencies=[Depends(requerir_token)])
def escribir_operaciones(
    sheet_name: str,
    payload: WritesRequest,
    repo: PostgresRepository = Depends(get_repo),
    settings: Settings = Depends(get_settings),
):
    # Escrituras idempotentes sobre `operational_rows` (tablas aditivas).
    # No usa el snapshot ni `active_migration`; no activa doble escritura:
    # Apps Script decide cuándo llamar a esta ruta.
    if (
        es_usuarios(sheet_name)
        or es_empresas(sheet_name)
        or not es_hoja_escritura(sheet_name)
    ):
        raise HTTPException(
            status_code=400, detail="Hoja no permitida para escritura."
        )

    empresa = str(payload.company_id or "").strip().upper()
    if not empresa:
        raise HTTPException(status_code=422, detail="company_id es obligatorio.")

    if len(payload.operations) > _MAX_OPERACIONES_ESCRITURA:
        raise HTTPException(
            status_code=413, detail="Demasiadas operaciones en la solicitud."
        )

    validas = []
    invalidas = []
    for operacion in payload.operations:
        detalle = _validar_operacion_escritura(operacion, empresa)
        if not detalle and operacion.op in ("insert", "update", "patch"):
            detalle = validar_payload(operacion.payload, settings)
        if detalle:
            invalidas.append(
                {
                    "operation_id": str(operacion.operation_id),
                    "status": "invalid",
                    "detail": detalle,
                }
            )
        else:
            validas.append(operacion.model_dump(mode="json"))

    try:
        resultado = (
            repo.aplicar_escrituras(sheet_name, empresa, validas)
            if validas
            else {"sheet_name": sheet_name, "company_id": empresa, "applied": 0, "results": []}
        )
    except Exception:
        logger.exception("Fallo al aplicar escrituras.")
        raise HTTPException(
            status_code=503, detail="No se pudieron aplicar las escrituras."
        )

    por_id = {r["operation_id"]: r for r in resultado.get("results", [])}
    for invalida in invalidas:
        por_id[invalida["operation_id"]] = invalida
    resultado["results"] = [
        por_id[str(op.operation_id)] for op in payload.operations
    ]
    return resultado


@app.post("/import/rows", dependencies=[Depends(requerir_token)])
def insertar_filas(
    payload: RowsRequest,
    repo: PostgresRepository = Depends(get_repo),
    settings: Settings = Depends(get_settings),
):
    if es_usuarios(payload.sheet_name):
        raise HTTPException(status_code=400, detail="La hoja Usuarios no se importa.")
    if not es_hoja_permitida(payload.sheet_name):
        raise HTTPException(status_code=400, detail="Hoja no permitida.")

    if len(payload.rows) > settings.max_rows_per_request:
        raise HTTPException(status_code=413, detail="Demasiadas filas en la solicitud.")

    numeros = [fila.source_row_number for fila in payload.rows]
    if len(numeros) != len(set(numeros)):
        raise HTTPException(
            status_code=422,
            detail="La solicitud contiene números de fila duplicados.",
        )

    for fila in payload.rows:
        if fila.source_row_number > settings.max_row_number:
            raise HTTPException(
                status_code=422, detail="Número de fila fuera de rango."
            )
        error = validar_payload(fila.payload, settings)
        if error:
            raise HTTPException(status_code=422, detail=error)

    filas = [fila.model_dump() for fila in payload.rows]
    try:
        escritas = repo.insertar_filas(payload.batch_id, payload.sheet_name, filas)
    except BatchNotFound:
        raise HTTPException(status_code=404, detail="El lote no existe.")
    except BatchConflict:
        raise HTTPException(status_code=409, detail="El lote no admite escrituras.")
    except Exception:
        logger.exception("Fallo al insertar filas.")
        raise HTTPException(status_code=503, detail="No se pudieron escribir las filas.")

    return {
        "batch_id": str(payload.batch_id),
        "sheet_name": payload.sheet_name,
        "rows_written": escritas,
    }


@app.post(
    "/import/batches/{batch_id}/finalize",
    dependencies=[Depends(requerir_token)],
)
def finalizar_lote(
    batch_id: UUID,
    payload: FinalizeRequest,
    repo: PostgresRepository = Depends(get_repo),
):
    for hoja in payload.expected_row_counts:
        if es_usuarios(hoja):
            raise HTTPException(
                status_code=400, detail="La hoja Usuarios no se importa."
            )
        if not es_hoja_permitida(hoja):
            raise HTTPException(
                status_code=400, detail="Hoja no permitida en los conteos."
            )

    try:
        return repo.finalizar_lote(
            batch_id,
            payload.expected_row_counts,
            payload.client_checksum,
        )
    except BatchNotFound:
        raise HTTPException(status_code=404, detail="El lote no existe.")
    except BatchConflict:
        raise HTTPException(status_code=409, detail="El lote no admite finalización.")
    except CountMismatch as exc:
        # Mensaje controlado (solo nombres de hoja de la lista blanca/conteos).
        raise HTTPException(
            status_code=409,
            detail=str(exc) or "Los conteos del lote no coinciden.",
        )
    except Exception:
        logger.exception("Fallo al finalizar el lote.")
        raise HTTPException(status_code=503, detail="No se pudo finalizar el lote.")
