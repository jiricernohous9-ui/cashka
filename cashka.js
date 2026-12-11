// Nová Cashka: stránka Obědy (bez buildu, kvůli CSP žádné inline skripty).
// Obsluha nahraje výpis a výkaz, stránka měsíc zpracuje a ukáže výsledek: souhrn,
// platby k rozhodnutí, doplatky, přeplatky. Výpis běhu, cesty ani zipy nevidí.
// Motor je dnešní Cashka: postup.js (zámek, deník, zápis přes Graph), Python ve Workeru.
import CFG from "./config.js";
import { prihlas } from "./prihlaseni.js";
import { vytvorKlienta, otevriSlozku, stahni, prevezmiZamek, odemkni, Chyba, ZAMEK_PLATI_MS } from "./graph.js";
import { MESICE, nactiStav, navrhMesice, nahrajVstupy, nactiPrehled, nahrajKoncepty, spustMesic, stahniUpominky, stahniVyuctovani, vratPredBehem, varovaniBehu, zatriditPlatby } from "./postup.js";

const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const ULOZENY_ODKAZ = "paymentsSlozka";   // stejná složka jako na správě
// KLIENT_POSTA: Graph pro koncepty ve schránce jídelny, jen s jedním pokusem (opakované
// založení po nejasné chybě by mohlo nechat dva stejné koncepty). Null = tlačítko není.
let KLIENT_POSTA = null, TOKEN_POSTA = null;
let S = null, KDO = "", KLIENT = null, STAV = null, DATA = null, DATA_STAV = null, ZANEPRAZDNENO = false, PY_OK = false;
// Rozhodnutí z karty zatřídění, zatím neuložená: "měsíc|klíč" → {mesic, klic, zak, neni_obed, poznamka}.
// Ukládají se najednou, jeden zápis do složky trvá asi minutu.
const ROZH = new Map();

// ---------- Python ve Workeru ----------
const pracovnik = new Worker(new URL("./pracovnik.js", import.meta.url), { type: "module" });
const cekajici = new Map();
let dalsiId = 1, krok = () => {};
pracovnik.onmessage = ({ data }) => {
  if (data.hlas) return krok(data.hlas);
  const c = cekajici.get(data.id); cekajici.delete(data.id);
  if (data.chyba) c.chyba(new Error(data.chyba)); else c.ok(data.vysl);
};
function python(prikaz, a = {}) {
  const id = dalsiId++;
  return new Promise((ok, chyba) => { cekajici.set(id, { ok, chyba }); pracovnik.postMessage({ id, prikaz, ...a }); });
}
pracovnik.onerror = e => {
  for (const c of cekajici.values()) c.chyba(new Error("Výpočet se nenačetl: " + (e.message || "chyba workeru")));
  cekajici.clear();
};

// ---------- drobnosti ----------
const kc = n => (n < 0 ? "−" : "") + new Intl.NumberFormat("cs-CZ", { maximumFractionDigits: 2 }).format(Math.abs(n)) + " Kč";
const cislo = n => new Intl.NumberFormat("cs-CZ").format(n);
const sklon = (n, a, b, c) => n === 1 ? a : n >= 2 && n <= 4 ? b : c;
const zaku = n => `${cislo(n)} ${sklon(n, "žák", "žáci", "žáků")}`;
const plateb = n => `${cislo(n)} ${sklon(n, "platba", "platby", "plateb")}`;
const nUpominek = n => `${cislo(n)} ${sklon(n, "upomínka", "upomínky", "upomínek")}`;
const velke = t => t.charAt(0).toUpperCase() + t.slice(1);
/** „listopad“ → „Listopad 2026“ (školní rok 2026/27). */
const mesicRok = m => `${velke(m)} ${MESICE.indexOf(m) < 4 ? 2026 : 2027}`;
const cas = d => new Date(d).toLocaleString("cs-CZ");
// Python vidí složku jako /data, obsluha ji zná pod jménem z OneDrivu.
const proObsluhu = t => String(t || "").replaceAll("/data/", (S?.nazev || "složka") + "/").replaceAll("/data", S?.nazev || "složka");
let toastCas;
function toast(text) {
  const t = $("toast"); t.textContent = text;
  if (t.matches(":popover-open")) t.hidePopover();
  t.showPopover(); clearTimeout(toastCas); toastCas = setTimeout(() => t.hidePopover(), 4500);
}
function okno(html) { $("oknoTelo").innerHTML = html; if (!$("okno").open) $("okno").showModal(); }
// Zavřít v obou oknech (zpráva a karta zatřídění).
for (const id of ["okno", "oknoPlatby"])
  $(id).addEventListener("click", e => { if (e.target.closest("[data-zavrit]")) $(id).close(); });
// Okno zpracování nejde zavřít klávesou Esc, dokud běží.
$("okno").addEventListener("cancel", e => { if (ZANEPRAZDNENO) e.preventDefault(); });
function stahniSoubor(data, nazev, typ) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([data], { type: typ }));
  a.download = nazev; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 60000);
}

// ---------- stav složky a lišta ----------
// Bez dat stránky návrh ze stavu složky; s daty jejich na_rade (null = rok je celý zpracovaný).
const naRade = () => DATA ? (DATA.na_rade ?? null) : navrhMesice(STAV?.zapsane);
const ciziZamek = () => STAV?.zamek && !STAV.zamek.stary ? STAV.zamek : null;

function kresliListu() {
  const a = STAV.aktualni, d = STAV.denik, z = ciziZamek(), m = naRade();
  const vypis = a.vypis.length, vykaz = a.vykaz.length;
  $("vPreruseno").hidden = !d;
  if (d) {
    let t = d.poskozeny
      ? "Zpracování se nedokončilo a jeho záznam nejde přečíst. Nic nespouštěj a ozvi se Jiřímu."
      : `${d.mesic === "zatřídění" ? "Ukládání rozhodnutí" : `Zpracování ${d.mesic || ""}`} (${d.kdo || "neznámo kdo"}, ${cas(d.kdy)}) se nedokončilo. Tlačítko vrátí složku do stavu před ním, pak ho spusť znovu.`;
    if (!d.poskozeny && z) {
      const zbyva = Math.max(1, Math.ceil((ZAMEK_PLATI_MS - (Date.now() - new Date(z.kdy))) / 60000));
      t += ` Složku teď drží ${z.kdo}: když zpracování ještě běží, počkej. Když je stránka zavřená, vrátit půjde nejpozději za ${zbyva} min.`;
    }
    $("prerusenoText").textContent = t;
  }
  let text;
  if (d) text = "";
  else if (!m) text = "Celý školní rok je zpracovaný.";
  else if (z) text = `Složku teď používá ${esc(z.kdo)} (${esc(z.proc || "zpracování")}).`;
  else if (vypis > 1 || vykaz > 1 || a.jine.length) text = `<span class="ceka">Ve složce ke zpracování je něco navíc. Ozvi se Jiřímu.</span>`;
  else if (vypis && vykaz) text = `${velke(m)}: výpis i výkaz jídelny jsou nahrané.`;
  else text = `${velke(m)}: ${vypis ? "výpis nahraný" : `<span class="ceka">chybí výpis</span>`}, ${vykaz ? "výkaz jídelny nahraný" : `<span class="ceka">chybí výkaz jídelny</span>`}.`;
  $("stavVstupu").innerHTML = text;
  const pripraveno = !!m && vypis === 1 && vykaz === 1 && !a.jine.length;
  $("zpracovat").hidden = !pripraveno || !!d;
  $("zpracovat").textContent = m ? `Zpracovat ${m}` : "Zpracovat";
  povolTlacitka();
}

