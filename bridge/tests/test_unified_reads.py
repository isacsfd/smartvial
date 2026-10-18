"""Fase D: lecturas unificadas snapshot + operational_rows.

Casos: snapshot intacto, inserción, actualización (sin duplicar), borrado
lógico (sin resucitar desde el snapshot), reintento idempotente, conflicto de
revisión, paginación/conteos, aislamiento por empresa y coherencia del resumen.
"""

from __future__ import annotations

from uuid import uuid4


def preparar(repo, extra_rows=None):
    repo.batches["b1"] = {"spreadsheet_id": "ss", "status": "validated", "notes": None}
    repo.active_batch = "b1"
    repo.rows[("b1", "Vehiculos", 2)] = {
        "company_id": "EMPRESA1",
        "record_id": "V1",
        "payload": {"ID_EMPRESA": "EMPRESA1", "ID_VEHICULO": "V1", "PLACA": "ORIGINAL", "ESTADO": "ACTIVO"},
    }
    repo.rows[("b1", "Vehiculos", 3)] = {
        "company_id": "EMPRESA1",
        "record_id": None,
        "payload": {"ID_EMPRESA": "EMPRESA1", "PLACA": "SIN-ID", "ESTADO": "ACTIVO"},
    }
    for fila in extra_rows or []:
        repo.rows[fila[0]] = fila[1]


def leer(client, auth_headers, empresa="EMPRESA1"):
    return client.get(f"/reads/Vehiculos?company_id={empresa}", headers=auth_headers).json()


def escribir(client, headers, operaciones, empresa="EMPRESA1"):
    return client.post(
        "/writes/Vehiculos",
        json={"company_id": empresa, "operations": operaciones},
        headers=headers,
    ).json()


def insert(op_id=None, row_id="V9", payload=None):
    return {
        "operation_id": str(op_id or uuid4()),
        "op": "insert",
        "row_id": row_id,
        "payload": payload or {"ID_EMPRESA": "EMPRESA1", "ID_VEHICULO": row_id, "PLACA": "NUEVA", "ESTADO": "ACTIVO"},
    }


def test_snapshot_intacto(client, auth_headers, repo):
    preparar(repo)
    filas = leer(client, auth_headers)["rows"]
    assert [f["origin"] for f in filas] == ["snapshot", "snapshot"]
    assert leer(client, auth_headers)["vista"] == "unificada"
    # La fila histórica sin identificador se conserva y es visible.
    assert any(f["row_id"] is None and f["payload"]["PLACA"] == "SIN-ID" for f in filas)


def test_insercion_nueva(client, auth_headers, repo):
    preparar(repo)
    cuerpo = escribir(client, auth_headers, [insert(row_id="V9")])
    assert cuerpo["results"][0]["status"] == "applied"

    filas = leer(client, auth_headers)["rows"]
    placas = [f["payload"]["PLACA"] for f in filas]
    assert placas == ["ORIGINAL", "SIN-ID", "NUEVA"]
    nueva = filas[-1]
    assert nueva["origin"] == "operational" and nueva["row_id"] == "V9"


def test_actualizacion_reemplaza_sin_duplicar(client, auth_headers, repo):
    preparar(repo)
    cuerpo = escribir(client, auth_headers, [
        {"operation_id": str(uuid4()), "op": "update", "row_id": "V1", "expected_revision": 1,
         "payload": {"ID_EMPRESA": "EMPRESA1", "ID_VEHICULO": "V1", "PLACA": "EDITADA", "ESTADO": "ACTIVO"}}
    ])
    assert cuerpo["results"][0]["status"] == "applied"

    filas = leer(client, auth_headers)["rows"]
    coincidencias = [f for f in filas if f["row_id"] == "V1"]
    assert len(coincidencias) == 1
    assert coincidencias[0]["payload"]["PLACA"] == "EDITADA"
    assert coincidencias[0]["origin"] == "operational"
    assert coincidencias[0]["revision"] == 2


def test_borrado_logico_no_reaparece(client, auth_headers, repo):
    preparar(repo)
    escribir(client, auth_headers, [
        {"operation_id": str(uuid4()), "op": "update", "row_id": "V1", "expected_revision": 1,
         "payload": {"ID_EMPRESA": "EMPRESA1", "ID_VEHICULO": "V1", "PLACA": "EDITADA", "ESTADO": "ACTIVO"}}
    ])
    escribir(client, auth_headers, [
        {"operation_id": str(uuid4()), "op": "delete", "row_id": "V1", "payload": {}}
    ])
    filas = leer(client, auth_headers)["rows"]
    assert all(f["row_id"] != "V1" for f in filas)
    assert all(f["payload"]["PLACA"] != "ORIGINAL" for f in filas)
    # El resumen tampoco debe contar el vehículo eliminado.
    resumen = client.get("/summary/company/EMPRESA1", headers=auth_headers).json()
    assert resumen["operacion"]["vehiculos"]["total"] == 1


