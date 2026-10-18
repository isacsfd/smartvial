"""Pruebas de integración contra PostgreSQL aislado (se omiten sin base).

Se ejecutan solo si se cumplen AMBAS condiciones:
  - SMARTVIAL_TEST_DSN definido (DSN de prueba autorizado)
  - SMARTVIAL_PERMITIR_PRUEBA_REAL=1 (confirmación explícita)

Nunca apuntar a producción. Estas pruebas solo LEEN el snapshot del lote
indicado y operan sobre `operational_rows` con datos de ensayo propios.
"""

from __future__ import annotations

import os

import pytest

DSN = os.environ.get("SMARTVIAL_TEST_DSN", "")
PERMITIDO = os.environ.get("SMARTVIAL_PERMITIR_PRUEBA_REAL") == "1"

pytestmark = pytest.mark.skipif(
    not DSN or not PERMITIDO,
    reason="Requiere SMARTVIAL_TEST_DSN y SMARTVIAL_PERMITIR_PRUEBA_REAL=1.",
)


def test_tablas_de_fase_c_existen():
    import psycopg

    with psycopg.connect(DSN) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_name IN ('operational_rows', 'write_log')"
            )
            assert {fila[0] for fila in cur.fetchall()} == {"operational_rows", "write_log"}


def test_repositorio_unificado_contra_base_real():
    import psycopg

    from src.repository import PostgresRepository

    repo = PostgresRepository(DSN)
    with psycopg.connect(DSN) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT batch_id FROM active_migration WHERE singleton = TRUE")
            fila = cur.fetchone()
    if not fila or fila[0] is None:
        pytest.skip("La base de prueba no tiene lote activo.")
    lectura = repo.leer_filas_empresa("Vehiculos", "EMPRESA1")
    assert lectura["vista"] == "unificada"
    for registro in lectura["rows"]:
        assert registro["origin"] in ("snapshot", "operational")
