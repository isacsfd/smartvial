"""Verificación de SOLO LECTURA de un lote importado en el puente.

Uso (PowerShell):
    $env:BRIDGE_URL="https://<servicio>.onrender.com"
    $env:BRIDGE_TOKEN="<token>"   # o SMARTVIAL_BRIDGE_TOKEN
    python -m scripts.verificar_lote --batch-id <UUID> [--reporte informe.json] [--empresa EMPRESA1]

No imprime payloads ni el token. No escribe nada en Neon ni en el puente.
`--reporte` acepta el objeto devuelto por `importarSnapshotNeonPuente`
(usa `informePorHoja`) o un mapeo directo `<hoja> -> {encontradas, enviadas}`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

_RAIZ = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _RAIZ not in sys.path:
    sys.path.insert(0, _RAIZ)

from scripts.prueba_sintetica_fase_b import ClienteHTTP  # noqa: E402
from src.sheets import HOJA_EMPRESAS, HOJA_EXCLUIDA, HOJAS_PERMITIDAS  # noqa: E402

_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _cargar_reporte(ruta: str):
    if not ruta:
        return None
    with open(ruta, "r", encoding="utf-8") as archivo:
        datos = json.load(archivo)
    if not isinstance(datos, dict):
        return None
    informe = datos.get("informePorHoja")
    if isinstance(informe, dict):
        return {str(k): v for k, v in informe.items()}
    return {str(k): v for k, v in datos.items()}


def verificar(cliente, batch_id: str, reporte=None, empresa=None, log=print) -> int:
    fallos: list[str] = []

    estado, lote = cliente.get(f"/import/batches/{batch_id}")
    if estado != 200:
        log(f"LOTE HTTP {estado}")
        return 1
    status = str(lote.get("status") or "")
    sellados = {str(k): int(v) for k, v in (lote.get("row_counts") or {}).items()}
    checksum = str(lote.get("checksum") or "")

    estado, diagnostico = cliente.get(f"/import/batches/{batch_id}/rows")
    if estado != 200:
        log(f"ROWS HTTP {estado}")
        return 1
    reales = {str(k): int(v) for k, v in (diagnostico.get("hojas") or {}).items()}

    if status != "validated":
        fallos.append("estado=" + status)
    if HOJA_EXCLUIDA in reales or HOJA_EXCLUIDA in sellados:
        fallos.append("Usuarios presente")
    faltan = sorted(set(HOJAS_PERMITIDAS) - set(sellados))
    if faltan:
        fallos.append("faltan hojas: " + ",".join(faltan))
    if not _HEX64.match(checksum):
        fallos.append("checksum inválido")

    log("hoja\treporte_encontradas\treporte_enviadas\treal\tsellado\testado")
    total = 0
    for hoja in HOJAS_PERMITIDAS:
        real = reales.get(hoja, 0)
        sellado = sellados.get(hoja, 0)
        total += real
        entrada = (reporte or {}).get(hoja) or {}
        encontradas = entrada.get("encontradas")
        enviadas = entrada.get("enviadas")

        if real != sellado:
            fallos.append(f"{hoja}: real {real} != sellado {sellado}")
            estado_hoja = "DIFERENCIA"
        elif encontradas is None:
            estado_hoja = "ok" if real == 0 else f"ok ({real})"
        elif int(encontradas) == 0:
            estado_hoja = "vacia"  # hoja vacía en Sheets: 0 es correcto
        elif int(enviadas or 0) != real:
            fallos.append(f"{hoja}: enviadas {enviadas} != real {real}")
            estado_hoja = "DIFERENCIA"
        elif real == 0:
            fallos.append(f"{hoja}: Sheets tenía {encontradas} y el lote 0")
            estado_hoja = "INCOMPLETA"
        else:
            estado_hoja = "ok"
        log(f"{hoja}\t{encontradas}\t{enviadas}\t{real}\t{sellado}\t{estado_hoja}")

    if empresa:
        for hoja in HOJAS_PERMITIDAS:
            if hoja == HOJA_EMPRESAS:
                continue  # Empresas se mantiene en Sheets: /reads la rechaza
            if reales.get(hoja, 0) == 0:
                continue
            estado, cuerpo = cliente.get(
                f"/reads/{hoja}?company_id={empresa}&batch_id={batch_id}"
            )
            if estado != 200:
                fallos.append(f"{hoja}: /reads HTTP {estado}")
                log(f"reads {hoja}: HTTP {estado}")
                continue
            filas = cuerpo.get("rows") or []
            numeros = [int(f.get("source_row_number", 0)) for f in filas]
            orden = all(numeros[i] > numeros[i - 1] for i in range(1, len(numeros)))
            log(f"reads {hoja}: filas={len(filas)} orden={orden}")
            if not orden:
                fallos.append(f"{hoja}: orden no ascendente")

    log(f"total filas={total} checksum={checksum[:12]}...")
    if fallos:
        log("RESULTADO=FAIL")
        for fallo in fallos:
            log("  - " + fallo)
        return 1
    log("RESULTADO=PASS")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Verificación de solo lectura de un lote del puente."
    )
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--reporte", default="")
    parser.add_argument("--empresa", default="")
    args = parser.parse_args(argv)

    base = os.environ.get("BRIDGE_URL", "").strip()
    token = (
        os.environ.get("BRIDGE_TOKEN", "").strip()
        or os.environ.get("SMARTVIAL_BRIDGE_TOKEN", "").strip()
    )
    if not base or not token:
        print("Faltan BRIDGE_URL y BRIDGE_TOKEN/SMARTVIAL_BRIDGE_TOKEN en el entorno.")
        return 2

    cliente = ClienteHTTP(base, token)
    return verificar(
        cliente,
        args.batch_id,
        reporte=_cargar_reporte(args.reporte),
        empresa=args.empresa.strip().upper() or None,
    )


if __name__ == "__main__":
    raise SystemExit(main())
