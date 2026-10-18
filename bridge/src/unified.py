"""Vista lógica unificada: snapshot (`legacy_sheet_rows`) + `operational_rows`.

Reglas de precedencia e identidad (documentadas en FASE_D_LECTURAS_UNIFICADAS.md):

- Clave lógica: (sheet_name, company_id, row_id). El `row_id` del snapshot es
  `legacy_sheet_rows.record_id`; el de las escrituras es `operational_rows.row_id`.
- Si existe una fila operativa ACTIVA con la misma clave, **reemplaza** al
  registro del snapshot (no se duplica).
- Si existe una fila operativa con borrado lógico (`deleted_at`), la clave queda
  **oculta**: el snapshot no la resucita.
- Las filas históricas sin `record_id` no se pueden emparejar: se conservan
  visibles tal cual (solo-snapshot) y no admiten reemplazo ni borrado.
- Orden estable: primero las filas del snapshot por `source_row_number`; después
  las filas operativas nuevas (nacidas de escrituras), ordenadas por `row_id`.
"""

from __future__ import annotations

from typing import Any, Iterable

SNAPSHOT = "snapshot"
OPERATIVO = "operational"


def _clave(company_id: Any, row_id: Any) -> tuple[str, str] | None:
    empresa = str(company_id or "").strip().upper()
    registro = str(row_id or "").strip()
    if not empresa or not registro:
        return None
    return (empresa, registro)


def vista_unificada(
    filas_snapshot: Iterable[dict[str, Any]],
    filas_operativas: Iterable[dict[str, Any]],
    company_id: str | None = None,
) -> list[dict[str, Any]]:
    """Devuelve la vista unificada, opcionalmente acotada a una empresa."""
    empresa_filtro = str(company_id or "").strip().upper()

    operativas: dict[tuple[str, str], dict[str, Any]] = {}
    for fila in filas_operativas:
        clave = _clave(fila.get("company_id"), fila.get("row_id"))
        if clave is None:
            continue
        operativas[clave] = fila

    salida: list[dict[str, Any]] = []
    claves_reemplazadas: set[tuple[str, str]] = set()

    ordenadas = sorted(
        filas_snapshot,
        key=lambda f: (
            str(f.get("company_id") or "").upper(),
            int(f.get("source_row_number") or 0),
        ),
    )
    for fila in ordenadas:
        empresa = str(fila.get("company_id") or "").strip().upper()
        if empresa_filtro and empresa != empresa_filtro:
            continue
        registro = str(fila.get("record_id") or "").strip()
        clave = _clave(empresa, registro)
        if clave is not None and clave in operativas:
            # La escritura manda: reemplazo (activa) u ocultamiento (borrada).
            claves_reemplazadas.add(clave)
            continue
        salida.append(
            {
                "company_id": empresa,
                "source_row_number": int(fila.get("source_row_number") or 0),
                "row_id": registro or None,
                "payload": fila.get("payload") or {},
                "revision": 1,
                "origin": SNAPSHOT,
            }
        )

    for clave, fila in sorted(operativas.items()):
        if fila.get("deleted_at") is not None:
            continue
        if empresa_filtro and clave[0] != empresa_filtro:
            continue
        salida.append(
            {
                "company_id": clave[0],
                "source_row_number": None,
                "row_id": clave[1],
                "payload": fila.get("payload") or {},
                "revision": int(fila.get("revision") or 1),
                "origin": OPERATIVO,
            }
        )

    return salida


def paginar(filas: list[dict[str, Any]], offset: int, limite: int) -> dict[str, Any]:
    """Paginación determinista sobre la vista unificada ya ordenada."""
    total = len(filas)
    inicio = max(0, int(offset))
    pagina = filas[inicio: inicio + max(0, int(limite))]
    siguiente = inicio + len(pagina)
    return {
        "total": total,
        "rows": pagina,
        "next_offset": siguiente if siguiente < total else None,
    }
