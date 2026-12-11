// Python jádro programu v Pyodide. Používá ho Web Worker stránky i testy pod Node.
//
// Všechno se bere ze stránky samé (nacti(cesta) → Uint8Array), nic z CDN: Pyodide,
// Pillow, čistá kolečka, moduly programu a písmo DejaVu Sans pro kartičky.
// Data leží ve virtuálním disku /data. Python vrátí, co se v něm změnilo.

const PISMA = "/usr/share/fonts/truetype/dejavu/";   // kde je karticka.py hledá

const PY_POMOCNIK = `
import hashlib, io, os, shutil, sys, traceback, zipfile
from contextlib import redirect_stdout, redirect_stderr

DATA = "/data"

def _bajty(data):
    # Uint8Array z JS přijde jako JsProxy, bytes z Pythonu zůstanou.
    return data.to_bytes() if hasattr(data, "to_bytes") else bytes(data)

def rozbal_kolecko(cesta):
    site = next(p for p in sys.path if p.endswith("site-packages"))
    with zipfile.ZipFile(cesta) as z:
        z.extractall(site)

def _otisky():
    vysl = {}
    for koren, _, soubory in os.walk(DATA):
        for s in soubory:
            cesta = os.path.join(koren, s)
            with open(cesta, "rb") as f:
                vysl[os.path.relpath(cesta, DATA)] = hashlib.sha256(f.read()).hexdigest()
    return vysl

def priprav(soubory, casy=None):
    # casy = {rel: sekundy od 1970}: čas změny z OneDrivu. Payments podle něj vybírá
    # novější ze dvou výpisů téhož období, bez něj by měly všechny soubory „teď“.
    shutil.rmtree(DATA, ignore_errors=True)
    os.makedirs(DATA)
    for rel, data in soubory.items():
        cesta = os.path.join(DATA, rel)
        os.makedirs(os.path.dirname(cesta), exist_ok=True)
        with open(cesta, "wb") as f:
            f.write(_bajty(data))
        if casy and rel in casy:
            os.utime(cesta, (casy[rel], casy[rel]))

def _cti(rel):
    with open(os.path.join(DATA, rel), "rb") as f:
        return f.read()

def _beh(nadpis, fn, drzi_zamek):
    import zamek
    from prostredi import Chyba
    zamek.nastav(zamek.VnejsiZamek("vystupy/web.zamek", drzi=lambda: drzi_zamek))
    pred = _otisky()
    vystup = io.StringIO()
    chyba = None
    with redirect_stdout(vystup), redirect_stderr(vystup):
        try:
            print(nadpis)
            fn()
        except Chyba as e:
            chyba = str(e)
        except Exception:
            chyba = "Program spadl:\\n" + traceback.format_exc()
    po = _otisky()
    # Program je psaný pro Windows (vstupy\\anketa), stránka ukazuje cesty s lomítky.
    vypsano = vystup.getvalue().replace("\\\\", "/")
    if chyba:
        chyba = chyba.replace("\\\\", "/")
        # Chybou zastavený běh nezapisuje nic: ani to, co stihl rozdělat.
        return {"vystup": vypsano, "chyba": chyba,
                "zmenene": {}, "nove": {}, "zmizele": []}
    return {
        "vystup": vypsano, "chyba": None,
        "zmenene": {r: _cti(r) for r in po if r in pred and po[r] != pred[r]},
        "nove": {r: _cti(r) for r in po if r not in pred},
        "zmizele": [r for r in pred if r not in po],
    }

def _over_vykaz(mesic):
    # Nová Cashka bere měsíc „na řadě“; výkaz musí být za týž měsíc, jinak by se
    # třeba listopadový výkaz zapsal jako prosinec.
    from prostredi import Chyba
    import obedy_prehled
    akt = os.path.join(DATA, "vstupy", "aktualni")
    vykazy = [n for n in (os.listdir(akt) if os.path.isdir(akt) else [])
              if n.lower().endswith(".xls") and not n.startswith("~$")]
    if len(vykazy) != 1:
        return   # chybějící nebo dva výkazy ohlásí běh sám
    m = obedy_prehled.mesic_vykazu(os.path.join(akt, vykazy[0]))
    if m is None:
        raise Chyba("Ve výkazu jídelny nepoznám, za jaký je měsíc. Nic jsem nezapsal, ozvi se Jiřímu.")
    if m != mesic:
        raise Chyba(f"Výkaz jídelny je za {m}, na řadě je ale {mesic}. Nic jsem nezapsal. "
                    f"Nahraj výkaz za {mesic}, nebo se ozvi Jiřímu.")

def spust_obedy(mesic, drzi_zamek, over_vykaz=False):
    def fn():
        import spust
        if over_vykaz:
            _over_vykaz(mesic)
        spust.main(mesic)
    v = _beh("Cashka, měsíční běh obědů", fn, drzi_zamek)
    if not v["chyba"]:
        # Data stránky Obědy rovnou ze stavu po běhu (ve virtuálním disku je).
        v["prehled"] = prehled_obedy()
    return v

def zatrid_obedy(rozhodnuti_json, drzi_zamek):
    # Karta zatřídění: rozhodnutí do fronty měsíce a dořešení (src/zatrideni.py).
    import json
    pocty = {}
    def fn():
        import zatrideni
        pocty.update(zatrideni.zatrid(DATA, json.loads(rozhodnuti_json)))
    v = _beh("Cashka, zatřídění plateb", fn, drzi_zamek)
    if not v["chyba"]:
        v["pocty"] = json.dumps(pocty, ensure_ascii=False)
        v["prehled"] = prehled_obedy()
    return v

def prehled_obedy():
    import json, obedy_prehled
    return json.dumps(obedy_prehled.prehled(DATA), ensure_ascii=False)

def spust_payments(drzi_zamek, dnes=None, ted=None):
    # dnes a ted (ISO) jen pro testy a srovnání s nativním během, jinak teď.
    from datetime import date, datetime
    from pathlib import Path
    def fn():
        import payments_spust
        payments_spust.main(data=Path(DATA),
                            dnes=date.fromisoformat(dnes) if dnes else None,
                            ted=datetime.fromisoformat(ted) if ted else None)
    return _beh("Cashka, běh Payments (platby za akce)", fn, drzi_zamek)
def _vystupy_mesice(mesic):
    koren = os.path.join(DATA, "vystupy", mesic)
    vysl = {}
    for k, _, soubory in os.walk(koren):
        for s in soubory:
            cesta = os.path.join(k, s)
            with open(cesta, "rb") as f:
                vysl[os.path.relpath(cesta, koren).replace(os.sep, "/")] = f.read()
    return vysl

def nahled_obedy(mesic, drzi_zamek):
    # Náhled: celý běh měsíce nad staženými soubory jen ve virtuálním disku. Ze změn se
    # vrací jen výstupy měsíce ke stažení, stránka do složky nic nezapisuje.
    # Zapsaný měsíc (třeba starou cestou) se počítá jako opakuj_mesic: ze zálohy stavu
    # před ním a se vstupy z archivu; co leží v aktualni, náhled nebere.
    import zamek
    from datetime import datetime
    from prostredi import Chyba
    zamek.nastav(zamek.VnejsiZamek("vystupy/web.zamek", drzi=lambda: drzi_zamek))
    vystup = io.StringIO()
    chyba = None
    with redirect_stdout(vystup), redirect_stderr(vystup):
        try:
            import spust, opakuj_mesic
            from evidence import Evidence, rozpoznej_mesic
            mesic = rozpoznej_mesic(mesic) or mesic
            print("Cashka, náhled běhu obědů: do složky se nic nezapíše")
            stav = os.path.join(DATA, "vystupy", "stav-2026-27.json")
            zapsane = []
            if os.path.exists(stav):
                with open(stav, encoding="utf-8") as f:
                    zapsane = Evidence.z_json(f.read()).zapsane_mesice
            if mesic in zapsane:
                # Virtuální disk: aktualni (třeba vstupy dalšího měsíce) pryč celé, ať je
                # opakuj nepovažuje za cizí a běh je nevezme.
                shutil.rmtree(os.path.join(DATA, "vstupy", "aktualni"), ignore_errors=True)
                opakuj_mesic.opakuj(DATA, mesic, datetime.now())
                print(f"Měsíc {mesic} už je zapsaný: náhled ho počítá ze zálohy stavu "
                      f"před ním a se vstupy z archivu. Paměť účtů je z doby po zápisu.")
            spust.main(mesic)
        except Chyba as e:
            chyba = str(e)
        except Exception:
            chyba = "Program spadl:\\n" + traceback.format_exc()
    vypsano = vystup.getvalue().replace("\\\\", "/")
    # Řádky o uložení výstupů a přesunu vstupů platí pro ostrý běh, náhled nic z toho nedělá.
    vypsano = "".join(r for r in vypsano.splitlines(True)
                      if not r.startswith(("Výstupy: ", "Zpracované vstupy přesunuty do ")))
    vypsano = vypsano.rstrip() + ("\\n\\nNÁHLED: do složky se nic nezapsalo. Stav roku a paměť zůstaly, "
                "vstupy se nepřesunuly" + ("." if chyba else ", výstupy jsou jen v zipu ke stažení.") + "\\n")
    if chyba:
        return {"vystup": vypsano, "chyba": chyba.replace("\\\\", "/"), "vystupy": {}}
    return {"vystup": vypsano, "chyba": None, "vystupy": _vystupy_mesice(mesic)}

def vyuctovani(klic, dnes):
    # Vyúčtování žáka jako PDF (kartička na vyžádání, s QR jen při doplatku).
    # Zapíše se jen do virtuálního disku, do složky ne.
    from datetime import date
    import karticka_na_vyzadani as kv
    with redirect_stdout(io.StringIO()):
        cesta = kv.vyrob(DATA, klic, date.fromisoformat(dnes))
    with open(cesta, "rb") as f:
        return {"nazev": os.path.basename(cesta), "data": f.read()}

def zabal(soubory):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in sorted(soubory):
            z.writestr(rel, _bajty(soubory[rel]))
    return b.getvalue()
`;

