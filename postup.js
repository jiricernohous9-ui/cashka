// Postupy obrazovek bez DOM (testují se pod Node proti mocku):
// stav složky, nahrání výpisu a výkazu, běh měsíce obědů, běh Payments, výstupy ke stažení.
// Každý zápis do složky jde pod zámkem vystupy/web.zamek a zámek se vždy uvolní.
// Zápis běhu jde pod deníkem: přerušený běh se vrací vratPredBehem.
import * as g from "./graph.js";
import { zalozKoncept, najdiKoncept } from "./posta.js";
import { DENIK, ZALOHA, ctiDenik, jenPotrebne, planZapisu, preskocit, smazZalohu, stahniVstupy, stahnoutPredBehem, vratPodleDeniku, zapis } from "./synchronizace.js";

export const MESICE = ["září", "říjen", "listopad", "prosinec", "leden",
  "únor", "březen", "duben", "květen", "červen"];
export const STAV = "vystupy/stav-2026-27.json";
export const AKTUALNI = "vstupy/aktualni/";
/** Payments: výpisy, které nahrává stránka, a výstupy s frontou (návrh, docs/plany/2026-12-10-cashka-payments.md). */
export const VYPISY = "vstupy/vypisy/";
export const PAYMENTS = "vystupy/payments/";
export const STAV_PAYMENTS = PAYMENTS + "STAV.txt";
/** Deník a hlášky: běh Payments se v nich jmenuje takhle (u obědů je tam měsíc). */
export const BEH_PAYMENTS = "Payments";

/**
 * Co se stáhne před během Payments: totéž co u obědů a navíc celé vystupy/payments/.
 * Běh v ní staré upomínky a tabulky akcí maže a vyrábí znovu, takže je musí vidět,
 * a čte z ní frontu s rozhodnutími.
 */
export function stahnoutProPayments(rel) {
  if (stahnoutPredBehem(rel)) return true;
  const casti = rel.split("/"), jm = casti[casti.length - 1];
  // Složky odložené starým programem (…-stare-…, …-puvodni-…) ne: úklid by je v prohlížeči
  // přesunul do vystupy/_stare, kterou stránka nečte ani nezapisuje.
  if (casti.slice(0, -1).some(c => /-(stare|puvodni)-\d{8}-\d{4,6}$/.test(c))) return false;
  return rel.startsWith(PAYMENTS) && !jm.startsWith("~$") && jm !== ".DS_Store";
}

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
  return { strom, zapsane, aktualni, vystupy, zamek, denik, payments: await stavPayments(s, strom) };
}

/** Payments na obrazovce: nahrané výpisy, STAV.txt posledního běhu (jen počty), výstupy. */
export async function stavPayments(s, strom) {
  const vypisy = [...strom.values()]
    .filter(p => !p.slozka && p.rel.startsWith(VYPISY) && !p.rel.slice(VYPISY.length).includes("/"))
    .map(p => jmeno(p.rel)).filter(n => pripona(n) === ".xlsx" && !n.startsWith("~$")).sort();
  const vystupy = [...strom.values()].filter(p => !p.slozka && p.rel.startsWith(PAYMENTS));
  const st = strom.get(STAV_PAYMENTS);
  let stav = null;
  if (st) {
    try { stav = new TextDecoder().decode(await g.stahni(s, st)).replace(/\r\n/g, "\n").trim(); }
    catch (e) { stav = null; }
  }
  return { vypisy, stav, kdy: st?.zmeneno || null, souboru: vystupy.length,
    velikost: vystupy.reduce((a, p) => a + p.velikost, 0) };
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
  return podZamkem(s, kdo, "nahrání vstupů", async (zamek, hlidac) => {
    const { aktualni, denik } = await nactiStav(s);
    if (denik) throw new g.Chyba(ROZEPSANO, { kod: "rozepsano" });
    if (soubory.vypis && aktualni.vypis.length)
      throw new g.Chyba(`Ve vstupy/aktualni už je výpis (${aktualni.vypis.join(", ")}). Nejdřív spusť měsíc, nebo ho odeber v OneDrivu.`, { kod: "aktualni" });
    if (soubory.vykaz && aktualni.vykaz.length)
      throw new g.Chyba(`Ve vstupy/aktualni už je výkaz (${aktualni.vykaz.join(", ")}). Nejdřív spusť měsíc, nebo ho odeber v OneDrivu.`, { kod: "aktualni" });
    const nahrano = [];
    for (const f of [soubory.vypis, soubory.vykaz].filter(Boolean)) {
      await hlidac.over();
      await g.nahrajNovy(s, AKTUALNI + f.jmeno, f.data, { pred: () => hlidac.over() });
      nahrano.push(f.jmeno);
    }
    return nahrano;
  });
}

