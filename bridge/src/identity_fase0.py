"""Identidad determinista para la hoja `Diagnosticos` (Fase 0).

Contrato propuesto (resuelve el bloqueo de identidad comprobado):

- `TIPO = INICIAL`      -> record_id = ID_DIAGNOSTICO            (cabecera)
- `TIPO = INICIAL_ITEM` -> record_id = ID_DIAGNOSTICO:CODIGO_CRITERIO (hijo)

Reglas:
- No se generan identificadores aleatorios ni se infiere el criterio por
  posición: ambos valores provienen de columnas reales de la fila.
- Una fila que no pueda identificarse inequívocamente se RECHAZA con un
  motivo explícito (nunca se le asigna una identidad dudosa).
- Las demás hojas no se tocan.
- La transformación es idempotente: aplicar el mapeo a un record_id ya
  compuesto devuelve el mismo valor.

Limitaciones documentadas (no resueltas aquí):
- Filas con ID_DIAGNOSTICO ausente: no editables (quedan solo-lectura).
- Duplicados históricos de la clave resultante: se reportan como colisión;
  la reconciliación debe depurarlos en origen antes de importar.
"""

from __future__ import annotations

from typing import Any


def _campo(payload: dict[str, Any], encabezado: str) -> str:
    objetivo = "".join(
        c if c.isalnum() else "_" for c in str(encabezado).strip().upper()
    )
    for clave, valor in payload.items():
        normal = "".join(
            c if c.isalnum() else "_" for c in str(clave).strip().upper()
        )
        if normal == objetivo:
            return str(valor if valor is not None else "").strip()
    return ""


def record_id_diagnostico(payload: dict[str, Any]) -> dict[str, Any]:
    """Devuelve {status, record_id, motivo} para una fila de `Diagnosticos`."""
    if not isinstance(payload, dict):
        return {"status": "rechazada", "record_id": None, "motivo": "payload no válido"}

    tipo = _campo(payload, "TIPO").upper()
    id_diagnostico = _campo(payload, "ID_DIAGNOSTICO")

    if not id_diagnostico:
        return {
            "status": "rechazada",
            "record_id": None,
            "motivo": "ID_DIAGNOSTICO ausente",
        }

    if tipo == "INICIAL":
        return {"status": "ok", "record_id": id_diagnostico, "motivo": ""}

    if tipo == "INICIAL_ITEM":
        criterio = _campo(payload, "CODIGO_CRITERIO")
        if not criterio:
            return {
                "status": "rechazada",
                "record_id": None,
                "motivo": "CODIGO_CRITERIO ausente en INICIAL_ITEM",
            }
        return {
            "status": "ok",
            "record_id": id_diagnostico + ":" + criterio,
            "motivo": "",
        }

    return {
        "status": "rechazada",
        "record_id": None,
        "motivo": "TIPO no identificable: " + (tipo or "(vacío)"),
    }


def transformar_filas(filas: list[dict[str, Any]]) -> dict[str, Any]:
    """Transforma y verifica unicidad por (hoja, empresa, record_id)."""
    resultados = []
    vistos: dict[tuple[str, str, str], int] = {}
    colisiones = []
    for indice, fila in enumerate(filas):
        payload = fila.get("payload") if isinstance(fila.get("payload"), dict) else {}
        resultado = record_id_diagnostico(payload)
        empresa = str(fila.get("company_id") or "").strip().upper()
        clave = None
        if resultado["status"] == "ok" and empresa:
            clave = ("Diagnosticos", empresa, resultado["record_id"])
            if clave in vistos:
                colisiones.append(resultado["record_id"])
                resultado = {
                    "status": "colision",
                    "record_id": resultado["record_id"],
                    "motivo": "clave duplicada (primera aparición: fila " + str(vistos[clave]) + ")",
                }
            else:
                vistos[clave] = indice
        elif resultado["status"] == "ok" and not empresa:
            resultado = {
                "status": "rechazada",
                "record_id": None,
                "motivo": "empresa ausente",
            }
        resultados.append(resultado)
    return {
        "resultados": resultados,
        "colisiones": colisiones,
        "ok": sum(1 for r in resultados if r["status"] == "ok"),
        "rechazadas": sum(1 for r in resultados if r["status"] == "rechazada"),
        "unica_por_hoja_empresa": len(colisiones) == 0,
    }