// Vrstva Microsoft Graphu: složka Cashky na OneDrivu podle sdíleného odkazu.
// Běží v prohlížeči i pod Node (testy proti mocku), jen fetch a nic dalšího.
//
// Zásady:
// - existující soubor se přepisuje jen s If-Match (eTag z chvíle stažení): když ho mezitím
//   někdo změnil, Graph vrátí 412 a nic se nezapíše,
// - nový soubor se zakládá s conflictBehavior=fail: když už existuje, 409 a nic se nepřepíše,
// - zámek běhu vystupy/web.zamek se zakládá stejně (druhé založení selže),
// - stránka, která zámek drží, ho každé 3 minuty obnoví (nový čas „kdy“), takže zámek,
//   který se 15 minut neobnovil, patří zavřené nebo spadlé stránce a smí se převzít,
// - dočasné chyby (429, 502, 503, 504, výpadek sítě) se několikrát zkusí znovu s čekáním
//   (Retry-After, jinak rostoucí pauza). Zápis, který po dočasné chybě narazí na „už
//   existuje“ nebo „mezitím změněno“, se mohl napoprvé přece provést: když je v souboru
//   přesně náš obsah (velikost a SHA-256), je to úspěch, jinak skutečný konflikt.

export const ZAMEK = "vystupy/web.zamek";
// Zámek neobnovený déle než tohle smí převzít kdokoli (stránka se zavřela uprostřed běhu).
export const ZAMEK_PLATI_MS = 15 * 60 * 1000;
export const ZAMEK_OBNOVA_MS = 3 * 60 * 1000;
export const ZAMEK_PLATI_MINUT = ZAMEK_PLATI_MS / 60000;

export class Chyba extends Error {
  constructor(zprava, { status = 0, kod = "", info = null, poOpakovani = false } = {}) {
    super(zprava);
    this.status = status;
    this.kod = kod;
    this.info = info;
    // Chyba přišla až na opakovaný pokus: předchozí pokus se mohl na serveru provést.
    this.poOpakovani = poOpakovani;
  }
}

/** Odpovědi, které stojí za to zkusit znovu (přetížení, výpadek brány, omezení počtu dotazů). */
export const PRECHODNE = new Set([429, 502, 503, 504]);
/** Kolikrát zkusit dotaz celkem a jak dlouho mezi pokusy čekat (asi minuta a půl celkem). */
export const OPAKOVANI = { pokusu: 8, pauzaMs: 1000, maxPauzaMs: 30000, maxRetryAfterMs: 120000 };

/** Pauza před dalším pokusem: Retry-After ze serveru, jinak 1, 2, 4, … s (s rozptylem). */
export function pauzaPred(pokus, r, o = OPAKOVANI, nahoda = Math.random) {
  const ra = (r?.headers?.get?.("Retry-After") || "").trim();
  if (ra) {
    const ms = /^\d+$/.test(ra) ? Number(ra) * 1000 : Date.parse(ra) - Date.now();
    if (Number.isFinite(ms) && ms >= 0) return Math.min(ms, o.maxRetryAfterMs);
  }
  return Math.min(o.pauzaMs * 2 ** pokus, o.maxPauzaMs) * (0.8 + 0.4 * nahoda());
}

/** SHA-256 obsahu jako hex (prohlížeč i Node). */
export async function otisk(data) {
  const h = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
  return [...h].map(b => b.toString(16).padStart(2, "0")).join("");
}

/**
 * Klient Graphu: cfg.zaklad (…/v1.0), cfg.ziskejToken (async, v testu null).
 * Volitelně cfg.opakovani (jako OPAKOVANI), cfg.cekej(ms) (testy), cfg.hlasOpakovani(text).
 * Zápisy berou volbu `pred` (async): volá se před každým opakovaným pokusem a smí ho
 * zastavit výjimkou (ztracený zámek, jiný souběžný zápis už selhal).
 */
