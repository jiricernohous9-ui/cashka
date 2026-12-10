"""Kontrolní přehled: všichni žáci v jedné tabulce.

Kartičky v PDF jsou doklad pro rodiče, ale kontrolovat čtyřicet PDF
nejde. Tenhle přehled je proti tomu jeden list, kde je vidět celý
měsíc najednou: dá se seřadit, přefiltrovat, sečíst a hlavně porovnat
s tabulkou, kterou Fína vede roky.

Sloupce jsou schválně stejné jako v její tabulce, aby šla čísla
porovnávat vedle sebe bez přepočítávání.
"""
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from evidence import HRANICE_UPOMINKY, MESICE

CERVENA = PatternFill("solid", fgColor="FFC7CE")
ZELENA = PatternFill("solid", fgColor="C6EFCE")
SEDA = PatternFill("solid", fgColor="D9D9D9")
ZLUTA = PatternFill("solid", fgColor="FFF2CC")


def stav_pred_mesicem(zak, mesic: str) -> float:
    """Zůstatek na začátku měsíce: stav k 31. 8. a všechny dřívější měsíce.

    Dřív tu byl stav k 31. 8., takže od října řádek nesečetl (Jiří 30. 11.
    hledal, proč začátek + rozdíl nedává zůstatek). Teď platí
    stav na začátku + rozdíl měsíce = zůstatek celkem.
    """
    drive = MESICE[:MESICE.index(mesic)] if mesic in MESICE else []
    return zak.pocatecni_zustatek + sum(
        m.rozdil for k, m in zak.mesice.items() if k in drive)


def uloz_prehled(evidence, cesta, mesic: str, hranice_upominky: float = HRANICE_UPOMINKY) -> None:
    wb = Workbook()
    sh = wb.active
    sh.title = f"Kontrola {mesic}"

    hlavicky = ["třída", "jméno", "stav na začátku měsíce", f"hrazeno {mesic}",
                f"odebráno ks {mesic}", f"odebráno Kč {mesic}",
                f"rozdíl {mesic}", "zůstatek celkem", "stav"]
    for j, h in enumerate(hlavicky, start=1):
        b = sh.cell(row=1, column=j, value=h)
        b.font = Font(bold=True)
        b.fill = SEDA
        b.alignment = Alignment(wrap_text=True, vertical="center")

    radek = 2
    for zak in sorted(evidence.zaci.values(), key=lambda z: (z.trida, z.jmeno)):
        m = zak.mesice.get(mesic)
        stav = ("dluh" if zak.celkem <= -hranice_upominky else
                "drobný dluh" if zak.celkem < 0 else
                "přeplatek" if zak.celkem > 0 else "na nule")
        hodnoty = [zak.trida, zak.jmeno, stav_pred_mesicem(zak, mesic),
                   m.hrazeno if m else 0, m.odebrano if m else 0,
                   m.kc if m else 0, m.rozdil if m else 0, zak.celkem, stav]
        for j, v in enumerate(hodnoty, start=1):
            b = sh.cell(row=radek, column=j, value=v)
            if j >= 3 and j <= 8:
                b.number_format = "#,##0"
        if zak.celkem <= -hranice_upominky:
            sh.cell(row=radek, column=8).fill = CERVENA
            sh.cell(row=radek, column=9).fill = CERVENA
        elif zak.celkem > 0:
            sh.cell(row=radek, column=8).fill = ZELENA
        radek += 1

    # Součtový řádek, aby šlo porovnat s tabulkou Fíny na jeden pohled.
    sh.cell(row=radek + 1, column=2, value="CELKEM").font = Font(bold=True)
    for j, klic in ((3, "pocatecni"), (4, "hrazeno"), (5, "ks"), (6, "kc"),
                    (7, "rozdil"), (8, "celkem")):
        sloupec = get_column_letter(j)
        b = sh.cell(row=radek + 1, column=j,
                    value=f"=SUM({sloupec}2:{sloupec}{radek - 1})")
        b.font = Font(bold=True)
        b.fill = ZLUTA
        b.number_format = "#,##0"

    for j, sirka in enumerate([8, 28, 14, 14, 14, 14, 12, 16, 14], start=1):
        sh.column_dimensions[get_column_letter(j)].width = sirka
    sh.freeze_panes = "C2"
    sh.auto_filter.ref = f"A1:I{radek - 1}"
    wb.save(cesta)
