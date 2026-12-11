"""Data stránky Obědy v nové Cashce: jen čte, nic nezapisuje.

Stránka neukazuje výpis běhu, ale výsledek: souhrn posledního měsíce,
předchozí měsíce, platby k rozhodnutí, doplatky a přeplatky (zaplaceno
přesně patří k přeplatkům, s nulou) a detail každého žáka: měsíce jako
na kartičce, jednotlivé platby a upomínku tak, jak odejde. Všechno se bere ze stavu roku
(`vystupy/stav-2026-27.json`) a z front zapsaných měsíců, tedy z téhož,
z čeho dnešní běh dělá kontrolní přehled a upomínky.

Doplatek je záporný zůstatek celkem (stejně jako „dluh“ a „drobný dluh“
v `kontrola-<měsíc>.xlsx`), upomínka jde od `HRANICE_UPOMINKY` výš.
Kdo na obědy nechodí (letos nic neodebral) a je na nule, se neukazuje.

Jednotlivé platby jsou z rozpisu běhu (`platby-<měsíc>.json`, píše ho
`spust.py`) a z dořešení (řádek fronty, který `dopsano.json` připsal
žákovi). Měsíc zpracovaný před rozpisem nemá; detail pak řekne, kolik
z měsíce není rozepsáno, a nic nedopočítává.

Upomínky jsou koncepty posledního běhu (`koncepty-<měsíc>.xlsx` a k nim
`.eml` v `maily/`), stránka je jen nabídne ke stažení. Když nesedí se
stavem roku (jiní žáci nebo částky), stránka je nenabídne: program
netipuje, která strana platí.
"""
import json
from pathlib import Path

from evidence import HRANICE_UPOMINKY, MESICE, SOUBOR_STAVU, Evidence
from fronta_excel import LISTY

# Listy fronty, které patří obědům. Vyloučené (ne obědy) jdou do Payments.
LISTY_K_ROZHODNUTI = ("k_doreseni", "sporne", "mimo_evidenci")
NULA = 0.005


def _kc(x: float) -> float:
    # Peníze na haléře, ať se v JSON neobjeví 0.30000000000000004.
    return round(float(x or 0), 2)


def _radky_fronty(cesta: Path) -> tuple[list, dict]:
    """Všechny řádky fronty měsíce a klíče dořešení řádků s účtem."""
    from openpyxl import load_workbook
    import dores
    wb = load_workbook(cesta, read_only=True, data_only=True)
    radky = []
    # Všechny listy v pořadí sešitu a se stejným výběrem řádků jako dořešení:
    # klíč položky (dores.klice_polozek) čísluje shodné platby podle pořadí.
    for nazev, atribut, _ in LISTY:
        if nazev not in wb.sheetnames:
            continue
        for r in wb[nazev].iter_rows(min_row=3, values_only=True):
            if not r or len(r) < 11 or not any(r[:8]):
                continue
            radky.append({"list": nazev, "atribut": atribut, "datum": str(r[0] or "").strip(),
                          "castka": float(r[1] or 0), "platce": str(r[2] or "").strip(),
                          "zprava": str(r[3] or "").strip(), "vs": str(r[4] or "").strip(),
                          "ucet": str(r[5] or "").strip(), "duvod": str(r[6] or "").strip(),
                          "navrhy": [str(x).strip() for x in r[7:10] if x and str(x).strip()],
                          "rozhodnuti": str(r[10] or "").strip(),
                          # Stejný výběr řádků jako fronta_excel.nacti_rozhodnuti
                          # (účet bez strip), jinak by se klíče rozjely.
                          "ma_ucet": bool(r[5])})
    wb.close()
    # Klíč jen řádkům s účtem, stejně jako dořešení (nacti_rozhodnuti bere jen ty).
    s_uctem = [p for p in radky if p["ma_ucet"]]
    klice = {id(p): k for p, k in zip(s_uctem, dores.klice_polozek(s_uctem))}
    return radky, klice


def _otevrene_z_fronty(cesta: Path, hotovo: dict, fronta=None) -> list:
    """Položky fronty měsíce, o kterých ještě nikdo nerozhodl."""
    import dores
    radky, klice = fronta or _radky_fronty(cesta)
    otevrene = []
    for p in radky:
        if p["atribut"] not in LISTY_K_ROZHODNUTI:
            continue
        # Vyplněné jméno ještě nic neznamená: dokud dořešení platbu nepřipsalo
        # (dopsano.json), peníze u žáka nejsou a platba pořád čeká.
        if p["ma_ucet"] and dores.vyrizeno(klice[id(p)], p["ucet"], hotovo):
            continue
        polozka = {k: v for k, v in p.items() if k not in ("rozhodnuti", "ma_ucet")}
        # Jméno vyplněné v Excelu, které dořešení ještě nezpracovalo: připíše
        # se při příštím uložení na stránce, proto ho stránka musí ukázat.
        polozka["v_excelu"] = p["rozhodnuti"]
        # Klíč pro zatřídění na stránce (src/zatrideni.py). Platba bez účtu ho
        # nemá: dořešení ji neumí připsat, stránka ji jen ukáže.
        polozka["klic"] = klice.get(id(p))
        polozka["otisk"] = "|".join((p["platce"], p["zprava"], p["vs"]))
        otevrene.append(polozka)
    return otevrene


