"""Humo local de los tres endpoints con el repositorio en memoria (sin DB real).

Uso: python scripts/smoke_endpoints.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

os.environ.setdefault("BRIDGE_TOKEN", "token-de-prueba")
os.environ.setdefault("ENVIRONMENT", "development")

from fastapi.testclient import TestClient  # noqa: E402

from src.main import app, get_repo  # noqa: E402
from tests.conftest import FakeRepository, TOKEN  # noqa: E402


def main() -> int:
    repo = FakeRepository()
    app.dependency_overrides[get_repo] = lambda: repo
    cliente = TestClient(app)
    headers = {"X-Bridge-Token": TOKEN}

    repo.batches["b1"] = {"spreadsheet_id": "ss", "status": "validated", "notes": None}
    repo.active_batch = "b1"
    repo.rows[("b1", "Vehiculos", 2)] = {
        "company_id": "EMPRESA1",
        "payload": {"ESTADO": "ACTIVO", "PLACA": "AAA", "SOAT_VENCE": "2026-10-25", "ID_VEHICULO": "V1"},
    }

    print("GET /health                          ->", cliente.get("/health").status_code)
    resumen = cliente.get("/summary/company/EMPRESA1", headers=headers)
    print("GET /summary/company/EMPRESA1        ->", resumen.status_code,
          resumen.json()["operacion"]["vehiculos"], "alertas:", resumen.json()["alertas"]["total"])
    empresa = cliente.get("/reads/Vehiculos?company_id=EMPRESA1", headers=headers)
    print("GET /reads/Vehiculos (empresa)       ->", empresa.status_code,
          len(empresa.json()["rows"]), "fila(s)")
    plataforma = cliente.get("/reads/Vehiculos?scope=platform", headers=headers)
    print("GET /reads/Vehiculos (platform)      ->", plataforma.status_code,
          "total", plataforma.json()["total"])
    escritura = cliente.post(
        "/writes/Vehiculos",
        headers=headers,
        json={
            "company_id": "EMPRESA1",
            "operations": [
                {
                    "operation_id": "11111111-1111-1111-1111-111111111111",
                    "op": "insert",
                    "row_id": "V9",
                    "payload": {"ID_EMPRESA": "EMPRESA1", "PLACA": "NUEVA"},
                }
            ],
        },
    )
    print("POST /writes/Vehiculos (insert)      ->", escritura.status_code,
          escritura.json()["results"][0])
    repetida = cliente.post(
        "/writes/Vehiculos",
        headers=headers,
        json={
            "company_id": "EMPRESA1",
            "operations": [
                {
                    "operation_id": "11111111-1111-1111-1111-111111111111",
                    "op": "insert",
                    "row_id": "V9",
                    "payload": {"ID_EMPRESA": "EMPRESA1", "PLACA": "NUEVA"},
                }
            ],
        },
    )
    print("POST /writes/Vehiculos (duplicada)   ->", repetida.status_code,
          repetida.json()["results"][0]["status"])
    prohibida = cliente.post(
        "/writes/Empresas",
        headers=headers,
        json={"company_id": "EMPRESA1", "operations": [
            {"operation_id": "22222222-2222-2222-2222-222222222222", "op": "insert", "row_id": "E1", "payload": {"ID_EMPRESA": "EMPRESA1"}}
        ]},
    )
    print("POST /writes/Empresas (prohibida)    ->", prohibida.status_code)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
