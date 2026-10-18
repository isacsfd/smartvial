"""Pruebas del auditor de identidad Fase 0 (fixtures, sin base de datos)."""

from scripts.auditoria_identidad_fase0 import auditar


def fila(tipo, id_diagnostico, criterio, empresa="EMPRESA1", record_id=None):
    payload = {"TIPO": tipo, "ID_DIAGNOSTICO": id_diagnostico}
    if criterio is not None:
        payload["CODIGO_CRITERIO"] = criterio
    return {
        "company_id": empresa,
        "record_id": record_id if record_id is not None else id_diagnostico,
        "payload": payload,
    }


def test_historico_con_identidad_antigua_compartida():
    # Contrato ANTIGUO: cabecera e hijos con el mismo record_id.
    res = auditar([
        fila("INICIAL", "D1", None),
        fila("INICIAL_ITEM", "D1", "C1"),
        fila("INICIAL_ITEM", "D1", "C2"),
    ])
    assert res["conteos_por_tipo"] == {"INICIAL": 1, "INICIAL_ITEM": 2}
    compartidas = res["identidad_antigua_compartida"]
    assert len(compartidas) == 1 and compartidas[0]["record_id"] == "D1" and compartidas[0]["filas"] == 3
    assert res["unica_por_hoja_empresa"] is True  # la clave NUEVA sí es única
    assert res["decision_manual_requerida"] is True


def test_colision_clave_nueva_requiere_decision():
    res = auditar([
        fila("INICIAL_ITEM", "D1", "C1"),
        fila("INICIAL_ITEM", "D1", "C1"),
    ])
    assert res["colisiones_clave_nueva"][0]["clave"] == ["Diagnosticos", "EMPRESA1", "D1:C1"]
    assert res["unica_por_hoja_empresa"] is False
    assert res["decision_manual_requerida"] is True


def test_rechazadas_con_motivo():
    res = auditar([
        fila("INICIAL_ITEM", "D1", ""),           # criterio vacío
        fila("INICIAL", "", None),                # id ausente
        fila("OTRO", "D2", "C1"),                 # tipo desconocido
        fila("INICIAL", "D3", None, empresa=""),  # empresa ausente
    ])
    motivos = sorted(r["motivo"] for r in res["rechazadas"])
    assert len(res["rechazadas"]) == 4
    assert any("CODIGO_CRITERIO" in m for m in motivos)
    assert any("ID_DIAGNOSTICO" in m for m in motivos)
    assert any("TIPO" in m for m in motivos)
    assert any("empresa" in m for m in motivos)
    assert res["conteos_por_tipo"]["OTRO"] == 1


def test_conflicto_con_operational_rows():
    res = auditar(
        [fila("INICIAL", "D1", None)],
        claves_operativas={("Diagnosticos", "EMPRESA1", "D1")},
    )
    assert res["conflictos_con_operational_rows"] == [{"clave": ["Diagnosticos", "EMPRESA1", "D1"]}]
    assert res["decision_manual_requerida"] is True


def test_sin_operational_rows_no_hay_conflictos():
    res = auditar([fila("INICIAL", "D1", None)])
    assert res["conflictos_con_operational_rows"] == []
    assert res["claves_nuevas_unicas"] == 1
    assert res["plan_ejecucion"][0].startswith("1)")