def _upominky(data: Path, mesic: str, ev: Evidence) -> dict:
    """Koncepty upomínek posledního měsíce a jestli sedí se stavem roku."""
    from openpyxl import load_workbook
    from eml import nazev_eml
    cesta = data / "vystupy" / mesic / f"koncepty-{mesic}.xlsx"
    if not cesta.exists():
        return {"seznam": [], "chybi": True, "nesedi": False}
    seznam = []
    try:
        wb = load_workbook(cesta, read_only=True, data_only=True)
        try:
            # Sloupce jako maily.uloz_koncepty: žák, třída, komu, předmět, částka, příloha, problém.
            for r in wb.active.iter_rows(min_row=2, values_only=True):
                r = tuple(r or ()) + (None,) * 7
                if not r[0]:
                    continue
                priloha = str(r[5] or "").strip()
                seznam.append({
                    "klic": str(r[0]).strip(), "trida": str(r[1] or "").strip(),
                    # Předmět a text, jak upomínka odejde (maily.uloz_koncepty).
                    "predmet": str(r[3] or "").strip(), "telo": str(r[7] or "").rstrip(),
                    "komu": [a.strip() for a in str(r[2] or "").split(";") if a.strip()],
                    "castka": _kc(r[4]), "problem": str(r[6] or "").strip(),
                    "eml": f"vystupy/{mesic}/maily/{nazev_eml(priloha)}" if priloha.lower().endswith(".pdf") else None,
                })
        finally:
            wb.close()
    except Exception:
        # Vadný seznam konceptů nesmí shodit celou stránku; upomínky se jen nenabídnou.
        return {"seznam": [], "chybi": False, "nesedi": True}
    # Tytéž žáci se stejnou částkou, jaké by upomínce dal stav roku teď.
    nesedi = sorted((u["klic"], u["castka"]) for u in seznam) != _dluznici(ev) \
        or any(not u["eml"] for u in seznam) \
        or len({u["eml"] for u in seznam}) != len(seznam)
    return {"seznam": seznam, "chybi": False, "nesedi": nesedi}


def _dluznici(ev: Evidence) -> list:
    """(klíč evidence, dluh) žáků, kterým běh dá upomínku (Evidence.dluznici)."""
    klice = {id(z): k for k, z in ev.zaci.items()}
    return sorted((klice[id(z)], _kc(z.dluh)) for z in ev.dluznici(hranice=HRANICE_UPOMINKY))


def _datum(x) -> str:
    """Datum z buňky fronty jako ISO den („2026-09-05 00:00:00“ → „2026-09-05“)."""
    x = str(x or "").strip()
    return x[:10] if len(x) >= 10 and x[4] == "-" and x[7] == "-" else x


def _detail(z, zapsane: list, platby: list) -> dict:
    """Detail žáka: měsíce jako na kartičce (karticka.uloz_karticku) a rozpis plateb.

    Když se součet rozepsaných plateb měsíce nerovná tomu, co evidence za měsíc
    připsala (měsíc zpracovaný starší verzí bez rozpisu, ruční oprava stavu),
    stránka to řekne a rozdíl nedopočítává do žádné platby.
    """
    mesice, nesedi = [], []
    for m in zapsane:
        r = z.mesice.get(m)
        if r is None:
            continue
        mesice.append({"mesic": m, "obedu": r.odebrano, "odebrano": _kc(r.kc),
                       "zaplaceno": _kc(r.hrazeno), "rozdil": _kc(r.rozdil)})
        rozepsano = sum(p["castka"] for p in platby if p["mesic"] == m)
        if abs(rozepsano - r.hrazeno) > NULA:
            nesedi.append({"mesic": m, "zaplaceno": _kc(r.hrazeno), "rozepsano": _kc(rozepsano)})
    poradi = {m: i for i, m in enumerate(MESICE)}
    platby = sorted(platby, key=lambda p: (poradi.get(p["mesic"], 99), p["datum"], -p["castka"]))
    return {"pocatecni": _kc(z.pocatecni_zustatek), "celkem": _kc(z.celkem),
            "mesice": mesice, "platby": platby, "nerozepsano": nesedi, "upominka": None}


