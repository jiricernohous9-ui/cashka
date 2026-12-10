"""Nová verze programu si převezme data ze staré složky.

Nová verze se posílá vždy celá a bez dat (data nikdy necestují v zipu).
Obsluha ji rozbalí vedle staré, dvojklikem na `Prevzit data ze stare
verze.bat` si nová složka zkopíruje `data` ze staré a dál se pracuje
v nové. Stará zůstane netknutá jako záloha, nic se nepřesouvá ani nemaže.

Mezikrok do sdílené složky školy (docs/architektura.md, kap. 11), kde se
verze přepínají souborem `aktualni.txt` a tohle odpadne.

Program nikoho nevybírá sám, ani když najde jedinou starou složku:
převzetí dat z jiné kopie (třeba ze zkušebního balíčku) by tiše
pokračovalo ve špatném stavu roku.

Spuštění:
    .venv/bin/python src/prevzit_data.py
"""
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from prostredi import Chyba  # noqa: E402

# Stav školního roku, podle něj se pozná složka, ve které už se pracovalo.
VZOR_STAVU = "stav-[0-9][0-9][0-9][0-9]-[0-9][0-9].json"
HLOUBKA = 4
PRESKOCIT = {"appdata", "node_modules", "$recycle.bin"}
# Soubory, které v data má i čistá nová verze, nebo je tam dá systém.
BALICKU = {"podpis.txt", ".ds_store", "desktop.ini", "thumbs.db"}


def stav_roku(slozka: Path):
    """Soubor se stavem roku ve složce Obědů, nebo None."""
    vystupy = Path(slozka) / "data" / "vystupy"
    soubory = sorted(vystupy.glob(VZOR_STAVU)) if vystupy.is_dir() else []
    return soubory[-1] if soubory else None


def koreny_hledani(domov: Path, sam: Path | None = None) -> list:
    """Kam se balíčky obvykle rozbalují. OneDrive může mít vlastní Plochu.

    Jako první místo, kam se rozbalila nová verze (o dvě úrovně výš než
    její složka Obedy): stará obvykle leží vedle, i když má obsluha
    Stažené soubory přesunuté jinam.
    """
    koreny = [Path(sam).resolve().parent, Path(sam).resolve().parent.parent] if sam else []
    koreny += [domov / n for n in ("Downloads", "Desktop", "Documents")]
    koreny += sorted(p for p in domov.glob("OneDrive*") if p.is_dir())
    vysledek = []
    for k in koreny:
        if k.is_dir() and k not in vysledek:
            vysledek.append(k)
    return vysledek


def kandidati(koreny, sam: Path, hloubka: int = HLOUBKA) -> list:
    """[(složka, čas posledního zápisu stavu)] od nejnovější, bez `sam`."""
    sam = Path(sam).resolve()
    nalezene = {}
    for koren in koreny:
        koren = Path(koren)
        zaklad = len(koren.parts)
        for cesta, slozky, soubory in os.walk(koren):
            aktualni = Path(cesta)
            if len(aktualni.parts) - zaklad >= hloubka:
                slozky[:] = []
            slozky[:] = [s for s in slozky
                         if not s.startswith(".") and s.lower() not in PRESKOCIT]
            if any(s.lower() == "obedy.bat" for s in soubory):
                # Do složky Obědů se dál nesestupuje (python, program).
                slozky[:] = []
                stav = stav_roku(aktualni)
                if stav is not None and aktualni.resolve() != sam:
                    nalezene[aktualni.resolve()] = stav.stat().st_mtime
    return sorted(nalezene.items(), key=lambda x: -x[1])


def _soubory(koren: Path) -> dict:
    return {str(p.relative_to(koren)): p.stat().st_size
            for p in koren.rglob("*") if p.is_file()}