function povolTlacitka() {
  const blok = ZANEPRAZDNENO || !STAV || !!STAV.denik || !!ciziZamek();
  $("nahratVypis").disabled = blok || !!STAV?.aktualni.vypis.length;
  $("nahratVykaz").disabled = blok || !!STAV?.aktualni.vykaz.length;
  $("zpracovat").disabled = blok || !PY_OK;
  $("zpracovat").title = PY_OK ? "" : "Připravuji výpočet…";
  $("vratit").disabled = ZANEPRAZDNENO || !STAV?.denik || !!STAV.denik.poskozeny || !!ciziZamek();
  $("excel").disabled = ZANEPRAZDNENO || !DATA?.kontrola || !STAV?.strom.get(DATA.kontrola);
  // Upomínky jen ke čtení, ale ne během zápisu a ne s neuloženými rozhodnutími
  // (připsaná platba by upomínku změnila).
  // Ani během cizího nebo přerušeného zápisu: dávka by mohla být smíšená.
  const proc = ROZH.size ? "Nejdřív ulož rozhodnutí." : blok && !ZANEPRAZDNENO ? "Složka se právě zapisuje." : "";
  const up = $("stahnoutUpominky");
  if (up) { up.disabled = blok || !PY_OK || !!ROZH.size; up.title = proc || (PY_OK ? "" : "Připravuji výpočet…"); }
  const dk = $("doKonceptu");
  if (dk) { dk.disabled = blok || !!ROZH.size; dk.title = proc; }
  for (const b of document.querySelectorAll("[data-upominka]")) { b.disabled = blok || !!ROZH.size; b.title = proc; }
  for (const b of document.querySelectorAll("[data-vyuctovani]")) { b.disabled = ZANEPRAZDNENO || !PY_OK; b.title = PY_OK ? "" : "Připravuji výpočet…"; }
  const ul = $("ulozitRozh");
  if (ul) { ul.disabled = blok || !PY_OK || !ROZH.size; ul.title = PY_OK ? "" : "Připravuji výpočet…"; }
  $("nahratVypis").className = !STAV?.aktualni.vypis.length ? "hl" : "ved";
  $("nahratVykaz").className = STAV?.aktualni.vypis.length && !STAV.aktualni.vykaz.length ? "hl" : "ved";
}

// ---------- data stránky ----------
// Rozbalené detaily žáků (klíč evidence), ať po překreslení zůstanou otevřené.
const OTEVRENE = new Set();
let PREPLATKY_OTEVRENE = false;   // oddíl Přeplatky zůstane po překreslení, jak ho obsluha nechala
const SLOUPCU = 6;

/**
 * Tabulka žáků. Doplatky i přeplatky mají tytéž sloupce ve stejném pořadí a šířce
 * (colgroup, table-layout: fixed), čísla vpravo: třída, žák, odebráno a zaplaceno
 * za měsíc, doplatek/přeplatek, upomínka. Klik na řádek rozbalí detail žáka.
 */
function tabulkaLidi(p, lide, druh, upominky = null) {
  const m = p.posledni, dopl = druh === "doplatky";
  return `<div class="posun"><table class="lide"><colgroup><col class="c-trida"><col><col class="c-kc"><col class="c-kc"><col class="c-kc"><col class="c-upom"></colgroup>
  <thead><tr><th>Třída</th><th>Žák</th><th class="k">Odebráno ${esc(m)}</th><th class="k">Zaplaceno ${esc(m)}</th><th class="k">${dopl ? "Doplatek" : "Přeplatek"}</th><th>${dopl ? "Upomínka" : ""}</th></tr></thead><tbody>${
    lide.map(z => {
      const otevreny = OTEVRENE.has(z.klic), id = "detail-" + idZaka(z.klic);
      const stav = z.celkem < 0 ? "doplatek" : z.celkem > 0 ? "preplatek" : "nula";
      return `<tr class="zak${otevreny ? " otevreny" : ""}" data-zak="${esc(z.klic)}"><td>${esc(z.trida)}</td><td><button class="jmeno-tl" type="button" aria-expanded="${otevreny}" aria-controls="${id}">${esc(z.jmeno)}</button></td><td class="k ${z.odebrano ? "" : "nula"}">${kc(z.odebrano)}</td><td class="k ${z.zaplatil ? "" : "nula"}">${kc(z.zaplatil)}</td><td class="k ${stav}">${kc(Math.abs(z.celkem))}${
        dopl && !z.upominka ? `<div class="bez-upominky">bez upomínky</div>` : ""}</td><td>${upominky ? bunkaUpominky(upominky.get(z.klic)) : ""}</td></tr>${
        otevreny ? `<tr class="detail-zaka" id="${id}"><td colspan="${SLOUPCU}">${detailZaka(p, z)}</td></tr>` : ""}`;
    }).join("")
  }</tbody></table></div>`;
}
// Klíč evidence jako id prvku (jména s mezerami, diakritikou a závorkami).
const idZaka = k => [...new TextEncoder().encode(k)].map(b => b.toString(16).padStart(2, "0")).join("");

/** Detail žáka z jádra (obedy_prehled._detail): měsíce, platby a co dostanou rodiče. */
function detailZaka(p, z) {
  const d = p.detail?.[z.klic];
  if (!d) return `<p class="meta">Detail žáka se nenačetl. Ozvi se Jiřímu.</p>`;
  const soucet = k => d.mesice.reduce((a, x) => a + x[k], 0);
  const mesice = `<table class="tab-uzka"><thead><tr><th>Měsíc</th><th class="k">Obědů</th><th class="k">Odebráno</th><th class="k">Zaplaceno</th><th class="k">Rozdíl</th></tr></thead><tbody>${
    d.pocatecni ? `<tr><td>Převod z minulého roku</td><td></td><td></td><td></td><td class="k ${barva(d.pocatecni)}">${kc(d.pocatecni)}</td></tr>` : ""}${
    d.mesice.map(x => `<tr><td>${velke(x.mesic)}</td><td class="k">${cislo(x.obedu)}</td><td class="k">${kc(x.odebrano)}</td><td class="k">${kc(x.zaplaceno)}</td><td class="k ${barva(x.rozdil)}">${kc(x.rozdil)}</td></tr>`).join("")}
    <tr class="celkem"><td>Celkem</td><td class="k">${cislo(soucet("obedu"))}</td><td class="k">${kc(soucet("odebrano"))}</td><td class="k">${kc(soucet("zaplaceno"))}</td><td class="k ${barva(d.celkem)}">${kc(d.celkem)}</td></tr></tbody></table>`;
  const platby = d.platby.length ? `<table class="tab-uzka"><thead><tr><th>Datum</th><th class="k">Částka</th><th>VS</th><th>Zpráva</th></tr></thead><tbody>${
    d.platby.map(x => `<tr><td>${esc(datum(x.datum) || velke(x.mesic))}</td><td class="k">${kc(x.castka)}</td><td>${esc(x.vs)}</td><td>${esc(x.zprava)}</td></tr>`).join("")}</tbody></table>`
    : d.nerozepsano.length ? "" : `<p class="meta">Žádné platby.</p>`;
  const nerozepsano = d.nerozepsano.map(x => `<p class="meta">${esc(velke(x.mesic))}: ${kc(x.zaplaceno - x.rozepsano)} bez rozpisu.</p>`).join("");
  const u = d.upominka;
  return `<div class="detail-mrizka">
    <section><h3>Po měsících</h3>${mesice}
      <p><button class="ved male" type="button" data-vyuctovani="${esc(z.klic)}">Stáhnout vyúčtování (PDF)</button></p></section>
    <section><h3>Platby</h3>${platby}${nerozepsano}
      ${u ? `<h3>Upomínka</h3><p>${u.komu.length ? u.komu.map(esc).join(", ") : `<span class="bez-mailu">chybí e-mail</span>`}${
        u.problem && u.komu.length ? `<br><span class="bez-mailu">${esc(u.problem)}</span>` : ""}
        <br><button class="odkaz-tl" type="button" data-upominka="${esc(u.eml)}">stáhnout upomínku</button></p>` : ""}</section></div>`;
}
const barva = n => n < -0.005 ? "doplatek" : n > 0.005 ? "preplatek" : "";
const datum = iso => /^\d{4}-\d\d-\d\d$/.test(iso || "") ? new Date(iso + "T12:00").toLocaleDateString("cs-CZ") : iso;


