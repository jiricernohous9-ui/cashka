// Obrazovka stránky (bez buildu, kvůli CSP žádné inline skripty).
// Logika postupů je v postup.js, Graph v graph.js, Python ve Web Workeru (pracovnik.js).
import CFG from "./config.js";
import { prihlas } from "./prihlaseni.js";
import { vytvorKlienta, otevriSlozku, prevezmiZamek, odemkni, Chyba, ZAMEK_PLATI_MS } from "./graph.js";
import { MESICE, nactiStav, navrhMesice, nahrajVstupy, spustMesic, souboryMesice, vratPredBehem } from "./postup.js";

const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const ULOZENY_ODKAZ = "paymentsSlozka";
let S = null, KDO = "", STAV = null, ZANEPRAZDNENO = false;

// ---------- Python ve Workeru ----------
const pracovnik = new Worker(new URL("./pracovnik.js", import.meta.url), { type: "module" });
const cekajici = new Map();
let dalsiId = 1;
pracovnik.onmessage = ({ data }) => {
  if (data.hlas) return prubeh(data.hlas);
  const c = cekajici.get(data.id); cekajici.delete(data.id);
  if (data.chyba) c.chyba(new Error(data.chyba)); else c.ok(data.vysl);
};
pracovnik.onerror = e => { $("sProgram").textContent = "Python se nenačetl: " + (e.message || "chyba workeru"); $("sProgram").className = "spatne"; povolTlacitka(); };
function python(prikaz, a = {}, prenos = []) {
  const id = dalsiId++;
  return new Promise((ok, chyba) => { cekajici.set(id, { ok, chyba }); pracovnik.postMessage({ id, prikaz, ...a }, prenos); });
}

// ---------- drobnosti ----------
function prubeh(t) { const e = $("prubeh"); e.textContent = t; e.hidden = !t; }
function zprava(id, text, trida = "") { const e = $(id); e.textContent = text; e.className = "zprava " + trida; }
const velikost = b => b > 1e6 ? (b / 1e6).toFixed(1).replace(".", ",") + " MB" : Math.max(1, Math.round(b / 1e3)) + " kB";
const souboru = n => n === 1 ? "soubor" : n > 1 && n < 5 ? "soubory" : "souborů";
async function cteniSouboru(vstup) {
  const f = vstup.files[0];
  return f ? { jmeno: f.name, data: new Uint8Array(await f.arrayBuffer()) } : null;
}
function stahniBlob(data, nazev) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([data], { type: "application/zip" }));
  a.download = nazev; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 60000);
}
function smazZpravy() {
  for (const id of ["nahratZprava", "behZprava", "vystupyZprava", "vratitZprava"]) zprava(id, "");
  $("behVystup").hidden = true;
}
// Python vidí složku jako virtuální disk /data, obsluha ji zná pod jménem z OneDrivu.
const proObsluhu = t => String(t || "").replaceAll("/data/", (S?.nazev || "složka") + "/").replaceAll("/data", S?.nazev || "složka");
const cas = d => new Date(d).toLocaleString("cs-CZ");
function zaneprazdni(ano) {
  ZANEPRAZDNENO = ano;
  for (const id of ["nahrat", "spustit", "obnovit", "jinaSlozka", "prevzit", "vratit"]) $(id).disabled = ano;
  document.querySelectorAll("#vystupy button").forEach(b => b.disabled = ano);
  if (!ano) { prubeh(""); povolTlacitka(); }
}
function povolTlacitka() {
  if (ZANEPRAZDNENO) return;
  const rozepsano = !!STAV?.denik;
  $("nahrat").disabled = rozepsano || !($("fVypis").files.length || $("fVykaz").files.length);
  const pripraven = $("sProgram").dataset.pripraven === "1";
  $("spustit").disabled = rozepsano || !STAV || !pripraven;
  // Vypnuté tlačítko musí říct proč, jinak klik propadne bez hlášky.
  $("spustitProc").textContent = rozepsano ? "nejdřív vrať přerušený běh"
    : !pripraven && $("sProgram").className !== "spatne" ? "čekám, až se načte Python…" : "";
  $("vratit").disabled = !rozepsano || !!STAV.denik.poskozeny || !!(STAV.zamek && !STAV.zamek.stary);
}

