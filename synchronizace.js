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
// Zápis i vracení jdou po fázích; uvnitř fáze až SOUBEH souborů naráz (zápis po jednom
// trval na ostrých datech 4 až 8 minut na měsíc).
import { ZAMEK, metadata, nahrajNovy, otisk, prepis, seznam, smaz, stahni, Chyba } from "./graph.js";

export { otisk };
/** Kolik nahrávání, mazání nebo stažení naráz (Graph víc souběžných dotazů omezuje). */
export const SOUBEH = 4;

/** Deník rozepsaného zápisu: dokud je ve složce, běh nedoběhl a jde vrátit. */
export const DENIK = "vystupy/web.denik";
/** Kopie přepisovaných a mazaných souborů z chvíle před zápisem. */
export const ZALOHA = "vystupy/web-zaloha";
const STAV_ROKU = /^vystupy\/stav-\d{4}-\d{2}\.json$/;

/** Podsložky, které se ani nevypisují (odložené staré výstupy). */
export const preskocit = rel => rel === "vystupy/_stare" || rel.endsWith("/_stare");

/** Všechny nadřazené složky cest (bez kořene): "a/b/c.txt" → a, a/b. */
export function predkove(rels) {
  const vysl = new Set();
  for (const rel of rels) {
    const casti = rel.split("/");
    for (let i = 1; i < casti.length; i++) vysl.add(casti.slice(0, i).join("/"));
  }
  return vysl;
}

/**
 * Výpis jen toho, co je potřeba: celé vstupy a kořen, soubory přímo ve vystupy/,
 * a z podsložek vystupy/ jen ty, ve kterých leží některá z `rels`. Výstupy minulých
 * měsíců (stovky souborů) se nevypisují.
 */
export function jenPotrebne(rels, stahnout = () => false) {
  // I cesty samotné: složka na místě cílového souboru se tak ve výpisu ukáže jako konflikt.
  const potrebne = predkove(rels);
  for (const rel of rels) potrebne.add(rel);
  // Podsložky, ze kterých se před během stahuje všechno (Payments: vystupy/payments/),
  // se vypisují celé: nový soubor v nich je změna, i když v podsložce dřív nic nebylo.
  return rel => preskocit(rel) || (rel.startsWith("vystupy/") && !potrebne.has(rel) && !stahnout(rel + "/x"));
}

/**
 * Pustí `fn` nad položkami, nejvýš `naraz` současně. Po první chybě nic nového nezačne,
 * počká, až doběhne rozběhnuté, a tu první chybu vyhodí (nic se nepíše „za zády“).
 */
export async function soubezne(polozky, fn, naraz = SOUBEH) {
  let i = 0, selhalo = false, chyba;
  const pracuj = async () => {
    while (!selhalo && i < polozky.length) {
      const x = polozky[i++];
      try { await fn(x); }
      catch (e) { if (!selhalo) { selhalo = true; chyba = e; } }
    }
  };
  await Promise.all(Array.from({ length: Math.min(naraz, polozky.length) }, pracuj));
  if (selhalo) throw chyba;
}

/**
 * Kontrola před každým zápisem i před každým jeho opakováním: `pred` (zámek) a navíc
 * stop, jakmile kterákoli souběžná úloha selhala (čekající opakování pak už nic nepošle).
 * `obal(fn)` obalí úlohu tak, aby její chyba zastavila ostatní.
 */
function hlidacChyb(pred) {
  let chyba = null;
  return {
    pred: async () => {
      const stop = () => { if (chyba) throw new Chyba(`Zápis zastaven, jiný souběžný zápis selhal (${chyba.message})`, { kod: "zastaveno" }); };
      stop();
      await pred();
      stop();                       // i když jiná úloha selhala, zatímco se ověřoval zámek
    },
    obal: fn => async x => { try { return await fn(x); } catch (e) { chyba ??= e; throw e; } },
  };
}

/** Najde položku ve výpisu; cestu uvnitř vynechané složky (_stare) se zeptá zvlášť. */
async function najdi(s, strom, rel) {
  return [...predkove([rel])].some(preskocit) ? metadata(s, rel) : strom.get(rel) || null;
}

