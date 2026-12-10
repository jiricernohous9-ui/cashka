"""Ruční zápis plateb v hotovosti.

Některé platby nosí rodiče v hotovosti. Zapisují se do sešitu
`vstupy/hotovost.xlsx`, jeden řádek na platbu, a započtou se stejně jako
převod. Kdo je zapsal, je vidět v tabulce akce ve sloupci způsob.

Řádek, kterému program nerozumí (akce nebo žák nesedí), se nezahodí:
objeví se ve frontě nezařazených, ať se opraví tady v sešitu.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from akce import castka_z_bunky, datum_z_bunky
from normalizace import normalizuj
from prostredi import Chyba

LIST = "Hotovost"
SLOUPCE = ["Datum", "Akce", "Žák", "Třída", "Částka", "Přijal(a)", "Poznámka"]


@dataclass(frozen=True)
class PlatbaHotove:
    """Tvarem stejná jako bankovní platba, ať ji zbytek programu zpracuje stejně."""
    radek: int
    datum: object
    akce: str
    zak: str
    trida: str
    castka: float
    prijal: str = ""
    poznamka: str = ""

    # Pole bankovní platby, která hotovost nemá.
    jmeno_platce: str = ""
    protiucet: str = ""
    vs: str = ""
    ss: str = ""
    ks: str = ""

    @property
    def zprava(self) -> str:
        return f"hotovost: {self.akce}, {self.zak} {self.trida}".strip()

    @property
    def je_prichozi(self) -> bool:
        return self.castka > 0

    @property
    def ucet_klic(self) -> str:
        return ""

    @property
    def id(self) -> str:
        otisk = hashlib.sha1(
            f"{self.datum}|{self.akce}|{self.zak}|{self.castka:.2f}".encode()
        ).hexdigest()[:10]
        return f"hotovost-{self.radek}-{otisk}"


def nacti(cesta) -> list:
    from openpyxl import load_workbook

    if not cesta.exists():
        return []
    try:
        wb = load_workbook(cesta, data_only=True)
    except PermissionError:
        raise Chyba(f"Sešit {cesta.name} je otevřený jinde, zavři ho a spusť znovu.") from None
    list_ = wb[LIST] if LIST in wb.sheetnames else wb[wb.sheetnames[0]]
    mapa, hlavicka = None, 0
    for radek in list_.iter_rows(min_row=1, max_row=5):
        nadpisy = {normalizuj(str(b.value)): b.column - 1 for b in radek if b.value}
        if "akce" in nadpisy and "castka" in nadpisy:
            mapa, hlavicka = nadpisy, radek[0].row
            break
    if mapa is None:
        wb.close()
        raise Chyba(f"V {cesta.name} chybí nadpisy sloupců (Datum, Akce, Žák, Částka).")

    def b(radek, nazev):
        i = mapa.get(normalizuj(nazev))
        return radek[i] if i is not None and i < len(radek) else None

    platby = []
    for cislo, radek in enumerate(list_.iter_rows(min_row=hlavicka + 1, values_only=True),
                                  start=hlavicka + 1):
        akce, zak = str(b(radek, "Akce") or "").strip(), str(b(radek, "Žák") or "").strip()
        castka = castka_z_bunky(b(radek, "Částka"))
        if not akce and not zak and castka is None:
            continue
        try:
            datum = datum_z_bunky(b(radek, "Datum"))
        except ValueError as e:
            raise Chyba(f"{cesta.name}, řádek {cislo}: {e}") from None
        platby.append(PlatbaHotove(
            radek=cislo, datum=datum, akce=akce, zak=zak,
            trida=str(b(radek, "Třída") or "").strip(), castka=castka or 0.0,
            prijal=str(b(radek, "Přijal(a)") or "").strip(),
            poznamka=str(b(radek, "Poznámka") or "").strip(),
        ))
    wb.close()
    return platby


def vytvor_vzor(cesta, radky=()) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    sh = wb.active
    sh.title = LIST
    sh.cell(row=1, column=1, value=(
        "Platby v hotovosti. Jeden řádek = jedna platba. Akci piš stejně jako "
        "v akce.xlsx, žáka stejně jako na seznamu.")).font = Font(italic=True, size=10)
    for j, h in enumerate(SLOUPCE, start=1):
        c = sh.cell(row=2, column=j, value=h)
        c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="D9D9D9")
    for i, r in enumerate(radky, start=3):
        for j, v in enumerate(r, start=1):
            c = sh.cell(row=i, column=j, value=v)
            if j == 1:
                c.number_format = "d. m. yyyy"
    for j, s in enumerate([12, 30, 28, 8, 12, 18, 30], start=1):
        sh.column_dimensions[chr(64 + j)].width = s
    sh.freeze_panes = "A3"
    wb.save(cesta)
