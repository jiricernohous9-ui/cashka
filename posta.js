// Pošta přes Microsoft Graph: koncepty upomínek ve sdílené schránce jídelny (stravovani@).
// Nic se neodesílá. Koncept se jen založí ve složce Koncepty a odešle ho člověk v Outlooku.
//
// Koncept vzniká přímo z hotového .eml (Graph umí založit zprávu z MIME), takže text, QR
// v těle i PDF vyúčtování jsou bajtově tytéž jako při stažení .eml. Jádro se nemění.
// Klient pro poštu se má vytvořit s jediným pokusem (opakovani.pokusu = 1): opakované
// založení po nejasné chybě by mohlo nechat v Konceptech dva stejné maily.
import { Chyba } from "./graph.js";

// Id zpráv neměnná i po přesunu (Koncepty → Odstraněná pošta), ať jde koncept dohledat.
const PREFER = { Prefer: 'IdType="ImmutableId"' };

/** Bajty jako base64 (prohlížeč i Node). */
export function base64(b) {
  if (typeof Buffer !== "undefined") return Buffer.from(b).toString("base64");
  let s = "";
  for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode(...b.subarray(i, i + 0x8000));
  return btoa(s);
}

const adresa = r => (r?.emailAddress?.address || "").trim().toLowerCase();

function popis(m) {
  return {
    id: m.id, koncept: m.isDraft !== false, predmet: m.subject || "", slozka: m.parentFolderId || "",
    komu: (m.toRecipients || []).map(adresa).filter(Boolean).sort(),
  };
}

/** Chyby Graphu u pošty řečí obsluhy (hlášky klienta mluví o složce na OneDrivu). */
function proPostu(e, schranka) {
  if (!(e instanceof Chyba)) return e;
  const po = { status: e.status, poOpakovani: e.poOpakovani };
  if (e.status === 401 || e.status === 403)
    return new Chyba(`Do schránky ${schranka} stránka nemůže zapisovat (chybí oprávnění aplikace nebo přístup ke schránce). Ozvi se Jiřímu.`, { ...po, kod: "schranka" });
  if (e.status === 404)
    return new Chyba(`Schránka ${schranka} nebyla nalezena. Ozvi se Jiřímu.`, { ...po, kod: "schranka" });
  return e;
}

/** Založí koncept ve složce Koncepty schránky z MIME (.eml). Vrací {id, koncept, predmet, komu}. */
export async function zalozKoncept(k, schranka, mime) {
  let m;
  try {
    m = await k.post(`/users/${encodeURIComponent(schranka)}/messages`, base64(mime),
      { typ: "text/plain", hlavicky: PREFER });
  } catch (e) { throw proPostu(e, schranka); }
  if (!m?.id) throw new Chyba("Školní Microsoft nevrátil založený koncept.", { kod: "sit", poOpakovani: true });
  return popis(m);
}

/**
 * Dřív založený koncept podle id: {id, koncept, smazany, …}, nebo null, když ve schránce
 * už není. Neměnné id přežije přesun, takže smazaný koncept se najde v Odstraněné poště:
 * `smazany` = leží tam (obsluha ho smazala, nepočítá se).
 */
export async function najdiKoncept(k, schranka, id) {
  const u = `/users/${encodeURIComponent(schranka)}`;
  let m;
  try {
    m = popis(await k.get(`${u}/messages/${encodeURIComponent(id)}?$select=id,isDraft,subject,toRecipients,parentFolderId`,
      { hlavicky: PREFER }));
  } catch (e) {
    if (e instanceof Chyba && e.status === 404) return null;
    throw proPostu(e, schranka);
  }
  let smazane;
  try { smazane = (await k.get(`${u}/mailFolders/deleteditems?$select=id`, { hlavicky: PREFER })).id; }
  catch (e) { throw proPostu(e, schranka); }
  return { ...m, smazany: !!m.slozka && m.slozka === smazane };
}
