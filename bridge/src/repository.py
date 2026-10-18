"""Acceso a datos con consultas parametrizadas y transacciones.

Todas las sentencias usan un SQL fijo con parámetros; nunca se interpola
SQL dinámico con nombres de tabla o columna provenientes del cliente.
No se realizan operaciones destructivas (DROP/DELETE/TRUNCATE) y nunca se
modifica la tabla `active_migration` (más allá del singleton preexistente).
"""

from __future__ import annotations

import hashlib
from typing import Any, Iterable

import psycopg
from psycopg.types.json import Jsonb

from .sheets import HOJAS_PERMITIDAS
from .summary import hoy_utc, resumir_empresa
from .unified import paginar, vista_unificada

_HOJAS_PERMITIDAS_SET = frozenset(HOJAS_PERMITIDAS)


class BatchNotFound(Exception):
    """El lote solicitado no existe."""


class BatchConflict(Exception):
    """El lote existe pero no admite la operación solicitada."""


class CountMismatch(Exception):
    """Los conteos persistidos no coinciden con los esperados."""


class NoActiveMigration(Exception):
    """No hay un lote activo para las lecturas operativas."""


def calcular_checksum_global(hashes_por_hoja: dict[str, str]) -> str:
    """SHA-256 estable sobre las huellas por hoja, ordenadas por nombre."""
    material = "|".join(
        f"{nombre}:{hashes_por_hoja[nombre]}" for nombre in sorted(hashes_por_hoja)
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class PostgresRepository:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def _conectar(self) -> psycopg.Connection:
        return psycopg.connect(self._dsn)

    def crear_o_reanudar_lote(
        self, batch_id, spreadsheet_id: str, notes: str | None
    ) -> dict[str, Any]:
        bid = str(batch_id)
        with self._conectar() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO migration_batches "
                    "(id, source_spreadsheet_id, status, notes) "
                    "VALUES (%s, %s, 'running', %s) "
                    "ON CONFLICT (id) DO NOTHING",
                    (bid, spreadsheet_id, notes),
                )
                creado = cur.rowcount == 1
                cur.execute(
                    "SELECT status, source_spreadsheet_id "
                    "FROM migration_batches WHERE id = %s",
                    (bid,),
                )
                fila = cur.fetchone()
                if fila is None:
                    raise BatchNotFound("El lote no existe.")
                estado, ssid = fila[0], fila[1]
                if str(ssid) != str(spreadsheet_id):
                    raise BatchConflict("El lote pertenece a otro spreadsheet.")
                if estado not in ("running", "failed"):
                    raise BatchConflict("El lote no admite reanudación.")
                if estado == "failed":
                    cur.execute(
                        "UPDATE migration_batches SET status = 'running', "
                        "notes = COALESCE(%s, notes) WHERE id = %s",
                        (notes, bid),
                    )
            conn.commit()
        return {"batch_id": bid, "status": "running", "created": creado}

    def obtener_lote(self, batch_id) -> dict[str, Any]:
        bid = str(batch_id)
        with self._conectar() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, source_spreadsheet_id, status, row_counts, checksum "
                    "FROM migration_batches WHERE id = %s",
                    (bid,),
                )
                fila = cur.fetchone()
        if fila is None:
            raise BatchNotFound("El lote no existe.")
        return {
            "batch_id": str(fila[0]),
            "spreadsheet_id": fila[1],
            "status": fila[2],
            "row_counts": fila[3],
            "checksum": fila[4],
        }

    def _estado_lote(self, cur, bid: str) -> str:
        cur.execute("SELECT status FROM migration_batches WHERE id = %s", (bid,))
        fila = cur.fetchone()
        if fila is None:
            raise BatchNotFound("El lote no existe.")
        return fila[0]

    def resumen_filas_lote(
        self, batch_id, sheet_name: str | None, limite: int
    ) -> dict[str, Any]:
        """Lectura de diagnóstico de un lote (solo metadatos, sin payloads).

        No depende de `active_migration`: usa el `batch_id` explícito. Solo
        devuelve los conteos por hoja de la lista blanca y, si se pide una
        hoja concreta, una muestra mínima (número de fila y presencia de
        identificadores/claves), nunca los valores del payload.
        """
        bid = str(batch_id)
        with self._conectar() as conn:
            with conn.cursor() as cur:
                estado = self._estado_lote(cur, bid)
                cur.execute(
                    "SELECT sheet_name, count(*) FROM legacy_sheet_rows "
                    "WHERE batch_id = %s GROUP BY sheet_name",
                    (bid,),
                )
                conteos = {
                    str(nombre): int(total)
                    for nombre, total in cur.fetchall()
                    if str(nombre) in _HOJAS_PERMITIDAS_SET
                }
                resultado: dict[str, Any] = {
                    "batch_id": bid,
                    "status": estado,
                    "hojas": conteos,
                }
                if sheet_name is not None:
                    cur.execute(
                        "SELECT source_row_number, record_id, company_id, payload "
                        "FROM legacy_sheet_rows "
                        "WHERE batch_id = %s AND sheet_name = %s "
                        "ORDER BY source_row_number LIMIT %s",
                        (bid, sheet_name, int(limite)),
                    )
                    filas = [
                        {
                            "source_row_number": int(numero),
                            "claves": len(payload) if isinstance(payload, dict) else 0,
                            "tiene_record_id": bool(registro),
                            "tiene_company_id": bool(empresa),
                        }
                        for numero, registro, empresa, payload in cur.fetchall()
                    ]
                    resultado["sheet_name"] = sheet_name
                    resultado["filas"] = filas
                return resultado

    def _filas_snapshot(
        self, cur, bid: str, sheet_name: str, company_id: str | None = None
    ) -> list[dict[str, Any]]:
        consulta = (
            "SELECT company_id, source_row_number, record_id, payload "
            "FROM legacy_sheet_rows WHERE batch_id = %s AND sheet_name = %s"
        )
        parametros: list[Any] = [bid, sheet_name]
        if company_id:
            consulta += " AND company_id = %s"
            parametros.append(company_id)
        consulta += " ORDER BY company_id, source_row_number"
        cur.execute(consulta, parametros)
        return [
            {
                "company_id": str(empresa or ""),
                "source_row_number": int(numero),
                "record_id": registro,
                "payload": payload if isinstance(payload, dict) else {},
            }
            for empresa, numero, registro, payload in cur.fetchall()
        ]

    def _filas_operativas(
        self, cur, sheet_name: str, company_id: str | None = None
    ) -> list[dict[str, Any]]:
        consulta = (
            "SELECT company_id, row_id, payload, revision, deleted_at "
            "FROM operational_rows WHERE sheet_name = %s"
        )
        parametros: list[Any] = [sheet_name]
        if company_id:
            consulta += " AND company_id = %s"
            parametros.append(company_id)
        cur.execute(consulta, parametros)
        return [
            {
                "company_id": str(empresa or ""),
                "row_id": str(registro or ""),
                "payload": payload if isinstance(payload, dict) else {},
                "revision": int(revision or 1),
                "deleted_at": borrado,
            }
            for empresa, registro, payload, revision, borrado in cur.fetchall()
        ]

    def leer_filas_empresa(
        self, sheet_name: str, company_id: str, batch_id=None
    ) -> dict[str, Any]:
        """Lectura operativa unificada de una hoja/empresa.

        Combina el snapshot y las escrituras (`operational_rows`) con la
        precedencia definida en `src/unified.py`. Solo lectura. Si no hay lote
        activo, lanza `NoActiveMigration` (no se ocultan fallos como vacío).
        """
        empresa = str(company_id).strip().upper()
        with self._conectar() as conn:
            with conn.cursor() as cur:
                bid = self._resolver_lote(cur, batch_id)
                snapshot = self._filas_snapshot(cur, bid, sheet_name, empresa)
                operativas = self._filas_operativas(cur, sheet_name, empresa)
        return {
            "batch_id": bid,
            "sheet_name": sheet_name,
            "company_id": empresa,
            "vista": "unificada",
            "rows": vista_unificada(snapshot, operativas, empresa),
        }

    def _resolver_lote(self, cur, batch_id) -> str:
        if batch_id is None:
            cur.execute("SELECT batch_id FROM active_migration WHERE singleton = TRUE")
            fila = cur.fetchone()
            if not fila or fila[0] is None:
                raise NoActiveMigration("No hay un lote activo.")
            return str(fila[0])
        bid = str(batch_id)
        self._estado_lote(cur, bid)
        return bid

    def resumen_empresa(self, company_id: str, batch_id=None) -> dict[str, Any]:
        """Indicadores mínimos del dashboard para una empresa del snapshot."""
        empresa = str(company_id).strip().upper()
        hojas = ("Vehiculos", "Conductores", "Inspecciones", "Mantenimientos",
                 "Siniestros", "Actividades", "PESV")
        with self._conectar() as conn:
            with conn.cursor() as cur:
                bid = self._resolver_lote(cur, batch_id)
                estado = self._estado_lote(cur, bid)
                por_hoja: dict[str, list[dict[str, Any]]] = {h: [] for h in hojas}
                for hoja in hojas:
                    snapshot = self._filas_snapshot(cur, bid, hoja, empresa)
                    operativas = self._filas_operativas(cur, hoja, empresa)
                    for fila in vista_unificada(snapshot, operativas, empresa):
                        por_hoja[hoja].append(fila["payload"])
                cur.execute(
                    "SELECT max(imported_at) FROM legacy_sheet_rows "
                    "WHERE batch_id = %s AND company_id = %s",
                    (bid, empresa),
                )
                fila = cur.fetchone()
                importado = fila[0].isoformat() if fila and fila[0] else None

        agregados = resumir_empresa(por_hoja, hoy_utc())
        return {
            "batch_id": bid,
            "company_id": empresa,
            "vista": "unificada",
            "escrituras_reflejadas": True,
            "batch_status": estado,
            "imported_at_max": importado,
            "fecha_corte": hoy_utc().isoformat(),
            **agregados,
        }

    def leer_filas_plataforma(
        self, sheet_name: str, batch_id=None, limite: int = 100, offset: int = 0
    ) -> dict[str, Any]:
        """Lectura paginada multiempresa sobre la vista unificada."""
        with self._conectar() as conn:
            with conn.cursor() as cur:
                bid = self._resolver_lote(cur, batch_id)
                snapshot = self._filas_snapshot(cur, bid, sheet_name)
                operativas = self._filas_operativas(cur, sheet_name)
        filas = vista_unificada(snapshot, operativas)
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

    def aplicar_escrituras(
        self, sheet_name: str, company_id: str, operaciones: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Aplica un lote de operaciones idempotentes sobre `operational_rows`.

        Requiere las tablas aditivas `operational_rows` y `write_log`
        (ver `sql/fase_c_writes.sql`). No toca el snapshot ni `active_migration`.
        """
        empresa = str(company_id).strip().upper()
        resultados: list[dict[str, Any]] = []
        aplicadas = 0

        with self._conectar() as conn:
            with conn.cursor() as cur:
                for operacion in operaciones:
                    operation_id = str(operacion["operation_id"])
                    row_id = str(operacion["row_id"])
                    op = str(operacion["op"])
                    revision_esperada = operacion.get("expected_revision")
                    payload = operacion.get("payload") or {}

                    cur.execute(
                        "SELECT revision, status FROM write_log WHERE operation_id = %s",
                        (operation_id,),
                    )
                    previa = cur.fetchone()
                    if previa is not None:
                        resultados.append({
                            "operation_id": operation_id,
                            "status": "duplicate",
                            "revision": int(previa[0]),
                        })
                        continue

                    cur.execute(
                        "SELECT revision, deleted_at, payload FROM operational_rows "
                        "WHERE sheet_name = %s AND company_id = %s AND row_id = %s",
                        (sheet_name, empresa, row_id),
                    )
                    actual = cur.fetchone()

                    def registrar(status: str, revision: int, detalle: str = "") -> None:
                        # Solo las operaciones aplicadas entran al log: así un
                        # conflicto o validación fallida no queda "quemado" y el
                        # reintento con el mismo operation_id sigue siendo posible.
                        if status == "applied":
                            cur.execute(
                                "INSERT INTO write_log (operation_id, sheet_name, company_id, "
                                "row_id, op, revision, status) "
                                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                                (operation_id, sheet_name, empresa, row_id, op, revision, status),
                            )
                        resultado = {
                            "operation_id": operation_id,
                            "status": status,
                            "revision": revision,
                        }
                        if detalle:
                            resultado["detail"] = detalle
                        resultados.append(resultado)

                    if op == "insert":
                        if actual is not None and actual[1] is None:
                            registrar("conflict", int(actual[0]), "La fila ya existe.")
                            continue
                        revision = (int(actual[0]) + 1) if actual is not None else 1
                        cur.execute(
                            "INSERT INTO operational_rows (sheet_name, company_id, row_id, "
                            "payload, revision, deleted_at, updated_at, updated_by) "
                            "VALUES (%s, %s, %s, %s, %s, NULL, now(), %s) "
                            "ON CONFLICT (sheet_name, company_id, row_id) DO UPDATE SET "
                            "payload = EXCLUDED.payload, revision = EXCLUDED.revision, "
                            "deleted_at = NULL, updated_at = now()",
                            (sheet_name, empresa, row_id, Jsonb(payload), revision, "bridge"),
                        )
                        registrar("applied", revision)
                        aplicadas += 1
                        continue

                    en_snapshot = False
                    if actual is None or actual[1] is not None:
                        # Registro histórico editado por primera vez: se admite
                        # si existe en el snapshot vigente (revision implícita 1).
                        try:
                            bid_snapshot = self._resolver_lote(cur, None)
                        except NoActiveMigration:
                            bid_snapshot = None
                        if bid_snapshot:
                            cur.execute(
                                "SELECT count(*) FROM legacy_sheet_rows WHERE batch_id = %s "
                                "AND sheet_name = %s AND company_id = %s AND record_id = %s",
                                (bid_snapshot, sheet_name, empresa, row_id),
                            )
                            coincidencias = int(cur.fetchone()[0])
                            if coincidencias > 1:
                                registrar(
                                    "conflict",
                                    0,
                                    "Identificador ambiguo en el snapshot (duplicado): "
                                    "solo lectura.",
                                )
                                continue
                            en_snapshot = coincidencias == 1
                        if not en_snapshot:
                            registrar("conflict", 0, "La fila no existe.")
                            continue

                    if op == "patch" and revision_esperada is None:
                        registrar(
                            "invalid",
                            0,
                            "patch requiere expected_revision.",
                        )
                        continue

                    revision_actual = 1 if actual is None else int(actual[0])
                    if revision_esperada is not None and int(revision_esperada) != revision_actual:
                        registrar(
                            "conflict",
                            revision_actual,
                            f"revision {revision_actual} != {int(revision_esperada)}",
                        )
                        continue

                    revision = revision_actual + 1

                    if op in ("update", "patch"):
                        payload_final = payload
                        if op == "patch":
                            # Base: la fila operativa vigente o, si la fila nace
                            # del snapshot, su payload histórico (fila única).
                            if actual is not None:
                                base = actual[2] if isinstance(actual[2], dict) else {}
                            else:
                                base = {}
                                if bid_snapshot:
                                    cur.execute(
                                        "SELECT payload FROM legacy_sheet_rows "
                                        "WHERE batch_id = %s AND sheet_name = %s "
                                        "AND company_id = %s AND record_id = %s",
                                        (bid_snapshot, sheet_name, empresa, row_id),
                                    )
                                    fila_snapshot = cur.fetchone()
                                    if fila_snapshot and isinstance(fila_snapshot[0], dict):
                                        base = fila_snapshot[0]
                            payload_final = dict(base)
                            payload_final.update(payload)

                        if actual is None:
                            cur.execute(
                                "INSERT INTO operational_rows (sheet_name, company_id, "
                                "row_id, payload, revision, updated_by) "
                                "VALUES (%s, %s, %s, %s, %s, %s)",
                                (sheet_name, empresa, row_id, Jsonb(payload_final), revision, "bridge"),
                            )
                        else:
                            cur.execute(
                                "UPDATE operational_rows SET payload = %s, revision = %s, "
                                "updated_at = now() "
                                "WHERE sheet_name = %s AND company_id = %s AND row_id = %s",
                                (Jsonb(payload_final), revision, sheet_name, empresa, row_id),
                            )
                        registrar("applied", revision)
                        aplicadas += 1
                        continue

                    if actual is None:
                        cur.execute(
                            "INSERT INTO operational_rows (sheet_name, company_id, row_id, "
                            "payload, revision, deleted_at, updated_by) "
                            "VALUES (%s, %s, %s, %s, %s, now(), %s)",
                            (sheet_name, empresa, row_id, Jsonb({}), revision, "bridge"),
                        )
                    else:
                        cur.execute(
                            "UPDATE operational_rows SET deleted_at = now(), revision = %s, "
                            "updated_at = now() "
                            "WHERE sheet_name = %s AND company_id = %s AND row_id = %s",
                            (revision, sheet_name, empresa, row_id),
                        )
                    registrar("applied", revision)
                    aplicadas += 1

            conn.commit()

        return {
            "sheet_name": sheet_name,
            "company_id": empresa,
            "applied": aplicadas,
            "results": resultados,
        }

    def insertar_filas(
        self, batch_id, sheet_name: str, filas: Iterable[dict[str, Any]]
    ) -> int:
        bid = str(batch_id)
        # Deduplicación defensiva por número de fila (la última fila gana, igual
        # que el UPSERT). La ruta ya rechaza duplicados, pero así el conteo
        # devuelto siempre coincide con lo persistido.
        vistas: dict[tuple[str, int], dict[str, Any]] = {}
        for fila in filas:
            vistas[(sheet_name, int(fila["source_row_number"]))] = fila

        parametros = [
            (
                bid,
                nombre,
                numero,
                fila.get("record_id") or None,
                fila.get("company_id") or None,
                Jsonb(fila["payload"]),
            )
            for (nombre, numero), fila in vistas.items()
        ]
        if not parametros:
            return 0
        with self._conectar() as conn:
            with conn.cursor() as cur:
                estado = self._estado_lote(cur, bid)
                if estado not in ("running", "failed"):
                    raise BatchConflict("El lote no admite escrituras.")
                cur.executemany(
                    "INSERT INTO legacy_sheet_rows "
                    "(batch_id, sheet_name, source_row_number, record_id, company_id, payload) "
                    "VALUES (%s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (batch_id, sheet_name, source_row_number) DO UPDATE SET "
                    "payload = EXCLUDED.payload, "
                    "record_id = EXCLUDED.record_id, "
                    "company_id = EXCLUDED.company_id, "
                    "imported_at = now()",
                    parametros,
                )
            conn.commit()
        return len(parametros)

    def finalizar_lote(
        self,
        batch_id,
        expected_row_counts: dict[str, int],
        client_checksum: str | None,
    ) -> dict[str, Any]:
        bid = str(batch_id)
        with self._conectar() as conn:
            with conn.cursor() as cur:
                estado = self._estado_lote(cur, bid)
                if estado not in ("running", "failed"):
                    raise BatchConflict("El lote no admite finalización.")

                cur.execute(
                    "SELECT sheet_name, count(*) FROM legacy_sheet_rows "
                    "WHERE batch_id = %s GROUP BY sheet_name",
                    (bid,),
                )
                reales = {str(s): int(n) for s, n in cur.fetchall()}

                for hoja in reales:
                    if hoja not in _HOJAS_PERMITIDAS_SET:
                        raise CountMismatch("El lote contiene una hoja no permitida.")

                esperados = {str(k): int(v) for k, v in expected_row_counts.items()}

                # Integridad: deben estar TODAS las hojas de la lista blanca,
                # incluidas las de cero filas. Así una hoja olvidada por el
                # cliente no puede finalizar como si estuviera vacía.
                faltantes = sorted(_HOJAS_PERMITIDAS_SET - set(esperados))
                if faltantes:
                    raise CountMismatch(
                        "Faltan hojas en la finalización: " + ", ".join(faltantes)
                    )
                extra = sorted(set(esperados) - _HOJAS_PERMITIDAS_SET)
                if extra:
                    raise CountMismatch(
                        "Hay hojas no permitidas en la finalización: " + ", ".join(extra)
                    )

                for hoja in set(reales) | set(esperados):
                    if reales.get(hoja, 0) != esperados.get(hoja, 0):
                        raise CountMismatch(
                            "Los conteos no coinciden para la hoja: " + str(hoja)
                        )

                cur.execute(
                    "SELECT sheet_name, "
                    "md5(string_agg(md5(payload::text), '' ORDER BY source_row_number)) "
                    "FROM legacy_sheet_rows WHERE batch_id = %s GROUP BY sheet_name",
                    (bid,),
                )
                hashes = {str(s): (h or "") for s, h in cur.fetchall()}
                checksum = calcular_checksum_global(hashes)

                cur.execute(
                    "UPDATE migration_batches SET status = 'validated', "
                    "completed_at = now(), row_counts = %s, checksum = %s "
                    "WHERE id = %s",
                    (Jsonb(esperados), checksum, bid),
                )
            conn.commit()

        return {
            "batch_id": bid,
            "status": "validated",
            "row_counts": esperados,
            "checksum": checksum,
            "client_checksum": client_checksum,
        }