// ---------- stav složky ----------
async function obnov() {
  STAV = await nactiStav(S);
  const z = STAV.zapsane;
  $("sZapsane").textContent = z === null ? "stav školního roku chybí nebo je poškozený" : z.length ? z.join(", ") : "zatím žádný";
  $("sZapsane").className = z === null ? "spatne" : "";
  const a = STAV.aktualni;
  const casti = [];
  casti.push(a.vypis.length ? `výpis ${a.vypis.join(", ")}` : "výpis chybí");
  casti.push(a.vykaz.length ? `výkaz ${a.vykaz.join(", ")}` : "výkaz chybí");
  if (a.jine.length) casti.push(`navíc ${a.jine.join(", ")}`);
  $("sAktualni").textContent = casti.join("; ");
  $("sAktualni").className = a.vypis.length === 1 && a.vykaz.length === 1 && !a.jine.length ? "ok" : "varuj";
  const zam = STAV.zamek;
  $("sZamek").textContent = zam ? `${zam.kdo} (${zam.proc || "běh"}) od ${cas(zam.od)}${zam.stary ? ", stránka se dlouho neozvala" : ""}` : "volno";
  $("sZamek").className = zam ? "varuj" : "ok";
  const d = STAV.denik;
  $("prevzit").hidden = !(zam && zam.stary) || !!d;
  $("vPreruseno").hidden = !d;
  if (d) {
    let t = d.poskozeny
      ? "Ve složce je přerušený běh, ale jeho deník nejde přečíst. Nic nespouštěj a ozvi se Jiřímu."
      : `Běh ${d.mesic || ""} (${d.kdo || "neznámo kdo"}, ${cas(d.kdy)}) se nedokončil a složka je napůl zapsaná. Tlačítko vrátí stav roku a vstupy ze zálohy a smaže, co se stihlo zapsat. Pak běh spusť znovu.`;
    if (!d.poskozeny && zam && !zam.stary) {
      const zbyva = Math.max(1, Math.ceil((ZAMEK_PLATI_MS - (Date.now() - new Date(zam.kdy))) / 60000));
      t += ` Složku teď drží ${zam.kdo}: když ten běh ještě opravdu běží, počkej, až doběhne, a dej Obnovit. Když je stránka zavřená, vrátit půjde nejpozději za ${zbyva} min.`;
    }
    $("prerusenoText").textContent = t;
  }

  const sel = $("mesic"), navrh = navrhMesice(z);
  sel.innerHTML = MESICE.map(m => `<option value="${m}"${m === navrh ? " selected" : ""}>${m}${(z || []).includes(m) ? " (zapsaný)" : ""}</option>`).join("");
  $("spustit").textContent = "Spustit " + sel.value;

  $("vystupy").innerHTML = STAV.vystupy.length
    ? STAV.vystupy.map(v => `<tr><td>${esc(v.mesic)}</td><td class="c">${v.souboru} ${souboru(v.souboru)}, ${velikost(v.velikost)}</td><td class="c"><button class="ved male" type="button" data-mesic="${esc(v.mesic)}">Stáhnout zip</button></td></tr>`).join("")
    : `<tr><td class="c" style="text-align:left">Zatím žádné výstupy.</td></tr>`;
  document.querySelectorAll("#vystupy button").forEach(b => b.onclick = () => stahniMesic(b.dataset.mesic));
  povolTlacitka();
}

// ---------- akce ----------
async function nahrat() {
  zaneprazdni(true); smazZpravy();
  try {
    const soubory = { vypis: await cteniSouboru($("fVypis")), vykaz: await cteniSouboru($("fVykaz")) };
    prubeh("Nahrávám");
    const nahrano = await nahrajVstupy(S, KDO, soubory);
    $("fVypis").value = ""; $("fVykaz").value = "";
    // Hlášku až po načtení stavu: dřív bylo Spustit ještě pár sekund vypnuté a klik propadl.
    prubeh("Načítám stav složky");
    await obnov();
    const a = STAV.aktualni, oba = a.vypis.length === 1 && a.vykaz.length === 1;
    zprava("nahratZprava", "Nahráno: " + nahrano.join(", ") + (oba ? ". Můžeš spustit měsíc." : "."), "ok");
  } catch (e) { zprava("nahratZprava", e.message, "spatne"); await obnov().catch(() => {}); }
  finally { zaneprazdni(false); }
}