/**
 * Běh nad složkou se zápisem: zámek, stažení (`stahnout` vybírá co), Python
 * (`spust(soubory)`), zápis změn pod deníkem. Vrací {v, soubory} nebo vyhodí Chybu.
 */
async function behSeZapisem(s, kdo, { proc, nazev, stahnout, spust, hlas, obnovaMs, overMs, kontrola = () => {} }) {
  return podZamkem(s, kdo, proc, async (zamek, hlidac) => {
    hlas("Čtu složku");
    const strom = await g.seznam(s, { preskoc: preskocit });
    if (strom.has(DENIK)) throw new g.Chyba(ROZEPSANO, { kod: "rozepsano" });
    kontrola(strom);
    const { soubory, polozky } = await stahniVstupy(s, strom, hlas, stahnout);
    hlas(`Počítám ${nazev}`);
    // Čas změny z OneDrivu: Payments podle něj vybírá novější ze dvou výpisů téhož období.
    const casy = {};
    for (const [rel, p] of polozky) { const t = Date.parse(p.zmeneno); if (Number.isFinite(t)) casy[rel] = t / 1000; }
    const v = await spust(soubory, casy);
    if (v.chyba) return { v, soubory, zapsano: [], smazano: [] };
    await hlidac.zkontroluj();
    // Zbytek zálohy z dřívějšího běhu (deník už smazaný, záloha ne) by bránil nové záloze.
    if (strom.has(ZALOHA)) await smazZalohu(s, () => hlidac.over());
    const plan = planZapisu(v, polozky, strom);
    const { zapsano, smazano } = await zapis(s, plan, v, polozky, hlas,
      { puvodni: soubory, denik: { kdo, mesic: nazev }, pred: () => hlidac.over(), stahnout });
    return { v, soubory, zapsano, smazano };
  }, { obnovaMs, overMs });
}

/**
 * Běh měsíce obědů: zámek, stažení vstupů a stavu, Python (spustPython), zápis změn.
 * spustPython(soubory, mesic, drziZamek) → {vystup, chyba, zmenene, nove, zmizele}
 */
export async function spustMesic(s, kdo, mesic, spustPython, hlas = () => {}, { obnovaMs, overMs } = {}) {
  if (!MESICE.includes(mesic)) throw new g.Chyba(`Neznámý měsíc ${mesic}.`, { kod: "mesic" });
  const { v, zapsano, smazano } = await behSeZapisem(s, kdo, {
    proc: `obědy ${mesic}`, nazev: mesic, stahnout: stahnoutPredBehem, hlas, obnovaMs, overMs,
    spust: soubory => spustPython(soubory, mesic, true),
  });
  if (v.chyba) return { vystup: v.vystup, chyba: v.chyba, zapsano: [], smazano: [], vystupy: {} };
  const predpona = `vystupy/${mesic}/`;
  const vystupy = Object.fromEntries(Object.entries(v.nove).filter(([r]) => r.startsWith(predpona))
    .map(([r, d]) => [r.slice(predpona.length), d]));
  return { vystup: v.vystup, chyba: null, zapsano, smazano, vystupy, prehled: v.prehled || null };
}

/**
 * Co se stáhne před zatříděním plateb: totéž co před během a k tomu celé výstupy
 * dotčených měsíců. Dořešení v nich čte frontu a dopsano.json a kartičky, maily
 * a přehledy vyrábí znovu (staré musí vidět, ať se smažou ty, které zmizely).
 */
