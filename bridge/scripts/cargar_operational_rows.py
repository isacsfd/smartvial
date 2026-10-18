"""Carga de prueba: snapshot validado -> `operational_rows` (idempotente).

- Lee SOLO `legacy_sheet_rows` de un `batch_id` explícito (nunca
  `active_migration`, nunca modifica lotes).
- No sobrescribe filas existentes (`ON CONFLICT DO NOTHING`): reejecutable.
- Dry-run por defecto; escribe únicamente con `--apply`.
- Genera un informe de reconciliación por hoja y empresa.

Uso:
  python scripts/cargar_operational_rows.py --batch-id UUID [--dsn URL]
      [--apply] [--report informe.json]

Sin `--dsn` usa `NEON_DATABASE_URL`. No ejecutar contra producción.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.sheets import HOJAS_ESCRITURA  # noqa: E402

COLUMNA_ID = {
    "Vehiculos": "ID_VEHICULO",
    "Conductores": "ID_CONDUCTOR",
    "Documentos": "ID_DOCUMENTO",
    "EvaluacionesIA": "ID_EVALUACION",
    "Actividades": "ID_ACTIVIDAD",
    "Inspecciones": "ID_INSPECCION",
    "Mantenimientos": "ID_MANTENIMIENTO",
    "Siniestros": "ID_SINIESTRO",
    "PESV": "ID_REGISTRO",
    "Paso5Diagnostico": "ID_DIAGNOSTICO_P5",
    "Paso5Contratistas": "ID_CONTRATISTA_P5",
    "Paso5Colaboradores": "ID_COLABORADOR_P5",
    "Paso5Rutas": "ID_RUTA_P5",
    "Paso5Encuestas": "ID_ENCUESTA_P5",
    "Historial": "ID_EVENTO",
    "Diagnosticos": "ID_DIAGNOSTICO",
}

_NO_ALFANUM = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


def _clave(texto: str) -> str:
    import unicodedata

    normalizado = unicodedata.normalize("NFKD", str(texto or "").strip().upper())
    normalizado = "".join(c for c in normalizado if not unicodedata.combining(c))
    salida = []
    for caracter in normalizado:
        salida.append(caracter if caracter in _NO_ALFANUM else "_")
    resultado = "".join(salida)
    while "__" in resultado:
        resultado = resultado.replace("__", "_")
    return resultado


def _campo(payload: dict, encabezado: str):
    indice = {_clave(k): v for k, v in payload.items()}
    return indice.get(_clave(encabezado))


def plan_de_carga(filas: list[dict]) -> dict:
    """Clasifica las filas del snapshot sin tocar la base de datos.

    - `editables`: clave única con identificador → se puede cargar y editar.
    - `colisiones`: claves con más de un registro (identificador ambiguo) → NO
      se cargan ni se pueden editar (solo lectura hasta depurarlas).
    - `sin_row_id`: sin identificador → quedan solo-snapshot (no editables).
    """
    plan: dict[str, dict] = {}
    conteo_claves: dict[tuple, int] = {}
    entradas_por_clave: list[tuple[dict, tuple]] = []

    for fila in filas:
        hoja = str(fila.get("sheet_name") or "")
        payload = fila.get("payload") if isinstance(fila.get("payload"), dict) else {}
        empresa = str(fila.get("company_id") or _campo(payload, "ID_EMPRESA") or "").strip().upper()
        registro = fila.get("record_id") or _campo(payload, COLUMNA_ID.get(hoja, ""))

        entrada = plan.setdefault(
            hoja + "|" + (empresa or "SIN_EMPRESA"),
            {
                "sheet_name": hoja,
                "company_id": empresa,
                "total": 0,
                "cargables": 0,
                "editables": 0,
                "colisiones_filas": 0,
                "colisiones_claves": 0,
                "sin_row_id": 0,
                "hoja_no_permitida": 0,
                "duplicadas": 0,
            },
        )
        entrada["total"] += 1

        if hoja not in HOJAS_ESCRITURA:
            entrada["hoja_no_permitida"] += 1
            continue
        if not empresa or not registro:
            entrada["sin_row_id"] += 1
            continue

        clave = (hoja, empresa, str(registro).strip())
        conteo_claves[clave] = conteo_claves.get(clave, 0) + 1
        entradas_por_clave.append((entrada, clave))

    for entrada, clave in entradas_por_clave:
        if conteo_claves[clave] > 1:
            entrada["colisiones_filas"] += 1
            entrada["duplicadas"] += 1
        else:
            entrada["cargables"] += 1
            entrada["editables"] += 1

    for clave, veces in conteo_claves.items():
        if veces > 1:
            entrada = plan[clave[0] + "|" + clave[1]]
            entrada["colisiones_claves"] += 1

    return plan


def claves_editables(filas: list[dict]) -> set[tuple]:
    """Claves (hoja, empresa, row_id) que se pueden cargar/editar con seguridad."""
    conteo: dict[tuple, int] = {}
    for fila in filas:
        hoja = str(fila.get("sheet_name") or "")
        payload = fila.get("payload") if isinstance(fila.get("payload"), dict) else {}
        empresa = str(fila.get("company_id") or _campo(payload, "ID_EMPRESA") or "").strip().upper()
        registro = fila.get("record_id") or _campo(payload, COLUMNA_ID.get(hoja, ""))
        if hoja not in HOJAS_ESCRITURA or not empresa or not registro:
            continue
        clave = (hoja, empresa, str(registro).strip())
        conteo[clave] = conteo.get(clave, 0) + 1
    return {clave for clave, veces in conteo.items() if veces == 1}


def exigir_dsn_autorizado(dsn: str) -> str | None:
    """Control de seguridad: el DSN debe coincidir con SMARTVIAL_TEST_DSN."""
    autorizado = os.environ.get("SMARTVIAL_TEST_DSN", "")
    if not autorizado:
        return ("Falta SMARTVIAL_TEST_DSN (DSN de prueba autorizado). "
                "No se ejecuta nada contra bases no autorizadas.")
    if dsn != autorizado:
        return ("El DSN indicado no coincide con SMARTVIAL_TEST_DSN autorizado. "
                "No se ejecuta nada contra bases no autorizadas.")
    return None


def evaluar_reconciliacion(fuente: dict, destino: dict) -> dict:
    """Compara conteos del snapshot con los de `operational_rows`."""
    claves = sorted(set(fuente) | set(destino))
    detalle = []
    iguales = True
    for clave in claves:
        esperado = int((fuente.get(clave) or {}).get("cargables", 0))
        obtenido = int(destino.get(clave, 0))
        coincide = esperado == obtenido
        iguales = iguales and coincide
        detalle.append(
            {
                "clave": clave,
                "fuente_cargable": esperado,
                "destino": obtenido,
                "coincide": coincide,
            }
        )
    return {"iguales": iguales, "detalle": detalle}


def _leer_snapshot(conn, batch_id: str) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT sheet_name, source_row_number, record_id, company_id, payload "
            "FROM legacy_sheet_rows WHERE batch_id = %s",
            (batch_id,),
        )
        columnas = [d[0] for d in cur.description]
        return [dict(zip(columnas, fila)) for fila in cur.fetchall()]


def _aplicar(conn, filas: list[dict], claves: set[tuple]) -> int:
    import psycopg.types.json

    escritas = 0
    with conn.cursor() as cur:
        for fila in filas:
            hoja = str(fila["sheet_name"])
            payload = fila.get("payload") or {}
            empresa = str(fila.get("company_id") or _campo(payload, "ID_EMPRESA") or "").strip().upper()
            registro = fila.get("record_id") or _campo(payload, COLUMNA_ID.get(hoja, ""))
            if hoja not in HOJAS_ESCRITURA or not empresa or not registro:
                continue
            # Solo claves únicas: las colisiones quedan fuera (solo lectura).
            if (hoja, empresa, str(registro).strip()) not in claves:
                continue
            cur.execute(
                "INSERT INTO operational_rows "
                "(sheet_name, company_id, row_id, payload, revision, updated_by) "
                "VALUES (%s, %s, %s, %s, 1, 'carga_inicial') "
                "ON CONFLICT (sheet_name, company_id, row_id) DO NOTHING",
                (hoja, empresa, str(registro).strip(), psycopg.types.json.Jsonb(payload)),
            )
            escritas += cur.rowcount
    conn.commit()
    return escritas


def _conteo_destino(conn) -> dict:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT sheet_name || '|' || company_id, count(*) FROM operational_rows "
            "WHERE deleted_at IS NULL GROUP BY 1"
        )
        return {clave: int(total) for clave, total in cur.fetchall()}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--dsn", default="")
    parser.add_argument("--apply", action="store_true", help="Escribe (por defecto solo dry-run).")
    parser.add_argument("--si-es-prueba", action="store_true",
                        help="Confirmación explícita para escribir en la base de prueba.")
    parser.add_argument("--report", default="")
    args = parser.parse_args()

    if not args.dsn:
        print("Falta --dsn (no se toca ninguna base). Use el DSN de prueba autorizado.")
        return 2

    error_dsn = exigir_dsn_autorizado(args.dsn)
    if error_dsn:
        print(error_dsn)
        return 2

    if args.apply and not args.si_es_prueba:
        print("Para escribir se requiere --si-es-prueba (confirmación explícita).")
        return 2

    import psycopg

    with psycopg.connect(args.dsn) as conn:
        filas = _leer_snapshot(conn, args.batch_id)
        plan = plan_de_carga(filas)
        claves = claves_editables(filas)

        informe = {
            "batch_id": args.batch_id,
            "modo": "apply" if args.apply else "dry-run",
            "filas_leidas": len(filas),
            "claves_editables": len(claves),
            "plan": plan,
        }

        if args.apply:
            informe["filas_escritas"] = _aplicar(conn, filas, claves)
        else:
            informe["filas_escritas"] = 0

        conteo = _conteo_destino(conn)
        fuente = {
            clave: {"cargables": datos["cargables"]} for clave, datos in plan.items()
        }
        informe["reconciliacion"] = evaluar_reconciliacion(fuente, conteo)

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
