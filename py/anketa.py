"""Anketa o měsíčním stavu účtu za obědy (Jiří 16. až 19. 10. 2026).

Rodina dostane v mailu rodičům odkaz do Microsoft Forms (formulář pod
stravovani@gmvv.cz, odpovídat může kdokoli bez přihlášení). Odkaz předvyplní
číslo rodiny, tedy VS jejích dětí, i odpověď Ano, takže rodič jen odešle.
Formulář je anonymní, rodinu pozná program jen podle čísla v odkazu.

Odpovědi se stáhnou z Forms („Zobrazit odpovědi“, „Otevřít v Excelu“) do
`vstupy/anketa` a `nacti` z nich vezme přihlášené VS. Platí poslední
odpověď. Nic se netipuje: číslo, které v Bakalářích není, nebo odpověď,
které program nerozumí, jde k ruční kontrole.

Když někdo číslo v odkazu přepíše, nic neunikne: stav účtu jde na adresy
rodiny z Bakalářů, ne na toho, kdo formulář vyplnil.

Spuštění (kontrola odpovědí):
    .venv/bin/python src/anketa.py
"""
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, urlencode

sys.path.insert(0, str(Path(__file__).parent))

from prostredi import Chyba, jediny_soubor, koren_dat  # noqa: E402

ADRESA = "https://forms.cloud.microsoft/Pages/ResponsePage.aspx"
FORMULAR = "Ctejq_FPa0a7IkCLHFHqGxEAWyhDyqhHgBqXdzjM4ZJUQlhENTdFTUVPOTkyOTU2TTA1QkpZME1ZQS4u"
OTAZKA_CISLO = "rb37254e5fbcf46f89c8396e6061f5474"
OTAZKA_ODPOVED = "r27869df3500c47869277ee171b800115"
ANO = "Ano"
NE = "Ne"   # odkaz na odhlášení v mailu se stavem účtu

# Podle začátku nadpisu sloupce v exportu z Forms.
SLOUPEC_CISLO = ("číslo rodiny", "variabilní symbol")
SLOUPEC_ODPOVED = ("chcete každý měsíc",)


def _cisla(text) -> list:
    return [c for c in re.split(r"[\s,;+]+", str(text or "").strip()) if c]


def odkaz(vs, odpoved: str = ANO) -> str:
    """Předvyplněný odkaz do ankety s VS všech dětí rodiny a odpovědí."""
    cisla = sorted({str(v).strip() for v in vs if str(v).strip()})
    if not cisla:
        raise ValueError("Odkaz do ankety bez variabilního symbolu nejde.")
    return ADRESA + "?" + urlencode({"id": FORMULAR,
                                     OTAZKA_CISLO: ", ".join(cisla),
                                     OTAZKA_ODPOVED: odpoved},
                                    quote_via=quote)  # Forms ukáže „+“ místo mezery


@dataclass
class Vysledek:
    prihlasene: set = field(default_factory=set)   # VS, kterým jde stav účtu
    nezname: list = field(default_factory=list)    # VS, které v Bakalářích nejsou
    nejasne: list = field(default_factory=list)    # odpovědi k ruční kontrole


def _sloupec(hlavicka, zacatky, popis, soubor) -> int:
    for i, h in enumerate(hlavicka):
        if str(h or "").strip().lower().startswith(zacatky):
            return i
    raise Chyba(f"V {soubor.name} chybí sloupec „{popis}“. Je to export odpovědí "
                f"z ankety o stavu účtu?")