export function stahnoutProZatrideni(mesice) {
  return rel => {
    if (stahnoutPredBehem(rel)) return true;
    const casti = rel.split("/"), jm = casti[casti.length - 1];
    if (casti[0] !== "vystupy" || !mesice.includes(casti[1]) || casti.length < 3) return false;
    // Složky odložené starým programem ne, úklid by je přesouval (viz stahnoutProPayments).
    if (casti.slice(0, -1).some(c => /-(stare|puvodni)-\d{8}-\d{4,6}$/.test(c))) return false;
    return !jm.startsWith("~$") && jm !== ".DS_Store";
  };
}

/**
 * Zatřídí platby z karty na stránce Obědy: rozhodnutí [{mesic, klic, zak | neni_obed,
 * poznamka}] zapíše do front měsíců a dořeší je (src/zatrideni.py), pod zámkem a deníkem
 * jako běh měsíce. `spustPython(soubory, rozhodnuti, drziZamek)` je zatridObedy z jádra.
 * Vrací {chyba, vystup, pocty, prehled, zapsano, smazano}.
 */
export async function zatriditPlatby(s, kdo, rozhodnuti, spustPython, hlas = () => {}, { obnovaMs, overMs } = {}) {
  const mesice = [...new Set(rozhodnuti.map(r => r.mesic))];
  if (!rozhodnuti.length || mesice.some(m => !MESICE.includes(m)))
    throw new g.Chyba("Není co zatřídit.", { kod: "mesic" });
  const pripisuje = rozhodnuti.some(r => r.zak);
  const { v, zapsano, smazano } = await behSeZapisem(s, kdo, {
    proc: "zatřídění plateb", nazev: "zatřídění", stahnout: stahnoutProZatrideni(mesice), hlas, obnovaMs, overMs,
    // Připsání do dřívějšího měsíce vyrobí znovu i upomínky posledního zapsaného
    // (src/zatrideni.py), takže se stahuje i jeho složka. Určuje se pod zámkem ze
    // stromu, který se pak stahuje (mezitím zpracovaný měsíc se tak nepřehlédne).
    kontrola: strom => {
      const posledni = MESICE.filter(m => strom.has(`vystupy/${m}/fronta-${m}.xlsx`)).pop();
      if (pripisuje && posledni && !mesice.includes(posledni)) mesice.push(posledni);
    },
    spust: soubory => spustPython(soubory, rozhodnuti, true),
  });
  if (v.chyba) return { vystup: v.vystup, chyba: v.chyba, zapsano: [], smazano: [] };
  return { vystup: v.vystup, chyba: null, pocty: v.pocty, prehled: v.prehled, zapsano, smazano };
}

/**
 * Co potřebují data stránky Obědy (src/obedy_prehled.py): stav roku, u každého
 * zapsaného měsíce jeho fronta, záznam dořešení a rozpis plateb (detail žáka)
 * a u posledního seznam konceptů upomínek. Nic dalšího se nestahuje.
 */
export function souboryPrehledu(strom, zapsane) {
  const rels = [STAV];
  for (const m of zapsane || []) rels.push(`vystupy/${m}/fronta-${m}.xlsx`, `vystupy/${m}/dopsano.json`, `vystupy/${m}/platby-${m}.json`);
  const posledni = MESICE.filter(m => (zapsane || []).includes(m)).pop();
  if (posledni) rels.push(`vystupy/${posledni}/koncepty-${posledni}.xlsx`);
  return rels.filter(r => strom.get(r) && !strom.get(r).slozka);
}

