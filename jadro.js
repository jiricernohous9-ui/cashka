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

def priprav(soubory):
    shutil.rmtree(DATA, ignore_errors=True)
    os.makedirs(DATA)
    for rel, data in soubory.items():
        cesta = os.path.join(DATA, rel)
        os.makedirs(os.path.dirname(cesta), exist_ok=True)
        with open(cesta, "wb") as f:
            f.write(_bajty(data))

def _cti(rel):
    with open(os.path.join(DATA, rel), "rb") as f:
        return f.read()

def spust_obedy(mesic, drzi_zamek):
    import zamek
    from prostredi import Chyba
    zamek.nastav(zamek.VnejsiZamek("vystupy/web.zamek", drzi=lambda: drzi_zamek))
    pred = _otisky()
    vystup = io.StringIO()
    chyba = None
    with redirect_stdout(vystup), redirect_stderr(vystup):
        try:
            import spust
            print("Cashka, měsíční běh obědů")
            spust.main(mesic)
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

/** Měsíc obědů nad soubory {rel: Uint8Array}; vrací {vystup, chyba, zmenene, nove, zmizele}. */
export function spustObedy({ py }, soubory, mesic, drziZamek) {
  const vstup = naPython(py, soubory);
  py.globals.get("priprav")(vstup);
  vstup.destroy();
  return naJs(py.globals.get("spust_obedy")(mesic, !!drziZamek));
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
