/* Pruebas del helper de identidad del importador (extraído y evaluado aislado). */
import fs from "node:fs"; import path from "node:path"; import vm from "node:vm";
import { fileURLToPath } from "node:url";
const __dirname = path.dirname(fileURLToPath(import.meta.url));
const fuente = fs.readFileSync(path.join(__dirname, "..", "importarSnapshotNeonPuente.js"), "utf8");
const inicio = fuente.indexOf("function recordIdPuentePorTipo_(");
if (inicio < 0) { console.error("helper no encontrado"); process.exit(2); }
let nivel = 0, fin = -1;
for (let i = fuente.indexOf("{", inicio); i < fuente.length; i++) {
  if (fuente[i] === "{") nivel++;
  else if (fuente[i] === "}") { nivel--; if (nivel === 0) { fin = i + 1; break; } }
}
const sandbox = {};
vm.createContext(sandbox);
vm.runInContext(fuente.slice(inicio, fin), sandbox);
const helper = sandbox.recordIdPuentePorTipo_;
let pass = 0, fail = 0;
function check(c, m) { if (c) pass++; else { fail++; console.error("FALLO: " + m); } }

check(helper("Diagnosticos", {TIPO: "INICIAL"}, "D1") === "D1", "INICIAL -> ID_DIAGNOSTICO");
check(helper("Diagnosticos", {TIPO: "INICIAL_ITEM", CODIGO_CRITERIO: "C7"}, "D1") === "D1:C7", "INICIAL_ITEM -> compuesto");
check(helper("Diagnosticos", {TIPO: "INICIAL_ITEM", CODIGO_CRITERIO: "C1"}, "D1") === "D1:C1" &&
      helper("Diagnosticos", {TIPO: "INICIAL_ITEM", CODIGO_CRITERIO: "C1"}, "D2") === "D2:C1", "criterios iguales en diagnosticos distintos no colisionan");
check(helper("Diagnosticos", {TIPO: "INICIAL_ITEM"}, "D1") === null, "criterio ausente -> null");
check(helper("Diagnosticos", {TIPO: "INICIAL_ITEM", CODIGO_CRITERIO: "  "}, "D1") === null, "criterio vacio -> null");
check(helper("Diagnosticos", {TIPO: "INICIAL"}, "") === null, "ID ausente -> null");
check(helper("Diagnosticos", {TIPO: "OTRO"}, "D1") === null, "tipo desconocido -> null");
check(helper("Vehiculos", {TIPO: "INICIAL"}, "V1") === "V1" && helper("Historial", {TIPO: "X"}, "H9") === "H9", "otras hojas sin cambios");
check(helper("Diagnosticos", {TIPO: "INICIAL"}, "D1") === helper("Diagnosticos", {TIPO: "INICIAL"}, "D1"), "determinista (misma entrada, misma salida)");
check(helper("Diagnosticos", {TIPO: "INICIAL_ITEM", CODIGO_CRITERIO: "C7"}, "D1") === "D1:C7", "con columnas crudas (ID_DIAGNOSTICO) el compuesto se forma una sola vez");
console.log("PRUEBAS IDENTIDAD IMPORTAOR  PASS=" + pass + " FAIL=" + fail);
process.exit(fail === 0 ? 0 : 1);