/**
 * Koncepty upomínek ke stažení (.eml z maily/ posledního měsíce). `stav` je stav složky,
 * ze kterého jsou `upominky` (data stránky); `jen` = cesta jednoho .eml, jinak všechny.
 * Nic neodesílá ani nezapisuje. Vrací {jméno .eml: bajty}. Odmítne (kod "upominky"):
 * upomínky, které nesedí se stavem roku (program netipuje, která strana platí), neúplnou
 * dávku (dala by se omylem rozeslat jako celá) a dvě upomínky pod stejným jménem souboru.
 * Odmítne i rozepsanou složku (deník, cizí zámek) a složku, která se od načtení dat
 * změnila (kod "zmeneno", stránka se má načíst znovu): jinak by šla stará nebo smíšená dávka.
 */
export async function stahniUpominky(s, stav, upominky, jen = null, { podMymZamkem = false } = {}) {
  if (!upominky || upominky.chybi || !upominky.seznam.length)
    throw new g.Chyba("Upomínky k poslednímu měsíci nejsou.", { kod: "upominky" });
  if (upominky.nesedi)
    throw new g.Chyba("Upomínky nesedí s doplatky. Nestahuj je a ozvi se Jiřímu.", { kod: "upominky" });
  const vse = upominky.seznam.map(u => u.eml);
  const jmena = vse.map(jmeno);
  if (new Set(jmena).size !== jmena.length)
    throw new g.Chyba("Dvě upomínky mají stejné jméno souboru. Ozvi se Jiřímu.", { kod: "upominky" });
  const chybi = vse.filter(r => !stav.strom.get(r) || stav.strom.get(r).slozka);
  if (chybi.length)
    throw new g.Chyba(`Ve složce chybí ${chybi.length} z ${vse.length} upomínek. Ozvi se Jiřímu.`, { kod: "upominky", info: { chybi } });
  const rels = jen == null ? vse : vse.filter(r => r === jen);
  if (!rels.length) throw new g.Chyba("Tahle upomínka mezi koncepty není.", { kod: "upominky" });
  // Na čem upomínky stojí: data stránky (stav roku, fronty, koncepty) a samotné .eml.
  const hlidane = [...souboryPrehledu(stav.strom, stav.zapsane), ...vse];
  const overSlozku = async () => {
    const ted = await nactiStav(s);
    // Pod vlastním zámkem (nahrání do Konceptů) je zámek náš; deník cizího běhu ale vadí vždy.
    if (ted.denik || (!podMymZamkem && ted.zamek && !ted.zamek.stary))
      throw new g.Chyba("Složku teď někdo zapisuje. Upomínky stáhni, až doběhne.", { kod: "upominky" });
    const jine = hlidane.filter(r => ted.strom.get(r)?.eTag !== stav.strom.get(r)?.eTag);
    if (jine.length || souboryPrehledu(ted.strom, ted.zapsane).some(r => !stav.strom.get(r)))
      throw new g.Chyba("Složka se od načtení stránky změnila.", { kod: "zmeneno" });
  };
  await overSlozku();
  const soubory = {};
  for (const rel of rels) soubory[jmeno(rel)] = await g.stahni(s, stav.strom.get(rel));
  // A znovu po stažení: kdyby mezitím začal zápis, mohla by být dávka smíšená.
  await overSlozku();
  return soubory;
}

/** Deník konceptů v Outlooku za měsíc (mimo složku měsíce, ať ho opakovaný běh nesmaže). */
export const denikKonceptu = mesic => `vystupy/posta/koncepty-${mesic}.json`;

/**
 * Nahraje upomínky posledního měsíce jako koncepty do schránky jídelny (Graph, `posta` =
 * klient s jediným pokusem). Nic neodesílá. Kontroly jako u stažení (stahniUpominky),
 * navíc pod zámkem složky a s deníkem `denikKonceptu(mesic)`: co v něm je, se znovu
 * nenahraje, takže opakované kliknutí nenechá v Konceptech dva stejné maily.
 * Upomínky bez e-mailu a s problémem z běhu (chybí podpis…) se přeskočí, program netipuje.
 * Před každým založením se do deníku zapíše „zakládám“, po něm id konceptu: když se
 * založení nepovede s nejasným výsledkem, zůstane „zakládám“ a příště se upomínka
 * nenahraje sama (může být v Konceptech), jen se ohlásí.
 * Upomínka změněná od nahrání (měsíc zpracovaný znovu) se nahraje jen tehdy, když starý
 * koncept ve schránce už není (smazaný, odeslaný), jinak skončí v `zmenene`.
 * Vrací {nahrano, znovu, uz, bezMailu, sProblemem, nejasne, zmenene, zastaveno, nesedi}
 * (seznamy klíčů žáků; `nesedi` = koncept vznikl, ale příjemci nesedí s upomínkou).
 */