export function vytvorKlienta(cfg) {
  const o = { ...OPAKOVANI, ...(cfg.opakovani || {}) };
  const cekej = cfg.cekej || (ms => new Promise(r => setTimeout(r, ms)));

  // Pošle dotaz a přečte celou odpověď, při dočasné chybě znovu. `priprav()` vrací
  // [url, init] (token se bere před každým pokusem; jeho chyba se neopakuje a jde dál).
  // Vrací {r, telo, nejasne}: r = poslední odpověď (null = síť nejde ani po všech
  // pokusech), telo = bajty odpovědi, nejasne = některý pokus mohl na serveru proběhnout.
  async function sOpakovanim(priprav, pred = null) {
    let nejasne = false;
    for (let pokus = 0; ; pokus++) {
      const [url, init] = await priprav();
      // Kontrola až těsně před opakovaným odesláním (po čekání i po získání tokenu).
      if (pokus > 0 && pred) await pred();
      let r = null, telo = null;
      try { r = await fetch(url, init); telo = new Uint8Array(await r.arrayBuffer()); }
      catch (e) { r = null; }                 // síť, i když spadla až při čtení odpovědi
      if (r && !PRECHODNE.has(r.status)) return { r, telo, nejasne };
      if (pokus + 1 >= o.pokusu) return { r, telo, nejasne };
      nejasne = true;
      const ms = pauzaPred(pokus, r, o);
      cfg.hlasOpakovani?.(`Školní Microsoft ${r ? "odpověděl " + r.status : "neodpovídá"}, zkouším to znovu za ${Math.max(1, Math.round(ms / 1000))} s (pokus ${pokus + 2} z ${o.pokusu})`);
      await cekej(ms);
    }
  }

  // `typ` = vlastní Content-Type pro textové tělo (koncept mailu z MIME jde jako text/plain).
  async function volej(metoda, cesta, { telo, hlavicky = {}, surove = false, pred = null, typ: vlastniTyp = "" } = {}) {
    const url = /^https?:/.test(cesta) ? cesta : cfg.zaklad + cesta;
    let body, typ;
    if (telo instanceof Uint8Array) { body = telo; typ = "application/octet-stream"; }
    else if (typeof telo === "string" && vlastniTyp) { body = telo; typ = vlastniTyp; }
    else if (telo !== undefined) { body = JSON.stringify(telo); typ = "application/json"; }
    const { r, telo: odpoved, nejasne } = await sOpakovanim(async () => {
      const h = { Accept: "application/json", ...hlavicky };
      const token = cfg.ziskejToken ? await cfg.ziskejToken() : null;
      if (token) h.Authorization = "Bearer " + token;
      if (typ) h["Content-Type"] = typ;
      return [url, { method: metoda, headers: h, body }];
    }, pred);
    const po = { poOpakovani: nejasne };
    if (!r) throw new Chyba("Nepodařilo se spojit se školním Microsoftem (síť). Zkus to znovu.", { kod: "sit", ...po });
    if (r.ok && surove) return odpoved;
    if (r.status === 204) return null;
    let j = null;
    try { j = odpoved.length ? JSON.parse(new TextDecoder().decode(odpoved)) : null; } catch (e) { /* není JSON */ }
    if (!r.ok) {
      const kod = j?.error?.code || "";
      if (r.status === 401) throw new Chyba("Přihlášení vypršelo. Obnov stránku a přihlas se znovu.", { status: 401, kod, ...po });
      if (r.status === 403) throw new Chyba("Ke složce nemáš přístup. Požádej toho, kdo ji spravuje, o sdílení s právem upravovat.", { status: 403, kod, ...po });
      if (r.status === 404) throw new Chyba("Soubor nebo složka nebyla nalezena.", { status: 404, kod, ...po });
      if (r.status === 409) throw new Chyba("Soubor už existuje, nic jsem nepřepsal.", { status: 409, kod: "existuje", ...po });
      if (r.status === 412) throw new Chyba("Soubor mezitím někdo změnil, nic jsem nezapsal.", { status: 412, kod: "zmeneno", ...po });
      if (r.status === 423) throw new Chyba("Soubor má někdo otevřený (zamčený v Excelu). Zavři ho a zkus to znovu.", { status: 423, kod: "otevreny", ...po });
      if (PRECHODNE.has(r.status))
        throw new Chyba(`Školní Microsoft je přetížený (${r.status}) ani po ${o.pokusu} pokusech.`, { status: r.status, kod: "pretizeno", ...po });
      throw new Chyba(`Školní Microsoft odpověděl chybou ${r.status}${kod ? " (" + kod + ")" : ""}.`, { status: r.status, kod, ...po });
    }
    // Úspěch bez čitelného těla (ztracená odpověď u zápisu) jako síťová chyba po zápisu.
    if (j === null && metoda !== "DELETE")
      throw new Chyba("Školní Microsoft nevrátil čitelnou odpověď. Zkus to znovu.", { kod: "sit", poOpakovani: true });
    return j;
  }
  return {
    cekej,
    get: (c, o) => volej("GET", c, o),
    put: (c, telo, o = {}) => volej("PUT", c, { ...o, telo }),
    post: (c, telo, o = {}) => volej("POST", c, { ...o, telo }),
    del: (c, o) => volej("DELETE", c, o),
    stahniUrl: async url => {
      // downloadUrl je předem podepsaná adresa: bez tokenu, jinak ji SharePoint odmítne.
      const { r, telo } = await sOpakovanim(async () => [url, {}]);
      if (!r) throw new Chyba("Stažení souboru selhalo (síť).", { kod: "sit" });
      if (PRECHODNE.has(r.status)) throw new Chyba(`Stažení souboru selhalo, školní Microsoft je přetížený (${r.status}).`, { status: r.status, kod: "pretizeno" });
      if (!r.ok) throw new Chyba(`Stažení souboru selhalo (${r.status}).`, { status: r.status });
      return telo;
    },
  };
}