/** Komu upomínka jde a tlačítko na stažení jednoho konceptu (.eml). */
function bunkaUpominky(u) {
  if (!u) return "";
  const komu = u.komu.length ? `<div class="zprava-platby">${u.komu.map(esc).join(", ")}</div>` : "";
  // Problém z běhu (chybí e-mail, chybí podpis…), jak ho zapsal do konceptů.
  const problem = u.problem ? `<div class="bez-mailu">${esc(u.problem)}</div>` : !u.komu.length ? `<div class="bez-mailu">chybí e-mail</div>` : "";
  return `${komu}${problem}<button class="odkaz-tl" type="button" data-upominka="${esc(u.eml)}">stáhnout</button>`;
}

/** Lišta nad doplatky: kolik upomínek je a tlačítko na zip, nebo proč nejsou. */
function listaUpominek(p) {
  const u = p.upominky, maJit = p.doplatky.some(z => z.upominka);
  if (u.nesedi) return `<p class="varovani" role="alert">Upomínky ve složce nesedí s doplatky. Nestahuj je a ozvi se Jiřímu.</p>`;
  if (!u.seznam.length) return maJit ? `<p class="varovani" role="alert">Upomínky za ${esc(p.posledni)} ve složce nejsou. Ozvi se Jiřímu.</p>` : "";
  const bez = u.seznam.filter(x => !x.komu.length).length, sProblemem = u.seznam.filter(x => x.problem && x.komu.length).length;
  const doKonceptu = KLIENT_POSTA && u.seznam.length > bez + sProblemem
    ? `<button class="ved" type="button" id="doKonceptu">Nahrát do Konceptů (${cislo(u.seznam.length - bez - sProblemem)})</button>` : "";
  return `<div class="rozhodnuti-lista"><button class="hl" type="button" id="stahnoutUpominky">Stáhnout upomínky (${cislo(u.seznam.length)})</button>${doKonceptu}
    <span class="meta">${nUpominek(u.seznam.length)} jako koncepty do Outlooku${bez ? `, <span class="bez-mailu">${cislo(bez)} bez e-mailu</span>` : ""}${sProblemem ? `, <span class="bez-mailu">${cislo(sProblemem)} s problémem</span>` : ""}</span></div>`;
}

function kresliData() {
  const el = $("data"), p = DATA;
  if (!p) { el.innerHTML = `<p class="nacitam">Načítám…</p>`; return; }
  if (p.chybi_stav) { el.innerHTML = `<p class="prazdne spatne">Ve složce chybí stav školního roku. Ozvi se Jiřímu.</p>`; return; }
  if (!p.zapsane.length) { el.innerHTML = `<p class="prazdne">Zatím není zpracovaný žádný měsíc.</p>`; return; }
  const m = p.posledni, mm = p.mesice[p.mesice.length - 1];
  const dluh = p.doplatky.reduce((a, z) => a - z.celkem, 0), prepl = p.preplatky.reduce((a, z) => a + z.celkem, 0);
  const upominek = p.doplatky.filter(z => z.upominka).length;
  const naNule = p.preplatky.filter(z => !z.celkem).length;
  const kRozh = p.k_rozhodnuti, kRozhKc = kRozh.reduce((a, x) => a + x.castka, 0);
  const drivejsi = p.mesice.slice(0, -1).reverse();
  el.innerHTML = `
  <h2>${mesicRok(m)}<span class="meta">Klamovka, ${cislo(mm.stravniku)} strávníků, ${cislo(mm.obedu)} obědů po ${kc(p.sazba)}</span></h2>
  <div class="souhrn-sekce">
    <div><div class="popisek">Odebráno</div><div class="hodnota">${kc(mm.odebrano)}</div></div>
    <div><div class="popisek">Přišlo</div><div class="hodnota">${kc(mm.prislo)}</div></div>
    <div><div class="popisek">Dluží</div><div class="hodnota ${dluh ? "doplatek" : ""}">${kc(dluh)}</div><div class="pod">${zaku(p.doplatky.length)}</div></div>
    <div><div class="popisek">Přeplatky</div><div class="hodnota ${prepl > 0 ? "preplatek" : ""}">${kc(prepl)}</div><div class="pod">${zaku(p.preplatky.length)}${naNule ? `, ${cislo(naNule)} na nule` : ""}</div></div>
  </div>
  ${drivejsi.length ? `<div class="posun"><table class="tab-uzka" style="margin-top:12px"><thead><tr><th>Předchozí měsíce</th><th class="k">Obědů</th><th class="k">Odebráno</th><th class="k">Přišlo</th><th class="k">Rozdíl</th></tr></thead><tbody>${
    drivejsi.map(x => `<tr><td>${mesicRok(x.mesic)}</td><td class="k">${cislo(x.obedu)}</td><td class="k">${kc(x.odebrano)}</td><td class="k">${kc(x.prislo)}</td><td class="k">${kc(x.prislo - x.odebrano)}</td></tr>`).join("")}</tbody></table></div>` : ""}

  <h2 id="kRozhodnuti">Platby k rozhodnutí${kRozh.length ? `<span class="meta">${plateb(kRozh.length)}, ${kc(kRozhKc)}</span>` : ""}</h2>
  ${kRozh.length ? `<div class="rozhodnuti-lista">
    ${kRozh.some(x => x.klic) ? `<button class="${ROZH.size ? "ved" : "hl"}" type="button" id="rozhodnoutVse">Rozhodnout postupně</button>` : ""}
    <button class="hl" type="button" id="ulozitRozh" ${ROZH.size ? "" : "hidden"}>Uložit rozhodnutí (${cislo(ROZH.size)})</button>
    ${ROZH.size ? `<span class="meta">Rozhodnutí se zapíšou až po uložení.</span>` : ""}</div>
  <div class="posun"><table><thead><tr><th>Datum</th><th class="k">Částka</th><th>Plátce a zpráva</th><th>Proč</th><th>Návrh programu</th><th></th></tr></thead><tbody>${
    kRozh.map(x => { const k = klicRozh(x), r = ROZH.get(k); return `<tr class="${r ? "vybrano" : ""}"><td>${esc(x.datum || mesicRok(x.mesic))}</td><td class="k">${kc(x.castka)}</td><td>${esc(x.platce || "neznámý plátce")}<div class="zprava-platby">${x.zprava ? "„" + esc(x.zprava) + "“" : "bez zprávy"}${x.vs ? ", VS " + esc(x.vs) : ""}</div></td><td>${esc(proc(x))}</td><td>${x.v_excelu ? `${esc(sTridou(x.v_excelu))}<div class="zprava-platby">vyplněno v Excelu</div>` : potvrditelny(x) ? esc(sTridou(potvrditelny(x))) : `<span class="meta">bez návrhu</span>`}</td><td class="k">${
      r ? `<span class="vyber-zak ${r.zak ? "" : "neni"}">${r.zak ? esc(sTridou(r.zak)) : "není za obědy"}</span> <button class="odkaz-tl" type="button" data-zrusit="${esc(k)}">zrušit</button>`
        : x.klic ? `<button class="ved male" type="button" data-rozhodnout="${esc(k)}">Rozhodnout</button>` : `<span class="meta" title="Platba nemá číslo účtu, stránka ji připsat neumí.">ozvi se Jiřímu</span>`}</td></tr>`; }).join("")
  }</tbody></table></div>` : `<p class="prazdne">Nic nečeká.</p>`}

  <h2>Doplatky<span class="meta">${zaku(p.doplatky.length)}, ${kc(dluh)}${upominek ? `, upomínka ${cislo(upominek)}` : ""}</span></h2>
  ${listaUpominek(p)}
  ${p.doplatky.length ? tabulkaLidi(p, p.doplatky, "doplatky",
    p.upominky.seznam.length && !p.upominky.nesedi ? new Map(p.upominky.seznam.map(u => [u.klic, u])) : null) : `<p class="prazdne">Nikdo nedluží.</p>`}

  <details id="oddilPreplatky"${PREPLATKY_OTEVRENE ? " open" : ""}><summary>Přeplatky<span class="meta">${zaku(p.preplatky.length)}${naNule ? `, z toho ${cislo(naNule)} na nule` : ""}, ${kc(prepl)}</span></summary>
    ${p.preplatky.length ? tabulkaLidi(p, p.preplatky, "preplatky") : `<p class="prazdne">Žádné přeplatky.</p>`}
  </details>`;
  $("pocObedy").textContent = kRozh.length || "";
  $("pocObedy").title = kRozh.length ? plateb(kRozh.length) + " k rozhodnutí" : "";
  povolTlacitka();
}