export async function nahrajKoncepty(s, posta, schranka, kdo, stav, upominky, mesic, hlas = () => {}, { obnovaMs, overMs } = {}) {
  return podZamkem(s, kdo, "nahrání upomínek do Konceptů", async (zamek, hlidac) => {
    const soubory = await stahniUpominky(s, stav, upominky, null, { podMymZamkem: true });
    const rel = denikKonceptu(mesic);
    let p = await g.metadata(s, rel), denik = { schranka, polozky: {} };
    if (p) {
      try { denik = JSON.parse(new TextDecoder().decode(await g.stahni(s, p))); }
      catch (e) { throw new g.Chyba(`Deník konceptů ${rel} nejde přečíst. Nic jsem nenahrál, ozvi se Jiřímu.`, { kod: "upominky" }); }
      if (denik.schranka !== schranka)
        throw new g.Chyba(`Upomínky za ${mesic} už šly do jiné schránky (${denik.schranka}). Nic jsem nenahrál, ozvi se Jiřímu.`, { kod: "upominky" });
    }
    const zapisDenik = async () => {
      await hlidac.over();
      const data = new TextEncoder().encode(JSON.stringify(denik, null, 1));
      p = p ? await g.prepis(s, p, data, { pred: () => hlidac.over() }) : await g.nahrajNovy(s, rel, data, { pred: () => hlidac.over() });
    };
    const v = { nahrano: 0, znovu: 0, uz: 0, bezMailu: 0, sProblemem: 0, nejasne: [], zmenene: [], zastaveno: null, nesedi: [] };
    const k = upominky.seznam.filter(u => u.komu.length && !u.problem);
    v.bezMailu = upominky.seznam.filter(u => !u.komu.length).length;
    v.sProblemem = upominky.seznam.filter(u => u.komu.length && u.problem).length;
    for (const [i, u] of k.entries()) {
      hlas(`Nahrávám do Konceptů ${i + 1} z ${k.length}`);
      const mime = soubory[jmeno(u.eml)], o = await g.otisk(mime), z = denik.polozky[u.eml];
      if (z?.stav === "zakladam") { v.nejasne.push(u.klic); continue; }
      if (z && z.otisk === o) { v.uz++; continue; }
      if (z) {
        // Upomínka se od nahrání změnila (měsíc se zpracoval znovu): starý koncept musí pryč první.
        // Odeslaný nebo smazaný starý koncept nevadí, v Konceptech ale nesmí zůstat.
        const stary = await najdiKoncept(posta, schranka, z.id);
        if (stary && stary.koncept && !stary.smazany) { v.zmenene.push(u.klic); continue; }
      }
      denik.polozky[u.eml] = { stav: "zakladam", otisk: o, kdo, kdy: new Date().toISOString() };
      await zapisDenik();
      let n;
      // Zámek ověřit těsně před založením (po uspání ho mohl převzít jiný zápis). Když je
      // pryč, „zakládám“ zůstane v deníku a upomínka se příště jen ohlásí: bezpečná strana.
      await hlidac.over();
      try { n = await zalozKoncept(posta, schranka, mime); }
      catch (e) {
        // Jasné odmítnutí (oprávnění, chybná data) koncept nezaložilo: záznam pryč, dál nejít.
        // Síť nebo přetížení: koncept mohl vzniknout, „zakládám“ zůstává.
        if (e.status >= 400 && e.status < 500 && e.status !== 408 && e.status !== 429 && !e.poOpakovani) {
          if (z) denik.polozky[u.eml] = z; else delete denik.polozky[u.eml];
          await zapisDenik();
        } else v.nejasne.push(u.klic);
        v.zastaveno = e.message;
        break;
      }
      denik.polozky[u.eml] = { stav: "zalozeno", otisk: o, id: n.id, komu: n.komu, kdo, kdy: new Date().toISOString() };
      await zapisDenik();
      if (z) v.znovu++; else v.nahrano++;
      const cekane = u.komu.map(a => a.trim().toLowerCase()).sort();
      if (!n.koncept || JSON.stringify(n.komu) !== JSON.stringify(cekane)) v.nesedi.push(u.klic);
    }
    return v;
  }, { obnovaMs, overMs });
}

