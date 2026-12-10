"""Nedoručitelné adresy rodičů.

Rozhodnuto 27. 10. 2026 (Jiří) po třech nedoručenkách z mailu rodičům
z 21. 10. (všechny 550 5.1.1, adresa neexistuje). Obsluha zapíše adresu
z nedoručenky do `vstupy/nedorucene.xlsx`, jeden řádek na adresu. Program
ji při načtení exportu z Bakalářů vynechá, takže nejde do žádného konceptu
(upomínky, mail rodičům, stav účtu). Druhá adresa rodiny se použije dál.

Evidence je podle adresy, ne podle žáka: když se adresa v Bakalářích
opraví, nová ve výčtu není a použije se sama. Adresy se porovnávají bez
ohledu na velikost písmen a mezery.

Na konci běhu program řekne, které adresy opravit v Bakalářích, které
rodiny nemají žádnou platnou adresu a které zápisy už nejsou potřeba.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from normalizace import normalizuj
from prostredi import Chyba

SOUBOR = "nedorucene.xlsx"
LIST = "Nedoručené"
SLOUPCE = ["Adresa", "Datum", "Poznámka"]
# Nadpis sloupce s adresou, jak ho obsluha může napsat (bez mezer a pomlček).
NADPISY = {"adresa", "email", "mail"}
# Tvar e-mailu. Co mu nevyhovuje, hlásí vadne-adresy.txt zvlášť.
ADRESA = re.compile(r"[^@\s;,]+@[^@\s;,]+\.[^@\s;,]+")


def klic(adresa) -> str:
    """Adresa pro porovnání: bez mezer a malými písmeny."""
    return "".join(str(adresa or "").split()).lower()


def nacti(cesta) -> dict:
    """Mapa klíč adresy -> adresa, jak ji obsluha zapsala.

    Když sešit chybí, založí se prázdný vzor s návodem v hlavičce.
    """
    from openpyxl import load_workbook

    cesta = Path(cesta)
    if not cesta.exists():
        vytvor_vzor(cesta)
        return {}
    try:
        wb = load_workbook(cesta, read_only=True, data_only=True)
    except PermissionError:
        raise Chyba(f"Sešit {cesta.name} je otevřený jinde, zavři ho a spusť znovu.") from None
    list_ = wb[LIST] if LIST in wb.sheetnames else wb[wb.sheetnames[0]]
    radky = list(list_.iter_rows(min_row=1, values_only=True))
    wb.close()
    sloupec, hlavicka = None, 0
    for i, radek in enumerate(radky[:5], start=1):
        nadpisy = [normalizuj(str(v)).replace("-", "").replace(" ", "") if v else ""
                   for v in radek]
        sloupec = next((j for j, n in enumerate(nadpisy) if n in NADPISY), None)
        if sloupec is not None:
            hlavicka = i
            break
    if sloupec is None:
        if any(v not in (None, "") for r in radky for v in r):
            raise Chyba(f"V {cesta.name} chybí nadpis sloupce Adresa. Doplň ho nad "
                        f"adresy, nebo sešit smaž a program založí nový vzor.")
        return {}
    adresy = {}
    for radek in radky[hlavicka:]:
        hodnota = radek[sloupec] if sloupec < len(radek) else None
        k = klic(hodnota)
        if k:
            adresy.setdefault(k, str(hodnota).strip())
    return adresy


def vytvor_vzor(cesta) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    sh = wb.active
    sh.title = LIST
    sh.cell(row=1, column=1, value=(
        "Adresy z nedoručenek (Outlook vrátí mail, že adresa neexistuje). Jeden "
        "řádek = jedna adresa, opiš ji přesně z nedoručenky. Program ji vynechá "
        "ve všech mailech a na konci běhu ji vypíše k opravě v Bakalářích. "
        "Až bude v Bakalářích opravená, řádek smaž.")).font = Font(italic=True, size=10)
    for j, h in enumerate(SLOUPCE, start=1):
        c = sh.cell(row=2, column=j, value=h)
        c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="D9D9D9")
    for j, s in enumerate([40, 14, 40], start=1):
        sh.column_dimensions[chr(64 + j)].width = s
    sh.freeze_panes = "A3"
    wb.save(cesta)


@dataclass
class Vynechani:
    """Co se při načtení registru vynechalo.

    `zaci` jsou dvojice (žák už bez vynechaných adres, vynechané adresy
    tak, jak jsou v Bakalářích), jen žáci, kterým se něco vynechalo.
    `nepouzite` jsou adresy ze sešitu, které v exportu nejsou, posuzuje
    se za celou školu.
    """
    zaci: list = field(default_factory=list)
    nepouzite: list = field(default_factory=list)
    vsichni: list = field(default_factory=list)   # všichni žáci registru, kvůli rodinám

    def k_oprave(self) -> list:
        """[(adresa, [žáci])] podle abecedy, každá adresa jednou."""
        podle = {}
        for z, adresy in self.zaci:
            for a in adresy:
                deti = podle.setdefault(klic(a), (a, []))[1]
                if z not in deti:
                    deti.append(z)
        return [podle[k] for k in sorted(podle)]

    def bez_adresy(self) -> list:
        """Rodiny (seznamy žáků), kterým nezbyla žádná platná adresa.

        Rodinu spojí společná adresa, platná i vynechaná, jako v mailu
        rodičům. Hlásí se jen rodiny, kterých se vynechání týká.
        """
        dotcene = {id(z) for z, _ in self.zaci}
        rodiny = []      # [(klíče adres, platná adresa?, [žáci])]
        for z in self.vsichni or [z for z, _ in self.zaci]:
            platne = [m for m in _adresy(z) if ADRESA.fullmatch(m)]
            klice = {klic(m) for m in platne} | {klic(a) for a in z.nedorucitelne}
            if not klice:
                continue
            spojene = [r for r in rodiny if r[0] & klice]
            for r in spojene:
                rodiny.remove(r)
            rodiny.append((klice.union(*(r[0] for r in spojene)),
                           bool(platne) or any(r[1] for r in spojene),
                           [x for r in spojene for x in r[2]] + [z]))
        bez = [sorted(r[2], key=lambda z: z.jmeno) for r in rodiny
               if not r[1] and any(id(z) in dotcene for z in r[2])]
        return sorted(bez, key=lambda d: d[0].jmeno)

    def jen(self, zaci) -> "Vynechani":
        """Jen pro zadané žáky (registr.jen_tridy)."""
        klice = {id(z) for z in zaci}
        return Vynechani([(z, a) for z, a in self.zaci if id(z) in klice],
                         list(self.nepouzite), list(zaci))


def _adresy(z) -> list:
    return [m.strip() for _, pole in z.zastupci
            for m in re.split(r"[,;]", pole or "") if m.strip()]


def vycisti(zastupci, nedorucitelne) -> tuple[tuple, list]:
    """(zástupci bez nedoručitelných adres, vynechané adresy).

    Pole může nést víc adres oddělených čárkou nebo středníkem, vynechá
    se jen ta nedoručitelná. Jméno zástupce zůstane, podle něj se páruje.
    """
    if not nedorucitelne:
        return tuple(zastupci), []
    vysledek, vynechane = [], []
    for jm, pole in zastupci:
        casti = [m.strip() for m in re.split(r"[,;]", pole or "") if m.strip()]
        zbyle = [m for m in casti if klic(m) not in nedorucitelne]
        vynechane += [m for m in casti if klic(m) in nedorucitelne]
        vysledek.append((jm, pole if len(zbyle) == len(casti) else ", ".join(zbyle)))
    return tuple(vysledek), vynechane


def _deti(zaci) -> str:
    return "; ".join(f"{z.jmeno}, {z.trida}" for z in zaci)


def radky(v: Vynechani | None, *, hlas_rodiny=True) -> list:
    """Odstavce do vadne-adresy.txt. Prázdný seznam, když není co hlásit."""
    if v is None:
        return []
    vysledek = []
    k_oprave = v.k_oprave()
    if k_oprave:
        vysledek += ["", f"Nedoručitelné adresy z {SOUBOR}, v žádném mailu nejsou. "
                         f"Oprav je v Bakalářích:"]
        vysledek += [f"{a} ({_deti(d)})" for a, d in k_oprave]
    bez = v.bez_adresy() if hlas_rodiny else []
    if bez:
        vysledek += ["", "Rodiny, kterým nezbyla žádná platná adresa (mail jim nepůjde, "
                         "zjisti novou adresu):"]
        vysledek += [", ".join(f"{z.jmeno} ({z.trida})" for z in r) for r in bez]
    if v.nepouzite:
        vysledek += ["", f"Adresy z {SOUBOR}, které už v Bakalářích nejsou "
                         f"(nejspíš opravené, řádek můžeš smazat):"]
        vysledek += list(v.nepouzite)
    return vysledek[1:]


def uloz(v: Vynechani | None, cesta, predtim=(), *, hlas_rodiny=True) -> None:
    """Zapíše vadné adresy (`predtim`) a pod ně nedoručitelné do `cesta`.

    Když není co hlásit, starý soubor z minulého běhu zmizí, ať neplete.
    `hlas_rodiny=False` použije výstup pro část školy, který nedoručení
    už vyhodnotil přes celé rodiny a má vlastní seznam dětí bez mailu.
    """
    dalsi = radky(v, hlas_rodiny=hlas_rodiny)
    obsah = list(predtim) + ([""] if predtim and dalsi else []) + dalsi
    if obsah:
        Path(cesta).write_text("\n".join(obsah), encoding="utf-8")
    elif Path(cesta).exists():
        Path(cesta).unlink()


def vypis(v: Vynechani | None, tisk=print, soubor: str = "vadne-adresy.txt") -> None:
    """Krátké hlášení na konec běhu. Podrobnosti jsou v `soubor`."""
    if v is None:
        return
    k_oprave, bez = v.k_oprave(), v.bez_adresy()
    if k_oprave:
        tisk(f"⚠ Nedoručitelné adresy vynechané v mailech: {len(k_oprave)}. "
             f"Oprav je v Bakalářích, seznam je ve {soubor}.")
    if bez:
        tisk(f"⚠ Rodiny bez jediné platné adresy: {len(bez)}. Mail jim nepůjde, "
             f"seznam je ve {soubor}.")
    if v.nepouzite:
        tisk(f"Adresy z {SOUBOR}, které už v Bakalářích nejsou: {len(v.nepouzite)} "
             f"(seznam je ve {soubor}, řádky můžeš smazat).")
