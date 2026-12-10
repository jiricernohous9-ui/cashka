"""Změří, kolik procent plateb kaskáda spáruje sama.

Výstup je záměrně **bez jmen a bez částek po jednotlivcích** — jen
souhrnná čísla, aby šel report ukázat komukoli. Ostrá data zůstávají
v ~/gmvv-obedy-data/ a nikam neodcházejí.

Spuštění:
    .venv/bin/python src/mereni.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import jidelna
import vypis
from parovani import Registr, zpracuj, je_za_obedy

VSTUPY = Path.home() / "gmvv-obedy-data" / "vstupy"


def nacti_registr(pdfka) -> Registr:
    zaci = set()
    for p in pdfka:
        odbery, _ = jidelna.nacti(p)
        zaci.update(o.jmeno for o in odbery)
    return Registr(zaci=sorted(zaci))


def main():
    if not VSTUPY.exists():
        print(f"Chybí složka {VSTUPY}")
        return 1

    pdfka = sorted(VSTUPY.glob("*.pdf"))
    excely = sorted(VSTUPY.glob("*.xlsx"))
    if not excely:
        print(f"Ve {VSTUPY} nejsou žádné bankovní výpisy (.xlsx)")
        return 1

    registr = nacti_registr(pdfka)
    print(f"Registr žáků z {len(pdfka)} výkazů jídelny: {len(registr.zaci)} jmen")
    print(f"Bankovních výpisů: {len(excely)}")
    if not registr.zaci:
        print("  (bez výkazu jídelny nemá kaskáda proti čemu párovat)")
    print()

    celkem = {"transakci": 0, "prichozich": 0, "obedy": 0, "nejiste": 0}
    zdroje: dict[str, int] = {}
    ss_kdekoliv = False
    naucena_krivka = []

    # Od nejstaršího, aby se naučená mapa stihla naplnit dřív, než ji potřebujeme.
    for cesta in excely:
        platby, sloupce = vypis.nacti(cesta)
        ss_dostupny = "ss" in sloupce
        ss_kdekoliv = ss_kdekoliv or ss_dostupny

        celkem["transakci"] += len(platby)
        celkem["prichozich"] += sum(1 for p in platby if p.je_prichozi)

        kandidati = []
        for p in platby:
            verdikt = je_za_obedy(p, registr, ss_dostupny)
            if verdikt is False:
                continue
            if verdikt is None:
                celkem["nejiste"] += 1
            kandidati.append(p)
        celkem["obedy"] += len(kandidati)

        pred = len(registr.naucene)
        vysledky = zpracuj(kandidati, registr, ss_dostupny)
        for v in vysledky:
            zdroje[v.zdroj] = zdroje.get(v.zdroj, 0) + 1

        sparovano = sum(1 for v in vysledky if v.sparovano)
        naucena_krivka.append((
            cesta.stem[:28], len(vysledky), sparovano,
            len(registr.naucene) - pred, "ano" if ss_dostupny else "NE",
        ))

    print(f"{'výpis':30} {'plateb':>7} {'spárováno':>10} {'nauč.+':>7} {'SS':>4}")
    for radek in naucena_krivka:
        print(f"{radek[0]:30} {radek[1]:>7} {radek[2]:>10} {radek[3]:>7} {radek[4]:>4}")

    print()
    print(f"Transakcí celkem:        {celkem['transakci']}")
    print(f"  z toho příchozích:     {celkem['prichozich']}")
    print(f"  kandidátů na obědy:    {celkem['obedy']}")
    if not ss_kdekoliv:
        print(f"  z toho nejistých:      {celkem['nejiste']}  "
              f"(žádný výpis nenese specifický symbol, filtr obědů je odhad)")
    print()
    print("Čím se platba poznala:")
    obedy = celkem["obedy"] or 1
    for zdroj, pocet in sorted(zdroje.items(), key=lambda d: -d[1]):
        print(f"  {zdroj:22} {pocet:>5}  {pocet / obedy * 100:5.1f} %")

    sparovano = obedy - zdroje.get("nespárováno", 0)
    print()
    print(f"ÚSPĚŠNOST PÁROVÁNÍ: {sparovano}/{celkem['obedy']} "
          f"= {sparovano / obedy * 100:.1f} %")
    print(f"Naučená mapa účet -> žák: {len(registr.naucene)} účtů")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
