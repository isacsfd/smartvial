/*
 * Arnés de equivalencia: ejecuta las funciones reales de Apps Script
 * (`obtenerResumenOperacionInterno_` y `generarAlertasEmpresa_`) en un
 * contexto `vm` con hojas falsas construidas desde un fixture JSON, y
 * devuelve por stdout el resultado que el puente debe reproducir.
 *
 * Uso: node validar_summary_gas.mjs <fixture.json> <carpeta-gas>
 *   (ejecutar con TZ=America/Bogota para imitar la zona de Apps Script)
 */

import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";

const [fixturePath, gasDir] = process.argv.slice(2);
if (!fixturePath || !gasDir) {
  console.error("Uso: node validar_summary_gas.mjs <fixture.json> <carpeta-gas>");
  process.exit(2);
}

const fixture = JSON.parse(fs.readFileSync(fixturePath, "utf8"));
const empresa = fixture.company_id;

/* Hojas falsas: cabeceras = unión ordenada de claves de payload por hoja. */
const hojas = {};
for (const fila of fixture.rows) {
  if (!hojas[fila.sheet]) hojas[fila.sheet] = {headers: [], grid: []};
  const hoja = hojas[fila.sheet];
  Object.keys(fila.payload).forEach((k) => {
    if (!hoja.headers.includes(k)) hoja.headers.push(k);
  });
}

function hojaFalsa(nombre) {
  const def = hojas[nombre];
  if (!def) return null;
  const grid = [def.headers.slice()];
  hojasGrid[nombre].forEach((fila) => grid.push(fila));
  return {
    getName: () => nombre,
    getLastRow() {
      let last = 0;
      grid.forEach((r, i) => {
        if (r.some((v) => v !== "" && v != null)) last = i + 1;
      });
      return last;
    },
    getLastColumn() {
      let last = 0;
      grid.forEach((r) =>
        r.forEach((v, c) => {
          if (v !== "" && v != null) last = Math.max(last, c + 1);
        })
      );
      return last;
    },
    getDataRange() {
      return this.getRange(1, 1, Math.max(1, this.getLastRow()), Math.max(1, this.getLastColumn()));
    },
    getRange(fila, col, numFilas, numCols) {
      if (numFilas === undefined) {
        return {
          getValues: () => [[grid[fila - 1] && grid[fila - 1][col - 1] !== undefined ? grid[fila - 1][col - 1] : ""]],
          getValue: () => (grid[fila - 1] && grid[fila - 1][col - 1] !== undefined ? grid[fila - 1][col - 1] : ""),
          setValue() { return this; }, setValues() { return this; },
          setBackground() { return this; }, setFontColor() { return this; },
          setFontWeight() { return this; }, setVerticalAlignment() { return this; },
        };
      }
      if (numCols === undefined) numCols = Math.max(1, (grid[0] || []).length - col + 1);
      return {
        getValues() {
          const out = [];
          for (let i = 0; i < numFilas; i++) {
            const row = grid[fila - 1 + i] || [];
            const a = [];
            for (let j = 0; j < numCols; j++) a.push(row[col - 1 + j] !== undefined ? row[col - 1 + j] : "");
            out.push(a);
          }
          return out;
        },
        setValues() { return this; },
        setBackground() { return this; }, setFontColor() { return this; },
        setFontWeight() { return this; }, setVerticalAlignment() { return this; },
      };
    },
    appendRow(arr) { grid.push(arr.slice()); },
    setFrozenRows() {},
  };
}

/* Filas por hoja, ya rellenadas al ancho de cabeceras. */
const hojasGrid = {};
Object.keys(hojas).forEach((nombre) => {
  const def = hojas[nombre];
  hojasGrid[nombre] = fixture.rows
    .filter((f) => f.sheet === nombre)
    .sort((a, b) => a.source_row_number - b.source_row_number)
    .map((f) => def.headers.map((h) => (f.payload[h] === undefined ? "" : f.payload[h])));
});
const hojasDef = hojas;

const sandbox = {
  console,
  Logger: {log() {}},
  PropertiesService: {
    getScriptProperties: () => ({getProperty: () => "", setProperty() {}, deleteProperty() {}}),
  },
  SpreadsheetApp: {
    openById: () => ({
      getSheetByName: (n) => (hojasDef[n] ? hojaFalsa(n) : null),
      insertSheet: () => null,
      getId: () => "ss-test",
    }),
    flush() {},
  },
  Session: {getScriptTimeZone: () => "America/Bogota"},
  Utilities: {
    formatDate: (fecha) => {
      const d = new Date(fecha);
      const p = (n) => String(n).padStart(2, "0");
      return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate());
    },
    getUuid: () => "uuid",
  },
  LockService: {getScriptLock: () => ({waitLock() {}, releaseLock() {}})},
  UrlFetchApp: {fetch() { throw new Error("sin red"); }},
  DriveApp: {getFolderById: () => ({})},
};
vm.createContext(sandbox);
const archivos = ["Código.js", "Operacion.js", "Gestion.js", "PESV.js", "LecturaPuenteNeon.js"];
vm.runInContext(
  archivos.map((a) => fs.readFileSync(path.join(gasDir, a), "utf8")).join("\n"),
  sandbox,
  {filename: "gas.js"}
);

const hoy = vm.runInContext("fechaSoloDia_(new Date())", sandbox);
const pad = (n) => String(n).padStart(2, "0");
const fechaCorte = hoy.getFullYear() + "-" + pad(hoy.getMonth() + 1) + "-" + pad(hoy.getDate());

const operacion = sandbox.obtenerResumenOperacionInterno_(empresa);
const alertas = sandbox.generarAlertasEmpresa_(empresa);

console.log(
  JSON.stringify({
    fecha_corte: fechaCorte,
    operacion,
    alertas: {
      total: alertas.length,
      criticas: alertas.filter((a) => a.prioridad === "CRITICA").length,
      proximas: alertas.filter((a) => a.prioridad === "PROXIMA").length,
      detalle: alertas.map((a) => ({
        tipo: a.tipo,
        entidad: a.entidad,
        idEntidad: a.idEntidad,
        fecha: a.fecha,
        diasRestantes: a.diasRestantes,
        prioridad: a.prioridad,
      })),
    },
  })
);
