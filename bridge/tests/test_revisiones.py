"""Auditoría de revisiones, conflictos y log de operaciones (Fase D.1)."""

from __future__ import annotations

from uuid import uuid4


def preparar(repo):
    repo.batches["b1"] = {"spreadsheet_id": "ss", "status": "validated", "notes": None}
    repo.active_batch = "b1"
    repo.rows[("b1", "Vehiculos", 2)] = {
        "company_id": "EMPRESA1",
        "record_id": "V1",
        "payload": {"ID_EMPRESA": "EMPRESA1", "ID_VEHICULO": "V1", "PLACA": "ORIGINAL", "ESTADO": "ACTIVO"},
    }


def escribir(client, headers, operaciones):
    return client.post(
        "/writes/Vehiculos",
        json={"company_id": "EMPRESA1", "operations": operaciones},
        headers=headers,
    ).json()


def op(operacion, row_id, payload=None, expected=None, op_id=None):
    cuerpo = {
        "operation_id": str(op_id or uuid4()),
        "op": operacion,
        "row_id": row_id,
        "payload": payload if payload is not None else {"ID_EMPRESA": "EMPRESA1", "ID_VEHICULO": row_id, "PLACA": "X", "ESTADO": "ACTIVO"},
    }
    if expected is not None:
        cuerpo["expected_revision"] = expected
    return cuerpo


def leer(client, headers):
    return client.get("/reads/Vehiculos?company_id=EMPRESA1", headers=headers).json()["rows"]


def test_revision_incorrecta_no_modifica_registro_ni_log(client, auth_headers, repo):
    preparar(repo)
    op_id = uuid4()
    escribir(client, auth_headers, [op("update", "V1", payload={"ID_EMPRESA": "EMPRESA1", "PLACA": "NO", "ESTADO": "ACTIVO"}, expected=9, op_id=op_id)])
    filas = leer(client, auth_headers)
    assert filas[0]["payload"]["PLACA"] == "ORIGINAL"
    assert filas[0]["origin"] == "snapshot"
    assert str(op_id) not in repo.write_log  # el conflicto no escribe en el log


def test_secuencia_completa_de_revisiones(client, auth_headers, repo):
    preparar(repo)
    # 1) primera edición de una fila del snapshot -> revisión 2
    escribir(client, auth_headers, [op("update", "V1", payload={"ID_EMPRESA": "EMPRESA1", "PLACA": "R2", "ESTADO": "ACTIVO"}, expected=1)])
    assert [f for f in leer(client, auth_headers) if f["row_id"] == "V1"][0]["revision"] == 2
    # 2) segunda edición -> revisión 3 (con expected correcto)
    escribir(client, auth_headers, [op("update", "V1", payload={"ID_EMPRESA": "EMPRESA1", "PLACA": "R3", "ESTADO": "ACTIVO"}, expected=2)])
    fila = [f for f in leer(client, auth_headers) if f["row_id"] == "V1"][0]
    assert fila["revision"] == 3 and fila["payload"]["PLACA"] == "R3"
    # 3) borrado lógico -> revisión 4 y oculto
    escribir(client, auth_headers, [op("delete", "V1", expected=3)])
    assert all(f["row_id"] != "V1" for f in leer(client, auth_headers))
    # 4) inserción independiente -> revisión 1
    escribir(client, auth_headers, [op("insert", "V9")])
    assert [f for f in leer(client, auth_headers) if f["row_id"] == "V9"][0]["revision"] == 1


def test_operation_id_repetido_no_reejecuta(client, auth_headers, repo):
    preparar(repo)
    op_id = uuid4()
    primera = escribir(client, auth_headers, [op("insert", "V8", op_id=op_id)])
    segunda = escribir(client, auth_headers, [op("insert", "V8", op_id=op_id)])
    assert primera["results"][0]["status"] == "applied"
    assert segunda["results"][0]["status"] == "duplicate"
    assert repo.write_log[str(op_id)]["revision"] == 1
    assert len([f for f in leer(client, auth_headers) if f["row_id"] == "V8"]) == 1


def test_snapshot_con_record_id_duplicado_es_solo_lectura(client, auth_headers, repo):
    preparar(repo)
    repo.rows[("b1", "Vehiculos", 5)] = {
        "company_id": "EMPRESA1",
        "record_id": "V1",  # duplicado del registro de la fila 2
        "payload": {"ID_EMPRESA": "EMPRESA1", "ID_VEHICULO": "V1", "PLACA": "DUPLICADA", "ESTADO": "ACTIVO"},
    }
    cuerpo = escribir(client, auth_headers, [op("update", "V1", payload={"ID_EMPRESA": "EMPRESA1", "PLACA": "NO", "ESTADO": "ACTIVO"}, expected=1)])
    assert cuerpo["results"][0]["status"] == "conflict"
    assert "ambiguo" in cuerpo["results"][0]["detail"]
    assert all(f["payload"]["PLACA"] != "NO" for f in leer(client, auth_headers))
