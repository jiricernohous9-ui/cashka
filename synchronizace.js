// Co se před během stáhne a jak se změny zapíšou zpět do složky Payments.
//
// Stahují se vstupy a stav (vstupy/**, soubory přímo ve vystupy/ a v kořeni). Výstupy
// minulých měsíců (podsložky vystupy/) se nestahují, jsou velké a běh je nečte, jen
// do nich zapisuje. Zápis jde ve třech krocích:
//   1. plán: co se změnilo, co přibylo, co zmizelo (Python přesunul vstupy do archivu),
//   2. kontrola před zápisem: změněné a mizející soubory mají pořád svůj eTag a nové
//      ještě neexistují; když ne, nezapíše se NIC,
//   3. zápis: nové s conflictBehavior=fail, změněné s If-Match, mazání s If-Match.
import { ZAMEK, metadata, nahrajNovy, prepis, seznam, smaz, stahni, Chyba } from "./graph.js";

/** Podsložky, které se ani nevypisují (odložené staré výstupy). */
export const preskocit = rel => rel === "vystupy/_stare" || rel.endsWith("/_stare");

/** Má se soubor stáhnout před během? */
export function stahnoutPredBehem(rel) {
  const casti = rel.split("/");
  const jmeno = casti[casti.length - 1];
  if (rel === ZAMEK || jmeno.startsWith("~$") || jmeno === ".DS_Store") return false;
  if (casti[0] === "vystupy") return casti.length === 2;   // jen soubory přímo ve vystupy/
  return true;
}

/** Stáhne vstupy a stav: {soubory: {rel: Uint8Array}, polozky: Map rel → položka}. */
export async function stahniVstupy(s, strom, hlas = () => {}) {
  const vyber = [...strom.values()].filter(p => !p.slozka && stahnoutPredBehem(p.rel));
  const soubory = {}, polozky = new Map();
  let hotovo = 0;
  // Po čtyřech naráz: rychlé, a Graph to neomezí.
  for (let i = 0; i < vyber.length; i += 4) {
    await Promise.all(vyber.slice(i, i + 4).map(async p => {
      soubory[p.rel] = await stahni(s, p);
      polozky.set(p.rel, p);
      hotovo++;
    }));
    hlas(`Stahuji vstupy ${hotovo}/${vyber.length}`);
  }
  return { soubory, polozky };
}

/**
 * Změnily se od stažení vstupy nebo stav? Porovná znovu načtený strom se staženými
 * soubory: jiný eTag, zmizelý soubor i nový soubor, který by se stáhl. Vrací seznam změn.
 */
export async function zmenyOdStazeni(s, stazene) {
  const ted = await seznam(s, { preskoc: preskocit });
  const zmeny = [];
  for (const [rel, p] of stazene) {
    const t = ted.get(rel);
    if (!t) zmeny.push({ rel, kdo: "", kdy: "", duvod: "smazaný" });
    else if (t.eTag !== p.eTag) zmeny.push({ rel, kdo: t.kdo, kdy: t.zmeneno, duvod: "změněný" });
  }
  for (const t of ted.values())
    if (!t.slozka && stahnoutPredBehem(t.rel) && !stazene.has(t.rel))
      zmeny.push({ rel: t.rel, kdo: t.kdo, kdy: t.zmeneno, duvod: "přibyl" });
  return zmeny;
}

/**
 * Plán zápisu ze změn, které vrátil Python, a ze stromu složky z chvíle před během.
 * zmeny = {zmenene: {rel: data}, nove: {rel: data}, zmizele: [rel]}
 */
export function planZapisu(zmeny, stazene, strom) {
  const plan = { prepsat: [], zalozit: [], smazat: [], konflikty: [] };
  for (const rel of Object.keys(zmeny.zmenene).sort()) {
    const p = stazene.get(rel);
    if (!p) plan.konflikty.push({ rel, duvod: "změněný soubor, který se nestahoval" });
    else plan.prepsat.push(rel);
  }
  for (const rel of Object.keys(zmeny.nove).sort()) {
    if (strom.has(rel)) plan.konflikty.push({ rel, duvod: "ve složce už je (třeba výstup dřívějšího běhu)" });
    else plan.zalozit.push(rel);
  }
  for (const rel of [...zmeny.zmizele].sort()) {
    const p = stazene.get(rel);
    if (!p) plan.konflikty.push({ rel, duvod: "zmizel soubor, který se nestahoval" });
    else plan.smazat.push(rel);
  }
  return plan;
}

/**
 * Zapíše plán. Před prvním zápisem ověří, že se ve složce od stažení nic nezměnilo.
 * Vrací {zapsano: [rel], smazano: [rel]}; při chybě Chyba s info {zapsano, smazano, chybi}.
 */
export async function zapis(s, plan, zmeny, stazene, hlas = () => {}) {
  if (plan.konflikty.length)
    throw new Chyba("Ve složce je něco, co by se přepsalo. Nic jsem nezapsal.",
      { kod: "konflikt", info: { konflikty: plan.konflikty, zapsano: [], smazano: [] } });

  hlas("Kontroluji, jestli se mezitím nic nezměnilo");
  // Všechny stažené vstupy a stav, ne jen přepisované: výsledek ze starého registru
  // nebo podpisu by se jinak uložil, i když ho někdo mezitím opravil.
  const zmenene = await zmenyOdStazeni(s, stazene);
  for (const rel of plan.zalozit) {
    const ted = await metadata(s, rel);
    if (ted) zmenene.push({ rel, kdo: ted.kdo, kdy: ted.zmeneno, duvod: "mezitím vznikl" });
  }
  if (zmenene.length) {
    const kdo = [...new Set(zmenene.map(z => z.kdo).filter(Boolean))].join(", ");
    throw new Chyba(`Během běhu se ve složce změnilo ${zmenene.length} souborů${kdo ? " (" + kdo + ")" : ""}. Nic jsem nezapsal, spusť to znovu.`,
      { kod: "zmeneno", info: { konflikty: zmenene, zapsano: [], smazano: [] } });
  }

  const zapsano = [], smazano = [];
  const celkem = plan.zalozit.length + plan.prepsat.length + plan.smazat.length;
  try {
    // Nejdřív nové (výstupy, archiv), pak přepisy (stav), mazání vstupů úplně nakonec:
    // když se zápis přeruší, vstupy zůstanou a měsíc nezmizí napůl.
    for (const rel of plan.zalozit) {
      await nahrajNovy(s, rel, zmeny.nove[rel]); zapsano.push(rel);
      hlas(`Zapisuji ${zapsano.length + smazano.length}/${celkem}`);
    }
    for (const rel of plan.prepsat) {
      await prepis(s, stazene.get(rel), zmeny.zmenene[rel]); zapsano.push(rel);
      hlas(`Zapisuji ${zapsano.length + smazano.length}/${celkem}`);
    }
    for (const rel of plan.smazat) {
      await smaz(s, stazene.get(rel)); smazano.push(rel);
      hlas(`Zapisuji ${zapsano.length + smazano.length}/${celkem}`);
    }
  } catch (e) {
    const zbyva = [...plan.zalozit, ...plan.prepsat, ...plan.smazat].filter(r => !zapsano.includes(r) && !smazano.includes(r));
    throw new Chyba(`Zápis se přerušil po ${zapsano.length + smazano.length} z ${celkem} souborů: ${e.message} Ozvi se Jiřímu, složka je napůl zapsaná.`,
      { kod: "napul", info: { zapsano, smazano, chybi: zbyva, priciny: e.kod } });
  }
  return { zapsano, smazano };
}