const enc = s => s.split("/").map(encodeURIComponent).join("/");

/** Kód sdíleného odkazu pro /shares (base64url s předponou u!). */
export function kodOdkazu(odkaz) {
  const b = typeof Buffer !== "undefined"
    ? Buffer.from(odkaz, "utf-8").toString("base64")
    : btoa(String.fromCharCode(...new TextEncoder().encode(odkaz)));
  return "u!" + b.replace(/=+$/, "").replace(/\//g, "_").replace(/\+/g, "-");
}

/** Najde složku podle sdíleného odkazu („Kopírovat odkaz“ u složky Cashky). */
export async function otevriSlozku(k, odkaz) {
  if (!/^https:\/\/|^http:\/\/127\.0\.0\.1|^http:\/\/localhost/.test(odkaz || ""))
    throw new Chyba("Tohle nevypadá jako odkaz na složku z OneDrivu.", { kod: "odkaz" });
  const p = await k.get(`/shares/${kodOdkazu(odkaz)}/driveItem?$select=id,name,folder,parentReference,webUrl`);
  if (!p.folder) throw new Chyba("Odkaz vede na soubor, ne na složku. Zkopíruj odkaz na celou složku Cashky.", { kod: "odkaz" });
  return { k, disk: p.parentReference.driveId, koren: p.id, nazev: p.name, webUrl: p.webUrl || "" };
}

function polozka(p, rel) {
  return {
    rel, id: p.id, eTag: p.eTag, velikost: p.size || 0, slozka: !!p.folder,
    zmeneno: p.lastModifiedDateTime || "", kdo: p.lastModifiedBy?.user?.displayName || "",
    downloadUrl: p["@microsoft.graph.downloadUrl"] || "",
  };
}

/**
 * Celý strom složky: Map rel → položka. `preskoc(rel)` vynechá podsložku i s obsahem
 * (třeba vystupy/_stare), ať se nečtou stovky starých souborů. `od` = vypsat jen
 * podsložku (rel); ta je ve výsledku taky, a když není, výsledek je prázdný.
 */
export async function seznam(s, { preskoc = () => false, od = "" } = {}) {
  const vysl = new Map();
  let start = s.koren;
  if (od) {
    const p = await metadata(s, od);
    if (!p || !p.slozka) return vysl;
    vysl.set(od, p);
    start = p.id;
  }
  const fronta = [[start, od ? od + "/" : ""]];
  while (fronta.length) {
    const [id, pred] = fronta.shift();
    let url = `/drives/${s.disk}/items/${id}/children?$top=200`;
    while (url) {
      const r = await s.k.get(url);
      for (const p of r.value) {
        const rel = pred + p.name;
        if (p.folder) {
          if (preskoc(rel)) continue;
          vysl.set(rel, polozka(p, rel));
          fronta.push([p.id, rel + "/"]);
        } else vysl.set(rel, polozka(p, rel));
      }
      url = r["@odata.nextLink"] || null;
    }
  }
  return vysl;
}

/** Obsah souboru (Uint8Array). */
export async function stahni(s, p) {
  // downloadUrl platí jen chvíli. Prošlou (nebo chybějící) se vezme čerstvá z metadat;
  // /content s tokenem se v prohlížeči nepoužívá (přesměrování neprojde přes CORS).
  if (p.downloadUrl) {
    try { return await s.k.stahniUrl(p.downloadUrl); }
    catch (e) { if (e.kod === "sit" || e.kod === "pretizeno") throw e; }
  }
  const cerstva = await s.k.get(`/drives/${s.disk}/items/${p.id}`);
  const url = cerstva["@microsoft.graph.downloadUrl"];
  if (!url) throw new Chyba(`Soubor ${p.rel} nejde stáhnout (chybí odkaz ke stažení).`, { kod: "stazeni" });
  return s.k.stahniUrl(url);
}

/** Aktuální metadata jednoho souboru podle cesty, null když není. */
export async function metadata(s, rel) {
  try { return polozka(await s.k.get(`/drives/${s.disk}/items/${s.koren}:/${enc(rel)}`), rel); }
  catch (e) { if (e.status === 404) return null; throw e; }
}

/** Je v souboru (položce) přesně tenhle obsah? Velikost, pak SHA-256 staženého obsahu. */
export async function obsahujeData(s, p, data) {
  if (!p || p.slozka || p.velikost !== data.length) return false;
  return await otisk(await stahni(s, p)) === await otisk(data);
}

/**
 * Založí nový soubor; když už existuje, Chyba kod "existuje" a nic se nepřepíše.
 * Po dočasné chybě (poOpakovani) se soubor mohl zapsat napoprvé: když je v něm náš
 * obsah, je to úspěch. Konflikt bez souboru (souběžné zakládání téže složky) se po
 * krátké pauze zkusí znovu. `pred` = kontrola před každým opakovaným pokusem.
 */
export async function nahrajNovy(s, rel, data, { pred = null } = {}) {
  const url = `/drives/${s.disk}/items/${s.koren}:/${enc(rel)}:/content?@microsoft.graph.conflictBehavior=fail`;
  let nejasne = false;
  for (let pokus = 0; ; pokus++) {
    try { return polozka(await s.k.put(url, data, { pred }), rel); }
    catch (e) {
      if (e.kod !== "existuje") throw e;
      nejasne ||= e.poOpakovani;
      const ted = await metadata(s, rel);
      if (ted && nejasne && await obsahujeData(s, ted, data)) return ted;
      if (!ted && pokus < 2) {
        await s.k.cekej?.(500 * (pokus + 1));
        if (pred) await pred();
        continue;
      }
      throw e;
    }
  }
}

/**
 * Přepíše soubor jen tehdy, když má pořád eTag z chvíle stažení (jinak kod "zmeneno").
 * Po dočasné chybě a 412: když na téže cestě leží tentýž soubor (id) s naším obsahem,
 * zapsal ho první pokus, úspěch.
 */
export async function prepis(s, p, data, { pred = null } = {}) {
  if (!p?.eTag) throw new Chyba("Bez eTagu nepřepisuju.", { kod: "bez-etagu" });
  try {
    const n = await s.k.put(`/drives/${s.disk}/items/${p.id}/content`, data, { hlavicky: { "If-Match": p.eTag }, pred });
    return polozka(n, p.rel);
  } catch (e) {
    if (e.kod !== "zmeneno" || !e.poOpakovani) throw e;
    const ted = await metadata(s, p.rel);              // podle cesty: přesunutý soubor nestačí
    if (ted && ted.id === p.id && await obsahujeData(s, ted, data)) return ted;
    throw e;
  }
}

/**
 * Smaže soubor (do koše OneDrivu) jen se stejným eTagem. 404 po dočasné chybě znamená,
 * že první pokus soubor smazal.
 */
export async function smaz(s, p, { pred = null } = {}) {
  if (!p?.eTag) throw new Chyba("Bez eTagu nemažu.", { kod: "bez-etagu" });
  try { await s.k.del(`/drives/${s.disk}/items/${p.id}`, { hlavicky: { "If-Match": p.eTag }, pred }); }
  catch (e) { if (!(e.status === 404 && e.poOpakovani)) throw e; }
}

const textNaBajty = t => new TextEncoder().encode(t);
const bajtyNaText = b => new TextDecoder().decode(b);

/** Kdo a od kdy drží zámek (null, když zámek není). */
export async function ctiZamek(s) {
  const p = await metadata(s, ZAMEK);
  if (!p) return null;
  let info = {};
  try { info = JSON.parse(bajtyNaText(await stahni(s, p))); } catch (e) { /* poškozený zámek */ }
  const kdy = info.kdy || p.zmeneno;
  return { polozka: p, kdo: info.kdo || p.kdo || "neznámo", kdy, od: info.od || kdy, proc: info.proc || "" };
}

/**
 * Založí zámek; když ho drží někdo jiný, Chyba kod "zamceno" s info {kdo, kdy, stary}.
 * `ted` jen pro testy.
 */
export async function zamkni(s, kdo, proc, ted = new Date()) {
  const obsah = textNaBajty(JSON.stringify({ kdo, proc, kdy: ted.toISOString() }));
  try {
    return { polozka: await nahrajNovy(s, ZAMEK, obsah), kdo, proc, kdy: ted.toISOString(), od: ted.toISOString() };
  } catch (e) {
    if (e.kod !== "existuje") throw e;
    const z = await ctiZamek(s);
    if (!z) return zamkni(s, kdo, proc, ted);  // mezitím zmizel
    const stary = ted - new Date(z.kdy) > ZAMEK_PLATI_MS;
    throw new Chyba(`Složku teď používá ${z.kdo} (${z.proc || "běh"}, od ${new Date(z.od).toLocaleString("cs-CZ")}).`,
      { kod: "zamceno", info: { ...z, stary } });
  }
}

/** Převezme starý zámek (If-Match na jeho eTag: když se mezitím změnil, selže). */
export async function prevezmiZamek(s, stary, kdo, proc, ted = new Date()) {
  const obsah = textNaBajty(JSON.stringify({ kdo, proc, kdy: ted.toISOString(), prevzato_od: stary.kdo }));
  return { polozka: await prepis(s, stary.polozka, obsah), kdo, proc, kdy: ted.toISOString(), od: ted.toISOString() };
}

/**
 * Obnoví vlastní zámek (nový čas „kdy“, If-Match na jeho eTag). Když ho mezitím někdo
 * převzal nebo smazal, Chyba kod "zamek-ztracen".
 */
export async function obnovZamek(s, zamek, ted = new Date()) {
  const obsah = textNaBajty(JSON.stringify({ kdo: zamek.kdo, proc: zamek.proc || "", kdy: ted.toISOString(), od: zamek.od || zamek.kdy }));
  try { zamek.polozka = await prepis(s, zamek.polozka, obsah); }
  catch (e) {
    if (e.kod === "zmeneno" || e.status === 404)
      throw new Chyba("Během běhu někdo převzal zámek složky. Nic jsem nezapsal.", { kod: "zamek-ztracen" });
    throw e;
  }
  zamek.kdy = ted.toISOString();
  return zamek;
}

/**
 * Hlídač zámku po dobu dlouhé práce: každých `kazdych` ms zámek obnoví. Obnova a kontroly
 * zámku jdou jedna po druhé (fronta), ať se kontrola eTagu nepotká s rozepsanou obnovou.
 * Výpadek sítě při obnově se zkusí příště; ztracený zámek se ohlásí v další kontrole.
 * `over()` se volá před každým zápisem: když zámek nebyl potvrzený déle než `overMs`
 * (třeba po uspání počítače), ověří ho u Graphu, ať se nepíše pod cizím zámkem.
 */
export function hlidejZamek(s, zamek, kazdych = ZAMEK_OBNOVA_MS, overMs = Math.min(2 * kazdych, 5 * 60 * 1000)) {
  let fronta = Promise.resolve(), ztracen = null, konec = false, potvrzeno = Date.now();
  const zarad = fn => { const p = fronta.then(fn); fronta = p.catch(() => {}); return p; };
  const ztrata = () => new Chyba("Během běhu někdo převzal zámek složky. Nic dalšího jsem nezapsal.", { kod: "zamek-ztracen" });
  const t = setInterval(() => zarad(async () => {
    if (konec || ztracen) return;
    try { await obnovZamek(s, zamek); potvrzeno = Date.now(); }
    catch (e) { if (e.kod === "zamek-ztracen") ztracen = e; }
  }), kazdych);
  const zkontroluj = async () => {
    if (ztracen) throw ztracen;
    const ted = await metadata(s, ZAMEK);
    if (!ted || ted.eTag !== zamek.polozka.eTag) { ztracen = ztrata(); throw ztracen; }
    potvrzeno = Date.now();
  };
  return {
    vFronte: fn => zarad(async () => { if (ztracen) throw ztracen; return fn(); }),
    zkontroluj: () => zarad(zkontroluj),
    over: () => zarad(async () => {
      if (ztracen) throw ztracen;
      if (Date.now() - potvrzeno >= overMs) await zkontroluj();
    }),
    async zastav() { konec = true; clearInterval(t); await fronta; },
    get ztracen() { return ztracen; },
  };
}

/** Uvolní vlastní zámek; cizí (jiný eTag) nechá být. */
export async function odemkni(s, zamek) {
  try { await smaz(s, zamek.polozka); return true; }
  catch (e) { if (e.kod === "zmeneno" || e.status === 404) return false; throw e; }
}
