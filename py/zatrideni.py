"""Zatřídění plateb z karty na stránce Obědy (nová Cashka).

Stránka nerozhoduje po svém: rozhodnutí zapíše do fronty měsíce
(`fronta-<měsíc>.xlsx`, sloupec KDO TO JE a poznámka) přesně tam, kam
by ho napsala obsluha v Excelu, a pak pustí dořešení (`dores.main`).
Peníze se tak připisují jedinou cestou, se stejnou pojistkou proti
dvojímu započtení (`dopsano.json`), stejným učením paměti účtů a se
stejnými upomínkami a kartičkami jako dosud.

Novinka je jen „není za obědy“ u položky z listu K dořešení, Sporné nebo
Žák tu už není. V Excelu na to místo nebylo (prázdno znamená „ještě
nevím“). Zapíše se do `dopsano.json` jako vyřízené bez žáka, takže
dořešení platbu dál přeskočí a stránka ji neukazuje. Paměť účtů se
nemění: rodič může z téhož účtu platit i obědy (viz úvod `dores.py`).
Poznámka se zapíše i do fronty, ať je to vidět i v Excelu.

Rozhodnutí přichází jako seznam slovníků:
    {"mesic": "září", "klic": "<klíč z dores.klice_polozek>",
     "otisk": "<plátce|zpráva|VS, viz otisk_radku>",
     "zak": "Příjmení Jméno" nebo None, "neni_obed": bool, "poznamka": ""}
"""
import json
from pathlib import Path

import dores
import fronta_excel
from evidence import MESICE, SOUBOR_STAVU, Evidence
from prostredi import Chyba

POZNAMKA_NENI_OBED = "není za obědy (Cashka)"


def otisk_radku(platce, zprava, vs) -> str:
    """Čím se liší platby se stejným klíčem (list, účet, datum, částka).

    Klíč je čísluje podle pořadí. Kdyby někdo frontu v Excelu mezitím
    přeřadil, ukazoval by klíč na jinou platbu; otisk to pozná.
    """
    return "|".join(str(x or "").strip() for x in (platce, zprava, vs))


def _radky_s_klici(sesit: Path):
    """[(název listu, číslo řádku, položka, klíč)] ve stejném pořadí a se
    stejnými klíči jako dořešení (`fronta_excel.nacti_rozhodnuti`)."""
    from openpyxl import load_workbook
    wb = load_workbook(sesit, read_only=True, data_only=True)
    radky = []
    for nazev, atribut, _ in fronta_excel.LISTY:
        if nazev not in wb.sheetnames:
            continue
        for i, r in enumerate(wb[nazev].iter_rows(min_row=3, values_only=True), start=3):
            if not r or len(r) < 11 or not r[5]:
                continue
            radky.append((nazev, i, {
                "list": nazev, "atribut": atribut, "ucet": str(r[5]).strip(),
                "castka": float(r[1] or 0), "datum": str(r[0] or "").strip(),
                "otisk": otisk_radku(r[2], r[3], r[4])}))
    wb.close()
    klice = dores.klice_polozek([p for _, _, p in radky])
    return [(n, i, p, k) for (n, i, p), k in zip(radky, klice)]