async function obnov() {
  STAV = await nactiStav(S);
  kresliListu();
  // Stav složky, ze kterého jsou data (STAV se mezitím může obnovit bez dat).
  try { const st = STAV; DATA = await nactiPrehled(S, st, soubory => python("prehled", { soubory })); DATA_STAV = st; }
  catch (e) {
    // Složka je otevřená, jen data stránky nejdou spočítat: ukázat to na místě dat.
    DATA = null; kresliListu();
    $("data").innerHTML = `<p class="prazdne spatne">Data obědů se nenačetla: ${esc(proObsluhu(e.message))}</p>`;
    return;
  }
  // Co mezitím rozhodl někdo jiný (nebo Excel), už v seznamu není: zapomenout.
  // Ne po přerušeném zápisu (deník): data jsou napůl zapsaná, po vrácení platby
  // zase čekají a rozhodnutí na stránce mají zůstat.
  // Rozhodnutí, jehož platba má teď jiný otisk (fronta v Excelu přeřazená), taky pryč.
  if (!STAV.denik) {
    const otevrene = new Map((DATA.k_rozhodnuti || []).map(x => [klicRozh(x), x.otisk]));
    for (const [k, r] of ROZH) if (otevrene.get(k) !== r.otisk) ROZH.delete(k);
  }
  kresliData(); kresliListu();
}

function zaneprazdni(ano) { ZANEPRAZDNENO = ano; povolTlacitka(); }

// Zámek zavřené stránky (15 minut bez obnovy) se převezme a uvolní sám, jako tlačítko
// „Převzít zámek“ na správě. Přerušený běh (deník) se tím neobchází: ten se musí vrátit.
async function uvolniStaryZamek() {
  const z = STAV?.zamek;
  if (!z?.stary || STAV.denik) return;
  await odemkni(S, await prevezmiZamek(S, z, KDO, "převzetí starého zámku"));
  STAV = await nactiStav(S);
}

// ---------- akce ----------
async function nahrat(druh, vstup) {
  const f = vstup.files[0]; if (!f) return;
  zaneprazdni(true);
  try {
    const soubor = { jmeno: f.name, data: new Uint8Array(await f.arrayBuffer()) };
    await uvolniStaryZamek();
    await nahrajVstupy(S, KDO, { vypis: druh === "vypis" ? soubor : null, vykaz: druh === "vykaz" ? soubor : null });
    STAV = await nactiStav(S); kresliListu();
    toast(druh === "vypis" ? "Výpis je nahraný." : "Výkaz jídelny je nahraný.");
  } catch (e) {
    okno(`<h2 id="oknoNadpis">Nahrání se nepovedlo</h2><p>${esc(proObsluhu(e.message))}</p><div class="okno-akce"><button class="hl" type="button" data-zavrit>Zavřít</button></div>`);
    await nactiStav(S).then(s => { STAV = s; kresliListu(); }).catch(() => {});
  } finally { vstup.value = ""; zaneprazdni(false); }
}

