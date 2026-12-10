// Postupy první obrazovky bez DOM (testují se pod Node proti mocku):
// stav složky, nahrání výpisu a výkazu, běh měsíce obědů, výstupy ke stažení.
// Každý zápis do složky jde pod zámkem vystupy/web.zamek a zámek se vždy uvolní.
// Zápis běhu jde pod deníkem: přerušený běh se vrací vratPredBehem.
import * as g from "./graph.js";
import { DENIK, ZALOHA, ctiDenik, planZapisu, preskocit, smazZalohu, stahniVstupy, vratPodleDeniku, zapis } from "./synchronizace.js";

export const MESICE = ["září", "říjen", "listopad", "prosinec", "leden",
  "únor", "březen", "duben", "květen", "červen"];
export const STAV = "vystupy/stav-2026-27.json";
export const AKTUALNI = "vstupy/aktualni/";

const jmeno = rel => rel.slice(rel.lastIndexOf("/") + 1);
const pripona = n => n.toLowerCase().slice(n.lastIndexOf("."));
/** Soubor s nápovědou ze zakládací složky („SEM PATRI DVA SOUBORY.txt“): není vstup. */
export const jeNapoveda = n => /^SEM PATRI .*\.txt$/i.test(n);

/** Přehled složky pro první obrazovku. */
export async function nactiStav(s) {
  const strom = await g.seznam(s, { preskoc: preskocit });
  let zapsane = null;
  const stav = strom.get(STAV);
  if (stav) {
    try { zapsane = JSON.parse(new TextDecoder().decode(await g.stahni(s, stav))).zapsane_mesice || []; }
    catch (e) { zapsane = null; }
  }
  const aktualni = { vypis: [], vykaz: [], jine: [] };
  for (const p of strom.values()) {
    if (p.slozka || !p.rel.startsWith(AKTUALNI) || p.rel.slice(AKTUALNI.length).includes("/")) continue;
    const n = jmeno(p.rel);
    if (n.startsWith("~$") || jeNapoveda(n)) continue;
    (pripona(n) === ".xlsx" ? aktualni.vypis : [".xls", ".pdf"].includes(pripona(n)) ? aktualni.vykaz : aktualni.jine).push(n);
  }
  const vystupy = MESICE.filter(m => strom.get("vystupy/" + m)?.slozka).map(m => {
    const soubory = [...strom.values()].filter(p => !p.slozka && p.rel.startsWith(`vystupy/${m}/`));
    return { mesic: m, souboru: soubory.length, velikost: soubory.reduce((a, p) => a + p.velikost, 0) };
  });
  const zamek = strom.has(g.ZAMEK) ? await g.ctiZamek(s) : null;
  if (zamek) zamek.stary = Date.now() - new Date(zamek.kdy) > g.ZAMEK_PLATI_MS;
  const denik = await ctiDenik(s, strom.get(DENIK));
  return { strom, zapsane, aktualni, vystupy, zamek, denik };
}

/** Měsíc, který je na řadě: první nezapsaný. */
export function navrhMesice(zapsane) {
  return MESICE.find(m => !(zapsane || []).includes(m)) || MESICE[MESICE.length - 1];
}

/** Ověří soubory k nahrání; vrací seznam chyb (prázdný = v pořádku). */
export function overVstupy({ vypis, vykaz }) {
  const chyby = [];
  if (!vypis && !vykaz) chyby.push("Vyber výpis nebo výkaz.");
  if (vypis && pripona(vypis.jmeno) !== ".xlsx") chyby.push("Výpis z banky musí být sešit .xlsx (export z George).");
  if (vykaz && pripona(vykaz.jmeno) === ".pdf") chyby.push("Výkaz v PDF stránka nepřečte. Vyžádej si od jídelny .xls.");
  else if (vykaz && pripona(vykaz.jmeno) !== ".xls") chyby.push("Výkaz od jídelny musí být .xls.");
  for (const f of [vypis, vykaz]) if (f && !f.data?.length) chyby.push(`${f.jmeno} je prázdný.`);
  return chyby;
}

const ROZEPSANO = "Ve složce je přerušený běh. Nejdřív ho vrať tlačítkem „Vrátit do stavu před během“.";

async function podZamkem(s, kdo, proc, fn, { obnovaMs, overMs, stary = null } = {}) {
  const zamek = stary ? await g.prevezmiZamek(s, stary, kdo, proc) : await g.zamkni(s, kdo, proc);
  const hlidac = g.hlidejZamek(s, zamek, obnovaMs ?? g.ZAMEK_OBNOVA_MS, overMs);
  let vysl;
  try { vysl = await fn(zamek, hlidac); }
  catch (e) { await hlidac.zastav(); await g.odemkni(s, zamek).catch(() => {}); throw e; }
  await hlidac.zastav();
  // Po úspěchu se neuvolněný zámek musí ohlásit: jinak by složka zůstala zamčená a nikdo
  // by nevěděl proč. Cizí zámek (jiný eTag) odemkni() nechá být a vrátí false.
  try { await g.odemkni(s, zamek); }
  catch (e) {
    throw new g.Chyba(`Hotovo, ale zámek složky se nepodařilo uvolnit (${e.message}). Dej Obnovit; když zůstane, za ${g.ZAMEK_PLATI_MINUT} minut ho půjde převzít.`,
      { kod: "odemknuti", info: { vysl } });
  }
  return vysl;
}

