"""Consistencia entre empresa, plataforma y resumen sobre la vista unificada."""

from __future__ import annotations

from uuid import uuid4


def preparar(repo):
    repo.batches["b1"] = {"spreadsheet_id": "ss", "status": "validated", "notes": None}
    repo.active_batch = "b1"
    for numero, (empresa, registro, placa, estado) in enumerate(
        [
            ("EMPRESA1", "V1", "A1", "ACTIVO"),
            ("EMPRESA1", "V2", "A2", "INACTIVO"),
            ("EMPRESA2", "Z1", "B1", "ACTIVO"),
            ("EMPRESA2", "Z2", "B2", "ACTIVO"),
        ],
        start=2,
    ):
        repo.rows[("b1", "Vehiculos", numero)] = {
            "company_id": empresa,
            "record_id": registro,
            "payload": {"ID_EMPRESA": empresa, "ID_VEHICULO": registro, "PLACA": placa, "ESTADO": estado},
        }


def test_vista_identica_en_empresa_plataforma_y_resumen(client, auth_headers, repo):
    preparar(repo)
    # Escritura: actualiza V1 y borra Z2.
    client.post(
        "/writes/Vehiculos",
        json={"company_id": "EMPRESA1", "operations": [
            {"operation_id": str(uuid4()), "op": "update", "row_id": "V1", "expected_revision": 1,
             "payload": {"ID_EMPRESA": "EMPRESA1", "ID_VEHICULO": "V1", "PLACA": "A1X", "ESTADO": "ACTIVO"}}
        ]},
        headers=auth_headers,
    )
    client.post(
        "/writes/Vehiculos",
        json={"company_id": "EMPRESA2", "operations": [
            {"operation_id": str(uuid4()), "op": "delete", "row_id": "Z2", "payload": {}}
        ]},
        headers=auth_headers,
    )

    empresa1 = client.get("/reads/Vehiculos?company_id=EMPRESA1", headers=auth_headers).json()["rows"]
    empresa2 = client.get("/reads/Vehiculos?company_id=EMPRESA2", headers=auth_headers).json()["rows"]
    plataforma = client.get("/reads/Vehiculos?scope=platform&limit=100", headers=auth_headers).json()

    assert len(empresa1) == 2 and len(empresa2) == 1
    assert plataforma["total"] == len(empresa1) + len(empresa2) == 3
    assert [f["company_id"] for f in plataforma["rows"]] == ["EMPRESA1", "EMPRESA1", "EMPRESA2"]
    # Orden estable: snapshot por fila y luego las operativas nuevas/editadas.
    assert [(f["row_id"], f["origin"]) for f in empresa1] == [
        ("V2", "snapshot"),
        ("V1", "operational"),
    ]
    assert [(f["row_id"], f["origin"]) for f in empresa2] == [("Z1", "snapshot")]

    resumen1 = client.get("/summary/company/EMPRESA1", headers=auth_headers).json()
    resumen2 = client.get("/summary/company/EMPRESA2", headers=auth_headers).json()
    assert resumen1["operacion"]["vehiculos"]["total"] == len(empresa1)
    assert resumen1["operacion"]["vehiculos"]["activos"] == 1
    assert resumen2["operacion"]["vehiculos"]["total"] == len(empresa2)
    assert resumen1["filas_por_hoja"]["Vehiculos"] == len(empresa1)


def test_paginacion_recorre_exactamente_la_vista(client, auth_headers, repo):
    preparar(repo)
    recogidas = []
    offset = 0
    while True:
        pagina = client.get(
            f"/reads/Vehiculos?scope=platform&limit=1&offset={offset}",
            headers=auth_headers,
        ).json()
        recogidas.extend(pagina["rows"])
        if pagina["next_offset"] is None:
            assert pagina["total"] == len(recogidas)
            break
        offset = pagina["next_offset"]
    assert [(f["company_id"], f["row_id"]) for f in recogidas] == [
        ("EMPRESA1", "V1"),
        ("EMPRESA1", "V2"),
        ("EMPRESA2", "Z1"),
        ("EMPRESA2", "Z2"),
    ]


def test_resumen_incluye_pesv_y_nivel_sigue_en_gas(client, auth_headers, repo):
    preparar(repo)
    resumen = client.get("/summary/company/EMPRESA1", headers=auth_headers).json()
    # PESV ya está en la vista unificada; el nivel lo aporta Apps Script (Sheets).
    assert resumen["pesv"]["totalPasos"] == 24
    assert resumen["pesv"]["nivel"] is None
    assert "operacion" in resumen and "alertas" in resumen