async function zpracovat() {
  const m = naRade();
  if (!m) return;
  zaneprazdni(true);
  okno(`<h2 id="oknoNadpis" hidden>Zpracovávám</h2><div class="zpracovavam" aria-live="polite">Zpracovávám ${esc(m)}…</div><div class="krok-behu" id="krokBehu"></div>`);
  krok = t => { const k = $("krokBehu"); if (k) k.textContent = t; };
  let v;
  try {
    await uvolniStaryZamek();
    v = await spustMesic(S, KDO, m, (soubory, mesic, drzi) => python("obedy", { soubory, mesic, drziZamek: drzi, overVykaz: true }), krok);
  } catch (e) {
    v = { chybaStranky: e };
  } finally { krok = () => {}; }
  ZANEPRAZDNENO = false;
  if (v.chybaStranky || v.chyba) {
    const text = v.chybaStranky ? v.chybaStranky.message : v.chyba;
    const kratce = proObsluhu(text).startsWith("Program spadl") ? "Program spadl. Nic se nezapsalo, ozvi se Jiřímu." : proObsluhu(text);
    povolTlacitka();
    okno(`<h2 id="oknoNadpis">${esc(velke(m))} se nezpracoval</h2><p>${esc(kratce)}</p>${v.chyba ? `<p class="meta">Do složky se nic nezapsalo.</p>` : ""}<div class="okno-akce"><button class="hl" type="button" data-zavrit>Zavřít</button></div>`);
    await obnov().catch(() => {});
    return;
  }
  // Čísla zprávy z běhu (měsíc, doplatky); stránka se pak načte ze složky, protože
  // Python po běhu nemá fronty dřívějších měsíců (stahují se jen vstupy a stav).
  const p = v.prehled || DATA, mm = p.mesice.find(x => x.mesic === m) || { odebrano: 0, prislo: 0, obedu: 0 };
  const kRozh = p.k_rozhodnuti.filter(x => x.mesic === m).length;
  const upominek = p.doplatky.filter(z => z.upominka).length;
  const varovani = varovaniBehu(v.vystup);
  okno(`<h2 id="oknoNadpis">${esc(velke(m))} je zpracovaný</h2>
    <table class="vysledek"><tbody>
      <tr><td>Odebráno</td><td class="k">${cislo(mm.obedu)} obědů</td><td class="k">${kc(mm.odebrano)}</td></tr>
      <tr><td>Přišlo za obědy</td><td></td><td class="k">${kc(mm.prislo)}</td></tr>
      <tr><td>Čeká na rozhodnutí</td><td class="k">${plateb(kRozh)}</td><td></td></tr>
      <tr><td>Dluží</td><td class="k">${zaku(p.doplatky.length)}</td><td class="k">${kc(p.doplatky.reduce((a, z) => a - z.celkem, 0))}</td></tr>
      <tr><td>Koncepty upomínek</td><td class="k">${cislo(upominek)}</td><td></td></tr>
    </tbody></table>
    ${varovani.length ? `<div class="varovani">Něco nesedí:<ul>${varovani.map(t => `<li>${esc(proObsluhu(t))}</li>`).join("")}</ul></div>` : ""}
    <div class="okno-akce"><button class="hl" type="button" data-zavrit>Zavřít</button></div>`);
  try { await obnov(); } catch (e) { toast("Stav složky se nenačetl, obnov stránku."); }
  povolTlacitka();
}