/**
 * Načte Pyodide a program. `loadPyodide` a `indexURL` dodá volající (worker: ./vendor/pyodide/,
 * Node: cesta na disku), `nacti(cesta)` vrátí bajty souboru stránky (kolecka/…, py/…, vendor/…).
 */
export async function nactiJadro({ loadPyodide, indexURL, nacti, hlas = () => {} }) {
  hlas("Načítám Python (Pyodide)");
  const py = await loadPyodide({ indexURL, stdout: () => {}, stderr: () => {} });
  hlas("Načítám knihovny");
  await py.loadPackage(["pillow"], { messageCallback: () => {}, errorCallback: () => {} });
  const sestava = JSON.parse(new TextDecoder().decode(await nacti("sestava.json")));
  py.runPython(PY_POMOCNIK, { globals: py.globals });
  py.FS.mkdirTree("/kolecka");
  for (const k of sestava.kolecka) {
    py.FS.writeFile("/kolecka/" + k, await nacti("kolecka/" + k));
    py.globals.get("rozbal_kolecko")("/kolecka/" + k);
  }
  hlas("Načítám program");
  py.FS.mkdirTree("/app");
  for (const m of sestava.moduly) py.FS.writeFile("/app/" + m, await nacti("py/" + m));
  py.FS.mkdirTree(PISMA);
  for (const f of ["DejaVuSans.ttf", "DejaVuSans-Bold.ttf"])
    py.FS.writeFile(PISMA + f, await nacti("vendor/pisma/" + f));
  py.runPython(`
import os, sys
sys.path.insert(0, "/app")
os.environ["GMVV_DATA"] = DATA
`, { globals: py.globals });
  return { py, sestava };
}

