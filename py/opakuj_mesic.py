"""Zopakovat měsíc: vrátit poslední zapsaný měsíc do stavu před během.

Když se po běhu opraví program (září 2026: platby za Klub mladého
diváka šly jako stravné), musí se měsíc spočítat znovu. Ručně to
znamená přejmenovat stav, vrátit výpis a výkaz z archivu a odložit
výstupy, a to je na počítači obsluhy přesně místo, kde se chybuje.

Skript nic nemaže, jen přejmenovává a kopíruje. Původní výstupy
odloží do vystupy/_stare (smaže je až běh po 14 dnech). Jde jen
u posledního zapsaného měsíce, jinak by se ztratily měsíce po něm. Paměť účtů
a zapamatovaná jména z jídelny zůstávají, ty jsou správně i pro nový běh.

Spuštění:
    .venv/bin/python src/opakuj_mesic.py září
"""
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from evidence import MESICE, Evidence, rozpoznej_mesic  # noqa: E402
from prostredi import Chyba, _do_stare, koren_dat  # noqa: E402

VSTUPNI = {".xlsx", ".xls", ".pdf"}


def opakuj(data, mesic: str, ted: datetime) -> dict:
    data = Path(data)
    mesic = rozpoznej_mesic(mesic) or mesic
    if mesic not in MESICE:
        raise Chyba(f"Neznámý měsíc {mesic!r}. Použij jeden z: {', '.join(MESICE)}")
    vy, vs = data / "vystupy", data / "vstupy"
    stav = vy / "stav-2026-27.json"
    if not stav.exists():
        raise Chyba(f"Chybí {stav}, není co vracet.")
    zapsane = Evidence.z_json(stav.read_text(encoding="utf-8")).zapsane_mesice
    if mesic not in zapsane:
        raise Chyba(f"Měsíc {mesic} není zapsaný, stačí spustit Obedy.bat.")
    po = zapsane[zapsane.index(mesic) + 1:]
    if po:
        raise Chyba(f"Po měsíci {mesic} je zapsaný ještě {', '.join(po)}. "
                    f"Vracet jde jen poslední měsíc, ozvi se Jiřímu.")
    zaloha = vy / f"stav-zaloha-pred-{mesic}.json"
    if not zaloha.exists():
        raise Chyba(f"Chybí záloha {zaloha.name}, bez ní se měsíc vrátit nedá.")
    archiv = vs / "archiv" / mesic
    soubory = sorted(p for p in archiv.glob("*") if p.is_file()) if archiv.is_dir() else []
    if not soubory:
        raise Chyba(f"V {archiv} nejsou výpis a výkaz za {mesic}.")
    aktualni = vs / "aktualni"
    vracene = {p.name for p in soubory}
    cizi = [p.name for p in aktualni.glob("*")
            if p.suffix.lower() in VSTUPNI or p.name in vracene]
    if cizi:
        raise Chyba(f"Ve složce aktualni už něco je ({', '.join(cizi)}). "
                    f"Přesuň to jinam a spusť znovu.")

    znacka = f"{ted:%Y%m%d-%H%M}"
    # Výstupy první: složka se sešitem otevřeným v Excelu nejde na
    # Windows přejmenovat, a to se musí zjistit dřív, než se sáhne na stav.
    # Do vystupy/_stare, ne vedle měsíců: 2. 11. 2026 se Fína ve
    # složkách říjen-puvodni-… ztrácela. Po 14 dnech je běh smaže.
    odlozene_vystupy = None
    if (vy / mesic).exists():
        try:
            odlozene_vystupy = _do_stare(vy / mesic, f"{mesic} puvodni", ted,
                                         hlidat_delku=None)
        except PermissionError:
            raise Chyba(f"Některý sešit ze složky vystupy\\{mesic} je otevřený "
                        f"v Excelu. Zavři ho a spusť znovu, nic jsem nezměnil.") from None
    odlozeny_stav = vy / f"stav-po-behu-{mesic}-{znacka}.json"
    stav.rename(odlozeny_stav)
    shutil.copy2(zaloha, stav)
    aktualni.mkdir(parents=True, exist_ok=True)
    for p in soubory:
        p.rename(aktualni / p.name)
    try:
        archiv.rmdir()
    except OSError:
        # Prázdnou složku na OneDrivu drží synchronizace (2. 11. 2026
        # u Fíny). Nevadí, běh do ní vstupy zase přesune.
        pass
    return {"mesic": mesic, "stav": odlozeny_stav, "vystupy": odlozene_vystupy,
            "vstupy": [p.name for p in soubory]}


def main(argv=None, vstup=input) -> int:
    argv = sys.argv[1:] if argv is None else argv
    mesic = argv[0] if argv else vstup("Který měsíc zopakovat (zari, rijen, ...): ")
    data = koren_dat()
    potvrzeni = vstup(f"Měsíc {mesic} se vrátí do stavu před během. Pokračovat? Napiš ano: ")
    if potvrzeni.strip().lower() != "ano":
        print("Nic jsem neudělal.")
        return 0
    v = opakuj(data, mesic, datetime.now())
    print(f"\nMěsíc {v['mesic']} je vrácený.")
    print(f"  stav po původním běhu: {v['stav'].name}")
    if v["vystupy"]:
        print(f"  původní výstupy: vystupy\\_stare\\{v['vystupy'].name}")
    print(f"  zpět v aktualni: {', '.join(v['vstupy'])}")
    print("\nTeď spusť Obedy.bat.")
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