async function spustit() {
  const mesic = $("mesic").value;
  if ((STAV?.zapsane || []).includes(mesic) && !confirm(`${mesic} už je zapsaný. Program ho znovu nezapíše a skončí chybou. Pokračovat?`)) return;
  zaneprazdni(true); smazZpravy();
  try {
    const v = await spustMesic(S, KDO, mesic, (soubory, m, drzi) => python("obedy", { soubory, mesic: m, drziZamek: drzi }), prubeh);
    $("behVystup").textContent = proObsluhu(v.vystup + (v.chyba ? "\nCHYBA: " + v.chyba : ""));
    $("behVystup").hidden = false;
    if (v.chyba) zprava("behZprava", "Běh skončil chybou, do složky se nic nezapsalo.", "spatne");
    else {
      zprava("behZprava", `Hotovo: ${mesic} zapsaný, ${v.zapsano.length} ${souboru(v.zapsano.length)} uloženo do složky, ${v.smazano.length} ${v.smazano.length === 1 ? "vstup přesunut" : v.smazano.length > 1 && v.smazano.length < 5 ? "vstupy přesunuty" : "vstupů přesunuto"} do archivu.`, "ok");
      if (Object.keys(v.vystupy).length) {
        const b = document.createElement("button");
        b.className = "hl male"; b.type = "button"; b.textContent = `Stáhnout výstupy ${mesic}`;
        b.onclick = async () => stahniBlob(await python("zabal", { soubory: v.vystupy }), `obedy-${mesic}.zip`);
        $("behZprava").append(" ", b);
      }
    }
    await obnov();
  } catch (e) {
    zprava("behZprava", e.message + (e.info?.konflikty?.length ? "\n" + e.info.konflikty.map(k => `  ${k.rel}: ${k.duvod}`).join("\n") : ""), "spatne");
    await obnov().catch(() => {});
  } finally { zaneprazdni(false); }
}

async function vratit() {
  const d = STAV?.denik, z = STAV?.zamek;
  if (!d || !confirm(`Vrátit složku do stavu před během ${d.mesic || ""}? Co ten běh stihl zapsat, se smaže, stav roku a vstupy se vrátí ze zálohy.`)) return;
  zaneprazdni(true); smazZpravy();
  try {
    const v = await vratPredBehem(S, KDO, prubeh, { stary: z && z.stary ? z : null });
    await obnov();
    zprava("behZprava", `Vráceno: složka je ve stavu před během ${v.mesic}. Vráceno ze zálohy ${v.obnoveno.length} ${souboru(v.obnoveno.length)}, smazáno ${v.smazano.length} rozepsaných. Teď můžeš běh spustit znovu.`, "ok");
  } catch (e) {
    await obnov().catch(() => {});
    zprava("vratitZprava", e.kod === "vraceni-konflikt" || e.kod === "denik-poskozeny"
      ? e.message + (e.info?.konflikty?.length ? "\n" + e.info.konflikty.map(k => `  ${k.rel}: ${k.duvod}`).join("\n") : "")
      : e.message + " Zkus to znovu, vracení jde opakovat.", "spatne");
  } finally { zaneprazdni(false); }
}

async function stahniMesic(mesic) {
  zaneprazdni(true); zprava("vystupyZprava", "");
  try {
    const soubory = await souboryMesice(S, mesic, STAV.strom, prubeh);
    prubeh("Balím zip");
    stahniBlob(await python("zabal", { soubory }), `obedy-${mesic}.zip`);
    zprava("vystupyZprava", `Staženo: obedy-${mesic}.zip`, "ok");
  } catch (e) { zprava("vystupyZprava", e.message, "spatne"); }
  finally { zaneprazdni(false); }
}