def prevezmi(stara: Path, nova: Path) -> int:
    """Zkopíruje `stara/data` do `nova/data`. Vrací počet souborů.

    Nová složka nesmí mít vlastní stav roku: to by znamenalo, že se v ní
    už pracovalo, a kopie by ho přepsala.
    """
    stara, nova = Path(stara), Path(nova)
    if stav_roku(stara) is None:
        raise Chyba(f"Ve složce {stara} nevidím data Obědů (chybí stav roku).")
    # Čistá nová verze má v data jen průvodní soubory „SEM PATRI …"
    # a výchozí podpis, který se přepíše podpisem obsluhy.
    vlastni = [p for p in (nova / "data").rglob("*")
               if p.is_file() and not p.name.upper().startswith("SEM ")
               and p.name.lower() not in BALICKU] \
        if (nova / "data").is_dir() else []
    if vlastni:
        raise Chyba(f"Složka {nova} už má vlastní data ({vlastni[0].name}), nic "
                    f"nepřepisuji. Rozbal novou verzi do čisté složky a převezmi znovu.")
    try:
        shutil.copytree(stara / "data", nova / "data", dirs_exist_ok=True)
    except OSError as e:
        raise Chyba(f"Kopírování se zastavilo ({e}). Je některý soubor otevřený? "
                    f"Zavři Excel, rozbal novou verzi do čisté složky a zkus to "
                    f"znovu, stará složka je v pořádku.") from None
    puvodni, kopie = _soubory(stara / "data"), _soubory(nova / "data")
    chybi = [k for k, v in puvodni.items() if kopie.get(k) != v]
    if chybi:
        raise Chyba(f"Kopie dat nesedí u {len(chybi)} souborů (např. {chybi[0]}). "
                    f"Je některý soubor otevřený? Zavři Excel a zkus to v čisté "
                    f"složce znovu, stará složka je v pořádku.")
    return len(puvodni)


def koren_instalace(koren_programu: Path) -> Path:
    """Složka, kam patří `data`: kořen sdílené složky, jinak složka Obedy."""
    import verze_dat
    return verze_dat.sdilena_slozka(koren_programu) or Path(koren_programu)


def main() -> int:
    import verze_dat
    sam = koren_instalace(Path(__file__).resolve().parent.parent)
    print(f"Tahle (nová) složka: {sam}\n")
    nalezene = kandidati(koreny_hledani(Path.home(), sam), sam)
    for i, (cesta, cas) in enumerate(nalezene, start=1):
        kdy = datetime.fromtimestamp(cas).strftime("%d. %m. %Y %H:%M")
        print(f"  {i}. {cesta}   (poslední běh {kdy})")
    if nalezene:
        print("\nStarou složku vyber číslem. Obvykle je to ta nahoře, s posledním během.")
    else:
        print("Starou složku Obědů jsem v Stažených souborech, na Ploše ani "
              "v Dokumentech nenašel.")
    volba = input("Číslo, nebo celá cesta ke staré složce Obedy (Enter = konec): ").strip()
    volba = volba.strip('"')
    if not volba:
        raise Chyba("Nic jsem nepřevzal.")
    if volba.isdigit() and 1 <= int(volba) <= len(nalezene):
        stara = nalezene[int(volba) - 1][0]
    else:
        stara = Path(volba)
        if not (stara / "Obedy.bat").exists():
            raise Chyba(f"Ve složce {stara} není Obedy.bat, to není složka Obědů.")
    pocet = prevezmi(stara, sam)
    # Převzatá data jsou z dnešní instalace, tedy ve formátu 1.
    verze_dat.zapis_format(sam / "data")
    print(f"\nHotovo, převzato {pocet} souborů z {stara}.")
    print(f"Odteď spouštěj všechno z této složky: {sam}")
    print("Starou složku nech zatím být jako zálohu, smazat ji jde po příštím měsíci.")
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
    except KeyboardInterrupt:
        print("\nPřerušeno, nic se nepřevzalo.")
        raise SystemExit(1)
