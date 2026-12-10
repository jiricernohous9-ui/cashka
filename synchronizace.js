// Co se před během stáhne a jak se změny zapíšou zpět do složky Cashky.
//
// Stahují se vstupy a stav (vstupy/**, soubory přímo ve vystupy/ a v kořeni). Výstupy
// minulých měsíců (podsložky vystupy/) se nestahují, jsou velké a běh je nečte, jen
// do nich zapisuje. Zápis jde ve třech krocích:
//   1. plán: co se změnilo, co přibylo, co zmizelo (Python přesunul vstupy do archivu),
//   2. kontrola před zápisem: změněné a mizející soubory mají pořád svůj eTag a nové
//      ještě neexistují; když ne, nezapíše se NIC,
//   3. zápis pod deníkem (viz zapis): nové s conflictBehavior=fail, změněné a mazané
//      s If-Match. Přerušený zápis jde vrátit do stavu před během (vratPredBehem).
import { ZAMEK, metadata, nahrajNovy, prepis, seznam, smaz, stahni, Chyba } from "./graph.js";

/** Deník rozepsaného zápisu: dokud je ve složce, běh nedoběhl a jde vrátit. */
export const DENIK = "vystupy/web.denik";
/** Kopie přepisovaných a mazaných souborů z chvíle před zápisem. */
export const ZALOHA = "vystupy/web-zaloha";
const STAV_ROKU = /^vystupy\/stav-\d{4}-\d{2}\.json$/;

/** Podsložky, které se ani nevypisují (odložené staré výstupy). */
export const preskocit = rel => rel === "vystupy/_stare" || rel.endsWith("/_stare");

