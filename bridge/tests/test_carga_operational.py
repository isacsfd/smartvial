"""Pruebas (sin base de datos) del plan de carga y la reconciliación."""

from __future__ import annotations

from scripts.cargar_operational_rows import evaluar_reconciliacion, plan_de_carga


def fila(hoja, numero, empresa, payload, record_id=None):
    return {
        "sheet_name": hoja,
        "source_row_number": numero,
        "record_id": record_id,
        "company_id": empresa,
        "payload": payload,
    }


def test_plan_clasifica_y_fallback_de_row_id():
    plan = plan_de_carga(
        [
            fila("Vehiculos", 2, "EMPRESA1", {"ID_VEHICULO": "V1", "ID_EMPRESA": "EMPRESA1"}),
            fila("Vehiculos", 3, "EMPRESA1", {"PLACA": "SIN-ID", "ID_EMPRESA": "EMPRESA1"}),
            fila("Vehiculos", 4, "EMPRESA1", {"ID_VEHICULO": "V1", "ID_EMPRESA": "EMPRESA1"}),
            fila("Empresas", 2, "", {"ID_EMPRESA": "EMPRESA1"}),
            fila("Conductores", 2, "", {"ID_CONDUCTOR": "C1"}),
        ]
    )
    vehiculos = plan["Vehiculos|EMPRESA1"]
    assert vehiculos["total"] == 3
    # V1 aparece dos veces: colisión => ninguna de las dos es cargable.
    assert vehiculos["cargables"] == 0
    assert vehiculos["editables"] == 0
    assert vehiculos["colisiones_claves"] == 1
    assert vehiculos["colisiones_filas"] == 2
    assert vehiculos["sin_row_id"] == 1
    # Empresas no admite carga operativa; sin empresa tampoco.
    assert plan["Empresas|EMPRESA1"]["hoja_no_permitida"] == 1
    assert plan["Conductores|SIN_EMPRESA"]["sin_row_id"] == 1


def test_plan_clave_unica_es_editable():
    plan = plan_de_carga(
        [fila("Vehiculos", 2, "EMPRESA1", {"ID_VEHICULO": "V1", "ID_EMPRESA": "EMPRESA1"})]
    )
    assert plan["Vehiculos|EMPRESA1"]["editables"] == 1
    assert plan["Vehiculos|EMPRESA1"]["cargables"] == 1
    assert plan["Vehiculos|EMPRESA1"]["colisiones_claves"] == 0


def test_guardia_dsn_requiere_variable_autorizada(monkeypatch):
    from scripts.cargar_operational_rows import exigir_dsn_autorizado

    monkeypatch.delenv("SMARTVIAL_TEST_DSN", raising=False)
    assert exigir_dsn_autorizado("postgresql://x") is not None
    monkeypatch.setenv("SMARTVIAL_TEST_DSN", "postgresql://test")
    assert exigir_dsn_autorizado("postgresql://x") is not None
    assert exigir_dsn_autorizado("postgresql://test") is None


def test_reconciliacion_detecta_diferencias():
    fuente = {"Vehiculos|EMPRESA1": {"cargables": 3}, "Vehiculos|EMPRESA2": {"cargables": 1}}
    destino = {"Vehiculos|EMPRESA1": 3}
    informe = evaluar_reconciliacion(fuente, destino)
    assert informe["iguales"] is False
    faltantes = [d for d in informe["detalle"] if not d["coincide"]]
    assert faltantes[0]["clave"] == "Vehiculos|EMPRESA2"
    assert informe["detalle"][0]["fuente_cargable"] == 3


def test_reconciliacion_ok():
    fuente = {"Vehiculos|EMPRESA1": {"cargables": 2}}
    assert evaluar_reconciliacion(fuente, {"Vehiculos|EMPRESA1": 2})["iguales"] is True
