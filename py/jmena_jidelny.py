"""Jména, která jídelna píše jinak než Bakaláři.

Výkaz od jídelny vede některé žáky s překlepem nebo zkomoleným křestním
jménem. Přesná shoda je mine, jejich obědy skončí v sešitu nesedících
jmen a škola je jídelně zaplatí, ale nikomu je nenaúčtuje.

Program jméno **nehádá**: podobné jméno může patřit jinému dítěti. Do
sešitu jen napíše návrh a obsluha vybere žáka z rozbalovátka. Dořešení
vybrané obědy připíše a spojení si zapamatuje, takže příští měsíc už
běh to jméno z jídelny pozná sám. Stejný princip jako naučené účty.
"""
import difflib
import json
import os
import uuid
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.worksheet.datavalidation import DataValidation

from normalizace import normalizuj

LIST = "Nesedící jména"
SLOUPEC_VYBER = "žák z evidence (vyber)"
PODOBNOST = 0.8


def navrh(jmeno: str, zname) -> str:
    """Nejpodobnější žák z evidence, nebo prázdný text. Jen nápověda."""
    podle_normy = {normalizuj(k): k for k in zname}
    shoda = difflib.get_close_matches(normalizuj(jmeno), list(podle_normy),
                                      n=1, cutoff=PODOBNOST)
    return podle_normy[shoda[0]] if shoda else ""


def vyrob_sesit(radky, zname, cesta, vybery=None, poznamky=None) -> None:
    """Sešit nesedících jmen s výběrem žáka. `radky` jsou (jméno, obědů, Kč).

    `vybery` (jméno z výkazu -> žák) vrátí do sloupce E, co obsluha už
    vybrala, když se sešit vyrábí znovu s novými žáky v rozbalovátku.
    """
    zname = sorted(zname)
    vybery, poznamky = vybery or {}, poznamky or {}
    wb = Workbook()
    sh = wb.active
    sh.title = LIST
    sh.cell(row=1, column=1, value=(
        "Tato jména jsou ve výkazu od jídelny, ale program je v evidenci nenašel. "
        "Když je to náš žák jen jinak napsaný, vyberte ho ve sloupci E, uložte, "
        "zavřete a spusťte Doresit frontu.bat. Návrh ve sloupci D je jen nápověda."
    )).font = Font(italic=True)
    for j, h in enumerate(["jméno z výkazu", "obědů", "Kč", "návrh programu",
                           SLOUPEC_VYBER, "poznámka"], start=1):
        sh.cell(row=2, column=j, value=h).font = Font(bold=True)

    radky = sorted(radky)
    for i, (jmeno, pocet, kc) in enumerate(radky, start=3):
        sh.cell(row=i, column=1, value=jmeno)
        sh.cell(row=i, column=2, value=pocet)
        sh.cell(row=i, column=3, value=kc)
        sh.cell(row=i, column=4, value=navrh(jmeno, zname))
        if vybery.get(jmeno):
            sh.cell(row=i, column=5, value=vybery[jmeno])
        if poznamky.get(jmeno):
            sh.cell(row=i, column=6, value=poznamky[jmeno])

    pomocny = wb.create_sheet("_žáci")
    for i, z in enumerate(zname, start=1):
        pomocny.cell(row=i, column=1, value=z)
    pomocny.sheet_state = "hidden"
    if radky and zname:
        dv = DataValidation(type="list", formula1=f"'_žáci'!$A$1:$A${len(zname)}",
                            allow_blank=True, showErrorMessage=True,
                            errorTitle="Žák není v evidenci",
                            error="Vyberte žáka ze seznamu.")
        sh.add_data_validation(dv)
        dv.add(f"E3:E{len(radky) + 2}")

    for sloupec, sirka in zip("ABCDEF", [34, 8, 10, 34, 34, 30]):
        sh.column_dimensions[sloupec].width = sirka
    sh.freeze_panes = "A3"
    Path(cesta).parent.mkdir(parents=True, exist_ok=True)
    wb.save(cesta)