// ---------- karta zatřídění ----------
const klicRozh = x => `${x.mesic}|${x.klic}`;
// DATA.zaci = [[klíč evidence, třída]]; jmenovci mají třídu v klíči („Jméno (2.A)“).
const stitek = ([k, tr]) => !tr || k.endsWith(")") ? k : `${k}, ${tr}`;
const zakPodleKlice = k => (DATA?.zaci || []).find(z => z[0] === k);
const sTridou = k => { const z = zakPodleKlice(k); return z ? stitek(z) : k; };
/** Návrh, který jde potvrdit: jméno z Excelu nebo první návrh, jen když je to žák evidence. */
const potvrditelny = p => [p.v_excelu, ...p.navrhy].find(j => j && zakPodleKlice(j)) || null;
function proc(x) {
  const d = x.duvod || "";
  // Důvod už název listu často nese („sporné, k ručnímu posouzení“): neopakovat ho.
  const s = (nazev, ...zacatky) => zacatky.some(z => d.toLowerCase().startsWith(z)) ? velke(d) : nazev + (d ? ": " + d : "");
  if (x.atribut === "sporne") return s("Sporné", "sporn");
  if (x.atribut === "mimo_evidenci") return s("Žák tu už není", "žák tu už není", "žák už");
  return d ? velke(d) : "Program neví, komu platba patří.";
}
let karta = { seznam: [], i: 0, rozbal: null };
const polozka = k => DATA?.k_rozhodnuti.find(x => klicRozh(x) === k);
/** Další nerozhodnutá platba od pozice start dál (dokola), jinak konec seznamu. */
function dalsiNerozhodnuta(start) {
  const n = karta.seznam.length;
  for (let j = 0; j < n; j++) { const i = (start + j) % n; if (!ROZH.has(karta.seznam[i])) return i; }
  return n;
}
function otevriKartu(odKlice) {
  karta.seznam = DATA.k_rozhodnuti.filter(x => x.klic).map(klicRozh);
  karta.i = odKlice ? Math.max(0, karta.seznam.indexOf(odKlice)) : dalsiNerozhodnuta(0);
  karta.rozbal = null;
  kresliKartu();
  if (!$("oknoPlatby").open) $("oknoPlatby").showModal();
}
function kresliKartu() {
  const t = $("platbaTelo"), k = karta.seznam[karta.i], p = k && polozka(k);
  if (!p) {
    const n = ROZH.size, zbyva = karta.seznam.filter(x => !ROZH.has(x)).length;
    t.innerHTML = `<h2 id="platbaNadpis">${zbyva ? "Hotovo pro teď" : "Všechno rozhodnuto"}</h2>
      <p>${n ? `Rozhodnuto ${plateb(n)}, zatím neuloženo.` : "Nic jsi nerozhodl."}${zbyva ? ` Nerozhodnuto zůstává ${plateb(zbyva)}.` : ""}</p>
      <div class="okno-akce"><button class="ved vlevo" type="button" data-zavrit>Zavřít</button>${n ? `<button class="hl" type="button" data-volba="ulozit">Uložit rozhodnutí</button>` : ""}</div>`;
    return;
  }
  const r = karta.rozbal, uz = ROZH.get(k), navrh = potvrditelny(p);
  // U „Žák tu už není“ program jmenuje žáka, který v evidenci není: jen jako důvod.
  const dalsi = p.navrhy.filter(j => j !== navrh && zakPodleKlice(j));
  t.innerHTML = `
    <div class="poradi">${karta.i + 1} z ${karta.seznam.length}, výpis ${esc(mesicRok(p.mesic))}</div>
    <h2 id="platbaNadpis">Komu patří tahle platba?</h2>
    <dl>
      <dt>Částka</dt><dd class="castka">${kc(p.castka)}</dd>
      <dt>Přišla</dt><dd>${esc(p.datum || "")}</dd>
      <dt>Plátce</dt><dd>${esc(p.platce || "neznámý plátce")}</dd>
      <dt>Zpráva</dt><dd>${p.zprava ? "„" + esc(p.zprava) + "“" : `<span class="meta">bez zprávy</span>`}${p.vs ? `, VS ${esc(p.vs)}` : ""}</dd>
      ${p.v_excelu ? `<dt>V Excelu</dt><dd>${esc(sTridou(p.v_excelu))}${zakPodleKlice(p.v_excelu) ? "" : ` <span class="meta">(není v evidenci)</span>`}</dd>` : ""}
      ${uz ? `<dt>Rozhodnuto</dt><dd class="vyber-zak ${uz.zak ? "" : "neni"}">${uz.zak ? esc(sTridou(uz.zak)) : "není za obědy"}</dd>` : ""}
    </dl>
    <div class="navrh ${navrh ? "" : "bez"}"><b>${navrh ? `Návrh: ${esc(sTridou(navrh))}` : "Program nemá návrh"}</b><p>${esc(proc(p))}${dalsi.length ? `. Další možnosti: ${dalsi.map(j => esc(sTridou(j))).join("; ")}` : ""}</p></div>
    <div class="ctyri">
      <button class="${navrh && !r ? "hl" : "ved"}" type="button" data-volba="potvrdit" ${navrh ? "" : "disabled"}>Potvrdit návrh</button>
      <button class="${navrh || r ? "ved" : "hl"}" type="button" data-volba="jinak" aria-expanded="${r === "jinak"}">Jiný žák</button>
      <button class="ved" type="button" data-volba="neni" aria-expanded="${r === "neni"}">Není za obědy</button>
      <button class="ved" type="button" data-volba="preskocit">Později</button>
    </div>
    ${r === "jinak" ? `<div class="rozbal">
      <div class="dva"><label>Žák<input type="text" id="jinakZak" list="jmenaZaku" placeholder="Začni psát jméno…" autocomplete="off" spellcheck="false"></label>
      <label>Poznámka<input type="text" id="jinakPozn" autocomplete="off" placeholder="nepovinná"></label></div>
      <datalist id="jmenaZaku">${DATA.zaci.map(z => `<option value="${esc(stitek(z))}">`).join("")}</datalist>
      <p class="chyba-pole" id="jinakChyba"></p>
      <div class="tlac"><button class="ved" type="button" data-volba="zpet">Zrušit</button><button class="hl" type="button" data-volba="jinak-ok">Připsat žákovi</button></div></div>` : ""}
    ${r === "neni" ? `<div class="rozbal">
      <p class="meta" style="margin:0">Žákovi se nic nepřipíše. Vrácení nebo zařazení jinam řeší Eva.</p>
      <label>Poznámka<input type="text" id="neniPozn" autocomplete="off" placeholder="např. platba za kurz"></label>
      <div class="tlac"><button class="ved" type="button" data-volba="zpet">Zrušit</button><button class="hl" type="button" data-volba="neni-ok">Uložit</button></div></div>` : ""}
    <div class="okno-akce"><button class="ved vlevo" type="button" data-zavrit>Zavřít</button>
      ${uz ? `<button class="ved" type="button" data-volba="zrusit">Zrušit rozhodnutí</button>` : ""}
      ${karta.i > 0 ? `<button class="ved" type="button" data-volba="predchozi">Předchozí</button>` : ""}</div>`;
  t.querySelector(".rozbal input[type=text]")?.focus();
}
function rozhodni(k, zak, neniObed, poznamka) {
  const p = polozka(k);
  ROZH.set(k, { mesic: p.mesic, klic: p.klic, otisk: p.otisk, zak: zak || null, neni_obed: !!neniObed, poznamka: poznamka || "" });
  karta.rozbal = null; karta.i = dalsiNerozhodnuta(karta.i + 1);
  kresliData(); kresliKartu();
}
$("platbaTelo").addEventListener("click", e => {
  const b = e.target.closest("[data-volba]"); if (!b) return;
  const v = b.dataset.volba, k = karta.seznam[karta.i], p = k && polozka(k);
  if (v === "ulozit") { $("oknoPlatby").close(); ulozitRozhodnuti(); return; }
  if (!p) return;
  if (v === "potvrdit") { const n = potvrditelny(p); if (n) rozhodni(k, n, false, ""); }
  else if (v === "jinak" || v === "neni") { karta.rozbal = karta.rozbal === v ? null : v; kresliKartu(); }
  else if (v === "zpet") { karta.rozbal = null; kresliKartu(); }
  else if (v === "jinak-ok") {
    const text = $("jinakZak").value.trim();
    // Z nabídky přijde štítek („Jméno, třída“); stačí i klíč evidence. Jmenovce
    // bez třídy nebrat: musí to být jednoznačné.
    const z = DATA.zaci.find(x => text === stitek(x) || text === x[0]);
    if (!z) { $("jinakChyba").textContent = text ? "Takový žák v seznamu není. Vyber ze seznamu, který se nabízí při psaní." : "Vyber žáka, ke kterému platba patří."; $("jinakZak").focus(); return; }
    rozhodni(k, z[0], false, $("jinakPozn").value.trim());
  }
  else if (v === "neni-ok") rozhodni(k, null, true, $("neniPozn").value.trim());
  else if (v === "zrusit") { ROZH.delete(k); kresliData(); kresliKartu(); }
  else if (v === "preskocit") { karta.rozbal = null; karta.i = karta.i + 1 < karta.seznam.length ? karta.i + 1 : karta.seznam.length; kresliKartu(); }
  else if (v === "predchozi") { karta.rozbal = null; karta.i--; kresliKartu(); }
});
$("platbaTelo").addEventListener("keydown", e => {
  if (e.key !== "Enter" || e.target.tagName !== "INPUT") return;
  e.preventDefault();
  $("platbaTelo").querySelector(".rozbal .hl")?.click();
});
$("data").addEventListener("click", e => {
  const r = e.target.closest("[data-rozhodnout]"); if (r) return otevriKartu(r.dataset.rozhodnout);
  if (e.target.closest("#stahnoutUpominky")) return stahnoutUpominky();
  if (e.target.closest("#doKonceptu")) return doKonceptu();
  const u = e.target.closest("[data-upominka]"); if (u) return stahnoutUpominky(u.dataset.upominka);
  const v = e.target.closest("[data-vyuctovani]"); if (v) return stahnoutVyuctovani(v.dataset.vyuctovani);
  // Klik na řádek žáka (kromě tlačítek v něm) rozbalí nebo sbalí jeho detail.
  const radek = e.target.closest("tr.zak");
  if (radek && (!e.target.closest("button, a") || e.target.closest(".jmeno-tl"))) {
    const k = radek.dataset.zak;
    if (OTEVRENE.has(k)) OTEVRENE.delete(k); else OTEVRENE.add(k);
    kresliData();
    document.querySelector(`tr.zak[data-zak="${CSS.escape(k)}"] .jmeno-tl`)?.focus();
    return;
  }
  const z = e.target.closest("[data-zrusit]"); if (z) { ROZH.delete(z.dataset.zrusit); kresliData(); return; }
  if (e.target.closest("#rozhodnoutVse")) return otevriKartu(null);
  if (e.target.closest("#ulozitRozh")) return ulozitRozhodnuti();
});
$("data").addEventListener("toggle", e => { if (e.target.id === "oddilPreplatky") PREPLATKY_OTEVRENE = e.target.open; }, true);
// Neuložená rozhodnutí by zavřením stránky zmizela.
addEventListener("beforeunload", e => { if (ROZH.size) e.preventDefault(); });