/** Data stránky Obědy: stáhne jen potřebné soubory a spočítá je `spocitej(soubory)` (Python). */
export async function nactiPrehled(s, stav, spocitej) {
  const soubory = {};
  for (const rel of souboryPrehledu(stav.strom, stav.zapsane)) soubory[rel] = await g.stahni(s, stav.strom.get(rel));
  return spocitej(soubory);
}

/** Co potřebuje vyúčtování žáka: stav roku, exporty z Bakalářů (VS) a noví žáci. */
export function souboryVyuctovani(strom) {
  return [...strom.keys()].filter(r => !strom.get(r).slozka && (r === STAV || r === "vstupy/novi-zaci.xlsx"
    || (/^vstupy\/registr\/[^/]+\.xlsx$/.test(r) && !r.split("/").pop().startsWith("~$"))));
}

/** Vyúčtování žáka jako PDF; spocitej(soubory) → {nazev, data}. Nic nezapisuje. */
export async function stahniVyuctovani(s, stav, spocitej) {
  const soubory = {};
  for (const rel of souboryVyuctovani(stav.strom)) soubory[rel] = await g.stahni(s, stav.strom.get(rel));
  return spocitej(soubory);
}

/** Varování z běhu pro obsluhu: jen řádky s ⚠, bez výpisu skriptu. */
export function varovaniBehu(vystup) {
  return String(vystup || "").split("\n").map(r => r.trim()).filter(r => r.startsWith("⚠"))
    .map(r => r.replace(/^⚠\s*/, ""));
}

/**
 * Běh Payments: totéž co měsíc obědů (zámek, deník, záloha, vrácení), stahuje navíc
 * celé vystupy/payments/. spustPython(soubory, drziZamek, casy) → {vystup, chyba, zmenene, nove, zmizele},
 * casy = {rel: sekundy od 1970} (čas změny souboru na OneDrivu).
 * `vystupy` = celé vystupy/payments/ po běhu {cesta v payments: data} (zip ke stažení).
 */
export async function spustPayments(s, kdo, spustPython, hlas = () => {}, { obnovaMs, overMs } = {}) {
  const { v, soubory, zapsano, smazano } = await behSeZapisem(s, kdo, {
    proc: "Payments", nazev: BEH_PAYMENTS, stahnout: stahnoutProPayments, hlas, obnovaMs, overMs,
    spust: (soubory, casy) => spustPython(soubory, true, casy),
    // Bez akce.xlsx program založí vzor a skončí chybou; chybou zastavený běh ale nic
    // nezapisuje, takže by obsluha hledala vzor, který ve složce není.
    kontrola: strom => {
      if (!strom.has("vstupy/akce.xlsx"))
        throw new g.Chyba("Ve složce chybí vstupy/akce.xlsx (akce, SS a částky). Bez něj Payments nespustím, ozvi se Jiřímu.", { kod: "akce" });
    },
  });
  if (v.chyba) return { vystup: v.vystup, chyba: v.chyba, zapsano: [], smazano: [], vystupy: {} };
  const po = { ...soubory, ...v.zmenene, ...v.nove };
  for (const r of v.zmizele) delete po[r];
  const vystupy = Object.fromEntries(Object.entries(po).filter(([r]) => r.startsWith(PAYMENTS))
    .map(([r, d]) => [r.slice(PAYMENTS.length), d]));
  return { vystup: v.vystup, chyba: null, zapsano, smazano, vystupy };
}

