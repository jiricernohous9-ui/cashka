"""Kartička na vyžádání: přehled plateb a obědů jednoho žáka za rok.

Rodič se během roku občas ozve, že chce vidět, kolik za který měsíc
zaplatil, i když nic nedluží (přání Fíny 7. 10. 2026). Obsluha napíše
část jména, vybere žáka ze seznamu a dostane PDF stejné jako kartička
k upomínce. Bez dluhu nemá QR platbu, není co platit.

Program nikoho nevybírá sám, ani když sedí jediný žák: kartička
cizího dítěte by šla cizí rodině. Nic se nezapisuje do stavu.

Spuštění:
    .venv/bin/python src/karticka_na_vyzadani.py
"""
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import novi_zaci as novi_mod  # noqa: E402
import registr as registr_mod  # noqa: E402
from evidence import Evidence  # noqa: E402
from karticka import uloz_karticku  # noqa: E402
from maily import adresar, najdi_v_adresari, nazev_prilohy  # noqa: E402
from normalizace import normalizuj  # noqa: E402
from prostredi import Chyba, koren_dat  # noqa: E402

OBDOBI = "září 2026 - červen 2027"
SLOZKA = "karticky-na-vyzadani"


def najdi(evidence, dotaz: str) -> list:
    """Žáci, u kterých každé slovo dotazu začíná některé slovo jména."""
    slova = normalizuj(dotaz).split()
    if not slova:
        return []
    return sorted(k for k, z in evidence.zaci.items()
                  if all(any(s.startswith(d) for s in normalizuj(z.jmeno).split())
                         for d in slova))


def _vs_zaka(data: Path, klic: str, zak) -> str:
    """Evidenční číslo z exportu z Bakalářů, když je k dispozici.

    Podle klíče evidence, u jmenovců se třídou: podle samotného jména
    by kartička mohla nést VS druhého dítěte.
    """
    try:
        soubor = registr_mod.exporty(data / "vstupy" / "registr")
    except Chyba as e:
        print(f"⚠ Kartička bude bez variabilního symbolu: {e}")
        return ""
    _, vs = adresar(registr_mod.nacti(
        soubor, novi=data / "vstupy" / novi_mod.SOUBOR).zaci)
    return str(najdi_v_adresari(vs, klic, zak, "") or "")


def _evidence(data: Path) -> Evidence:
    stav = data / "vystupy" / "stav-2026-27.json"
    if not stav.exists():
        raise Chyba(f"Chybí {stav}. Bez stavu školního roku kartička nejde vyrobit.")
    return Evidence.z_json(stav.read_text(encoding="utf-8"))


def vyrob(data, klic: str, dnes: date) -> Path:
    data = Path(data)
    zak = _evidence(data).stav(klic)
    cesta = data / "vystupy" / SLOZKA / nazev_prilohy(klic, f"{dnes:%Y-%m-%d}")
    cesta.parent.mkdir(parents=True, exist_ok=True)
    uloz_karticku(zak, cesta, obdobi=OBDOBI, vs=_vs_zaka(data, klic, zak))
    return cesta


def main(data=None, vstup=input, dnes: date | None = None) -> int:
    data = Path(data) if data else koren_dat()
    evidence = _evidence(data)
    dnes = dnes or date.today()
    while True:
        dotaz = vstup("\nČást jména žáka (Enter pro konec): ").strip()
        if not dotaz:
            return 0
        nalezeni = najdi(evidence, dotaz)
        if not nalezeni:
            print("Nikoho takového v evidenci nevidím. Zkus jen příjmení.")
            continue
        for i, k in enumerate(nalezeni, start=1):
            zak = evidence.stav(k)
            print(f"  {i}. {zak.jmeno} ({zak.trida})")
        volba = vstup("Číslo žáka (Enter zpět): ").strip()
        if not volba:
            continue
        if not volba.isdigit() or not 1 <= int(volba) <= len(nalezeni):
            print(f"Napiš číslo 1 až {len(nalezeni)}.")
            continue
        cesta = vyrob(data, nalezeni[int(volba) - 1], dnes)
        print(f"Hotovo: {cesta}")
        if hasattr(os, "startfile"):
            os.startfile(cesta)   # na Windows rovnou otevře PDF


if __name__ == "__main__":
    for proud in (sys.stdout, sys.stderr):
        try:
            proud.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    print("Obědy GMVV: kartička na vyžádání")
    try:
        raise SystemExit(main())
    except Chyba as e:
        print(f"\nCHYBA: {e}")
        raise SystemExit(1)
