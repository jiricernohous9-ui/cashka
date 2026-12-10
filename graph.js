// Vrstva Microsoft Graphu: složka Payments na OneDrivu podle sdíleného odkazu.
// Běží v prohlížeči i pod Node (testy proti mocku), jen fetch a nic dalšího.
//
// Zásady:
// - existující soubor se přepisuje jen s If-Match (eTag z chvíle stažení): když ho mezitím
//   někdo změnil, Graph vrátí 412 a nic se nezapíše,
// - nový soubor se zakládá s conflictBehavior=fail: když už existuje, 409 a nic se nepřepíše,
// - zámek běhu vystupy/web.zamek se zakládá stejně (druhé založení selže).

export const ZAMEK = "vystupy/web.zamek";
// Zámek starší než tohle smí převzít jiný uživatel (stránka se zavřela uprostřed běhu).
export const ZAMEK_PLATI_MS = 2 * 60 * 60 * 1000;

export class Chyba extends Error {
  constructor(zprava, { status = 0, kod = "", info = null } = {}) {
    super(zprava);
    this.status = status;
    this.kod = kod;
    this.info = info;
  }
}

/** Klient Graphu: cfg.zaklad (…/v1.0), cfg.ziskejToken (async, v testu null). */
export function vytvorKlienta(cfg) {
  async function volej(metoda, cesta, { telo, hlavicky = {}, surove = false } = {}) {
    const h = { Accept: "application/json", ...hlavicky };
    const token = cfg.ziskejToken ? await cfg.ziskejToken() : null;
    if (token) h.Authorization = "Bearer " + token;
    let body;
    if (telo instanceof Uint8Array) { body = telo; h["Content-Type"] = "application/octet-stream"; }
    else if (telo !== undefined) { body = JSON.stringify(telo); h["Content-Type"] = "application/json"; }
    const url = /^https?:/.test(cesta) ? cesta : cfg.zaklad + cesta;
    let r;
    try { r = await fetch(url, { method: metoda, headers: h, body }); }
    catch (e) { throw new Chyba("Nepodařilo se spojit se školním Microsoftem (síť). Zkus to znovu.", { kod: "sit" }); }
    if (r.ok && surove) return new Uint8Array(await r.arrayBuffer());
    if (r.status === 204) return null;
    let j = null;
    try { j = await r.json(); } catch (e) { /* prázdná odpověď */ }
    if (!r.ok) {
      const kod = j?.error?.code || "";
      if (r.status === 401) throw new Chyba("Přihlášení vypršelo. Obnov stránku a přihlas se znovu.", { status: 401, kod });
      if (r.status === 403) throw new Chyba("Ke složce Payments nemáš přístup. Požádej Jiřího o sdílení.", { status: 403, kod });
      if (r.status === 404) throw new Chyba("Soubor nebo složka nebyla nalezena.", { status: 404, kod });
      if (r.status === 409) throw new Chyba("Soubor už existuje, nic jsem nepřepsal.", { status: 409, kod: "existuje" });
      if (r.status === 412) throw new Chyba("Soubor mezitím někdo změnil, nic jsem nezapsal.", { status: 412, kod: "zmeneno" });
      if (r.status === 423) throw new Chyba("Soubor má někdo otevřený (zamčený v Excelu). Zavři ho a zkus to znovu.", { status: 423, kod: "otevreny" });
      throw new Chyba(`Školní Microsoft odpověděl chybou ${r.status}${kod ? " (" + kod + ")" : ""}.`, { status: r.status, kod });
    }
    return j;
  }
  return {
    get: (c, o) => volej("GET", c, o),
    put: (c, telo, o = {}) => volej("PUT", c, { ...o, telo }),
    del: (c, o) => volej("DELETE", c, o),
    stahniUrl: async url => {
      // downloadUrl je předem podepsaná adresa: bez tokenu, jinak ji SharePoint odmítne.
      let r;
      try { r = await fetch(url); } catch (e) { throw new Chyba("Stažení souboru selhalo (síť).", { kod: "sit" }); }
      if (!r.ok) throw new Chyba(`Stažení souboru selhalo (${r.status}).`, { status: r.status });
      return new Uint8Array(await r.arrayBuffer());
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

/** Najde složku podle sdíleného odkazu („Kopírovat odkaz“ u složky Payments). */
export async function otevriSlozku(k, odkaz) {
  if (!/^https:\/\/|^http:\/\/127\.0\.0\.1|^http:\/\/localhost/.test(odkaz || ""))
    throw new Chyba("Tohle nevypadá jako odkaz na složku z OneDrivu.", { kod: "odkaz" });
  const p = await k.get(`/shares/${kodOdkazu(odkaz)}/driveItem?$select=id,name,folder,parentReference,webUrl`);
  if (!p.folder) throw new Chyba("Odkaz vede na soubor, ne na složku. Zkopíruj odkaz na celou složku Payments.", { kod: "odkaz" });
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
 * (třeba vystupy/_stare), ať se nečtou stovky starých souborů.
 */
export async function seznam(s, { preskoc = () => false } = {}) {
  const vysl = new Map();
  const fronta = [[s.koren, ""]];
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
    catch (e) { if (e.kod === "sit") throw e; }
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

/** Založí nový soubor; když už existuje, Chyba kod "existuje" a nic se nepřepíše. */
export async function nahrajNovy(s, rel, data) {
  const p = await s.k.put(`/drives/${s.disk}/items/${s.koren}:/${enc(rel)}:/content?@microsoft.graph.conflictBehavior=fail`, data);
  return polozka(p, rel);
}

/** Přepíše soubor jen tehdy, když má pořád eTag z chvíle stažení (jinak kod "zmeneno"). */
export async function prepis(s, p, data) {
  if (!p?.eTag) throw new Chyba("Bez eTagu nepřepisuju.", { kod: "bez-etagu" });
  const n = await s.k.put(`/drives/${s.disk}/items/${p.id}/content`, data, { hlavicky: { "If-Match": p.eTag } });
  return polozka(n, p.rel);
}

/** Smaže soubor (do koše OneDrivu) jen se stejným eTagem. */
export async function smaz(s, p) {
  if (!p?.eTag) throw new Chyba("Bez eTagu nemažu.", { kod: "bez-etagu" });
  await s.k.del(`/drives/${s.disk}/items/${p.id}`, { hlavicky: { "If-Match": p.eTag } });
}

const textNaBajty = t => new TextEncoder().encode(t);
const bajtyNaText = b => new TextDecoder().decode(b);

/** Kdo a od kdy drží zámek (null, když zámek není). */
export async function ctiZamek(s) {
  const p = await metadata(s, ZAMEK);
  if (!p) return null;
  let info = {};
  try { info = JSON.parse(bajtyNaText(await stahni(s, p))); } catch (e) { /* poškozený zámek */ }
  return { polozka: p, kdo: info.kdo || p.kdo || "neznámo", kdy: info.kdy || p.zmeneno, proc: info.proc || "" };
}

/**
 * Založí zámek; když ho drží někdo jiný, Chyba kod "zamceno" s info {kdo, kdy, stary}.
 * `ted` jen pro testy.
 */
export async function zamkni(s, kdo, proc, ted = new Date()) {
  const obsah = textNaBajty(JSON.stringify({ kdo, proc, kdy: ted.toISOString() }));
  try {
    return { polozka: await nahrajNovy(s, ZAMEK, obsah), kdo, kdy: ted.toISOString() };
  } catch (e) {
    if (e.kod !== "existuje") throw e;
    const z = await ctiZamek(s);
    if (!z) return zamkni(s, kdo, proc, ted);  // mezitím zmizel
    const stary = ted - new Date(z.kdy) > ZAMEK_PLATI_MS;
    throw new Chyba(`Složku teď používá ${z.kdo} (${z.proc || "běh"}, od ${new Date(z.kdy).toLocaleString("cs-CZ")}).`,
      { kod: "zamceno", info: { ...z, stary } });
  }
}

/** Převezme starý zámek (If-Match na jeho eTag: když se mezitím změnil, selže). */
export async function prevezmiZamek(s, stary, kdo, proc, ted = new Date()) {
  const obsah = textNaBajty(JSON.stringify({ kdo, proc, kdy: ted.toISOString(), prevzato_od: stary.kdo }));
  return { polozka: await prepis(s, stary.polozka, obsah), kdo, kdy: ted.toISOString() };
}

/** Uvolní vlastní zámek; cizí (jiný eTag) nechá být. */
export async function odemkni(s, zamek) {
  try { await smaz(s, zamek.polozka); return true; }
  catch (e) { if (e.kod === "zmeneno" || e.status === 404) return false; throw e; }
}
