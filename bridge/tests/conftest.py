"""Pruebas del puente. No requieren credenciales reales ni escriben en Neon.

Se reemplaza la dependencia `get_repo` por un repositorio en memoria que imita
la semántica de idempotencia del UPSERT y la validación de conteos.
"""

from __future__ import annotations

import hashlib
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.main import app, get_repo  # noqa: E402
from src.repository import (  # noqa: E402
    BatchConflict,
    BatchNotFound,
    CountMismatch,
    NoActiveMigration,
)
from src.sheets import HOJAS_PERMITIDAS  # noqa: E402

TOKEN = "token-de-prueba"


class FakeRepository:
    """Repositorio en memoria con la misma interfaz que PostgresRepository."""

    def __init__(self) -> None:
        self.batches: dict[str, dict] = {}
        self.rows: dict[tuple[str, str, int], dict] = {}
        self.active_batch: str | None = None

    def crear_o_reanudar_lote(self, batch_id, spreadsheet_id, notes):
        bid = str(batch_id)
        existente = self.batches.get(bid)
        if existente is not None:
            if existente["spreadsheet_id"] != spreadsheet_id:
                raise BatchConflict("otro spreadsheet")
            if existente["status"] not in ("running", "failed"):
                raise BatchConflict("no admite reanudación")
            existente["status"] = "running"
            return {"batch_id": bid, "status": "running", "created": False}
        self.batches[bid] = {
            "spreadsheet_id": spreadsheet_id,
            "status": "running",
            "notes": notes,
        }
        return {"batch_id": bid, "status": "running", "created": True}

    def obtener_lote(self, batch_id):
        bid = str(batch_id)
        if bid not in self.batches:
            raise BatchNotFound("no existe")
        return {"batch_id": bid, **self.batches[bid]}

    def resumen_filas_lote(self, batch_id, sheet_name, limite):
        bid = str(batch_id)
        if bid not in self.batches:
            raise BatchNotFound("no existe")
        conteos: dict[str, int] = {}
        for (b, s, _rn) in self.rows:
            if b == bid and s in HOJAS_PERMITIDAS:
                conteos[s] = conteos.get(s, 0) + 1
        resultado = {
            "batch_id": bid,
            "status": self.batches[bid]["status"],
            "hojas": conteos,
        }
        if sheet_name is not None:
            filas = [
                {
                    "source_row_number": int(rn),
                    "claves": len(fila["payload"]),
                    "tiene_record_id": bool(fila.get("record_id")),
                    "tiene_company_id": bool(fila.get("company_id")),
                }
                for (b, s, rn), fila in self.rows.items()
                if b == bid and s == sheet_name
            ]
            filas.sort(key=lambda x: x["source_row_number"])
            resultado["sheet_name"] = sheet_name
            resultado["filas"] = filas[: int(limite)]
        return resultado

    def leer_filas_empresa(self, sheet_name, company_id, batch_id=None):
        from src.unified import vista_unificada

        bid = self._bid(batch_id)
        empresa = str(company_id).upper()
        filas = vista_unificada(
            self._snapshot_filas(bid, sheet_name, empresa),
            self._operativas_filas(sheet_name, empresa),
            empresa,
        )
        return {
            "batch_id": bid,
            "sheet_name": sheet_name,
            "company_id": empresa,
            "vista": "unificada",
            "rows": filas,
        }

    def _verificar_activo(self, bid, para="escrituras"):
        if bid not in self.batches:
            raise BatchNotFound("no existe")
        if self.batches[bid]["status"] not in ("running", "failed"):
            raise BatchConflict("no admite " + para)

    # --- Fase C: resumen, plataforma y escrituras ---

    def _bid(self, batch_id):
        bid = str(batch_id) if batch_id is not None else self.active_batch
        if bid is None:
            raise NoActiveMigration("No hay un lote activo.")
        if bid not in self.batches:
            raise BatchNotFound("no existe")
        return bid

    def _snapshot_filas(self, bid, sheet_name, empresa=None):
        filas = []
        for (b, s, rn), fila in self.rows.items():
            if b != bid or s != sheet_name:
                continue
            emp = str(fila.get("company_id") or "").upper()
            if empresa and emp != empresa:
                continue
            filas.append(
                {
                    "company_id": emp,
                    "source_row_number": int(rn),
                    "record_id": fila.get("record_id"),
                    "payload": fila.get("payload") or {},
                }
            )
        return filas

    def _operativas_filas(self, sheet_name, empresa=None):
        filas = []
        for (s, emp, row_id), fila in getattr(self, "operational", {}).items():
            if s != sheet_name:
                continue
            if empresa and emp != empresa:
                continue
            filas.append(
                {
                    "company_id": emp,
                    "row_id": row_id,
                    "payload": fila.get("payload") or {},
                    "revision": fila.get("revision", 1),
                    "deleted_at": fila.get("deleted_at"),
                }
            )
        return filas

    def resumen_empresa(self, company_id, batch_id=None):
        from src.summary import hoy_utc, resumir_empresa
        from src.unified import vista_unificada

        bid = self._bid(batch_id)
        empresa = str(company_id).upper()
        hojas = ("Vehiculos", "Conductores", "Inspecciones", "Mantenimientos",
                 "Siniestros", "Actividades", "PESV")
        por_hoja = {h: [] for h in hojas}
        for hoja in hojas:
            vista = vista_unificada(
                self._snapshot_filas(bid, hoja, empresa),
                self._operativas_filas(hoja, empresa),
                empresa,
            )
            por_hoja[hoja] = [fila["payload"] for fila in vista]
        agregados = resumir_empresa(por_hoja, hoy_utc())
        return {
            "batch_id": bid,
            "company_id": empresa,
            "vista": "unificada",
            "escrituras_reflejadas": True,
            "batch_status": self.batches[bid]["status"],
            "imported_at_max": None,
            "fecha_corte": hoy_utc().isoformat(),
            **agregados,
        }

    def leer_filas_plataforma(self, sheet_name, batch_id=None, limite=100, offset=0):
        from src.unified import paginar, vista_unificada

        bid = self._bid(batch_id)
        filas = vista_unificada(
            self._snapshot_filas(bid, sheet_name),
            self._operativas_filas(sheet_name),
        )
        filas.sort(
            key=lambda f: (
                f["company_id"],
                0 if f["origin"] == "snapshot" else 1,
                int(f["source_row_number"] or 0),
                str(f["row_id"] or ""),
            )
        )
        pagina = paginar(filas, offset, limite)
        return {
            "batch_id": bid,
            "sheet_name": sheet_name,
            "scope": "platform",
            "vista": "unificada",
            "limit": int(limite),
            "offset": int(offset),
            **pagina,
        }

    def aplicar_escrituras(self, sheet_name, company_id, operaciones):
        empresa = str(company_id).upper()
        if not hasattr(self, "operational"):
            self.operational = {}
            self.write_log = {}
        resultados = []
        aplicadas = 0
        for operacion in operaciones:
            operation_id = str(operacion["operation_id"])
            row_id = str(operacion["row_id"])
            op = str(operacion["op"])
            clave = (sheet_name, empresa, row_id)
            actual = self.operational.get(clave)

            if operation_id in self.write_log:
                previa = self.write_log[operation_id]
                resultados.append({
                    "operation_id": operation_id,
                    "status": "duplicate",
                    "revision": previa["revision"],
                })
                continue

            def registrar(status, revision, detalle=""):
                # Solo las aplicadas entran al log (conflictos reintentables).
                if status == "applied":
                    self.write_log[operation_id] = {"revision": revision, "status": status}
                resultado = {
                    "operation_id": operation_id,
                    "status": status,
                    "revision": revision,
                }
                if detalle:
                    resultado["detail"] = detalle
                resultados.append(resultado)

            if op == "insert":
                if actual is not None and actual.get("deleted_at") is None:
                    registrar("conflict", int(actual["revision"]), "La fila ya existe.")
                    continue
                revision = (int(actual["revision"]) + 1) if actual else 1
                self.operational[clave] = {
                    "payload": operacion.get("payload") or {},
                    "revision": revision,
                    "deleted_at": None,
                }
                registrar("applied", revision)
                aplicadas += 1
                continue

            en_snapshot = False
            if actual is None or actual.get("deleted_at") is not None:
                # Registro histórico del snapshot editado por primera vez.
                try:
                    bid = self._bid(None)
                except (NoActiveMigration, BatchNotFound):
                    bid = None
                coincidencias = 0
                if bid is not None:
                    coincidencias = sum(
                        1
                        for (b, s, _rn), f in self.rows.items()
                        if b == bid
                        and s == sheet_name
                        and str(f.get("company_id") or "").upper() == empresa
                        and str(f.get("record_id") or "") == row_id
                    )
                if coincidencias > 1:
                    registrar(
                        "conflict",
                        0,
                        "Identificador ambiguo en el snapshot (duplicado): solo lectura.",
                    )
                    continue
                en_snapshot = coincidencias == 1
                if not en_snapshot:
                    registrar("conflict", 0, "La fila no existe.")
                    continue

            revision_actual = 1 if actual is None else int(actual["revision"])
            esperada = operacion.get("expected_revision")
            if esperada is not None and int(esperada) != revision_actual:
                registrar(
                    "conflict",
                    revision_actual,
                    f"revision {revision_actual} != {int(esperada)}",
                )
                continue

            if op == "patch" and esperada is None:
                registrar("invalid", 0, "patch requiere expected_revision.")
                continue

            revision = revision_actual + 1

            payload_nuevo = operacion.get("payload") or {}
            if op == "patch":
                base = {}
                if actual is not None:
                    base = dict(actual.get("payload") or {})
                else:
                    bid = self._bid(None)
                    for (b, s, _rn), f in self.rows.items():
                        if (
                            b == bid
                            and s == sheet_name
                            and str(f.get("company_id") or "").upper() == empresa
                            and str(f.get("record_id") or "") == row_id
                        ):
                            base = dict(f.get("payload") or {})
                            break
                fusionado = dict(base)
                fusionado.update(payload_nuevo)
                payload_nuevo = fusionado

            if actual is None:
                actual = {
                    "payload": payload_nuevo,
                    "revision": revision,
                    "deleted_at": None if op in ("update", "patch") else "soft",
                }
                if op == "delete":
                    actual["payload"] = {}
                self.operational[clave] = actual
            elif op in ("update", "patch"):
                actual["payload"] = payload_nuevo
                actual["revision"] = revision
            else:
                actual["deleted_at"] = "soft"
                actual["revision"] = revision
            registrar("applied", revision)
            aplicadas += 1

        return {
            "sheet_name": sheet_name,
            "company_id": empresa,
            "applied": aplicadas,
            "results": resultados,
        }

    def insertar_filas(self, batch_id, sheet_name, filas):
        bid = str(batch_id)
        self._verificar_activo(bid)
        vistas: dict[int, dict] = {}
        for fila in filas:
            vistas[int(fila["source_row_number"])] = fila
        for numero, fila in vistas.items():
            self.rows[(bid, sheet_name, numero)] = fila
        return len(vistas)

    def finalizar_lote(self, batch_id, expected_row_counts, client_checksum):
        bid = str(batch_id)
        self._verificar_activo(bid, "finalización")
        reales: dict[str, int] = {}
        hashes: dict[str, str] = {}
        for (b, s, _rn), fila in self.rows.items():
            if b != bid:
                continue
            reales[s] = reales.get(s, 0) + 1
            hashes.setdefault(s, "")
            hashes[s] += str(fila["payload"])

        for hoja in reales:
            if hoja not in HOJAS_PERMITIDAS:
                raise CountMismatch("hoja no permitida")

        esperados = {str(k): int(v) for k, v in expected_row_counts.items()}
        faltantes = sorted(set(HOJAS_PERMITIDAS) - set(esperados))
        if faltantes:
            raise CountMismatch("faltan hojas: " + ",".join(faltantes))
        extra = sorted(set(esperados) - set(HOJAS_PERMITIDAS))
        if extra:
            raise CountMismatch("hojas no permitidas: " + ",".join(extra))

        for hoja in set(reales) | set(esperados):
            if reales.get(hoja, 0) != esperados.get(hoja, 0):
                raise CountMismatch("conteo " + hoja)

        huesos = {
            hoja: hashlib.md5(hashes[hoja].encode("utf-8")).hexdigest()
            for hoja in hashes
        }
        material = "|".join(f"{k}:{huesos[k]}" for k in sorted(huesos))
        checksum = hashlib.sha256(material.encode("utf-8")).hexdigest()

        self.batches[bid]["status"] = "validated"
        self.batches[bid]["checksum"] = checksum
        self.batches[bid]["row_counts"] = esperados
        return {
            "batch_id": bid,
            "status": "validated",
            "row_counts": esperados,
            "checksum": checksum,
            "client_checksum": client_checksum,
        }


@pytest.fixture(autouse=True)
def entorno(monkeypatch):
    monkeypatch.setenv("BRIDGE_TOKEN", TOKEN)
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("MAX_BODY_BYTES", "65536")
    monkeypatch.setenv("MAX_ROWS_PER_REQUEST", "3")
    monkeypatch.setenv("MAX_PAYLOAD_KEYS", "4")
    monkeypatch.setenv("MAX_VALUE_LENGTH", "16")
    monkeypatch.setenv("MAX_ROW_NUMBER", "1000")


@pytest.fixture
def repo():
    return FakeRepository()


@pytest.fixture
def client(repo):
    app.dependency_overrides[get_repo] = lambda: repo
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def auth_headers():
    return {"X-Bridge-Token": TOKEN}
