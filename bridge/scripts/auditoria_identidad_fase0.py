"""Auditoría de identidad de `Diagnosticos` (solo lectura).

Modos:
  --desde-json archivo.json   -> fixture/export local (sin base de datos)
  --batch-id UUID --dsn DSN   -> SOLO con SMARTVIAL_TEST_DSN (lecturas)

Informa: conteos por TIPO, identidad antigua compartida, filas rechazadas
(con motivo), unicidad de la clave nueva por (sheet_name, company_id, row_id)
y conflictos potenciales con `operational_rows` (si hay acceso a la base).
No crea lotes, no escribe, no toca `active_migration`.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from scripts.cargar_operational_rows import exigir_dsn_autorizado  # noqa: E402
from src.identity_fase0 import record_id_diagnostico  # noqa: E402

HOJA = "Diagnosticos"


def _campo(payload: dict, encabezado: str) -> str:
    objetivo = "".join(c if c.isalnum() else "_" for c in encabezado.strip().upper())
    for clave, valor in payload.items():
        normal = "".join(c if c.isalnum() else "_" for c in str(clave).strip().upper())
        if normal == objetivo:
            return str(valor if valor is not None else "").strip()
    return ""


def auditar(filas: list[dict], claves_operativas: set[tuple[str, str, str]] | None = None) -> dict:
    por_tipo = Counter()
    rechazadas = []
    antiguas = defaultdict(list)          # record_id antiguo -> filas
    nuevas = defaultdict(list)            # clave nueva -> filas
    for indice, fila in enumerate(filas):
        payload = fila.get("payload") if isinstance(fila.get("payload"), dict) else {}
        empresa = str(fila.get("company_id") or "").strip().upper()
        registro_antiguo = str(fila.get("record_id") or "").strip()
        tipo = _campo(payload, "TIPO").upper() or "(vacío)"
        por_tipo[tipo] += 1
        if registro_antiguo:
            antiguas[(empresa, registro_antiguo)].append(indice)
        resultado = record_id_diagnostico(payload)
        if resultado["status"] != "ok" or not empresa:
            rechazadas.append({
                "indice": indice,
                "tipo": tipo,
                "motivo": resultado["motivo"] if empresa else "empresa ausente",
            })
            continue
        nuevas[(HOJA, empresa, resultado["record_id"])].append(indice)

    identidad_antigua_compartida = [
        {"company_id": clave[0], "record_id": clave[1], "filas": len(ids), "indices": ids[:10]}
        for clave, ids in antiguas.items() if len(ids) > 1
    ]
    colisiones = [
        {"clave": list(clave), "filas": len(ids), "indices": ids[:10]}
        for clave, ids in nuevas.items() if len(ids) > 1
    ]
    conflictos_operativos = []
    if claves_operativas is not None:
        for clave in nuevas:
            if clave in claves_operativas:
                conflictos_operativos.append({"clave": list(clave)})

    return {
        "total_filas": len(filas),
        "conteos_por_tipo": dict(por_tipo),
        "rechazadas": rechazadas,
        "identidad_antigua_compartida": identidad_antigua_compartida,
        "claves_nuevas_unicas": sum(1 for _, ids in nuevas.items() if len(ids) == 1),
        "colisiones_clave_nueva": colisiones,
        "conflictos_con_operational_rows": conflictos_operativos,
        "unica_por_hoja_empresa": not colisiones,
        "decision_manual_requerida": bool(identidad_antigua_compartida or colisiones or conflictos_operativos),
        "plan_ejecucion": [
            "1) Revisar este informe y resolver manualmente rechazadas y colisiones en origen.",
            "2) Aplicar la transformación en el importador (ya integrada localmente, commit 9cd2339).",
            "3) Crear un lote nuevo EXCLUSIVO de Diagnosticos (no reescribir lotes históricos).",
            "4) Importar solo esa hoja y volver a ejecutar esta auditoría sobre el lote nuevo.",
            "5) Comparar con operational_rows y decidir conflictos uno a uno (sin resolución automática).",
            "6) Validar con PostgreSQL real y solo entonces integrar adaptadores GAS de Fase 0.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--desde-json", default="")
    parser.add_argument("--batch-id", default="")
    parser.add_argument("--dsn", default="")
    parser.add_argument("--report", default="")
    args = parser.parse_args()

    claves_operativas = None
    if args.desde_json:
        with open(args.desde_json, encoding="utf-8") as origen:
            datos = json.load(origen)
        filas = [f for f in datos.get("rows", datos)
                 if isinstance(f.get("payload"), dict) and _campo(f["payload"], "TIPO")
                 or str((f.get("payload") or {}).get("TIPO", "")).strip()]
    else:
        if not args.batch_id or not args.dsn:
            print("Use --desde-json o (--batch-id y --dsn con SMARTVIAL_TEST_DSN).")
            return 2
        error = exigir_dsn_autorizado(args.dsn)
        if error:
            print(error)
            return 2
        import psycopg

        with psycopg.connect(args.dsn) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT company_id, record_id, payload FROM legacy_sheet_rows "
                    "WHERE batch_id = %s AND sheet_name = %s "
                    "ORDER BY company_id, source_row_number",
                    (args.batch_id, HOJA),
                )
                filas = [
                    {"company_id": e, "record_id": r, "payload": p or {}}
                    for e, r, p in cur.fetchall()
                ]
                cur.execute(
                    "SELECT sheet_name, company_id, row_id FROM operational_rows "
                    "WHERE sheet_name = %s AND deleted_at IS NULL",
                    (HOJA,),
                )
                claves_operativas = {
                    (s, str(c or "").upper(), str(r or ""))
                    for s, c, r in cur.fetchall()
                }

    informe = auditar(filas, claves_operativas)
    texto = json.dumps(informe, indent=2, ensure_ascii=False)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as destino:
            destino.write(texto)
        print("Informe escrito en " + args.report)
    else:
        print(texto)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())