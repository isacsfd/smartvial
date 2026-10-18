"""Informe de auditoría de identidad por (sheet_name, company_id, row_id).

Detecta: registros sin identificador, colisiones (identificador duplicado) y
claves editables con seguridad. No asigna identificadores ni fusiona registros.

Modos:
  --desde-json archivo.json     (local, sin base de datos)
  --batch-id UUID --dsn DSN     (solo con SMARTVIAL_TEST_DSN autorizado)
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from scripts.cargar_operational_rows import (  # noqa: E402
    exigir_dsn_autorizado,
    plan_de_carga,
)


def informe(filas: list[dict]) -> dict:
    plan = plan_de_carga(filas)
    colisiones = {
        clave: datos
        for clave, datos in plan.items()
        if datos["colisiones_claves"] or datos["sin_row_id"] or datos["hoja_no_permitida"]
    }
    return {
        "total_filas": len(filas),
        "por_hoja_empresa": plan,
        "riesgos": colisiones,
        "regla": (
            "Solo las claves únicas (editables) se cargan y admiten escritura; "
            "las claves ausentes o colisionadas quedan solo de lectura."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--desde-json", default="")
    parser.add_argument("--batch-id", default="")
    parser.add_argument("--dsn", default="")
    args = parser.parse_args()

    if args.desde_json:
        with open(args.desde_json, encoding="utf-8") as origen:
            datos = json.load(origen)
        filas = datos.get("rows", datos)
    else:
        if not args.batch_id or not args.dsn:
            print("Use --desde-json o (--batch-id y --dsn con SMARTVIAL_TEST_DSN).")
            return 2
        error = exigir_dsn_autorizado(args.dsn)
        if error:
            print(error)
            return 2
        import psycopg

        from scripts.cargar_operational_rows import _leer_snapshot

        with psycopg.connect(args.dsn) as conn:
            filas = _leer_snapshot(conn, args.batch_id)

    print(json.dumps(informe(filas), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
