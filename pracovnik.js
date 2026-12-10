// Web Worker: Python jádro v Pyodide mimo hlavní vlákno, ať stránka při běhu nezamrzne.
// Všechno ze stránky samé (vendor/, kolecka/, py/), nic z CDN.
import { loadPyodide } from "./vendor/pyodide/pyodide.mjs";
import { nactiJadro, spustObedy, zabal } from "./jadro.js";

const nacti = async cesta => {
  const r = await fetch(new URL(cesta, import.meta.url));
  if (!r.ok) throw new Error(`Stránce chybí soubor ${cesta} (${r.status}).`);
  return new Uint8Array(await r.arrayBuffer());
};

let jadro = null;
function pripravene() {
  jadro ??= nactiJadro({
    loadPyodide, nacti,
    indexURL: new URL("./vendor/pyodide/", import.meta.url).href,
    hlas: text => postMessage({ hlas: text }),
  });
  return jadro;
}

onmessage = async ({ data: { id, prikaz, ...a } }) => {
  try {
    const j = await pripravene();
    let vysl;
    if (prikaz === "priprav") vysl = { verze: j.sestava.verze };
    else if (prikaz === "obedy") vysl = spustObedy(j, a.soubory, a.mesic, a.drziZamek);
    else if (prikaz === "zabal") vysl = zabal(j, a.soubory);
    else throw new Error("neznámý příkaz " + prikaz);
    postMessage({ id, vysl });
  } catch (e) {
    postMessage({ id, chyba: String(e?.message || e) });
  }
};
