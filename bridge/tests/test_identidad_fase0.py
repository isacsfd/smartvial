"""Pruebas de identidad determinista para Diagnósticos (Fase 0)."""

from src.identity_fase0 import record_id_diagnostico, transformar_filas


def fila(tipo, id_diagnostico, criterio=None, empresa="EMPRESA1"):
    payload = {"TIPO": tipo, "ID_DIAGNOSTICO": id_diagnostico}
    if criterio is not None:
        payload["CODIGO_CRITERIO"] = criterio
    return {"company_id": empresa, "payload": payload}


def test_cabecera_usa_id_diagnostico():
    r = record_id_diagnostico({"TIPO": "INICIAL", "ID_DIAGNOSTICO": "D1"})
    assert r == {"status": "ok", "record_id": "D1", "motivo": ""}


def test_hijos_compuestos_por_criterio():
    r = record_id_diagnostico({"TIPO": "INICIAL_ITEM", "ID_DIAGNOSTICO": "D1", "CODIGO_CRITERIO": "C7"})
    assert r["status"] == "ok" and r["record_id"] == "D1:C7"


def test_dos_diagnosticos_con_criterios_iguales_no_colisionan():
    res = transformar_filas([
        fila("INICIAL", "D1"),
        fila("INICIAL_ITEM", "D1", "C1"),
        fila("INICIAL", "D2"),
        fila("INICIAL_ITEM", "D2", "C1"),
    ])
    assert res["unica_por_hoja_empresa"] is True
    assert [r["record_id"] for r in res["resultados"]] == ["D1", "D1:C1", "D2", "D2:C1"]


def test_criterio_vacio_o_ausente_rechazado():
    assert record_id_diagnostico({"TIPO": "INICIAL_ITEM", "ID_DIAGNOSTICO": "D1"})["status"] == "rechazada"
    assert record_id_diagnostico({"TIPO": "INICIAL_ITEM", "ID_DIAGNOSTICO": "D1", "CODIGO_CRITERIO": "  "})["status"] == "rechazada"


def test_id_diagnostico_ausente_rechazado():
    assert record_id_diagnostico({"TIPO": "INICIAL"})["status"] == "rechazada"
    assert record_id_diagnostico({"TIPO": "INICIAL_ITEM", "CODIGO_CRITERIO": "C1"})["status"] == "rechazada"


def test_tipo_desconocido_rechazado():
    r = record_id_diagnostico({"TIPO": "OTRO", "ID_DIAGNOSTICO": "D1"})
    assert r["status"] == "rechazada" and "TIPO" in r["motivo"]


def test_duplicados_reportados_como_colision():
    res = transformar_filas([
        fila("INICIAL_ITEM", "D1", "C1"),
        fila("INICIAL_ITEM", "D1", "C1"),
    ])
    assert res["unica_por_hoja_empresa"] is False
    assert res["colisiones"] == ["D1:C1"]
    assert res["resultados"][1]["status"] == "colision"


def test_fila_historica_sin_identidad_es_solo_lectura():
    assert record_id_diagnostico({"TIPO": "INICIAL", "ID_DIAGNOSTICO": ""})["status"] == "rechazada"


def test_reejecucion_idempotente():
    original = fila("INICIAL_ITEM", "D1", "C1")
    primera = record_id_diagnostico(original["payload"])
    compuesto = {"TIPO": "INICIAL_ITEM", "ID_DIAGNOSTICO": "D1", "CODIGO_CRITERIO": "C1"}
    assert record_id_diagnostico(compuesto) == primera


def test_empresa_ausente_rechazada():
    res = transformar_filas([fila("INICIAL", "D1", empresa="")])
    assert res["resultados"][0]["status"] == "rechazada"