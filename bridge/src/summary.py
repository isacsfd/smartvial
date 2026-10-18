"""Agregados del resumen por empresa para `GET /summary/company/{company_id}`.

Calcula los indicadores mínimos del dashboard a partir del snapshot
(`legacy_sheet_rows.payload`). NO devuelve registros completos.

Reglas replicadas de Apps Script (documentadas aquí y verificables):
- `normalizarTexto_` (Código.js): trim + mayúsculas + sin diacríticos.
- `normalizarClave_`: texto normalizado con grupos no alfanuméricos -> "_".
- Estados (Operacion.js):
    vehiculo       INACTIVO | MANTENIMIENTO | (resto) ACTIVO
    conductor      INACTIVO | (resto) ACTIVO
    inspeccion     CERRADA | EN_SEGUIMIENTO | (resto) ABIERTA
    mantenimiento  PROGRAMADO | EN_PROCESO | REALIZADO | CANCELADO | (resto) PROGRAMADO
    siniestro      CERRADO | EN_INVESTIGACION | (resto) ABIERTO
- Conteos (Operacion.js `obtenerResumenOperacionInterno_`):
    inspecciones.abiertas    = estado != CERRADA
    mantenimientos.pendientes = estado no en (REALIZADO, CANCELADO)
    siniestros.abiertos      = estado != CERRADO
- Alertas (Gestion.js `generarAlertasEmpresa_` + `agregarAlertaVencimiento_`):
    vehiculos ACTIVO -> SOAT_VENCE y RTM_VENCE
    conductores ACTIVO -> LICENCIA_VENCE
    actividades estado no en (CERRADA, CUMPLIDA) -> FECHA_LIMITE
    mantenimientos estado en (PROGRAMADO, EN_PROCESO) -> FECHA_PROGRAMADA
  Solo se consideran fechas `yyyy-MM-dd` (igual que `parseFechaISO_`); una
  fecha en otro formato se ignora (mismo comportamiento del lado GAS).
  `dias = fecha - fecha_corte`; se descarta si `dias > 30`; prioridad
  CRITICA si `dias < 0` o `dias <= 7`, si no PROXIMA.

LIMITACIÓN CONOCIDA (bloqueo antes de activar): la equivalencia exacta con
Apps Script depende de que los formatos de fecha del payload (tal como los
guarda el importador) coincidan con `parseFechaISO_`, y de la zona horaria de
`fecha_corte`. Debe validarse con datos reales antes de usar este resumen en
producción (ver backend/DISENO_MIGRACION_NEON.md).
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from typing import Any, Iterable

_DIACRITICOS = re.compile(r"[\u0300-\u036f]")
_NO_ALFANUM = re.compile(r"[^A-Z0-9]+")
_FECHA_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def normalizar_texto(valor: Any) -> str:
    texto = str(valor if valor is not None else "").strip().upper()
    return _DIACRITICOS.sub("", unicodedata.normalize("NFD", texto))


def normalizar_clave(valor: Any) -> str:
    return _NO_ALFANUM.sub("_", normalizar_texto(valor))


def _token(valor: Any) -> str:
    return _NO_ALFANUM.sub("_", normalizar_texto(valor))


def _buscar(payload: dict[str, Any], claves: Iterable[str]) -> Any:
    indice = {normalizar_clave(k): v for k, v in payload.items()}
    for clave in claves:
        encontrado = indice.get(normalizar_clave(clave))
        if encontrado is not None and encontrado != "":
            return encontrado
    return ""


def estado_vehiculo(valor: Any) -> str:
    t = _token(valor)
    if t == "INACTIVO":
        return "INACTIVO"
    if t == "MANTENIMIENTO":
        return "MANTENIMIENTO"
    return "ACTIVO"


def estado_conductor(valor: Any) -> str:
    return "INACTIVO" if normalizar_texto(valor) == "INACTIVO" else "ACTIVO"


def estado_inspeccion(valor: Any) -> str:
    t = _token(valor)
    if t == "CERRADA":
        return "CERRADA"
    if t == "EN_SEGUIMIENTO":
        return "EN_SEGUIMIENTO"
    return "ABIERTA"


def estado_mantenimiento(valor: Any) -> str:
    t = _token(valor)
    if t in ("PROGRAMADO", "EN_PROCESO", "REALIZADO", "CANCELADO"):
        return t
    return "PROGRAMADO"


def estado_siniestro(valor: Any) -> str:
    t = _token(valor)
    if t == "CERRADO":
        return "CERRADO"
    if t == "EN_INVESTIGACION":
        return "EN_INVESTIGACION"
    return "ABIERTO"


def _fecha_iso(valor: Any) -> date | None:
    m = _FECHA_ISO.match(str(valor if valor is not None else "").strip())
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _agregar_alerta(
    salida: list[dict[str, Any]],
    corte: date,
    fecha_texto: Any,
    tipo: str,
    titulo: str,
    entidad: str,
    id_entidad: Any,
) -> None:
    fecha = _fecha_iso(fecha_texto)
    if fecha is None:
        return
    dias = (fecha - corte).days
    if dias > 30:
        return
    salida.append(
        {
            "tipo": tipo,
            "entidad": entidad,
            "idEntidad": str(id_entidad or ""),
            "titulo": titulo,
            "fecha": fecha.isoformat(),
            "diasRestantes": dias,
            "prioridad": "CRITICA" if dias < 0 or dias <= 7 else "PROXIMA",
        }
    )


def resumir_pesv(filas_pesv: list[dict[str, Any]]) -> dict[str, Any]:
    """Agregados de los 24 pasos PESV (reglas de `obtenerResumenPESVInterno_`).

    `nivel` queda en None a propósito: el nivel proviene de la clasificación
    (Empresas/clasificación en Sheets) y lo aporta Apps Script al fusionar.
    """
    estados = {"PENDIENTE", "EN_PROCESO", "PROCESO", "CUMPLE", "NO_CUMPLE"}

    def aplica(fila: dict) -> str:
        return normalizar_texto(_buscar(fila, ["APLICA_ACTUAL"])) or "PENDIENTE"

    def estado(fila: dict) -> str:
        t = _token(_buscar(fila, ["ESTADO"]))
        if t not in estados:
            return "PENDIENTE"
        return "EN_PROCESO" if t == "PROCESO" else t

    aplicables = [f for f in filas_pesv if aplica(f) == "SI"]
    cumple_aplicables = sum(1 for f in aplicables if estado(f) == "CUMPLE")
    cumple_total = sum(1 for f in filas_pesv if estado(f) == "CUMPLE")
    return {
        "totalRegistros": len(filas_pesv),
        "totalPasos": 24,
        "aplicables": len(aplicables),
        "cumplidosAplicables": cumple_aplicables,
        "cumplimientoNormativo": (
            round(cumple_aplicables / len(aplicables) * 100, 2) if aplicables else 0
        ),
        "preparacionIntegral": round(cumple_total / 24 * 100, 2),
        "nivel": None,
    }


def resumir_empresa(
    filas_por_hoja: dict[str, list[dict[str, Any]]],
    fecha_corte: date,
) -> dict[str, Any]:
    """Agregados del dashboard para una empresa (solo payloads de su empresa)."""
    vehiculos = filas_por_hoja.get("Vehiculos", [])
    conductores = filas_por_hoja.get("Conductores", [])
    inspecciones = filas_por_hoja.get("Inspecciones", [])
    mantenimientos = filas_por_hoja.get("Mantenimientos", [])
    siniestros = filas_por_hoja.get("Siniestros", [])
    actividades = filas_por_hoja.get("Actividades", [])

    estados_vehiculos = [estado_vehiculo(_buscar(f, ["ESTADO"])) for f in vehiculos]
    estados_conductores = [estado_conductor(_buscar(f, ["ESTADO"])) for f in conductores]
    estados_inspecciones = [estado_inspeccion(_buscar(f, ["ESTADO"])) for f in inspecciones]
    estados_mantenimientos = [
        estado_mantenimiento(_buscar(f, ["ESTADO"])) for f in mantenimientos
    ]
    estados_siniestros = [estado_siniestro(_buscar(f, ["ESTADO"])) for f in siniestros]

    alertas: list[dict[str, Any]] = []

    for fila, estado in zip(vehiculos, estados_vehiculos):
        if estado != "ACTIVO":
            continue
        placa = str(_buscar(fila, ["PLACA"]) or "")
        id_vehiculo = _buscar(fila, ["ID_VEHICULO", "ID"])
        _agregar_alerta(alertas, fecha_corte, _buscar(fila, ["SOAT_VENCE"]), "SOAT",
                        "Vehículo " + placa, "VEHICULO", id_vehiculo)
        _agregar_alerta(alertas, fecha_corte, _buscar(fila, ["RTM_VENCE"]), "RTM",
                        "Vehículo " + placa, "VEHICULO", id_vehiculo)

    for fila, estado in zip(conductores, estados_conductores):
        if estado != "ACTIVO":
            continue
        nombre = (
            str(_buscar(fila, ["NOMBRES"]) or "") + " " + str(_buscar(fila, ["APELLIDOS"]) or "")
        ).strip()
        _agregar_alerta(alertas, fecha_corte, _buscar(fila, ["LICENCIA_VENCE"]),
                        "Licencia de conducción", nombre, "CONDUCTOR",
                        _buscar(fila, ["ID_CONDUCTOR", "ID"]))

    for fila in actividades:
        if estado_mantenimiento(_buscar(fila, ["ESTADO"])) in ("REALIZADO", "CANCELADO"):
            continue
        estado = _token(_buscar(fila, ["ESTADO"]))
        if estado in ("CERRADA", "CUMPLIDA"):
            continue
        _agregar_alerta(alertas, fecha_corte, _buscar(fila, ["FECHA_LIMITE"]),
                        "Actividad PESV", str(_buscar(fila, ["TITULO"]) or ""),
                        "ACTIVIDAD", _buscar(fila, ["ID_ACTIVIDAD", "ID"]))

    for fila, estado in zip(mantenimientos, estados_mantenimientos):
        if estado not in ("PROGRAMADO", "EN_PROCESO"):
            continue
        _agregar_alerta(alertas, fecha_corte, _buscar(fila, ["FECHA_PROGRAMADA"]),
                        "Mantenimiento", "Vehículo " + str(_buscar(fila, ["PLACA"]) or ""),
                        "MANTENIMIENTO", _buscar(fila, ["ID_MANTENIMIENTO", "ID"]))

    alertas.sort(key=lambda a: a["diasRestantes"])

    return {
        "pesv": resumir_pesv(filas_por_hoja.get("PESV", [])),
        "operacion": {
            "vehiculos": {
                "total": len(vehiculos),
                "activos": estados_vehiculos.count("ACTIVO"),
                "mantenimiento": estados_vehiculos.count("MANTENIMIENTO"),
                "inactivos": estados_vehiculos.count("INACTIVO"),
            },
            "conductores": {
                "total": len(conductores),
                "activos": estados_conductores.count("ACTIVO"),
                "inactivos": estados_conductores.count("INACTIVO"),
            },
            "inspecciones": {
                "total": len(inspecciones),
                "abiertas": sum(1 for e in estados_inspecciones if e != "CERRADA"),
            },
            "mantenimientos": {
                "total": len(mantenimientos),
                "pendientes": sum(
                    1 for e in estados_mantenimientos if e not in ("REALIZADO", "CANCELADO")
                ),
            },
            "siniestros": {
                "total": len(siniestros),
                "abiertos": sum(1 for e in estados_siniestros if e != "CERRADO"),
            },
        },
        "alertas": {
            "total": len(alertas),
            "criticas": sum(1 for a in alertas if a["prioridad"] == "CRITICA"),
            "proximas": sum(1 for a in alertas if a["prioridad"] == "PROXIMA"),
            "detalle": alertas,
        },
        "filas_por_hoja": {hoja: len(filas) for hoja, filas in sorted(filas_por_hoja.items())},
    }


def hoy_utc() -> date:
    return datetime.utcnow().date()