/** Má se soubor stáhnout před během? */
export function stahnoutPredBehem(rel) {
  const casti = rel.split("/");
  const jmeno = casti[casti.length - 1];
  if (rel === ZAMEK || rel === DENIK || jmeno.startsWith("~$") || jmeno === ".DS_Store") return false;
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
  // Stav roku jako úplně poslední zápis: dokud není zapsaný, měsíc se nepočítá za hotový.
  plan.prepsat.sort((a, b) => STAV_ROKU.test(a) - STAV_ROKU.test(b));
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

/** Nejvyšší složky, které by zápis nově založil (při vrácení se smažou celé). */
export function noveSlozky(rels, strom) {
  const nove = new Set();
  for (const rel of rels) {
    const casti = rel.split("/");
    for (let i = 1; i < casti.length; i++) {
      const sl = casti.slice(0, i).join("/");
      if (!strom.has(sl)) { nove.add(sl); break; }
    }
  }
  return [...nove].sort();
}

const bajty = o => new TextEncoder().encode(JSON.stringify(o, null, 1));

/** SHA-256 obsahu jako hex (prohlížeč i Node). */
export async function otisk(data) {
  const h = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
  return [...h].map(b => b.toString(16).padStart(2, "0")).join("");
}

/**
 * Zapíše plán. Před prvním zápisem ověří, že se ve složce od stažení nic nezměnilo.
 * Pořadí, aby šel přerušený zápis vždycky vrátit:
 *   1. deník vystupy/web.denik s plánem,
 *   2. záloha: původní obsah přepisovaných a mazaných souborů do vystupy/web-zaloha/,
 *   3. nové soubory (výstupy, archiv vstupů), 4. mazání vstupů z aktualni,
 *   5. přepisy, stav roku úplně poslední,
 *   6. smazat deník, pak zálohu (zbytek zálohy bez deníku smaže příští běh).
 * `puvodni` = stažené soubory {rel: data}, `denik` = {kdo, mesic}.
 * Vrací {zapsano: [rel], smazano: [rel]}; při chybě Chyba s info {zapsano, smazano, chybi}.
 */
export async function zapis(s, plan, zmeny, stazene, hlas = () => {}, { puvodni, denik, strom, pred = async () => {} } = {}) {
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
  const zalohovat = [...plan.prepsat, ...plan.smazat];
  const celkem = 2 + zalohovat.length + plan.zalozit.length + plan.prepsat.length + plan.smazat.length;
  let krok = 0;
  const posun = () => hlas(`Zapisuji ${++krok}/${celkem}`);
  let rozepsano = false;
  // Otisky obsahu: vrácení pak sáhne jen na soubory, které jsou pořád takové, jak je
  // běh zapsal nebo našel (cizí opravu ani cizí soubor nepřepíše a nesmaže).
  const otisky = {};
  for (const rel of zalohovat) otisky[rel] = { puvodni: await otisk(puvodni[rel]) };
  for (const rel of plan.prepsat) otisky[rel].novy = await otisk(zmeny.zmenene[rel]);
  for (const rel of plan.zalozit) otisky[rel] = { novy: await otisk(zmeny.nove[rel]) };
  try {
    await pred();
    await nahrajNovy(s, DENIK, bajty({
      verze: 1, kdo: denik?.kdo || "", mesic: denik?.mesic || "", kdy: new Date().toISOString(),
      zaloha: ZALOHA + "/", zalozit: plan.zalozit, prepsat: plan.prepsat, smazat: plan.smazat,
      nove_slozky: noveSlozky(plan.zalozit, strom || new Map()), otisky,
    }));
    rozepsano = true; posun();
    for (const rel of zalohovat) { await pred(); await nahrajNovy(s, `${ZALOHA}/${rel}`, puvodni[rel]); posun(); }
    for (const rel of plan.zalozit) { await pred(); await nahrajNovy(s, rel, zmeny.nove[rel]); zapsano.push(rel); posun(); }
    for (const rel of plan.smazat) { await pred(); await smaz(s, stazene.get(rel)); smazano.push(rel); posun(); }
    for (const rel of plan.prepsat) { await pred(); await prepis(s, stazene.get(rel), zmeny.zmenene[rel]); zapsano.push(rel); posun(); }
    await pred();
    const d = await metadata(s, DENIK);
    if (d) await smaz(s, d);
    rozepsano = false; posun();
  } catch (e) {
    const proc = String(e.message).replace(/\.\)?$/, m => m.endsWith(")") ? ")" : "");
    const zbyva = [...plan.zalozit, ...plan.prepsat, ...plan.smazat].filter(r => !zapsano.includes(r) && !smazano.includes(r));
    if (!rozepsano)
      throw new Chyba(`Zápis se nepodařilo začít (${proc}). Nic jsem nezapsal, zkus to znovu.`,
        { kod: "nezacal", info: { zapsano, smazano, chybi: zbyva, priciny: e.kod } });
    if (e.kod === "zamek-ztracen")
      throw new Chyba("Během zápisu převzal zámek složky někdo jiný, dál jsem nepsal. Složka je napůl zapsaná, ale jde vrátit: až zámek uvolní, dej Obnovit a pak „Vrátit do stavu před během“.",
        { kod: "napul", info: { zapsano, smazano, chybi: zbyva, priciny: e.kod } });
    throw new Chyba(`Zápis se přerušil (${proc}). Složka je napůl zapsaná, ale jde vrátit: dej Obnovit a pak „Vrátit do stavu před během“.`,
      { kod: "napul", info: { zapsano, smazano, chybi: zbyva, priciny: e.kod } });
  }
  // Úklid zálohy: když selže, nevadí, smaže ji příští běh nebo vrácení.
  await smazZalohu(s).catch(() => {});
  return { zapsano, smazano };
}

/** Smaže složku zálohy, pokud je. */
export async function smazZalohu(s) {
  const z = await metadata(s, ZALOHA);
  if (z) await smaz(s, z);
}

/** Přečte deník: null když není, {poskozeny: true} když nejde přečíst. */
export async function ctiDenik(s, polozka) {
  if (!polozka) return null;
  try {
    const d = JSON.parse(new TextDecoder().decode(await stahni(s, polozka)));
    if (!Array.isArray(d.zalozit) || !Array.isArray(d.prepsat) || !Array.isArray(d.smazat) || !d.otisky) throw new Error("neúplný");
    return { ...d, polozka };
  } catch (e) {
    if (e.kod === "sit") throw e;
    return { poskozeny: true, polozka };
  }
}

/**
 * Vrátí složku do stavu před přerušeným během podle deníku (volá se pod zámkem).
 * Nejdřív prohlídka bez zápisu: každý dotčený soubor se porovná s otisky z deníku.
 * Když něco mezitím změnil někdo jiný (soubor není ani původní, ani zapsaný během),
 * nevrací se nic. Pak: přepsané a smazané soubory ze zálohy, založené soubory pryč,
 * nově založené složky jen prázdné, nakonec deník a záloha. Jde pustit znovu, když se
 * samo přeruší (co už je vrácené, prohlídka přeskočí).
 */