async function ulozitRozhodnuti() {
  const rozh = [...ROZH.values()];
  if (!rozh.length || ZANEPRAZDNENO) return;
  if (!STAV || STAV.denik || ciziZamek() || !PY_OK) { toast("Teď uložit nejde, složka je zaneprázdněná."); return; }
  zaneprazdni(true);
  okno(`<h2 id="oknoNadpis" hidden>Ukládám</h2><div class="zpracovavam" aria-live="polite">Ukládám rozhodnutí…</div><div class="krok-behu" id="krokBehu"></div>`);
  krok = t => { const k = $("krokBehu"); if (k) k.textContent = t; };
  let v;
  try {
    await uvolniStaryZamek();
    v = await zatriditPlatby(S, KDO, rozh, (soubory, r, drzi) => python("zatrid", { soubory, rozhodnuti: r, drziZamek: drzi }), krok);
  } catch (e) {
    v = { chybaStranky: e };
  } finally { krok = () => {}; }
  ZANEPRAZDNENO = false;
  if (v.chybaStranky || v.chyba) {
    const text = proObsluhu(v.chybaStranky ? v.chybaStranky.message : v.chyba);
    povolTlacitka();
    okno(`<h2 id="oknoNadpis">Rozhodnutí se neuložila</h2><p>${esc(text.startsWith("Program spadl") ? "Program spadl. Nic se nezapsalo, ozvi se Jiřímu." : text)}</p>${v.chyba ? `<p class="meta">Do složky se nic nezapsalo, rozhodnutí na stránce zůstala.</p>` : ""}<div class="okno-akce"><button class="hl" type="button" data-zavrit>Zavřít</button></div>`);
    await obnov().catch(() => {});
    return;
  }
  ROZH.clear();
  const p = v.prehled, upominek = p.doplatky.filter(z => z.upominka).length;
  // Dořešení běží pro měsíc rozhodnutí i pro poslední měsíc: stejná hláška jen jednou.
  const varovani = [...new Set(varovaniBehu(v.vystup))];
  okno(`<h2 id="oknoNadpis">Rozhodnutí jsou uložená</h2>
    <table class="vysledek"><tbody>
      <tr><td>Připsáno žákům</td><td class="k">${plateb(v.pocty.pripsano)}</td><td class="k">${kc(v.pocty.pripsano_kc)}</td></tr>
      ${v.pocty.pripsano > v.pocty.zak ? `<tr><td colspan="3" class="meta">Z toho ${plateb(v.pocty.pripsano - v.pocty.zak)} se jménem vyplněným dřív v Excelu.</td></tr>` : ""}
      ${v.pocty.neni_obed ? `<tr><td>Není za obědy</td><td class="k">${plateb(v.pocty.neni_obed)}</td><td></td></tr>` : ""}
      <tr><td>Dluží teď</td><td class="k">${zaku(p.doplatky.length)}</td><td class="k">${kc(p.doplatky.reduce((a, z) => a - z.celkem, 0))}</td></tr>
      <tr><td>Koncepty upomínek</td><td class="k">${cislo(upominek)}</td><td></td></tr>
    </tbody></table>
    ${varovani.length ? `<div class="varovani">Něco nesedí:<ul>${varovani.map(t => `<li>${esc(proObsluhu(t))}</li>`).join("")}</ul></div>` : ""}
    <div class="okno-akce"><button class="hl" type="button" data-zavrit>Zavřít</button></div>`);
  try { await obnov(); } catch (e) { toast("Stav složky se nenačetl, obnov stránku."); }
  povolTlacitka();
}

async function vratit() {
  const d = STAV?.denik, z = STAV?.zamek;
  const co = d?.mesic === "zatřídění" ? "ukládáním rozhodnutí" : `zpracováním ${d?.mesic || ""}`;
  if (!d || !confirm(`Vrátit složku do stavu před ${co}? Co se stihlo zapsat, se smaže.`)) return;
  zaneprazdni(true);
  try {
    await vratPredBehem(S, KDO, () => {}, { stary: z && z.stary ? z : null });
    await obnov();
    toast(d.mesic === "zatřídění" ? "Vráceno. Rozhodnutí můžeš uložit znovu." : "Vráceno. Teď můžeš měsíc zpracovat znovu.");
  } catch (e) {
    okno(`<h2 id="oknoNadpis">Vrácení se nepovedlo</h2><p>${esc(proObsluhu(e.message))}</p><p class="meta">Vracení jde zkusit znovu.</p><div class="okno-akce"><button class="hl" type="button" data-zavrit>Zavřít</button></div>`);
    await obnov().catch(() => {});
  } finally { zaneprazdni(false); }
}

/** Koncepty upomínek: jeden jako .eml, všechny jako zip. Nic se neodesílá. */
async function stahnoutUpominky(jen = null) {
  if (!DATA?.upominky || !DATA_STAV || ROZH.size || ZANEPRAZDNENO) return;
  zaneprazdni(true);
  try {
    const soubory = await stahniUpominky(S, DATA_STAV, DATA.upominky, jen);
    const nazvy = Object.keys(soubory);
    if (jen) stahniSoubor(soubory[nazvy[0]], nazvy[0], "message/rfc822");
    else {
      stahniSoubor(await python("zabal", { soubory }), `Upomínky ${DATA.posledni}.zip`, "application/zip");
      toast(`Staženo: ${nUpominek(nazvy.length)}. Rozbal zip a každou otevři dvojklikem v Outlooku.`);
    }
  } catch (e) {
    if (e.kod !== "zmeneno") { toast("Upomínky se nestáhly: " + e.message); return; }
    // Někdo mezitím složku změnil: načíst znovu a nechat obsluhu stáhnout nové upomínky.
    await obnov().catch(() => {});
    toast("Složka se mezitím změnila, stránka se načetla znovu. Upomínky stáhni znovu.");
  } finally { zaneprazdni(false); }
}

/**
 * Upomínky jako koncepty do schránky jídelny (Graph). Nic se neodesílá: koncepty odešle
 * obsluha v Outlooku. Co už v Konceptech je, se znovu nenahraje (deník ve složce).
 */
