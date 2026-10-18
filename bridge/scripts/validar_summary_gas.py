"""Validación cruzada `GET /summary/company` (Python) contra Apps Script.

Construye un fixture representativo, ejecuta el arnés Node con las funciones
reales de Apps Script (`TZ=America/Bogota`) y compara:

  - conteos de operación (estados normalizados);
  - alertas (totales y detalle por prioridad);
  - fechas en formatos no soportados (deben ignorarse en ambos lados);
  - aislamiento por empresa.

Uso:
  python scripts/validar_summary_gas.py [--gas-dir RUTA] [--node node]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import date, timedelta

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.summary import resumir_empresa  # noqa: E402

AQUI = os.path.dirname(os.path.abspath(__file__))
GAS_DIR_POR_DEFECTO = (
    "C:/Users/USUARIO/AppData/Local/Temp/opencode/smartvial-optimizacion"
)


def fecha(dias: int) -> str:
    return (date.today() + timedelta(days=dias)).isoformat()


def construir_fixture() -> dict:
    filas: list[dict] = []

    def fila(hoja: str, numero: int, empresa: str, payload: dict) -> None:
        filas.append(
            {
                "sheet": hoja,
                "source_row_number": numero,
                "company_id": empresa,
                "payload": {"ID_EMPRESA": empresa, **payload},
            }
        )

    # Vehículos: ACTIVO con SOAT próximo y RTM lejano; INACTIVO vencido;
    # MANTENIMIENTO; y formatos de fecha no soportados (deben ignorarse).
    fila("Vehiculos", 2, "EMPRESA1", {"ESTADO": "ACTIVO", "PLACA": "AAA", "ID_VEHICULO": "V1", "SOAT_VENCE": fecha(5), "RTM_VENCE": fecha(40)})
    fila("Vehiculos", 3, "EMPRESA1", {"ESTADO": "inactivo", "PLACA": "BBB", "ID_VEHICULO": "V2", "SOAT_VENCE": fecha(-2)})
    fila("Vehiculos", 4, "EMPRESA1", {"ESTADO": "MANTENIMIENTO", "PLACA": "CCC", "ID_VEHICULO": "V3", "SOAT_VENCE": fecha(1)})
    fila("Vehiculos", 5, "EMPRESA1", {"ESTADO": "ACTIVO", "PLACA": "DDD", "ID_VEHICULO": "V4",
         "SOAT_VENCE": (date.today() + timedelta(days=5)).isoformat() + "T05:00:00.000Z",
         "RTM_VENCE": (date.today() + timedelta(days=5)).strftime("%d/%m/%Y")})

    fila("Conductores", 2, "EMPRESA1", {"ESTADO": "ACTIVO", "NOMBRES": "Ana", "APELLIDOS": "Díaz", "ID_CONDUCTOR": "C1", "LICENCIA_VENCE": fecha(20)})
    fila("Inspecciones", 2, "EMPRESA1", {"ESTADO": "ABIERTA", "ID_INSPECCION": "I1"})
    fila("Inspecciones", 3, "EMPRESA1", {"ESTADO": "cerrada", "ID_INSPECCION": "I2"})
    fila("Mantenimientos", 2, "EMPRESA1", {"ESTADO": "PROGRAMADO", "PLACA": "AAA", "ID_MANTENIMIENTO": "M1", "FECHA_PROGRAMADA": fecha(-1)})
    fila("Mantenimientos", 3, "EMPRESA1", {"ESTADO": "REALIZADO", "PLACA": "AAA", "ID_MANTENIMIENTO": "M2", "FECHA_PROGRAMADA": fecha(2)})
    fila("Siniestros", 2, "EMPRESA1", {"ESTADO": "EN_INVESTIGACION", "ID_SINIESTRO": "S1"})
    fila("Actividades", 2, "EMPRESA1", {"ESTADO": "PENDIENTE", "TITULO": "Capacitar", "ID_ACTIVIDAD": "A1", "FECHA_LIMITE": fecha(3)})
    fila("Actividades", 3, "EMPRESA1", {"ESTADO": "CUMPLIDA", "ID_ACTIVIDAD": "A2", "FECHA_LIMITE": fecha(3)})
    fila("Actividades", 4, "EMPRESA1", {"ESTADO": "PENDIENTE", "ID_ACTIVIDAD": "A3", "TITULO": "Sin fecha", "FECHA_LIMITE": "15/01/2026"})

    # Otra empresa (aislamiento).
    fila("Vehiculos", 9, "EMPRESA2", {"ESTADO": "ACTIVO", "PLACA": "ZZZ", "ID_VEHICULO": "Z1", "SOAT_VENCE": fecha(-5)})

    return {"company_id": "EMPRESA1", "rows": filas}


def _multiset(alertas: list[dict]) -> list[tuple]:
    return sorted(
        (a["tipo"], a["entidad"], a["idEntidad"], a["prioridad"]) for a in alertas
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--gas-dir", default=GAS_DIR_POR_DEFECTO)
    parser.add_argument("--node", default="node")
    args = parser.parse_args()

    fixture = construir_fixture()
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
        json.dump(fixture, tmp, ensure_ascii=False)
        ruta_fixture = tmp.name

    entorno = dict(os.environ)
    entorno["TZ"] = "America/Bogota"
    proceso = subprocess.run(
        [args.node, os.path.join(AQUI, "validar_summary_gas.mjs"), ruta_fixture, args.gas_dir],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=entorno,
        check=False,
    )
    os.unlink(ruta_fixture)

    if proceso.returncode != 0:
        print("El arnés de Apps Script falló:")
        print(proceso.stderr)
        return 2

    gas = json.loads(proceso.stdout)
    corte = date.fromisoformat(gas["fecha_corte"])

    por_hoja: dict[str, list[dict]] = {}
    for fila in fixture["rows"]:
        if fila["company_id"] != fixture["company_id"]:
            continue
        por_hoja.setdefault(fila["sheet"], []).append(fila["payload"])

    puente = resumir_empresa(por_hoja, corte)

    fallos = 0

    def revisar(condicion: bool, mensaje: str) -> None:
        nonlocal fallos
        if condicion:
            print("  OK  " + mensaje)
        else:
            fallos += 1
            print("  DIF " + mensaje)

    print("Comparación resumen del puente vs Apps Script (fecha_corte " + gas["fecha_corte"] + ")")

    for clave, esperado in gas["operacion"].items():
        obtenido = puente["operacion"][clave]
        revisar(obtenido == esperado, f"operacion.{clave}: {obtenido} == {esperado}")

    revisar(
        puente["alertas"]["total"] == gas["alertas"]["total"],
        f"alertas.total: {puente['alertas']['total']} == {gas['alertas']['total']}",
    )
    revisar(
        puente["alertas"]["criticas"] == gas["alertas"]["criticas"],
        f"alertas.criticas: {puente['alertas']['criticas']} == {gas['alertas']['criticas']}",
    )
    revisar(
        puente["alertas"]["proximas"] == gas["alertas"]["proximas"],
        f"alertas.proximas: {puente['alertas']['proximas']} == {gas['alertas']['proximas']}",
    )
    revisar(
        _multiset(puente["alertas"]["detalle"]) == _multiset(gas["alertas"]["detalle"]),
        "alertas.detalle (tipo/entidad/id/prioridad) coincide",
    )

    dias_puente = sorted(a["diasRestantes"] for a in puente["alertas"]["detalle"])
    dias_gas = sorted(a["diasRestantes"] for a in gas["alertas"]["detalle"])
    revisar(
        len(dias_puente) == len(dias_gas)
        and all(abs(a - b) <= 1 for a, b in zip(dias_puente, dias_gas)),
        f"diasRestantes compatibles (±1 por zona horaria): {dias_puente} vs {dias_gas}",
    )

    # Los formatos no soportados no generan alertas en ninguno de los dos lados.
    revisar(
        all(a["entidad"] != "VEHICULO" or a["idEntidad"] != "V4" for a in gas["alertas"]["detalle"]),
        "GAS ignora fechas ISO/dd-MM-yyyy en el payload",
    )
    revisar(
        all(a["entidad"] != "VEHICULO" or a["idEntidad"] != "V4" for a in puente["alertas"]["detalle"]),
        "el puente ignora fechas ISO/dd-MM-yyyy en el payload",
    )

    print("Resultado: " + ("EQUIVALENTE" if fallos == 0 else f"{fallos} DIFERENCIAS"))
    return 0 if fallos == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