def prehled(data: Path) -> dict:
    """Všechno, co stránka Obědy ukazuje, jako slovník pro JSON."""
    data = Path(data)
    stav = data / "vystupy" / SOUBOR_STAVU
    if not stav.exists():
        return {"zapsane": [], "chybi_stav": True}
    ev = Evidence.z_json(stav.read_text(encoding="utf-8"))
    zapsane = [m for m in MESICE if m in ev.zapsane_mesice]

    mesice = []
    for m in zapsane:
        zaznamy = [z.mesice[m] for z in ev.zaci.values() if m in z.mesice]
        mesice.append({
            "mesic": m,
            "obedu": sum(r.odebrano for r in zaznamy),
            "stravniku": sum(1 for r in zaznamy if r.odebrano),
            "odebrano": _kc(sum(r.kc for r in zaznamy)),
            "prislo": _kc(sum(r.hrazeno for r in zaznamy)),
        })

    posledni = zapsane[-1] if zapsane else None
    doplatky, preplatky = [], []
    # Komu běh dá upomínku, stejným výběrem jako běh (ne znovu z haléřů na stránce).
    s_upominkou = {k for k, _ in _dluznici(ev)}
    for klic, z in ev.zaci.items():
        celkem = z.celkem
        m = z.mesice.get(posledni) if posledni else None
        radek = {"klic": klic, "jmeno": z.jmeno, "trida": z.trida, "celkem": _kc(celkem),
                 "odebrano": _kc(m.kc) if m else 0, "zaplatil": _kc(m.hrazeno) if m else 0}
        if celkem < -NULA:
            radek["upominka"] = klic in s_upominkou
            doplatky.append(radek)
        elif celkem > NULA or any(r.odebrano for r in z.mesice.values()):
            # Zaplaceno přesně (na nule) patří k přeplatkům, s nulou (Jiří 11. 12.).
            preplatky.append(radek)
    doplatky.sort(key=lambda r: (r["celkem"], r["jmeno"]))
    preplatky.sort(key=lambda r: (-r["celkem"], r["jmeno"]))

    k_rozhodnuti = []
    # Rozpis plateb po žácích: klíč evidence -> [platba]. Z běhu (platby-<měsíc>.json)
    # a z dořešení (řádek fronty, který dopsano.json připsal žákovi).
    rozpis = {}
    for m in zapsane:
        slozka = data / "vystupy" / m
        soubor_plateb = slozka / f"platby-{m}.json"
        if soubor_plateb.exists():
            for x in json.loads(soubor_plateb.read_text(encoding="utf-8")):
                rozpis.setdefault(x["zak"], []).append({
                    "mesic": m, "datum": x.get("datum", ""), "castka": _kc(x["castka"]),
                    "vs": x.get("vs", ""), "zprava": x.get("zprava", ""), "zdroj": "vypis"})
        cesta = slozka / f"fronta-{m}.xlsx"
        if not cesta.exists():
            continue
        zaznam = slozka / "dopsano.json"
        hotovo = json.loads(zaznam.read_text(encoding="utf-8")) if zaznam.exists() else {}
        fronta = _radky_fronty(cesta)
        for p in _otevrene_z_fronty(cesta, hotovo, fronta):
            p["mesic"] = m
            k_rozhodnuti.append(p)
        radky, klice = fronta
        for r in radky:
            z = hotovo.get(klice.get(id(r)))
            if isinstance(z, dict) and z.get("zak"):
                rozpis.setdefault(z["zak"], []).append({
                    "mesic": m, "datum": _datum(r["datum"]), "castka": _kc(z.get("castka", r["castka"])),
                    "vs": r["vs"], "zprava": r["zprava"], "zdroj": "doreseno"})

    upominky = _upominky(data, posledni, ev) if posledni else {"seznam": [], "chybi": True, "nesedi": False}
    # Text upomínek jen do detailu žáka, seznam ke stažení ho nepotřebuje.
    texty = {u["klic"]: (u.pop("predmet"), u.pop("telo")) for u in upominky["seznam"]}
    detail = {r["klic"]: _detail(ev.zaci[r["klic"]], zapsane, rozpis.get(r["klic"], []))
              for r in doplatky + preplatky}
    if not upominky["nesedi"]:
        for u in upominky["seznam"]:
            if u["klic"] in detail:
                predmet, telo = texty[u["klic"]]
                detail[u["klic"]]["upominka"] = {"predmet": predmet, "telo": telo, "komu": u["komu"],
                                                 "problem": u["problem"], "eml": u["eml"]}

    return {
        "zapsane": zapsane,
        "posledni": posledni,
        "na_rade": next((m for m in MESICE if m not in zapsane), None),
        "sazba": ev.sazba,
        "hranice_upominky": HRANICE_UPOMINKY,
        "mesice": mesice,
        "doplatky": doplatky,
        "preplatky": preplatky,
        "detail": detail,
        "k_rozhodnuti": k_rozhodnuti,
        # Výběr žáka v kartě zatřídění: jen žáci evidence, jiné jméno
        # dořešení nepřipíše.
        # Klíč evidence: jmenovci mají třídu v závorce („Jméno (2.A)“).
        "zaci": sorted(([k, z.trida] for k, z in ev.zaci.items()), key=lambda x: x[0]),
        "kontrola": f"vystupy/{posledni}/kontrola-{posledni}.xlsx" if posledni else None,
        "upominky": upominky,
    }


def mesic_vykazu(cesta) -> str | None:
    """Školní měsíc, za který je výkaz jídelny (None, když ho nepoznám)."""
    import jidelna
    from evidence import rozpoznej_mesic
    _, obdobi = jidelna.nacti(Path(cesta))
    return rozpoznej_mesic(obdobi)
