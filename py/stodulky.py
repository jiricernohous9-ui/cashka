"""Učebnice Stodůlek: ceník po třídách a jazycích z Verčiny tabulky.

Verča (studijní oddělení Stodůlky) z faktury dodavatelů udělá sešit
„Platby za učebnice … přehled k proplacení“: list na třídu, na něm dva
bloky vedle sebe, NĚMČINÁŘI a ŠPANĚLŠTINÁŘI, každý s položkami a cenou.
Pod položkami je řádek „cena celkem“ a u tříd s čipem do jídelny ještě
„cena bez čipu do jídelny“. Ve třídě platí všichni stejně, liší se jen
jazyk a čip (otázka 17 v docs/payments.md).

Payments z toho potřebuje jen platné částky na žáka pro každou třídu.
Dokud export z Bakalářů nenese jazykovou skupinu a čip, platí každá
z částek třídy jako zaplaceno celé (stejně jako „537 nebo 338“ na
Klamovce). Největší částka je předpis, ať tabulka ukáže, kdo dluží.
`bunka_trid` vrátí zápis do sloupce Třídy v `akce.xlsx`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from openpyxl import load_workbook

from math import isfinite

from akce import castka_textem, castka_z_bunky, normalizuj_tridu
from normalizace import normalizuj
from prostredi import Chyba

JAZYKY = (("NJ", "nemcin", "němčináři"), ("ŠJ", "spanel", "španělštináři"))
TRIDA = re.compile(r"\d\s*\.\s*[A-Za-z]")


@dataclass
class CenaTridy:
    trida: str
    castky: dict = field(default_factory=dict)   # jazyk -> (celkem, bez čipu nebo None)

    @property
    def platne(self) -> tuple:
        """Všechny platné částky třídy, od největší, bez opakování."""
        vse = {c for dvojice in self.castky.values() for c in dvojice if c}
        return tuple(sorted(vse, reverse=True))


@dataclass
class Cenik:
    tridy: dict = field(default_factory=dict)    # třída -> CenaTridy
    varovani: list = field(default_factory=list)


def _cislo(hodnota):
    """Číslo i text „4 000 Kč“. None u prázdné buňky a nečísla."""
    if isinstance(hodnota, bool):
        return None
    c = castka_z_bunky(hodnota)
    if c is None or not isfinite(c):
        return None
    return int(c) if float(c).is_integer() else round(c, 2)


def _trida_listu(nazev: str) -> str:
    m = TRIDA.search(nazev or "")
    if not m:
        raise Chyba(f"Ceník Stodůlek: list {nazev!r} nemá v názvu třídu (např. 1.A).")
    return normalizuj_tridu(m.group(0))


def _blok(radky, sloupec, trida, jmeno, varovani):
    """(celkem, bez čipu) jednoho jazyka; položky nad „cena celkem“ jsou součet."""
    celkem = bez_cipu = None
    polozky = 0
    for radek in radky[1:]:
        if len(radek) <= sloupec + 1:
            continue
        popis, cena = normalizuj(str(radek[sloupec] or "")), _cislo(radek[sloupec + 1])
        if popis.startswith("cena") and "bez cipu" in popis:
            bez_cipu = cena
            if not cena or cena <= 0:
                raise Chyba(f"Ceník Stodůlek, list {trida}, {jmeno}: řádek „cena bez "
                            f"čipu“ nemá kladnou částku (číslo, ne vzorec bez výsledku).")
        elif popis.startswith("cena celkem"):
            if celkem is not None:
                raise Chyba(f"Ceník Stodůlek, list {trida}, {jmeno}: „cena celkem“ "
                            f"je tam dvakrát.")
            celkem = cena
        elif popis and cena is not None and celkem is None:
            polozky += cena
    if not celkem or celkem <= 0:
        raise Chyba(f"Ceník Stodůlek, list {trida}: u bloku {jmeno} chybí "
                    f"řádek „cena celkem“ s kladnou částkou.")
    if bez_cipu is not None and bez_cipu >= celkem:
        raise Chyba(f"Ceník Stodůlek, list {trida}, {jmeno}: cena bez čipu není "
                    f"menší než cena celkem.")
    if polozky and abs(polozky - celkem) >= 0.01:
        varovani.append(f"Ceník Stodůlek, {trida}, {jmeno}: položky dávají "
                        f"{castka_textem(polozky)} Kč, cena celkem je "
                        f"{castka_textem(celkem)} Kč. Platí cena celkem.")
    return celkem, bez_cipu


def nacti_cenik(cesta) -> Cenik:
    cenik = Cenik()
    wb = load_workbook(cesta, read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            radky = [tuple(r) for r in ws.iter_rows(values_only=True)]
            if not radky or not any(c is not None for r in radky for c in r):
                continue
            trida = _trida_listu(ws.title)
            hlavicka = [normalizuj(str(c or "")) for c in radky[0]]
            cena = CenaTridy(trida=trida)
            for kod, klic, jmeno in JAZYKY:
                sloupce = [i for i, h in enumerate(hlavicka) if h.startswith(klic)]
                if len(sloupce) > 1:
                    raise Chyba(f"Ceník Stodůlek, list {ws.title}: nadpis {jmeno.upper()} "
                                f"je v prvním řádku dvakrát.")
                if sloupce:
                    cena.castky[kod] = _blok(radky, sloupce[0], trida, jmeno, cenik.varovani)
            nadpisy = [h for h in hlavicka if h and h != "cena"]
            if len(nadpisy) != len(cena.castky):
                raise Chyba(f"Ceník Stodůlek, list {ws.title}: v prvním řádku je nadpis, "
                            f"kterému nerozumím ({', '.join(nadpisy)}). Čekám NĚMČINÁŘI "
                            f"a ŠPANĚLŠTINÁŘI.")
            if not cena.castky:
                raise Chyba(f"Ceník Stodůlek, list {ws.title}: v prvním řádku chybí "
                            f"nadpis NĚMČINÁŘI nebo ŠPANĚLŠTINÁŘI.")
            if trida in cenik.tridy:
                raise Chyba(f"Ceník Stodůlek: třída {trida} je na dvou listech.")
            cenik.tridy[trida] = cena
    finally:
        wb.close()
    if not cenik.tridy:
        raise Chyba("Ceník Stodůlek: sešit nemá žádný list s třídou.")
    return cenik


def bunka_trid(cenik: Cenik) -> str:
    """Zápis do sloupce Třídy v akce.xlsx: „1.A=4130 nebo 4030, 2.A=2000 nebo 1400“.

    Haléře s tečkou, čárka v buňce odděluje třídy.
    """
    return ", ".join(
        f"{t}=" + " nebo ".join(castka_textem(c).replace(" ", "").replace(",", ".")
                                for c in cena.platne)
        for t, cena in cenik.tridy.items())