/** Nahraje výpis a výkaz do vstupy/aktualni. Nic nepřepíše a nepřidá druhý výpis k prvnímu. */
export async function nahrajVstupy(s, kdo, soubory) {
  const chyby = overVstupy(soubory);
  if (chyby.length) throw new g.Chyba(chyby.join(" "), { kod: "vstupy" });
  return podZamkem(s, kdo, "nahrání vstupů", async () => {
    const { aktualni, denik } = await nactiStav(s);
    if (denik) throw new g.Chyba(ROZEPSANO, { kod: "rozepsano" });
    if (soubory.vypis && aktualni.vypis.length)
      throw new g.Chyba(`Ve vstupy/aktualni už je výpis (${aktualni.vypis.join(", ")}). Nejdřív spusť měsíc, nebo ho odeber v OneDrivu.`, { kod: "aktualni" });
    if (soubory.vykaz && aktualni.vykaz.length)
      throw new g.Chyba(`Ve vstupy/aktualni už je výkaz (${aktualni.vykaz.join(", ")}). Nejdřív spusť měsíc, nebo ho odeber v OneDrivu.`, { kod: "aktualni" });
    const nahrano = [];
    for (const f of [soubory.vypis, soubory.vykaz].filter(Boolean)) {
      await g.nahrajNovy(s, AKTUALNI + f.jmeno, f.data);
      nahrano.push(f.jmeno);
    }
    return nahrano;
  });
}

/**
 * Běh měsíce obědů: zámek, stažení vstupů a stavu, Python (spustPython), zápis změn.
 * spustPython(soubory, mesic, drziZamek) → {vystup, chyba, zmenene, nove, zmizele}
 */
export async function spustMesic(s, kdo, mesic, spustPython, hlas = () => {}, { obnovaMs, overMs } = {}) {
  if (!MESICE.includes(mesic)) throw new g.Chyba(`Neznámý měsíc ${mesic}.`, { kod: "mesic" });
  return podZamkem(s, kdo, `obědy ${mesic}`, async (zamek, hlidac) => {
    hlas("Čtu složku");
    const strom = await g.seznam(s, { preskoc: preskocit });
    if (strom.has(DENIK)) throw new g.Chyba(ROZEPSANO, { kod: "rozepsano" });
    const { soubory, polozky } = await stahniVstupy(s, strom, hlas);
    hlas(`Počítám ${mesic}`);
    const v = await spustPython(soubory, mesic, true);
    if (v.chyba) return { vystup: v.vystup, chyba: v.chyba, zapsano: [], smazano: [], vystupy: {} };
    await hlidac.zkontroluj();
    // Zbytek zálohy z dřívějšího běhu (deník už smazaný, záloha ne) by bránil nové záloze.
    if (strom.has(ZALOHA)) await smazZalohu(s, () => hlidac.over());
    const plan = planZapisu(v, polozky, strom);
    const { zapsano, smazano } = await zapis(s, plan, v, polozky, hlas, { puvodni: soubory, denik: { kdo, mesic }, pred: () => hlidac.over() });
    const predpona = `vystupy/${mesic}/`;
    const vystupy = Object.fromEntries(Object.entries(v.nove).filter(([r]) => r.startsWith(predpona))
      .map(([r, d]) => [r.slice(predpona.length), d]));
    return { vystup: v.vystup, chyba: null, zapsano, smazano, vystupy };
  }, { obnovaMs, overMs });
}

/**
 * Vrátí složku do stavu před přerušeným během (podle deníku). `stary` = starý zámek
 * zavřené stránky, který se má převzít (jen když se 15 minut neobnovil).
 */
export async function vratPredBehem(s, kdo, hlas = () => {}, { stary = null } = {}) {
  return podZamkem(s, kdo, "vrácení přerušeného běhu", (z, hlidac) => vratPodleDeniku(s, hlas, () => hlidac.over()), { stary });
}

/** Soubory výstupů měsíce ze složky: {cesta v měsíci: data}. */
export async function souboryMesice(s, mesic, strom, hlas = () => {}) {
  const predpona = `vystupy/${mesic}/`;
  const vyber = [...strom.values()].filter(p => !p.slozka && p.rel.startsWith(predpona));
  const vysl = {};
  for (const [i, p] of vyber.entries()) {
    vysl[p.rel.slice(predpona.length)] = await g.stahni(s, p);
    hlas(`Stahuji výstupy ${i + 1}/${vyber.length}`);
  }
  return vysl;
}