async function doKonceptu() {
  if (!KLIENT_POSTA || !DATA?.upominky || !DATA_STAV || ROZH.size || ZANEPRAZDNENO) return;
  // Upomínky, stav i měsíc z téže chvíle: obnova stránky během potvrzení je nesmí smíchat.
  const u = DATA.upominky, stav = DATA_STAV, mesic = DATA.posledni;
  const n = u.seznam.filter(x => x.komu.length && !x.problem).length;
  if (!confirm(`Nahrát ${nUpominek(n)} jako koncepty do schránky ${CFG.schranka}? Nic se neodešle, koncepty pak odešleš v Outlooku.`)) return;
  zaneprazdni(true);
  okno(`<h2 id="oknoNadpis" hidden>Nahrávám</h2><div class="zpracovavam" aria-live="polite">Nahrávám upomínky do Konceptů…</div><div class="krok-behu" id="krokBehu"></div>`);
  const hlas = t => { const k = $("krokBehu"); if (k) k.textContent = t; };
  let v;
  try {
    // Oprávnění k poště dřív než zámek: může poslat stránku na přihlášení Microsoftu.
    await TOKEN_POSTA?.();
    await uvolniStaryZamek();
    if (DATA_STAV !== stav) throw new Chyba("Stránka se mezitím načetla znovu.", { kod: "zmeneno" });
    v = await nahrajKoncepty(S, KLIENT_POSTA, CFG.schranka, KDO, stav, u, mesic, hlas);
  } catch (e) {
    ZANEPRAZDNENO = false; povolTlacitka();
    const zmena = e.kod === "zmeneno";
    // Chyby před nahráváním (kontroly, zámek) nic nezaložily; jinak se mohla část stihnout.
    const predem = ["zmeneno", "upominky", "zamceno"].includes(e.kod);
    okno(`<h2 id="oknoNadpis">Upomínky se nenahrály${predem ? "" : " celé"}</h2><p>${esc(zmena ? "Složka se mezitím změnila. Stránka se načte znovu, pak to zkus ještě jednou." : proObsluhu(e.message))}</p><p class="meta">${predem ? "Do Konceptů nic nepřibylo." : "Část se mohla stihnout: podívej se do Konceptů. Co se stihlo, se příště znovu nenahraje. Když to nepůjde, ozvi se Jiřímu."}</p><div class="okno-akce"><button class="hl" type="button" data-zavrit>Zavřít</button></div>`);
    if (zmena) await obnov().catch(() => {});
    return;
  }
  ZANEPRAZDNENO = false; povolTlacitka();
  const jmena = kl => kl.map(k => esc(sTridou(k))).join(", ");
  const radky = [
    v.nahrano && `<tr><td>Nahráno do Konceptů</td><td class="k">${nUpominek(v.nahrano)}</td></tr>`,
    v.znovu && `<tr><td>Nahráno znovu (upomínka se změnila)</td><td class="k">${nUpominek(v.znovu)}</td></tr>`,
    v.uz && `<tr><td>Už v Konceptech z dřívějška</td><td class="k">${nUpominek(v.uz)}</td></tr>`,
    v.bezMailu && `<tr><td>Bez e-mailu, nenahráno</td><td class="k">${nUpominek(v.bezMailu)}</td></tr>`,
    v.sProblemem && `<tr><td>S problémem, nenahráno</td><td class="k">${nUpominek(v.sProblemem)}</td></tr>`,
  ].filter(Boolean).join("");
  const pozor = [
    v.zastaveno && `Nahrávání se zastavilo: ${esc(proObsluhu(v.zastaveno))}`,
    v.nejasne.length && `Nevím, jestli koncept vznikl (${jmena(v.nejasne)}). Podívej se do Konceptů, znovu se sám nenahraje. Ozvi se Jiřímu.`,
    v.zmenene.length && `Upomínka se od nahrání změnila a starý koncept je pořád ve schránce (${jmena(v.zmenene)}). Starý koncept smaž a nahraj znovu.`,
    v.nesedi.length && `Koncept má jiné příjemce než upomínka (${jmena(v.nesedi)}). Neodesílej ho, smaž ho a ozvi se Jiřímu.`,
  ].filter(Boolean);
  okno(`<h2 id="oknoNadpis">${pozor.length ? "Upomínky nahrané jen zčásti" : "Upomínky jsou v Konceptech"}</h2>
    <table class="vysledek"><tbody>${radky}</tbody></table>
    ${pozor.length ? `<div class="varovani"><ul>${pozor.map(t => `<li>${t}</li>`).join("")}</ul></div>` : ""}
    <p class="meta">Schránka ${esc(CFG.schranka)}, složka Koncepty. Nic se neodeslalo.</p>
    <div class="okno-akce"><button class="hl" type="button" data-zavrit>Zavřít</button></div>`);
  try { await obnov(); } catch (e) { toast("Stav složky se nenačetl, obnov stránku."); }
}

async function stahnoutVyuctovani(klic) {
  if (!DATA_STAV || ZANEPRAZDNENO) return;
  zaneprazdni(true);
  try {
    const dnes = new Date().toLocaleDateString("sv-SE");   // YYYY-MM-DD
    const v = await stahniVyuctovani(S, DATA_STAV, soubory => python("vyuctovani", { soubory, klic, dnes }));
    stahniSoubor(v.data, v.nazev, "application/pdf");
  } catch (e) { toast("Vyúčtování se nestáhlo: " + proObsluhu(e.message)); }
  finally { zaneprazdni(false); }
}

async function ulozExcel() {
  const p = STAV?.strom.get(DATA?.kontrola); if (!p) return;
  zaneprazdni(true);
  try { stahniSoubor(await stahni(S, p), `Obědy ${DATA.posledni}.xlsx`, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"); }
  catch (e) { toast("Excel se nestáhl: " + e.message); }
  finally { zaneprazdni(false); }
}

// Když složku drží jiná stránka, každou minutu se podívat znovu: po jejím doběhnutí
// (nebo když zámek zestárne) se tlačítka zase povolí bez obnovení stránky.
setInterval(() => {
  if (!S || ZANEPRAZDNENO || !STAV?.zamek) return;
  const drzel = STAV.zamek;
  nactiStav(S).then(st => {
    if (ZANEPRAZDNENO) return;
    STAV = st; kresliListu();
    if (!st.zamek && drzel) obnov().catch(() => {});
  }).catch(() => {});
}, 60000);

// ---------- start ----------
async function otevri(odkaz) {
  S = await otevriSlozku(KLIENT, odkaz);
  localStorage.setItem(ULOZENY_ODKAZ, odkaz);
  $("vOdkaz").hidden = true; $("vObedy").hidden = false;
  await obnov();
}

async function start() {
  const zAdresy = new URLSearchParams(location.search).get("slozka");
  if (zAdresy) localStorage.setItem(ULOZENY_ODKAZ, zAdresy.trim());
  const uzivatel = await prihlas(CFG);
  KDO = uzivatel.jmeno;
  $("uzivatel").textContent = uzivatel.jmeno;
  if (uzivatel.odhlas) { $("odhlasit").hidden = false; $("odhlasit").onclick = uzivatel.odhlas; }
  $("rezim").textContent = CFG.rezim === "test" ? "TESTOVACÍ režim, nic se neposílá do školního Microsoftu." : "";
  KLIENT = vytvorKlienta({ zaklad: CFG.zaklad, ziskejToken: uzivatel.token, hlasOpakovani: t => { if (ZANEPRAZDNENO) krok(t); } });
  if (CFG.schranka && uzivatel.tokenPosta) {
    TOKEN_POSTA = uzivatel.tokenPosta;
    KLIENT_POSTA = vytvorKlienta({ zaklad: CFG.zaklad, ziskejToken: uzivatel.tokenPosta, opakovani: { pokusu: 1 } });
  }

  $("nahratVypis").onclick = () => $("fVypis").click();
  $("nahratVykaz").onclick = () => $("fVykaz").click();
  $("fVypis").onchange = () => nahrat("vypis", $("fVypis"));
  $("fVykaz").onchange = () => nahrat("vykaz", $("fVykaz"));
  $("zpracovat").onclick = zpracovat;
  $("vratit").onclick = vratit;
  $("excel").onclick = ulozExcel;
  $("ulozOdkaz").onclick = async () => {
    $("odkazChyba").textContent = "";
    try { await otevri($("odkaz").value.trim()); } catch (e) { $("odkazChyba").textContent = e.message; }
  };

  // Výpočet se načítá hned na pozadí, ať je při zpracování připravený.
  python("priprav").then(v => { PY_OK = true; $("verze").textContent = "Verze " + v.verze; povolTlacitka(); })
    .catch(e => { $("data").innerHTML = `<p class="prazdne spatne">Výpočet se nenačetl (${esc(e.message)}). Zkus stránku otevřít znovu, nebo se ozvi Jiřímu.</p>`; });

  const odkaz = localStorage.getItem(ULOZENY_ODKAZ);
  $("stavStranky").hidden = true;
  if (!odkaz) { $("vOdkaz").hidden = false; return; }
  try { await otevri(odkaz); }
  catch (e) {
    $("vObedy").hidden = true; $("vOdkaz").hidden = false; $("odkaz").value = odkaz;
    $("odkazChyba").textContent = e.message;
  }
}

start().catch(e => {
  const s = $("stavStranky"); s.hidden = false; s.classList.add("chyba");
  s.textContent = "Stránka se nenačetla: " + (e instanceof Chyba ? e.message : e?.message || e);
});