def nacti(soubor: Path, zname_vs) -> Vysledek:
    """Přihlášené VS z exportu odpovědí. Platí poslední odpověď podle ID.

    `zname_vs` jsou platné VS (bez sdílených, jen třídy s obědy). Vrací je
    v podobě z Bakalářů, i když v odpovědi chybí vodicí nuly.
    """
    from openpyxl import load_workbook

    wb = load_workbook(soubor, read_only=True, data_only=True)
    try:
        # Export z Forms má v sešitu zapsaný rozsah jen A1, takže by se
        # bez přepočtu četl jen sloupec ID (2. 11. 2026 u Fíny).
        list_ = wb.active
        list_.reset_dimensions()
        radky = list(list_.iter_rows(values_only=True))
    finally:
        wb.close()
    if not radky:
        raise Chyba(f"{soubor.name} je prázdný.")
    hlavicka = radky[0]
    i_cislo = _sloupec(hlavicka, SLOUPEC_CISLO, "Číslo rodiny", soubor)
    i_odpoved = _sloupec(hlavicka, SLOUPEC_ODPOVED, "Chcete každý měsíc…", soubor)
    i_id = next((i for i, h in enumerate(hlavicka)
                 if str(h or "").strip().lower() == "id"), None)

    def bunka(r, i):
        return r[i] if i is not None and i < len(r) and r[i] is not None else ""

    def poradi(dvojice):
        # Řádky s číselným ID podle ID, ostatní za nimi podle řádku.
        n, r = dvojice
        try:
            return (0, int(bunka(r, i_id)), n)
        except (TypeError, ValueError):
            return (1, n, n)

    kanon = {}
    for z in zname_vs:
        z = str(z).strip()
        if z:
            kanon.setdefault(z.lstrip("0") or z, z)
    stav, v = {}, Vysledek()
    data = [(n, r) for n, r in enumerate(radky[1:], start=2) if any(r)]
    for n, r in sorted(data, key=poradi):
        cisla = _cisla(bunka(r, i_cislo))
        odpoved = str(bunka(r, i_odpoved)).strip().lower()
        if not cisla or not all(c.isdigit() for c in cisla) or odpoved not in ("ano", "ne"):
            v.nejasne.append(f"řádek {n}: číslo „{bunka(r, i_cislo)}“, "
                             f"odpověď „{bunka(r, i_odpoved)}“")
            # Nečitelná pozdější odpověď ruší dřívější: rozhodne člověk.
            for c in cisla:
                if c.isdigit():
                    stav.pop(kanon.get(c.lstrip("0") or c), None)
            continue
        for c in cisla:
            vs = kanon.get(c.lstrip("0") or c)
            if vs:
                stav[vs] = odpoved == "ano"
            elif odpoved == "ano":
                v.nezname.append(f"řádek {n}: číslo {c}")
    v.prihlasene = {c for c, ano in stav.items() if ano}
    return v


def main() -> int:
    import registr as registr_mod
    from evidence import Evidence

    data = koren_dat()
    soubor = jediny_soubor(data / "vstupy" / "anketa", ["*.xlsx"],
                           "export odpovědí z ankety o stavu účtu")
    registr = registr_mod.exporty(data / "vstupy" / "registr")
    stav = data / "vystupy" / "stav-2026-27.json"
    if not stav.exists():
        raise Chyba(f"Chybí {stav}, bez evidence obědů nevím, které třídy vedou obědy.")
    evidence = Evidence.z_json(stav.read_text(encoding="utf-8"))
    import novi_zaci as novi_mod
    cely = registr_mod.nacti(registr, novi=data / "vstupy" / novi_mod.SOUBOR)
    sporne = set(cely.potize_vs.duplicitni) if cely.potize_vs else set()
    tridy = {z.trida for z in evidence.zaci.values()}
    zname = {z.vs for z in registr_mod.jen_tridy(cely, tridy).zaci
             if z.vs and z.vs not in sporne}
    v = nacti(soubor, zname)
    print(f"Přihlášených dětí (VS): {len(v.prihlasene)}.")
    if v.nezname:
        print(f"⚠ Čísla, která mezi strávníky nejsou nebo jsou sdílená: "
              f"{len(v.nezname)}. Nepřihlásil jsem je, zkontrolujte je "
              f"v {soubor.name}:")
        for r in v.nezname:
            print(f"   {r}")
    if v.nejasne:
        print(f"⚠ Odpovědi, kterým nerozumím: {len(v.nejasne)}. Zkontrolujte je "
              f"v {soubor.name}:")
        for r in v.nejasne:
            print(f"   {r}")
    return 0


if __name__ == "__main__":
    for proud in (sys.stdout, sys.stderr):
        try:
            proud.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    try:
        raise SystemExit(main())
    except Chyba as e:
        print(f"\nCHYBA: {e}")
        raise SystemExit(1)