/**
 * Nahraje výpis z banky pro Payments do vstupy/vypisy/. Nic nepřepíše: výpis
 * se stejným jménem odmítne (Payments čte všechny výpisy, druhý by nic nepřidal).
 */
export async function nahrajVypisPayments(s, kdo, soubor) {
  const chyby = [];
  if (!soubor) chyby.push("Vyber výpis.");
  else if (pripona(soubor.jmeno) !== ".xlsx") chyby.push("Výpis z banky musí být sešit .xlsx (export z George).");
  else if (!soubor.data?.length) chyby.push(`${soubor.jmeno} je prázdný.`);
  if (chyby.length) throw new g.Chyba(chyby.join(" "), { kod: "vstupy" });
  return podZamkem(s, kdo, "nahrání výpisu pro Payments", async (zamek, hlidac) => {
    const strom = await g.seznam(s, { preskoc: preskocit });
    if (strom.has(DENIK)) throw new g.Chyba(ROZEPSANO, { kod: "rozepsano" });
    if (strom.has(VYPISY + soubor.jmeno))
      throw new g.Chyba(`Výpis ${soubor.jmeno} už ve vstupy/vypisy je. Payments čte všechny nahrané výpisy, stačí spustit.`, { kod: "existuje" });
    // Zámek ověřit před zápisem i před každým opakováním: po uspání stránky ho mohl
    // převzít jiný běh a výpis by přibyl za jeho zády.
    await hlidac.over();
    await g.nahrajNovy(s, VYPISY + soubor.jmeno, soubor.data, { pred: () => hlidac.over() });
    return soubor.jmeno;
  });
}

/** Výstupy Payments ze složky: {cesta v payments: data}. */
export async function souboryPayments(s, strom, hlas = () => {}) {
  const vyber = [...strom.values()].filter(p => !p.slozka && p.rel.startsWith(PAYMENTS));
  const vysl = {};
  for (const [i, p] of vyber.entries()) {
    vysl[p.rel.slice(PAYMENTS.length)] = await g.stahni(s, p);
    hlas(`Stahuji výstupy ${i + 1}/${vyber.length}`);
  }
  return vysl;
}

/**
 * Náhled měsíce obědů: zámek, stažení vstupů a stavu, Python, a nic víc. Do složky se
 * nezapíše stav roku, paměť, výstupy ani se nepřesunou vstupy; nevznikne deník ani záloha.
 * Výstupy měsíce se vrátí volajícímu (ke stažení jako zip). Zapsaný měsíc (třeba starou
 * cestou) Python počítá ze zálohy stavu před ním a se vstupy z archivu.
 * spustNahled(soubory, mesic, drziZamek) → {vystup, chyba, vystupy}
 */
export async function nahledMesice(s, kdo, mesic, spustNahled, hlas = () => {}, { obnovaMs, overMs } = {}) {
  if (!MESICE.includes(mesic)) throw new g.Chyba(`Neznámý měsíc ${mesic}.`, { kod: "mesic" });
  return podZamkem(s, kdo, `náhled obědů ${mesic}`, async (zamek, hlidac) => {
    hlas("Čtu složku");
    // Náhled nic nezapisuje, výstupy minulých měsíců (podsložky vystupy/) nepotřebuje.
    const strom = await g.seznam(s, { preskoc: jenPotrebne([]) });
    // Rozepsaný běh: stav ve složce není ani před, ani po běhu, náhled by lhal.
    if (strom.has(DENIK)) throw new g.Chyba(ROZEPSANO, { kod: "rozepsano" });
    const { soubory } = await stahniVstupy(s, strom, hlas);
    hlas(`Počítám náhled ${mesic}`);
    const v = await spustNahled(soubory, mesic, true);
    // Kdo mezitím převzal zámek, mohl měnit složku během stahování: takový náhled neplatí.
    await hlidac.zkontroluj();
    return { vystup: v.vystup, chyba: v.chyba || null, vystupy: v.chyba ? {} : v.vystupy };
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