const naPython = (py, soubory) => py.toPy(Object.fromEntries(Object.entries(soubory)));

function naJs(vysl) {
  const js = vysl.toJs({ dict_converter: Object.fromEntries });
  vysl.destroy();
  return js;
}

/**
 * Měsíc obědů nad soubory {rel: Uint8Array}; vrací {vystup, chyba, zmenene, nove, zmizele},
 * po úspěchu i `prehled` (data stránky Obědy po běhu). `overVykaz`: výkaz musí být za `mesic`.
 */
export function spustObedy({ py }, soubory, mesic, drziZamek, { overVykaz = false } = {}) {
  const vstup = naPython(py, soubory);
  py.globals.get("priprav")(vstup);
  vstup.destroy();
  const v = naJs(py.globals.get("spust_obedy")(mesic, !!drziZamek, !!overVykaz));
  if (v.prehled) v.prehled = JSON.parse(v.prehled);
  return v;
}

/**
 * Zatřídění plateb ze stránky (src/zatrideni.py) nad soubory {rel: Uint8Array}:
 * rozhodnutí [{mesic, klic, zak | neni_obed, poznamka}]. Vrací totéž co spustObedy
 * a navíc `pocty` {zak, neni_obed, mesice}.
 */
export function zatridObedy({ py }, soubory, rozhodnuti, drziZamek) {
  const vstup = naPython(py, soubory);
  py.globals.get("priprav")(vstup);
  vstup.destroy();
  const v = naJs(py.globals.get("zatrid_obedy")(JSON.stringify(rozhodnuti), !!drziZamek));
  if (v.prehled) v.prehled = JSON.parse(v.prehled);
  if (v.pocty) v.pocty = JSON.parse(v.pocty);
  return v;
}