def test_reintento_idempotente(client, auth_headers, repo):
    preparar(repo)
    op_id = uuid4()
    primera = escribir(client, auth_headers, [insert(op_id=op_id, row_id="V8")])
    segunda = escribir(client, auth_headers, [insert(op_id=op_id, row_id="V8")])
    assert primera["results"][0]["status"] == "applied"
    assert segunda["results"][0]["status"] == "duplicate"
    filas = leer(client, auth_headers)["rows"]
    assert len([f for f in filas if f["row_id"] == "V8"]) == 1


def test_conflicto_de_revision_no_cambia_lecturas(client, auth_headers, repo):
    preparar(repo)
    cuerpo = escribir(client, auth_headers, [
        {"operation_id": str(uuid4()), "op": "update", "row_id": "V1", "expected_revision": 5,
         "payload": {"ID_EMPRESA": "EMPRESA1", "ID_VEHICULO": "V1", "PLACA": "NO-DEBE", "ESTADO": "ACTIVO"}}
    ])
    assert cuerpo["results"][0]["status"] == "conflict"
    filas = leer(client, auth_headers)["rows"]
    assert filas[0]["payload"]["PLACA"] == "ORIGINAL"


def test_paginacion_y_conteos_unificados(client, auth_headers, repo):
    preparar(repo, extra_rows=[
        (("b1", "Vehiculos", 4), {"company_id": "EMPRESA2", "record_id": "Z1",
                                  "payload": {"ID_EMPRESA": "EMPRESA2", "PLACA": "Z1", "ESTADO": "ACTIVO"}}),
    ])
    escribir(client, auth_headers, [insert(row_id="V7")], empresa="EMPRESA1")

    pagina1 = client.get("/reads/Vehiculos?scope=platform&limit=2", headers=auth_headers).json()
    pagina2 = client.get("/reads/Vehiculos?scope=platform&limit=2&offset=2", headers=auth_headers).json()
    assert pagina1["total"] == 4  # 3 snapshot + 1 operativa
    assert len(pagina1["rows"]) == 2 and pagina1["next_offset"] == 2
    assert pagina2["next_offset"] is None
    claves = [
        (f["company_id"], f["row_id"], f["origin"])
        for f in pagina1["rows"] + pagina2["rows"]
    ]
    assert claves == [
        ("EMPRESA1", "V1", "snapshot"),
        ("EMPRESA1", None, "snapshot"),
        ("EMPRESA1", "V7", "operational"),
        ("EMPRESA2", "Z1", "snapshot"),
    ]


def test_aislamiento_entre_empresas(client, auth_headers, repo):
    preparar(repo)
    escribir(client, auth_headers, [insert(row_id="V1", payload={"ID_EMPRESA": "EMPRESA2", "PLACA": "DFIRMA2"})], empresa="EMPRESA2")
    filas1 = leer(client, auth_headers, "EMPRESA1")["rows"]
    filas2 = leer(client, auth_headers, "EMPRESA2")["rows"]
    assert all(f["company_id"] == "EMPRESA1" for f in filas1)
    assert all(f["company_id"] == "EMPRESA2" for f in filas2)
    # El V1 de EMPRESA2 no altera el V1 (original) de EMPRESA1.
    assert filas1[0]["payload"]["PLACA"] == "ORIGINAL"
    assert filas2[0]["payload"]["PLACA"] == "DFIRMA2"


def test_resumen_consistente_con_lecturas(client, auth_headers, repo):
    preparar(repo)
    escribir(client, auth_headers, [insert(row_id="V6", payload={"ID_EMPRESA": "EMPRESA1", "PLACA": "N6", "ESTADO": "MANTENIMIENTO"})])
    filas = leer(client, auth_headers)["rows"]
    resumen = client.get("/summary/company/EMPRESA1", headers=auth_headers).json()
    assert resumen["operacion"]["vehiculos"]["total"] == len(filas)
    assert resumen["operacion"]["vehiculos"]["mantenimiento"] == 1
    assert resumen["filas_por_hoja"]["Vehiculos"] == len(filas)