async function prevzit() {
  const z = STAV?.zamek;
  if (!z || !confirm(`Zámek drží ${z.kdo} od ${cas(z.od)}. Převzít ho jen tehdy, když ten běh už určitě neběží (zavřená stránka). Převzít?`)) return;
  zaneprazdni(true); smazZpravy();
  try {
    const muj = await prevezmiZamek(S, z, KDO, "převzetí zámku");
    await odemkni(S, muj);
    await obnov();
  } catch (e) { alert(e.message); await obnov().catch(() => {}); }
  finally { zaneprazdni(false); }
}

// ---------- start ----------
async function otevri(odkaz) {
  S = await otevriSlozku(KLIENT, odkaz);
  localStorage.setItem(ULOZENY_ODKAZ, odkaz);
  $("sNazev").textContent = S.nazev;
  $("vOdkaz").hidden = true; $("vPrace").hidden = false;
  await obnov();
}

let KLIENT;
async function start() {
  const zAdresy = new URLSearchParams(location.search).get("slozka");
  if (zAdresy) localStorage.setItem(ULOZENY_ODKAZ, zAdresy.trim());
  const uzivatel = await prihlas(CFG);
  KDO = uzivatel.jmeno;
  $("uzivatel").textContent = uzivatel.jmeno;
  if (uzivatel.odhlas) { $("odhlasit").hidden = false; $("odhlasit").onclick = uzivatel.odhlas; }
  $("rezim").textContent = CFG.rezim === "test"
    ? "TESTOVACÍ režim: vymyšlená data přes mock Graphu, nic se neposílá do školního Microsoftu."
    : "Výpočet běží v tomhle prohlížeči. Data jdou jen mezi prohlížečem a školním OneDrivem.";
  // Při opakování dočasné chyby Graphu ukázat, že se čeká (jinak to vypadá jako zaseknutí).
  KLIENT = vytvorKlienta({ zaklad: CFG.zaklad, ziskejToken: uzivatel.token, hlasOpakovani: t => { if (ZANEPRAZDNENO) prubeh(t); } });

  $("fVypis").onchange = $("fVykaz").onchange = povolTlacitka;
  $("nahrat").onclick = nahrat;
  $("spustit").onclick = spustit;
  $("mesic").onchange = () => { $("spustit").textContent = "Spustit " + $("mesic").value; };
  $("obnovit").onclick = async () => { zaneprazdni(true); smazZpravy(); try { await obnov(); } catch (e) { alert(e.message); } finally { zaneprazdni(false); } };
  $("prevzit").onclick = prevzit;
  $("vratit").onclick = vratit;
  $("jinaSlozka").onclick = () => { localStorage.removeItem(ULOZENY_ODKAZ); $("vPrace").hidden = true; $("vOdkaz").hidden = false; $("odkaz").value = ""; };
  $("ulozOdkaz").onclick = async () => {
    zprava("odkazChyba", "");
    try { await otevri($("odkaz").value.trim()); }
    catch (e) { zprava("odkazChyba", e.message, "spatne"); }
  };

  // Python se načítá hned na pozadí, ať je při spuštění připravený.
  python("priprav").then(v => {
    $("sProgram").textContent = "Python připravený"; $("sProgram").className = "ok"; $("sProgram").dataset.pripraven = "1";
    $("verze").textContent = "Verze programu " + v.verze; prubeh(""); povolTlacitka();
  }).catch(e => { $("sProgram").textContent = "Python se nenačetl: " + e.message; $("sProgram").className = "spatne"; povolTlacitka(); });

  const odkaz = localStorage.getItem(ULOZENY_ODKAZ);
  $("stavStranky").hidden = true;
  if (!odkaz) { $("vOdkaz").hidden = false; return; }
  try { await otevri(odkaz); }
  catch (e) {
    $("vOdkaz").hidden = false; $("odkaz").value = odkaz;
    zprava("odkazChyba", e.message, "spatne");
  }
}

start().catch(e => {
  const s = $("stavStranky"); s.hidden = false; s.classList.add("chyba");
  s.textContent = "Stránka se nenačetla: " + (e instanceof Chyba ? e.message : e?.message || e);
});