def zapis_do_fronty(sesit: Path, dopsano: Path, rozhodnuti: list, zaci: set) -> dict:
    """Zapíše rozhodnutí jednoho měsíce. Vrací počty {"zak": n, "neni_obed": n}.

    Celé, nebo nic: když jedno rozhodnutí nesedí (platba už ve frontě není,
    už je vyřízená, žák mimo evidenci), nezapíše se žádné.
    """
    from openpyxl import load_workbook
    sesit, dopsano = Path(sesit), Path(dopsano)
    hotovo = json.loads(dopsano.read_text(encoding="utf-8")) if dopsano.exists() else {}
    podle_klice = {k: (n, i, p) for n, i, p, k in _radky_s_klici(sesit)}

    zapsat, neni_obed, videno = [], [], set()
    for r in rozhodnuti:
        klic = r.get("klic") or ""
        if klic in videno:
            raise Chyba("Jedna platba je v rozhodnutích dvakrát. Nic jsem nezapsal.")
        videno.add(klic)
        if klic not in podle_klice:
            raise Chyba("Jedna z plateb už ve frontě není (někdo ji mezitím změnil). "
                        "Nic jsem nezapsal, načti stránku znovu.")
        nazev, i, p = podle_klice[klic]
        if "otisk" in r and r["otisk"] != p["otisk"]:
            raise Chyba("Fronta v Excelu se mezitím změnila (platby jsou jinak seřazené). "
                        "Nic jsem nezapsal, načti stránku znovu.")
        if dores.vyrizeno(klic, p["ucet"], hotovo):
            raise Chyba(f"Platba {p['castka']:.0f} Kč z {p['datum']} už je rozhodnutá. "
                        f"Nic jsem nezapsal, načti stránku znovu.")
        zak = (r.get("zak") or "").strip()
        poznamka = (r.get("poznamka") or "").strip()
        if zak and r.get("neni_obed"):
            raise Chyba("Platba nemůže být zároveň za oběd žáka a ne za obědy.")
        if zak:
            if zak not in zaci:
                raise Chyba(f"Žák {zak} není v evidenci obědů. Nic jsem nezapsal.")
            zapsat.append((nazev, i, zak, poznamka))
        elif r.get("neni_obed"):
            if p["atribut"] == "vyloucene":
                raise Chyba("Vyloučená platba už za obědy není.")
            neni_obed.append((nazev, i, klic, poznamka))
        else:
            raise Chyba("U platby chybí rozhodnutí. Nic jsem nezapsal.")

    wb = load_workbook(sesit)
    for nazev, i, zak, poznamka in zapsat:
        wb[nazev].cell(row=i, column=11, value=zak)
        if poznamka:
            wb[nazev].cell(row=i, column=12, value=poznamka)
    for nazev, i, _, poznamka in neni_obed:
        # Jméno, které tam kdo dřív napsal a dořešení ho ještě nezpracovalo,
        # pryč: jinak by ho příští dořešení připsalo navzdory „není za obědy“.
        wb[nazev].cell(row=i, column=11).value = None   # cell(value=None) nic nezmění
        wb[nazev].cell(row=i, column=12, value="; ".join(
            x for x in (POZNAMKA_NENI_OBED, poznamka) if x))
    wb.save(sesit)
    wb.close()

    if neni_obed:
        for _, _, klic, poznamka in neni_obed:
            hotovo[klic] = {"zak": None, "castka": 0.0, "neni_obed": True,
                            "poznamka": poznamka}
        dopsano.write_text(json.dumps(hotovo, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    return {"zak": len(zapsat), "neni_obed": len(neni_obed)}


def _pripsane(dopsano: Path) -> dict:
    """Klíče plateb, které dořešení připsalo žákovi, a jejich částky."""
    if not dopsano.exists():
        return {}
    hotovo = json.loads(dopsano.read_text(encoding="utf-8"))
    return {k: float(v.get("castka") or 0) for k, v in hotovo.items()
            if isinstance(v, dict) and v.get("zak")}


def zatrid(data, rozhodnuti: list, dores_main=None) -> dict:
    """Zapíše rozhodnutí ze stránky a u měsíců s připsáním pustí dořešení.

    Vrací {"zak", "neni_obed", "mesice", "pripsano", "pripsano_kc"}: kolik
    rozhodnutí přišlo ze stránky a kolik plateb dořešení skutečně připsalo
    (víc, když ve frontě bylo jméno vyplněné dřív v Excelu).
    Když se připisovalo do dřívějšího měsíce, vyrobí znovu i upomínky posledního.
    `dores_main` jen pro testy.
    """
    data = Path(data)
    if dores_main is None:
        # dores pracuje se složkou dat z doby importu (GMVV_DATA).
        if data.resolve() != dores.DATA.resolve():
            raise Chyba(f"Zatřídění nad {data}, dořešení ale nad {dores.DATA}.")
        dores_main = dores.main
    stav = data / "vystupy" / SOUBOR_STAVU
    if not stav.exists():
        raise Chyba("Chybí stav roku, nejdřív se musí zpracovat měsíc.")
    ev = Evidence.z_json(stav.read_text(encoding="utf-8"))
    po_mesicich = {}
    for r in rozhodnuti:
        m = r.get("mesic")
        if m not in MESICE or m not in ev.zapsane_mesice:
            raise Chyba(f"Měsíc {m} není zapsaný. Nic jsem nezapsal.")
        po_mesicich.setdefault(m, []).append(r)

    # Celé, nebo nic: běh jde ve virtuálním disku stránky a při jakékoli
    # chybě (i v pozdějším měsíci nebo v dořešení) stránka do složky
    # nezapíše nic (viz _beh ve web/jadro.js). Nativně (testy) platí
    # „celé, nebo nic“ jen v rámci jednoho měsíce.
    soucet = {"zak": 0, "neni_obed": 0, "mesice": [], "pripsano": 0, "pripsano_kc": 0.0}
    doreseno = []
    for m in MESICE:
        if m not in po_mesicich:
            continue
        cil = data / "vystupy" / m
        sesit = cil / f"fronta-{m}.xlsx"
        if not sesit.exists():
            raise Chyba(f"Chybí fronta za {m}. Nic jsem nezapsal.")
        pocty = zapis_do_fronty(sesit, cil / "dopsano.json", po_mesicich[m], set(ev.zaci))
        soucet["zak"] += pocty["zak"]
        soucet["neni_obed"] += pocty["neni_obed"]
        soucet["mesice"].append(m)
        if pocty["zak"]:
            pred = _pripsane(cil / "dopsano.json")
            # Prázdné Vyloučené stránka nepotvrzuje (ten list neukazuje).
            dores_main(m, potvrdit_vyloucene=False)
            po = _pripsane(cil / "dopsano.json")
            nove = [k for k in po if k not in pred]
            soucet["pripsano"] += len(nove)
            soucet["pripsano_kc"] += sum(po[k] for k in nove)
            doreseno.append(m)
    # Připsání do dřívějšího měsíce mění i zůstatky, ze kterých vznikly upomínky
    # posledního měsíce. Ty se proto vyrobí znovu (jako „Vyrobit maily znovu“),
    # jinak by Bára rozeslala upomínku za dluh, který je už zaplacený.
    if doreseno:
        posledni = [m for m in MESICE if m in ev.zapsane_mesice][-1]
        if posledni not in doreseno:
            pred = _pripsane(data / "vystupy" / posledni / "dopsano.json")
            dores_main(posledni, znovu=True, potvrdit_vyloucene=False)
            po = _pripsane(data / "vystupy" / posledni / "dopsano.json")
            # Jména vyplněná v Excelu v posledním měsíci se tím taky připíšou.
            nove = [k for k in po if k not in pred]
            soucet["pripsano"] += len(nove)
            soucet["pripsano_kc"] += sum(po[k] for k in nove)
    soucet["pripsano_kc"] = round(soucet["pripsano_kc"], 2)
    return soucet
