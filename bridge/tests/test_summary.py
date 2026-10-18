"""Pruebas de `GET /summary/company/{company_id}` (Fase C).

Verifican los agregados mínimos del dashboard con las mismas reglas de
normalización de Apps Script, el aislamiento por empresa y los metadatos de
frescura (el snapshot no se presenta como dato actualizado).
"""

from __future__ import annotations

from datetime import date, timedelta


def fecha(dias: int) -> str:
    return (date.today() + timedelta(days=dias)).isoformat()


def sembrar(repo, hoja, empresa, numero, payload):
    repo.rows[("b1", hoja, numero)] = {"company_id": empresa, "payload": payload}


def preparar(repo):
    repo.batches["b1"] = {"spreadsheet_id": "ss", "status": "validated", "notes": None}
    repo.active_batch = "b1"

    sembrar(repo, "Vehiculos", "EMPRESA1", 2, {"ESTADO": "ACTIVO", "PLACA": "AAA", "ID_VEHICULO": "V1", "SOAT_VENCE": fecha(5), "RTM_VENCE": fecha(40)})
    sembrar(repo, "Vehiculos", "EMPRESA1", 3, {"ESTADO": "inactivo", "PLACA": "BBB", "SOAT_VENCE": fecha(-2)})
    sembrar(repo, "Vehiculos", "EMPRESA1", 4, {"ESTADO": "MANTENIMIENTO", "PLACA": "CCC"})
    sembrar(repo, "Conductores", "EMPRESA1", 2, {"ESTADO": "ACTIVO", "NOMBRES": "Ana", "APELLIDOS": "Díaz", "LICENCIA_VENCE": fecha(20)})
    sembrar(repo, "Inspecciones", "EMPRESA1", 2, {"ESTADO": "ABIERTA"})
    sembrar(repo, "Inspecciones", "EMPRESA1", 3, {"ESTADO": "cerrada"})
    sembrar(repo, "Mantenimientos", "EMPRESA1", 2, {"ESTADO": "PROGRAMADO", "PLACA": "AAA", "FECHA_PROGRAMADA": fecha(-1)})
    sembrar(repo, "Mantenimientos", "EMPRESA1", 3, {"ESTADO": "REALIZADO", "FECHA_PROGRAMADA": fecha(1)})
    sembrar(repo, "Siniestros", "EMPRESA1", 2, {"ESTADO": "EN_INVESTIGACION"})
    sembrar(repo, "Actividades", "EMPRESA1", 2, {"ESTADO": "PENDIENTE", "TITULO": "Capacitar", "FECHA_LIMITE": fecha(3)})
    sembrar(repo, "Actividades", "EMPRESA1", 3, {"ESTADO": "CUMPLIDA", "FECHA_LIMITE": fecha(3)})
    sembrar(repo, "Actividades", "EMPRESA1", 4, {"ESTADO": "PENDIENTE", "FECHA_LIMITE": "15/01/2026"})

    # PESV: un paso aplicable cumplido y otro no aplicable.
    sembrar(repo, "PESV", "EMPRESA1", 2, {"PASO": 1, "ESTADO": "CUMPLE", "APLICA_ACTUAL": "SI", "ID_REGISTRO": "P1"})
    sembrar(repo, "PESV", "EMPRESA1", 3, {"PASO": 2, "ESTADO": "EN_PROCESO", "APLICA_ACTUAL": "SI", "ID_REGISTRO": "P2"})
    sembrar(repo, "PESV", "EMPRESA1", 4, {"PASO": 3, "ESTADO": "CUMPLE", "APLICA_ACTUAL": "NO", "ID_REGISTRO": "P3"})

    # Otra empresa: no debe mezclarse (número de fila distinto para no pisar).
    sembrar(repo, "Vehiculos", "EMPRESA2", 9, {"ESTADO": "ACTIVO", "PLACA": "ZZZ", "SOAT_VENCE": fecha(-5)})


def test_resumen_agregados(client, auth_headers, repo):
    preparar(repo)
    r = client.get("/summary/company/EMPRESA1", headers=auth_headers)
    assert r.status_code == 200
    cuerpo = r.json()

    assert cuerpo["operacion"]["vehiculos"] == {
        "total": 3, "activos": 1, "mantenimiento": 1, "inactivos": 1,
    }
    assert cuerpo["operacion"]["conductores"] == {"total": 1, "activos": 1, "inactivos": 0}
    assert cuerpo["operacion"]["inspecciones"] == {"total": 2, "abiertas": 1}
    assert cuerpo["operacion"]["mantenimientos"] == {"total": 2, "pendientes": 1}
    assert cuerpo["operacion"]["siniestros"] == {"total": 1, "abiertos": 1}

    # SOAT de V1 (+5, CRITICA) y FECHA_PROGRAMADA del mantenimiento (-1, CRITICA);
    # licencia +20 PROXIMA; actividad +3 CRITICA; RTM +40 y fecha no ISO se ignoran.
    assert cuerpo["alertas"]["total"] == 4
    assert cuerpo["alertas"]["criticas"] == 3
    assert cuerpo["alertas"]["proximas"] == 1
    assert [a["diasRestantes"] for a in cuerpo["alertas"]["detalle"]] == sorted(
        a["diasRestantes"] for a in cuerpo["alertas"]["detalle"]
    )

    assert cuerpo["filas_por_hoja"]["Vehiculos"] == 3

    # PESV: 3 registros, 2 aplicables, 1 cumplido aplicable, 2 cumplidos totales.
    assert cuerpo["pesv"]["totalRegistros"] == 3
    assert cuerpo["pesv"]["aplicables"] == 2
    assert cuerpo["pesv"]["cumplidosAplicables"] == 1
    assert cuerpo["pesv"]["cumplimientoNormativo"] == 50.0
    assert cuerpo["pesv"]["preparacionIntegral"] == round(2 / 24 * 100, 2)
    assert cuerpo["pesv"]["nivel"] is None  # lo aporta Apps Script (Sheets)


def test_resumen_aislamiento_y_metadatos(client, auth_headers, repo):
    preparar(repo)
    cuerpo = client.get("/summary/company/empresa2", headers=auth_headers).json()
    assert cuerpo["company_id"] == "EMPRESA2"
    assert cuerpo["operacion"]["vehiculos"]["total"] == 1

    # El resumen usa la vista unificada: refleja escrituras y oculta borrados.
    assert cuerpo["vista"] == "unificada"
    assert cuerpo["escrituras_reflejadas"] is True
    assert cuerpo["batch_status"] == "validated"
    assert cuerpo["fecha_corte"]


def test_resumen_sin_lote_o_inexistente(client, auth_headers, repo):
    assert client.get("/summary/company/EMPRESA1", headers=auth_headers).status_code == 409
    r = client.get(
        "/summary/company/EMPRESA1?batch_id=00000000-0000-0000-0000-000000000000",
        headers=auth_headers,
    )
    assert r.status_code == 404