/** Data stránky Obědy (src/obedy_prehled.py) ze souborů {rel: Uint8Array}. Nic nezapisuje. */
export function prehledObedy({ py }, soubory) {
  const vstup = naPython(py, soubory);
  py.globals.get("priprav")(vstup);
  vstup.destroy();
  return JSON.parse(py.globals.get("prehled_obedy")());
}

/**
 * Payments nad soubory {rel: Uint8Array}; `casy` = {rel: sekundy} (čas změny z OneDrivu,
 * Payments podle něj vybírá novější výpis), `dnes`/`ted` (ISO) jen pro testy.
 */
export function spustPayments({ py }, soubory, drziZamek, { dnes = null, ted = null, casy = null } = {}) {
  const vstup = naPython(py, soubory);
  const c = casy ? py.toPy(casy) : null;
  py.globals.get("priprav")(vstup, c);
  vstup.destroy(); c?.destroy();
  return naJs(py.globals.get("spust_payments")(!!drziZamek, dnes, ted));
}

/**
 * Náhled měsíce obědů nad soubory {rel: Uint8Array}: nic se nezapisuje, vrací
 * {vystup, chyba, vystupy: {cesta v měsíci: data}}.
 */
export function nahledObedy({ py }, soubory, mesic, drziZamek) {
  const vstup = naPython(py, soubory);
  py.globals.get("priprav")(vstup);
  vstup.destroy();
  return naJs(py.globals.get("nahled_obedy")(mesic, !!drziZamek));
}

/**
 * Vyúčtování žáka (src/karticka_na_vyzadani.py) jako PDF ze souborů {rel: Uint8Array}:
 * stav roku a export z Bakalářů (VS do QR). Nic nezapisuje. Vrací {nazev, data}.
 */
export function vyuctovaniZaka({ py }, soubory, klic, dnes) {
  const vstup = naPython(py, soubory);
  py.globals.get("priprav")(vstup);
  vstup.destroy();
  return naJs(py.globals.get("vyuctovani")(klic, dnes));
}

/** Zip ze souborů {rel: Uint8Array} (výstupy ke stažení). */
export function zabal({ py }, soubory) {
  const vstup = naPython(py, soubory);
  const z = py.globals.get("zabal")(vstup);
  vstup.destroy();
  const b = z.toJs(); z.destroy();
  return b;
}

/**
 * Předá Pythonu QR přečtené stránkou (kontrola dávky): {sha256 PNG: [texty]}.
 * Co tu není, kontrola počítá jako nečitelné a dávku nepustí.
 */
export function nastavPredcteneQr({ py }, predcteno) {
  const d = py.toPy(predcteno);
  py.runPython("import kontrola_davky as kd", { globals: py.globals });
  const kd = py.globals.get("kd");
  kd.nastav_ctecku_qr(kd.ctecka_z_predcteni(d));
  d.destroy();
}