def nacti_sesit(cesta):
    """(řádky, starý tvar). Starý sešit z dřívějšího běhu výběr nemá."""
    wb = load_workbook(cesta, data_only=True)
    sh = wb[LIST] if LIST in wb.sheetnames else wb.active
    stary = sh.cell(row=2, column=5).value != SLOUPEC_VYBER
    radky = []
    for r in sh.iter_rows(min_row=3, values_only=True):
        if not r or not r[0]:
            continue
        vyber = "" if stary or len(r) < 5 else str(r[4] or "").strip()
        poznamka = "" if stary or len(r) < 6 else str(r[5] or "").strip()
        radky.append({"jmeno": str(r[0]).strip(), "pocet": int(r[1] or 0),
                      "kc": float(r[2] or 0), "vyber": vyber, "poznamka": poznamka})
    wb.close()
    return radky, stary


def chybi_v_nabidce(cesta, zaci) -> bool:
    """Nabízí sloupec E všechny žáky evidence?

    Rozbalovátko ve sloupci E jiné jméno nepustí. Když do evidence
    přibyl žák až po vzniku sešitu (dořešení, sešit uložený z Excelu
    se starou nabídkou), musí se sešit vyrobit znovu.
    """
    wb = load_workbook(cesta, read_only=True)
    try:
        if "_žáci" not in wb.sheetnames:
            return True
        nabidka = {r[0] for r in wb["_žáci"].iter_rows(values_only=True) if r and r[0]}
    finally:
        wb.close()
    return bool(set(zaci) - nabidka)


def prirad(odbery_seznam, evidence, mapa: dict):
    """Odběry z výkazu podle klíče evidence a jména, která nesedí.

    Nejdřív jméno samo (Evidence.najdi_zaka), pak spojení, které
    obsluha dřív potvrdila. Spojení na žáka, kterého evidence nezná,
    se ignoruje.
    """
    sedi, nesedi = {}, []
    for o in odbery_seznam:
        klic = evidence.najdi_zaka(o.jmeno)
        if not klic:
            cil = mapa.get(normalizuj(o.jmeno))
            klic = cil if cil in evidence.zaci else None
        if klic:
            sedi[klic] = sedi.get(klic, 0) + o.pocet
        else:
            nesedi.append(o.jmeno)
    return sedi, nesedi


def dores(evidence, mesic: str, radky, mapa: dict, hotovo: dict):
    """Připíše obědy, u kterých obsluha vybrala žáka. Vrací (připsáno, varování).

    `hotovo` drží, co už se za měsíc připsalo, ať druhé dořešení nic
    nepřičte podruhé. `mapa` se doplní o potvrzená spojení.
    """
    pripsat, varovani = {}, []
    for r in radky:
        vyber = r["vyber"]
        if not vyber:
            continue
        # Hotové se vedou podle přesného jména z výkazu: dvě podoby, které
        # se liší jen háčky, jsou dva řádky a obědy obou se musí připsat.
        klic = r["jmeno"]
        if klic in hotovo:
            if hotovo[klic]["zak"] != vyber:
                varovani.append(f"{r['jmeno']}: obědy už připsané žákovi "
                                f"{hotovo[klic]['zak']}, změna se neprovede. Ozvi se Jiřímu.")
            continue
        if vyber not in evidence.zaci:
            varovani.append(f"{r['jmeno']}: žák {vyber} není v evidenci, "
                            f"vyberte ho ze seznamu.")
            continue
        pripsat[vyber] = pripsat.get(vyber, 0) + r["pocet"]
        hotovo[klic] = {"zak": vyber, "pocet": r["pocet"]}
        mapa[normalizuj(klic)] = vyber
    if pripsat:
        evidence.pripis_obedy(mesic, pripsat)
    return pripsat, varovani


def nacti_mapu(cesta) -> dict:
    try:
        data = json.loads(Path(cesta).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def uloz_mapu(cesta, mapa: dict) -> None:
    cesta = Path(cesta)
    cesta.parent.mkdir(parents=True, exist_ok=True)
    docasny = cesta.with_name(f".{cesta.name}.{uuid.uuid4().hex[:8]}.tmp")
    docasny.write_text(json.dumps(mapa, ensure_ascii=False, indent=2, sort_keys=True),
                       encoding="utf-8")
    os.replace(docasny, cesta)
