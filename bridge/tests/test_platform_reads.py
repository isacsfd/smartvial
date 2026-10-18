"""Pruebas de `GET /reads/{sheet_name}?scope=platform` (Fase C)."""

from __future__ import annotations


def sembrar(repo, empresa, numero, payload):
    repo.rows[("b1", "Vehiculos", numero)] = {
        "company_id": empresa,
        "payload": payload,
    }


def preparar(repo):
    repo.batches["b1"] = {"spreadsheet_id": "ss", "status": "validated", "notes": None}
    repo.active_batch = "b1"
    sembrar(repo, "EMPRESA1", 2, {"PLACA": "A1"})
    sembrar(repo, "EMPRESA1", 3, {"PLACA": "A2"})
    sembrar(repo, "EMPRESA2", 4, {"PLACA": "B1"})
    sembrar(repo, "EMPRESA2", 5, {"PLACA": "B2"})


def test_plataforma_paginacion(client, auth_headers, repo):
    preparar(repo)
    r = client.get(
        "/reads/Vehiculos?scope=platform&limit=2",
        headers=auth_headers,
    )
    assert r.status_code == 200
    cuerpo = r.json()
    assert cuerpo["scope"] == "platform"
    assert cuerpo["total"] == 4
    assert cuerpo["next_offset"] == 2
    assert [f["company_id"] for f in cuerpo["rows"]] == ["EMPRESA1", "EMPRESA1"]
    assert all("PLACA" in f["payload"] for f in cuerpo["rows"])

    r2 = client.get(
        "/reads/Vehiculos?scope=platform&limit=2&offset=2",
        headers=auth_headers,
    )
    assert [f["company_id"] for f in r2.json()["rows"]] == ["EMPRESA2", "EMPRESA2"]
    assert r2.json()["next_offset"] is None


def test_plataforma_validaciones(client, auth_headers, repo):
    preparar(repo)
    assert client.get("/reads/Vehiculos?scope=otro", headers=auth_headers).status_code == 422
    assert client.get("/reads/Vehiculos?scope=platform&limit=0", headers=auth_headers).status_code == 422
    assert client.get("/reads/Vehiculos?scope=platform&limit=501", headers=auth_headers).status_code == 422
    assert client.get("/reads/Empresas?scope=platform", headers=auth_headers).status_code == 400
    assert client.get("/reads/Usuarios?scope=platform", headers=auth_headers).status_code == 400


def test_plataforma_sin_lote_activo(client, auth_headers):
    r = client.get("/reads/Vehiculos?scope=platform", headers=auth_headers)
    assert r.status_code == 409


def test_lectura_empresa_no_cambia(client, auth_headers, repo):
    preparar(repo)
    # Sin company_id la ruta sigue siendo de empresa y exige el filtro.
    assert client.get("/reads/Vehiculos", headers=auth_headers).status_code == 422
    r = client.get("/reads/Vehiculos?company_id=EMPRESA1", headers=auth_headers)
    assert r.status_code == 200
    assert all(f["payload"]["PLACA"].startswith("A") for f in r.json()["rows"])
    assert "scope" not in r.json()