/**
 * Založí nové soubory (ulohy = [{rel, data, hotovo}]). Do složky, která ještě není
 * (`slozky` = známé složky), jde první soubor sám, Graph ji při tom založí; souběžné
 * zakládání téže složky by mohlo skončit konfliktem. Zbytek po SOUBEH naráz.
 */
async function zalozVse(s, ulohy, slozky, h) {
  const hned = [], potom = [];
  for (const u of ulohy) {
    const rodic = u.rel.includes("/") ? u.rel.slice(0, u.rel.lastIndexOf("/")) : "";
    if (!rodic || slozky.has(rodic)) potom.push(u);
    else { hned.push(u); for (const sl of predkove([u.rel])) slozky.add(sl); }
  }
  const jedna = h.obal(async u => { await h.pred(); await nahrajNovy(s, u.rel, u.data, { pred: h.pred }); u.hotovo?.(); });
  for (const u of hned) await jedna(u);
  await soubezne(potom, jedna);
}

/** Má se soubor stáhnout před během? */
export function stahnoutPredBehem(rel) {
  const casti = rel.split("/");
  const jmeno = casti[casti.length - 1];
  if (rel === ZAMEK || rel === DENIK || jmeno.startsWith("~$") || jmeno === ".DS_Store") return false;
  if (casti[0] === "vystupy") return casti.length === 2;   // jen soubory přímo ve vystupy/
  return true;
}

/**
 * Stáhne vstupy a stav: {soubory: {rel: Uint8Array}, polozky: Map rel → položka}.
 * `stahnout(rel)` vybírá, co se stáhne (obědy: stahnoutPredBehem, Payments navíc
 * celé vystupy/payments/).
 */