export async function vratPodleDeniku(s, hlas = () => {}, pred = async () => {}) {
  const strom = await seznam(s, { preskoc: preskocit });
  const d = await ctiDenik(s, strom.get(DENIK));
  if (!d) throw new Chyba("Ve složce není rozepsaný běh, není co vracet.", { kod: "bez-deniku" });
  if (d.poskozeny) throw new Chyba("Deník rozepsaného běhu nejde přečíst. Nic jsem nevracel, ozvi se Jiřímu.", { kod: "denik-poskozeny" });
  const zaloha = d.zaloha || ZALOHA + "/";
  const ot = d.otisky;
  const obnovit = [], odstranit = [], cizi = [];
  const celkem = d.prepsat.length + d.smazat.length + d.zalozit.length;
  let krok = 0;

  hlas("Kontroluji složku před vrácením");
  // Záloha vznikla celá dřív, než se cokoli přepsalo: soubor bez zálohy je netknutý.
  for (const rel of [...d.prepsat, ...d.smazat]) {
    hlas(`Kontroluji ${++krok}/${celkem}`);
    const z = strom.get(zaloha + rel);
    if (!z) continue;
    const ted = strom.get(rel);
    const h = ted ? await otisk(await stahni(s, ted)) : null;
    if (h && h === ot[rel]?.puvodni) continue;                  // už je původní
    if (!h && d.prepsat.includes(rel)) { cizi.push({ rel, duvod: "mezitím ho někdo smazal" }); continue; }
    if (h && !(d.prepsat.includes(rel) && h === ot[rel]?.novy)) {
      cizi.push({ rel, duvod: "mezitím ho změnil někdo jiný" }); continue;
    }
    const data = await stahni(s, z);
    if (!ot[rel]?.puvodni || await otisk(data) !== ot[rel].puvodni) {
      cizi.push({ rel, duvod: "záloha nesedí s deníkem" }); continue;
    }
    obnovit.push({ rel, ted, data });
  }
  for (const rel of d.zalozit) {
    hlas(`Kontroluji ${++krok}/${celkem}`);
    const ted = strom.get(rel);
    if (!ted) continue;
    if (await otisk(await stahni(s, ted)) === ot[rel]?.novy) odstranit.push(ted);
    else cizi.push({ rel, duvod: "není to soubor z tohoto běhu" });
  }
  if (cizi.length)
    throw new Chyba(`Některé soubory ve složce mezitím změnil někdo jiný, proto jsem nic nevracel. Ozvi se Jiřímu.`,
      { kod: "vraceni-konflikt", info: { konflikty: cizi } });

  const obnoveno = [], smazano = [];
  krok = 0;
  const vse = obnovit.length + odstranit.length;
  for (const { rel, ted, data } of obnovit) {
    await pred();
    if (ted) await prepis(s, ted, data); else await nahrajNovy(s, rel, data);
    obnoveno.push(rel); hlas(`Vracím ${++krok}/${vse}`);
  }
  for (const p of odstranit) {
    await pred();
    await smaz(s, p); smazano.push(p.rel); hlas(`Vracím ${++krok}/${vse}`);
  }
  // Nově založené složky jen tehdy, když v nich nezůstal žádný soubor (cizí se nemaže).
  // Výpis bez vynechávání (_stare taky) a mazání s eTagem složky z tohoto výpisu:
  // když do ní mezitím něco přibude, Graph mazání odmítne.
  const zbyle = [...(await seznam(s)).values()];
  for (const sl of [...(d.nove_slozky || [])].sort((a, b) => b.length - a.length)) {
    const p = zbyle.find(x => x.rel === sl);
    if (!p || zbyle.some(x => !x.slozka && x.rel.startsWith(sl + "/"))) continue;
    await pred();
    try { await smaz(s, p); }
    catch (e) { if (e.kod !== "zmeneno" && e.status !== 404) throw e; }
  }
  await pred();
  const dn = await metadata(s, DENIK);
  if (dn) await smaz(s, dn);
  await smazZalohu(s).catch(() => {});
  return { mesic: d.mesic || "", kdo: d.kdo || "", obnoveno, smazano };
}
