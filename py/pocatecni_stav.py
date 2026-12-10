"""Načtení počátečního stavu z ruční tabulky Fíny.

Stav k 31. 8. 2026 je jediný bod, kde nový systém navazuje na to, co
Fína dělala dosud: vypořádání června a prázdnin. Od září se navazuje
strojově, tenhle import je jednorázový.

Sloupce se hledají **podle názvů hlaviček**, ne podle pozic. Fína mezi
měsíci strukturu mění (v červnovém listu vypadlo pořadové číslo, takže
se všechno posunulo o sloupec doleva) a natvrdo zapsaný index by tiše
četl jiná čísla, aniž by se to projevilo chybou.
"""
from dataclasses import dataclass

from openpyxl import load_workbook

from normalizace import normalizuj

# Hlavičky, které v tabulce hledáme. Pojmenování se mezi listy drobně
# liší (mezera navíc, velikost písmen), proto se porovnává očištěně.
SLOUPCE = {
    "jmeno": ("jméno",),
    "trida": ("třída", "trida"),
    "zustatek": ("zůstatek", "zustatek"),
}


@dataclass(frozen=True)
class Zaznam:
    jmeno: str
    trida: str
    zustatek: float


def _mapa_sloupcu(list_):
    """Najde řádek s hlavičkami a vrátí, kde který sloupec je."""
    for radek in list_.iter_rows(min_row=1, max_row=8):
        hodnoty = [str(b.value).strip().lower() if b.value else "" for b in radek]
        if not any(h.startswith("jméno") for h in hodnoty):
            continue
        mapa = {}
        for kanonicky, varianty in SLOUPCE.items():
            for i, h in enumerate(hodnoty):
                if h in varianty or h.rstrip() in varianty:
                    mapa[kanonicky] = i
                    break
        if len(mapa) == len(SLOUPCE):
            return radek[0].row, mapa
    raise ValueError("V tabulce se nepodařilo najít hlavičky jméno/třída/zůstatek")


def nacti_stav(cesta, list_nazev: str | None = None, jen_zaci=None) -> list:
    """Načte poslední (nebo zadaný) měsíční list.

    `jen_zaci` omezí výsledek na žáky, kteří jsou na škole i letos;
    maturanti se vypořádávají zvlášť přes tabulku Vratky, do nového
    školního roku nepřecházejí.
    """
    wb = load_workbook(cesta, data_only=True)
    nazev = list_nazev or wb.sheetnames[-1]
    sh = wb[nazev]
    prvni_radek, mapa = _mapa_sloupcu(sh)

    # Jména se mezi tabulkou a registrem drobně liší (mezera navíc,
    # jiná diakritika). Registr je zdroj pravdy, takže se jméno rovnou
    # přepíše na jeho tvar; jinak by vznikly dva záznamy pro jednoho
    # žáka a každý by měl vlastní zůstatek.
    kanonicke = {normalizuj(z): z for z in jen_zaci} if jen_zaci is not None else None
    zaznamy = []
    for radek in sh.iter_rows(min_row=prvni_radek + 1, values_only=True):
        def bunka(klic):
            i = mapa[klic]
            return radek[i] if i < len(radek) else None

        jmeno = str(bunka("jmeno") or "").strip()
        if not jmeno:
            continue
        if kanonicke is not None:
            if normalizuj(jmeno) not in kanonicke:
                continue
            jmeno = kanonicke[normalizuj(jmeno)]
        zustatek = bunka("zustatek")
        zaznamy.append(Zaznam(
            jmeno=jmeno,
            trida=str(bunka("trida") or "").strip(),
            zustatek=float(zustatek) if isinstance(zustatek, (int, float)) else 0.0,
        ))
    wb.close()
    return zaznamy


def do_evidence(zaznamy, evidence, tridy: dict | None = None) -> None:
    """Vloží počáteční zůstatky do evidence jako výchozí bod.

    `tridy` je mapa jméno -> aktuální třída. Tabulka nese **loňské**
    třídy (stav k 31. 8. je z minulého školního roku), zatímco kartička
    má ukazovat tu letošní. Bez přepsání by se navíc žák nespároval
    s registrem a přidal by se do evidence podruhé.
    """
    from evidence import StavZaka

    for z in zaznamy:
        evidence.pridej_zaka(StavZaka(
            jmeno=z.jmeno,
            trida=(tridy or {}).get(z.jmeno, z.trida),
            pocatecni_zustatek=z.zustatek,
        ))


def zaloz_skolni_rok(cesta_stav, registr, list_nazev=None):
    """Sestaví evidenci pro nový školní rok.

    Pokračující žáci si nesou zůstatek, nováčci začínají na nule,
    všichni mají aktuální třídu. Vrací (evidence, počet přenesených).
    """
    from evidence import Evidence, StavZaka

    tridy = {z.jmeno: z.trida for z in registr.zaci}
    prenest = nacti_stav(cesta_stav, list_nazev=list_nazev,
                         jen_zaci=list(tridy))
    evidence = Evidence()
    do_evidence(prenest, evidence, tridy=tridy)

    prenesena = {(z.jmeno, tridy.get(z.jmeno, z.trida)) for z in prenest}
    for z in registr.zaci:
        if (z.jmeno, z.trida) not in prenesena:
            evidence.pridej_zaka(StavZaka(jmeno=z.jmeno, trida=z.trida))
    return evidence, len(prenest)