export async function stahniVstupy(s, strom, hlas = () => {}, stahnout = stahnoutPredBehem) {
  const vyber = [...strom.values()].filter(p => !p.slozka && stahnout(p.rel));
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
export async function zmenyOdStazeni(s, stazene, ted = null, stahnout = stahnoutPredBehem) {
  ted ??= await seznam(s, { preskoc: jenPotrebne(stazene.keys(), stahnout) });
  const zmeny = [];
  for (const [rel, p] of stazene) {
    const t = ted.get(rel);
    if (!t) zmeny.push({ rel, kdo: "", kdy: "", duvod: "smazaný" });
    else if (t.eTag !== p.eTag) zmeny.push({ rel, kdo: t.kdo, kdy: t.zmeneno, duvod: "změněný" });
  }
  for (const t of ted.values())
    if (!t.slozka && stahnout(t.rel) && !stazene.has(t.rel))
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

/**
 * Zapíše plán. Před prvním zápisem ověří, že se ve složce od stažení nic nezměnilo.
 * Pořadí, aby šel přerušený zápis vždycky vrátit:
 *   1. deník vystupy/web.denik s plánem,
 *   2. záloha: původní obsah přepisovaných a mazaných souborů do vystupy/web-zaloha/,
 *   3. nové soubory (výstupy, archiv vstupů), 4. mazání vstupů z aktualni,
 *   5. přepisy, stav roku úplně poslední,
 *   6. smazat deník, pak zálohu (zbytek zálohy bez deníku smaže příští běh).
 * Fáze jdou po sobě, soubory uvnitř fáze 2 až 5 až po SOUBEH naráz (stav roku sám).
 * `puvodni` = stažené soubory {rel: data}, `denik` = {kdo, mesic}, `stahnout` = co se
 * před během stahovalo (nový takový soubor ve složce = změna, zápis se zastaví).
 * Vrací {zapsano: [rel], smazano: [rel]}; při chybě Chyba s info {zapsano, smazano, chybi}.
 */
export async function zapis(s, plan, zmeny, stazene, hlas = () => {}, { puvodni, denik, pred = async () => {}, stahnout = stahnoutPredBehem } = {}) {
  if (plan.konflikty.length)
    throw new Chyba("Ve složce je něco, co by se přepsalo. Nic jsem nezapsal.",
      { kod: "konflikt", info: { konflikty: plan.konflikty, zapsano: [], smazano: [] } });

  hlas("Kontroluji, jestli se mezitím nic nezměnilo");
  // Všechny stažené vstupy a stav, ne jen přepisované: výsledek ze starého registru
  // nebo podpisu by se jinak uložil, i když ho někdo mezitím opravil.
  // Jeden výpis vstupů, stavu a složek, kam se zapisuje (ne metadata souboru po souboru).
  const ted = await seznam(s, { preskoc: jenPotrebne([...stazene.keys(), ...plan.zalozit], stahnout) });
  const zmenene = await zmenyOdStazeni(s, stazene, ted, stahnout);
  for (const rel of plan.zalozit) {
    const t = await najdi(s, ted, rel);
    if (t) zmenene.push({ rel, kdo: t.kdo, kdy: t.zmeneno, duvod: "mezitím vznikl" });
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
  const h = hlidacChyb(pred);
  // Složky podle čerstvého výpisu (starý strom ještě může mít smazanou zálohu).
  const slozky = new Set([...ted.values()].filter(p => p.slozka).map(p => p.rel));
  try {
    await h.pred();
    await nahrajNovy(s, DENIK, bajty({
      verze: 1, kdo: denik?.kdo || "", mesic: denik?.mesic || "", kdy: new Date().toISOString(),
      zaloha: ZALOHA + "/", zalozit: plan.zalozit, prepsat: plan.prepsat, smazat: plan.smazat,
      nove_slozky: noveSlozky(plan.zalozit, ted), otisky,
    }), { pred: h.pred });
    rozepsano = true; posun();
    await zalozVse(s, zalohovat.map(rel => ({ rel: `${ZALOHA}/${rel}`, data: puvodni[rel], hotovo: posun })), slozky, h);
    await zalozVse(s, plan.zalozit.map(rel => ({ rel, data: zmeny.nove[rel], hotovo: () => { zapsano.push(rel); posun(); } })), slozky, h);
    await soubezne(plan.smazat, h.obal(async rel => { await h.pred(); await smaz(s, stazene.get(rel), { pred: h.pred }); smazano.push(rel); posun(); }));
    const prepsatJednu = h.obal(async rel => { await h.pred(); await prepis(s, stazene.get(rel), zmeny.zmenene[rel], { pred: h.pred }); zapsano.push(rel); posun(); });
    // Stav roku sám a úplně poslední: dokud není zapsaný, měsíc se nepočítá za hotový.
    await soubezne(plan.prepsat.filter(r => !STAV_ROKU.test(r)), prepsatJednu);
    for (const rel of plan.prepsat.filter(r => STAV_ROKU.test(r))) await prepsatJednu(rel);
    await h.pred();
    const d = await metadata(s, DENIK);
    if (d) await smaz(s, d, { pred: h.pred });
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
  await smazZalohu(s, h.pred).catch(() => {});
  return { zapsano, smazano };
}

/** Smaže složku zálohy, pokud je (`pred` = kontrola zámku před mazáním i opakováním). */
export async function smazZalohu(s, pred = null) {
  if (pred) await pred();
  const z = await metadata(s, ZALOHA);
  if (z) await smaz(s, z, { pred });
}

/** Přečte deník: null když není, {poskozeny: true} když nejde přečíst. */
export async function ctiDenik(s, polozka) {
  if (!polozka) return null;
  try {
    const d = JSON.parse(new TextDecoder().decode(await stahni(s, polozka)));
    if (!Array.isArray(d.zalozit) || !Array.isArray(d.prepsat) || !Array.isArray(d.smazat) || !d.otisky) throw new Error("neúplný");
    return { ...d, polozka };
  } catch (e) {
    // Síť, přetížení a jiné chyby Graphu nejsou poškozený deník: ty jdou dál.
    if (e instanceof Chyba) throw e;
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
  const d = await ctiDenik(s, await metadata(s, DENIK));
  if (!d) throw new Chyba("Ve složce není rozepsaný běh, není co vracet.", { kod: "bez-deniku" });
  if (d.poskozeny) throw new Chyba("Deník rozepsaného běhu nejde přečíst. Nic jsem nevracel, ozvi se Jiřímu.", { kod: "denik-poskozeny" });
  const zaloha = d.zaloha || ZALOHA + "/";
  const ot = d.otisky;
  const zalohovane = [...d.prepsat, ...d.smazat];
  // Výpis jen složek, kterých se běh dotkl (ne výstupy jiných měsíců ani _stare).
  const strom = await seznam(s, { preskoc: jenPotrebne([DENIK, ...zalohovane, ...d.zalozit, ...zalohovane.map(r => zaloha + r)]) });
  const obnovit = [], odstranit = [], cizi = [];
  const celkem = zalohovane.length + d.zalozit.length;
  let krok = 0;

  hlas("Kontroluji složku před vrácením");
  // Záloha vznikla celá dřív, než se cokoli přepsalo: soubor bez zálohy je netknutý.
  // Prohlídka jen čte, po SOUBEH souborech naráz; výsledky v pořadí deníku.
  const kObnove = new Array(zalohovane.length).fill(null);
  await soubezne([...zalohovane.keys()], async i => {
    const rel = zalohovane[i];
    const z = await najdi(s, strom, zaloha + rel);
    if (z) {
      const ted = await najdi(s, strom, rel);
      const h = ted ? await otisk(await stahni(s, ted)) : null;
      if (h && h === ot[rel]?.puvodni) { /* už je původní */ }
      else if (!h && d.prepsat.includes(rel)) cizi.push({ rel, duvod: "mezitím ho někdo smazal" });
      else if (h && !(d.prepsat.includes(rel) && h === ot[rel]?.novy)) cizi.push({ rel, duvod: "mezitím ho změnil někdo jiný" });
      else {
        const data = await stahni(s, z);
        if (!ot[rel]?.puvodni || await otisk(data) !== ot[rel].puvodni) cizi.push({ rel, duvod: "záloha nesedí s deníkem" });
        else kObnove[i] = { rel, ted, data };
      }
    }
    hlas(`Kontroluji ${++krok}/${celkem}`);
  });
  obnovit.push(...kObnove.filter(Boolean));
  await soubezne(d.zalozit, async rel => {
    const ted = await najdi(s, strom, rel);
    if (ted) {
      if (await otisk(await stahni(s, ted)) === ot[rel]?.novy) odstranit.push(ted);
      else cizi.push({ rel, duvod: "není to soubor z tohoto běhu" });
    }
    hlas(`Kontroluji ${++krok}/${celkem}`);
  });
  if (cizi.length)
    throw new Chyba(`Některé soubory ve složce mezitím změnil někdo jiný, proto jsem nic nevracel. Ozvi se Jiřímu.`,
      { kod: "vraceni-konflikt", info: { konflikty: cizi } });

  const obnoveno = [], smazano = [];
  krok = 0;
  const vse = obnovit.length + odstranit.length;
  const h = hlidacChyb(pred);
  for (const { rel, ted, data } of obnovit) {
    await h.pred();
    if (ted) await prepis(s, ted, data, { pred: h.pred }); else await nahrajNovy(s, rel, data, { pred: h.pred });
    obnoveno.push(rel); hlas(`Vracím ${++krok}/${vse}`);
  }
  await soubezne(odstranit, h.obal(async p => {
    await h.pred();
    await smaz(s, p, { pred: h.pred }); smazano.push(p.rel); hlas(`Vracím ${++krok}/${vse}`);
  }));
  // Nově založené složky jen tehdy, když v nich nezůstal žádný soubor (cizí se nemaže).
  // Výpis jen té složky, ale bez vynechávání (_stare taky), a mazání s eTagem složky
  // z tohoto výpisu: když do ní mezitím něco přibude, Graph mazání odmítne.
  for (const sl of [...(d.nove_slozky || [])].sort((a, b) => b.length - a.length)) {
    const zbyle = [...(await seznam(s, { od: sl })).values()];
    const p = zbyle.find(x => x.rel === sl);
    if (!p || zbyle.some(x => !x.slozka)) continue;
    await h.pred();
    try { await smaz(s, p, { pred: h.pred }); }
    catch (e) { if (e.kod !== "zmeneno" && e.status !== 404) throw e; }
  }
  await h.pred();
  const dn = await metadata(s, DENIK);
  if (dn) await smaz(s, dn, { pred: h.pred });
  await smazZalohu(s, h.pred).catch(() => {});
  return { mesic: d.mesic || "", kdo: d.kdo || "", obnoveno, smazano };
}
