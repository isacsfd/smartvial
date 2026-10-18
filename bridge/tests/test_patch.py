"""Pruebas de la operación `patch` (merge parcial) del contrato /writes."""

from __future__ import annotations

from uuid import uuid4


def preparar(repo):
    repo.batches["b1"] = {"spreadsheet_id": "ss", "status": "validated", "notes": None}
    repo.active_batch = "b1"
    repo.rows[("b1", "Documentos", 2)] = {
        "company_id": "EMPRESA1",
        "record_id": "DOC1",
        "payload": {"ID_DOCUMENTO": "DOC1", "ID_EMPRESA": "EMPRESA1", "NOMBRE_DOCUMENTO": "Politica", "VERSION": 1, "ESTADO_DOCUMENTO": "ACTIVO", "APROBADO_POR": "", "PORCENTAJE_IA": 0},
    }


def escribir(client, headers, operaciones, empresa="EMPRESA1", sheet="Documentos"):
    return client.post(
        f"/writes/{sheet}",
        json={"company_id": empresa, "operations": operaciones},
        headers=headers,
    ).json()


def op(operacion, row_id, payload=None, expected=None, op_id=None):
    cuerpo = {
        "operation_id": str(op_id or uuid4()),
        "op": operacion,
        "row_id": row_id,
        "payload": payload if payload is not None else {},
    }
    if expected is not None:
        cuerpo["expected_revision"] = expected
    return cuerpo


def leer(client, headers):
    return client.get("/reads/Documentos?company_id=EMPRESA1", headers=headers).json()["rows"]


def test_patch_un_solo_campo_conserva_el_resto(client, auth_headers, repo):
    preparar(repo)
    r = escribir(client, auth_headers, [op("patch", "DOC1", {"NOMBRE_DOCUMENTO": "Politica v2"}, expected=1)])
    assert r["results"][0]["status"] == "applied"
    fila = [f for f in leer(client, auth_headers) if f["row_id"] == "DOC1"][0]
    assert fila["payload"]["NOMBRE_DOCUMENTO"] == "Politica v2"
    assert fila["payload"]["VERSION"] == 1 and fila["payload"]["ESTADO_DOCUMENTO"] == "ACTIVO"
    assert fila["revision"] == 2


def test_patch_null_explicito_sobrescribe(client, auth_headers, repo):
    preparar(repo)
    escribir(client, auth_headers, [op("patch", "DOC1", {"APROBADO_POR": None}, expected=1)])
    fila = [f for f in leer(client, auth_headers) if f["row_id"] == "DOC1"][0]
    assert fila["payload"]["APROBADO_POR"] is None


def test_patch_revision_obsoleta_rechazada(client, auth_headers, repo):
    preparar(repo)
    r = escribir(client, auth_headers, [op("patch", "DOC1", {"VERSION": 2}, expected=7)])
    assert r["results"][0]["status"] == "conflict"
    assert r["applied"] == 0
    fila = [f for f in leer(client, auth_headers) if f["row_id"] == "DOC1"][0]
    assert fila["payload"]["NOMBRE_DOCUMENTO"] == "Politica"


def test_patch_exige_expected_revision(client, auth_headers, repo):
    preparar(repo)
    r = escribir(client, auth_headers, [op("patch", "DOC1", {"VERSION": 2})])
    assert r["results"][0]["status"] == "invalid"


def test_patch_idempotente(client, auth_headers, repo):
    preparar(repo)
    op_id = uuid4()
    primera = escribir(client, auth_headers, [op("patch", "DOC1", {"VERSION": 2}, expected=1, op_id=op_id)])
    segunda = escribir(client, auth_headers, [op("patch", "DOC1", {"VERSION": 3}, expected=2, op_id=op_id)])
    assert primera["results"][0]["status"] == "applied"
    assert segunda["results"][0]["status"] == "duplicate"
    fila = [f for f in leer(client, auth_headers) if f["row_id"] == "DOC1"][0]
    assert fila["payload"]["VERSION"] == 2  # el reintento no reaplica


def test_patch_empresa_incorrecta_y_fila_ajena(client, auth_headers, repo):
    preparar(repo)
    r = escribir(client, auth_headers, [op("patch", "DOC1", {"ID_EMPRESA": "EMPRESA2", "VERSION": 9}, expected=1)])
    assert r["results"][0]["status"] == "invalid"
    r2 = escribir(client, auth_headers, [op("patch", "AJENA", {"VERSION": 9}, expected=1)], empresa="EMPRESA2")
    assert r2["results"][0]["status"] == "conflict"


def test_update_completo_no_cambia(client, auth_headers, repo):
    preparar(repo)
    escribir(client, auth_headers, [op("update", "DOC1", {"ID_DOCUMENTO": "DOC1", "NOMBRE_DOCUMENTO": "SoloEsto"}, expected=1)])
    fila = [f for f in leer(client, auth_headers) if f["row_id"] == "DOC1"][0]
    # update reemplaza: los campos no enviados desaparecen del payload.
    assert "ESTADO_DOCUMENTO" not in fila["payload"]
    assert fila["payload"]["NOMBRE_DOCUMENTO"] == "SoloEsto"


def test_versionado_documentos_lote_no_atomico(client, auth_headers, repo):
    preparar(repo)
    repo.rows[("b1", "Documentos", 3)] = {
        "company_id": "EMPRESA1",
        "record_id": "DOC2",
        "payload": {"ID_DOCUMENTO": "DOC2", "ID_EMPRESA": "EMPRESA1", "NOMBRE_DOCUMENTO": "Otra", "ES_VERSION_ACTUAL": "SI"},
    }
    r = escribir(client, auth_headers, [
        op("patch", "DOC1", {"ES_VERSION_ACTUAL": "NO"}, expected=1),
        op("patch", "DOC2", {"ES_VERSION_ACTUAL": "NO"}, expected=1),
        op("patch", "NO-EXISTE", {"ES_VERSION_ACTUAL": "NO"}, expected=1),
    ])
    estados = [x["status"] for x in r["results"]]
    assert estados == ["applied", "applied", "conflict"]  # sin atomicidad: los aplicados quedan
    for row_id in ("DOC1", "DOC2"):
        fila = [f for f in leer(client, auth_headers) if f["row_id"] == row_id][0]
        assert fila["payload"]["ES_VERSION_ACTUAL"] == "NO"
    assert all(f["row_id"] not in ("NO-EXISTE",) for f in leer(client, auth_headers))
