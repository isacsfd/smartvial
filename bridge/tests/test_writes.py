"""Pruebas de `POST /writes/{sheet_name}` (Fase C).

Cubren: creación, actualización, eliminación, idempotencia (duplicados),
control de concurrencia, validación, aislamiento por empresa, autorización,
errores parciales y no regresión del snapshot.
"""

from __future__ import annotations

from uuid import uuid4


def operacion(op, row_id, payload=None, expected_revision=None, operation_id=None):
    cuerpo = {
        "operation_id": str(operation_id or uuid4()),
        "op": op,
        "row_id": row_id,
        "payload": payload if payload is not None else {"ID_EMPRESA": "EMPRESA1"},
    }
    if expected_revision is not None:
        cuerpo["expected_revision"] = expected_revision
    return cuerpo


def escribir(client, headers, operaciones, company_id="EMPRESA1", sheet="Vehiculos"):
    return client.post(
        f"/writes/{sheet}",
        json={"company_id": company_id, "operations": operaciones},
        headers=headers,
    )


def test_writes_insert_update_delete(client, auth_headers):
    r = escribir(client, auth_headers, [operacion("insert", "V1", {"ID_EMPRESA": "EMPRESA1", "PLACA": "AAA"})])
    assert r.status_code == 200
    assert r.json()["results"][0]["status"] == "applied"
    assert r.json()["results"][0]["revision"] == 1

    r = escribir(client, auth_headers, [operacion("update", "V1", {"ID_EMPRESA": "EMPRESA1", "PLACA": "BBB"}, expected_revision=1)])
    assert r.json()["results"][0]["status"] == "applied"
    assert r.json()["results"][0]["revision"] == 2

    r = escribir(client, auth_headers, [operacion("delete", "V1")])
    assert r.json()["results"][0]["status"] == "applied"
    assert r.json()["results"][0]["revision"] == 3

    r = escribir(client, auth_headers, [operacion("update", "V1", {"ID_EMPRESA": "EMPRESA1"}, expected_revision=3)])
    assert r.json()["results"][0]["status"] == "conflict"


def test_writes_duplicado_idempotente(client, auth_headers):
    op_id = uuid4()
    primera = escribir(client, auth_headers, [operacion("insert", "V9", {"ID_EMPRESA": "EMPRESA1"}, operation_id=op_id)])
    segunda = escribir(client, auth_headers, [operacion("insert", "V9", {"ID_EMPRESA": "EMPRESA1"}, operation_id=op_id)])
    assert primera.json()["results"][0]["status"] == "applied"
    assert segunda.json()["results"][0]["status"] == "duplicate"
    assert segunda.json()["results"][0]["revision"] == 1
    assert segunda.json()["applied"] == 0


def test_writes_conflicto_de_concurrencia(client, auth_headers):
    escribir(client, auth_headers, [operacion("insert", "V2", {"ID_EMPRESA": "EMPRESA1"})])
    r = escribir(client, auth_headers, [operacion("update", "V2", {"ID_EMPRESA": "EMPRESA1"}, expected_revision=7)])
    assert r.json()["results"][0]["status"] == "conflict"
    assert "revision" in r.json()["results"][0]["detail"]


def test_writes_validacion(client, auth_headers):
    r = escribir(client, auth_headers, [operacion("insert", "V3", {"ID_EMPRESA": "EMPRESA2"})])
    assert r.json()["results"][0]["status"] == "invalid"
    assert "no pertenece" in r.json()["results"][0]["detail"]

    r = escribir(client, auth_headers, [operacion("insert", "V3", {})])
    assert r.json()["results"][0]["status"] == "invalid"

    r = escribir(client, auth_headers, [operacion("insert", "V3", {"ID_EMPRESA": "EMPRESA1", "A": 1, "B": 2, "C": 3, "D": 4})])
    assert r.json()["results"][0]["status"] == "invalid"

    r = client.post("/writes/Vehiculos", json={"company_id": "", "operations": [operacion("insert", "V4")]}, headers=auth_headers)
    assert r.status_code == 422


def test_writes_hojas_y_autorizacion(client, auth_headers):
    assert escribir(client, auth_headers, [operacion("insert", "X1")], sheet="Empresas").status_code == 400
    assert escribir(client, auth_headers, [operacion("insert", "X1")], sheet="Usuarios").status_code == 400
    assert escribir(client, auth_headers, [operacion("insert", "X1")], sheet="NoExiste").status_code == 400
    sin_token = client.post(
        "/writes/Vehiculos",
        json={"company_id": "EMPRESA1", "operations": [operacion("insert", "V5")]},
    )
    assert sin_token.status_code == 401


def test_writes_aislamiento_por_empresa(client, auth_headers):
    escribir(client, auth_headers, [operacion("insert", "V7", {"ID_EMPRESA": "EMPRESA1"})], company_id="EMPRESA1")
    escribir(client, auth_headers, [operacion("insert", "V7", {"ID_EMPRESA": "EMPRESA2"})], company_id="EMPRESA2")
    # Cada empresa conserva su propia revisión y su propio payload.
    r1 = escribir(client, auth_headers, [operacion("update", "V7", {"ID_EMPRESA": "EMPRESA1"}, expected_revision=1)], company_id="EMPRESA1")
    assert r1.json()["results"][0]["status"] == "applied"
    assert "EMPRESA1" in r1.json()["company_id"]


def test_writes_errores_parciales(client, auth_headers):
    cuerpo = [
        operacion("insert", "V8", {"ID_EMPRESA": "EMPRESA1"}),
        operacion("update", "NO-EXISTE", {"ID_EMPRESA": "EMPRESA1"}),
        operacion("insert", "V8B", {"ID_EMPRESA": "EMPRESA2"}),
    ]
    r = escribir(client, auth_headers, cuerpo)
    estados = [fila["status"] for fila in r.json()["results"]]
    assert estados == ["applied", "conflict", "invalid"]
    assert r.json()["applied"] == 1
    # El orden de la respuesta respeta el orden de la solicitud.
    assert r.json()["results"][0]["operation_id"] == cuerpo[0]["operation_id"]


def test_writes_no_toca_el_snapshot(client, auth_headers, repo):
    repo.batches["b1"] = {"spreadsheet_id": "ss", "status": "validated", "notes": None}
    repo.active_batch = "b1"
    repo.rows[("b1", "Vehiculos", 2)] = {"company_id": "EMPRESA1", "payload": {"PLACA": "ORIGINAL"}}
    escribir(client, auth_headers, [operacion("insert", "V1", {"ID_EMPRESA": "EMPRESA1", "PLACA": "NUEVO"})])
    assert repo.rows[("b1", "Vehiculos", 2)]["payload"]["PLACA"] == "ORIGINAL"
