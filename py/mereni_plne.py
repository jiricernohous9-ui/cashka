"""Změří úspěšnost kaskády na celém školním roce.

Výstup je pouze agregovaný — žádná jména, žádné částky po jednotlivcích.
Ostrá data zůstávají v ~/gmvv-obedy-data/ a nikam neodcházejí.

Spuštění:  .venv/bin/python src/mereni_plne.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import parovani
import registr as registr_mod
import vypis

VSTUPY = Path.home() / "gmvv-obedy-data" / "vstupy"


def sestav_registr(cesta) -> parovani.Registr:
    """Převede export z Bakalářů na registr, se kterým pracuje kaskáda."""
    return registr_kaskady(registr_mod.nacti(cesta))


def registr_kaskady(zdroj) -> parovani.Registr:
    """Totéž z už načteného (třeba jen na třídy obědů zúženého) registru."""
    tridy, rodice = {}, {}
    for z in zdroj.zaci:
        tridy.setdefault(z.jmeno, []).append(z.trida)
        for jm, _ in z.zastupci:
            if jm:
                rodice.setdefault(jm, []).append(z.jmeno)
    return parovani.Registr(
        zaci=sorted({z.jmeno for z in zdroj.zaci}),
        vs_na_zaka=zdroj.vs_na_zaka,
        tridy=tridy,
        rodice_na_zaky=rodice,
    )


def main():
    reg = sestav_registr(VSTUPY / "tabulky" / "EXPORT JIŘINA.xlsx")
    zdroje, mesice = {}, []
    celkem = nesparovano = rozdelenych = vyloucenych = 0

    # Od nejstaršího, aby se naučená mapa stihla naplnit dřív, než ji potřebujeme.
    for cesta in sorted((VSTUPY / "banka").glob("*.xlsx")):
        platby, _ = vypis.nacti(cesta)
        prichozi = [p for p in platby if p.je_prichozi]
        pred = len(reg.naucene)
        ok = 0

        for p in prichozi:
            # Nejdřív filtr: je to vůbec platba za obědy? Účet školy
            # přijímá i kurzy a výlety, ty do evidence nepatří.
            if parovani.je_za_obedy(p, reg, ss_dostupny=False) == parovani.NENI_OBED:
                vyloucenych += 1
                continue
            celkem += 1
            v = parovani.paruj(p, reg)
            zdroje[v.zdroj] = zdroje.get(v.zdroj, 0) + 1
            if v.sparovano:
                ok += 1
                if v.rozdeleni:
                    rozdelenych += 1
                if p.ucet_klic and v.zak and v.jistota >= 0.9:
                    reg.naucene.setdefault(p.ucet_klic, v.zak)
            else:
                nesparovano += 1

        mesice.append((cesta.stem[-7:], len(prichozi), ok, len(reg.naucene) - pred))

    print(f"{'měsíc':9} {'plateb':>7} {'spárováno':>10} {'úspěch':>8} {'nauč.+':>7}")
    for m, n, ok, nove in mesice:
        print(f"{m:9} {n:>7} {ok:>10} {ok / n * 100 if n else 0:>7.0f}% {nove:>7}")

    print()
    print("Čím se to poznalo:")
    for z, n in sorted(zdroje.items(), key=lambda d: -d[1]):
        print(f"  {z:34} {n:>5}  {n / celkem * 100:5.1f} %")

    sparovano = celkem - nesparovano
    print()
    print(f"Příchozích transakcí:      {celkem + vyloucenych}")
    print(f"  vyloučeno jako ne-obědy: {vyloucenych}  (kurzy, výlety)")
    print(f"Kandidátů na obědy:        {celkem}")
    print(f"Spárováno:        {sparovano}")
    print(f"Do fronty:        {nesparovano}")
    print(f"Rozděleno mezi sourozence: {rozdelenych}")
    print(f"ÚSPĚŠNOST CELKEM: {sparovano / celkem * 100:.1f} %")
    print(f"Naučená mapa:     {len(reg.naucene)} účtů")


if __name__ == "__main__":
    main()
