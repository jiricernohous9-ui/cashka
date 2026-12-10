"""Verze programu ve sdílené složce a verze formátu dat.

Sdílená složka (docs/architektura.md, kap. 7 a 11) vypadá takhle:

    <sdílená složka>/
      Obedy.bat, Payments.bat, …   spouštěče, přečtou program/aktualni.txt
      program/
        aktualni.txt               která verze běží (jeden řádek)
        2026-12-01/                jedna verze: python/, program/, MANIFEST.txt
      data/                        jediná složka dat, mimo verze
        stoly/format-dat.txt       verze formátu dat

Každý spouštěč nejdřív pustí tenhle modul (`python verze_dat.py`). Když
verze není celá (OneDrive ji ještě stahuje) nebo data zapsala novější
verze programu, napíše proč a skončí kódem 1. Spouštěč pak nic dalšího
nepustí, takže stará verze nikdy nepřepíše data v novějším formátu.

Program nic netipuje: chybějící soubor s formátem znamená data ze
starší instalace (formát 1, jiný tehdy nebyl), nečitelný soubor je
chyba pro Jiřího.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

# Zvýšit, jen když nová verze mění tvar dat tak, že by jim starší verze
# rozuměla špatně. Stejné číslo a soubor jako okno (větev okno, aplikace.py).
FORMAT_DAT = 1
SOUBOR_FORMATU = Path("stoly") / "format-dat.txt"
AKTUALNI = "aktualni.txt"
MANIFEST = "MANIFEST.txt"
KONEC_MANIFESTU = "# konec, souborů:"
OZVI_SE = "Ozvi se Jiřímu."

# Windows bez zapnutých dlouhých cest neotevře, nesmaže ani nerozbalí
# soubor, jehož celá cesta má víc než 259 znaků (MAX_PATH 260 s koncovou
# nulou). Sdílená složka JÍDELNA KLAMOVKA sama zabere asi 145 znaků
# (30. 11. 2026), proto se hlídá před každým během.
LIMIT_CESTY = 259
# Nejdelší cesta, kterou program pod složkou dat zakládá: záloha ze
# Zopakovat měsíc `vystupy\_stare\listopad puvodni 261130-2359 2\
# stav-uctu\karticky\` (65 znaků) a kartička se jménem žáka a měsícem
# (jméno do 23 znaků, `-listopad.pdf`, celkem 36). Víc by zablokovalo
# běh u Fíny (sdílená složka s daty má asi 150 znaků). Delší jméno
# zachytí přesná kontrola v Zopakovat měsíc (prostredi._do_stare).
REZERVA_DAT = 101


def sdilena_slozka(koren_programu) -> Path | None:
    """Kořen sdílené složky, když program běží z `program/<verze>/`.

    `koren_programu` je složka verze (ta, ve které leží `python`
    a `program`). Mimo sdílenou složku (zip, Mac) vrací None.
    """
    koren_programu = Path(koren_programu)
    rodic = koren_programu.parent
    if rodic.name.lower() == "program" and (rodic / AKTUALNI).is_file():
        return rodic.parent
    return None


def aktualni_verze(sdilena) -> str | None:
    """Verze z `program/aktualni.txt`, nebo None, když soubor chybí."""
    try:
        text = (Path(sdilena) / "program" / AKTUALNI).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None
    radky = text.strip().splitlines()
    return radky[0].strip() if radky else None


def zapis_manifest(slozka_verze) -> int:
    """Zapíše seznam souborů verze s velikostmi. Vrací jejich počet."""
    slozka_verze = Path(slozka_verze)
    radky = []
    for p in sorted(slozka_verze.rglob("*")):
        if p.is_file() and p.name != MANIFEST:
            rel = p.relative_to(slozka_verze).as_posix()
            radky.append(f"{rel}\t{p.stat().st_size}")
    # Poslední řádek nese počet: zkrácený nebo prázdný manifest se pozná.
    radky.append(f"{KONEC_MANIFESTU} {len(radky)}")
    (slozka_verze / MANIFEST).write_text("\n".join(radky) + "\n", encoding="utf-8")
    return len(radky) - 1


def chybejici_soubory(slozka_verze) -> list:
    """Soubory z manifestu, které ve verzi chybí nebo mají jinou velikost.

    Bez manifestu, s prázdným nebo zkráceným (nesedí závěrečný řádek
    s počtem) vrací [MANIFEST]: verze se ještě stahuje, nebo je rozbitá.
    """
    slozka_verze = Path(slozka_verze)
    try:
        text = (slozka_verze / MANIFEST).read_text(encoding="utf-8")
    except OSError:
        return [MANIFEST]
    radky = [r for r in text.splitlines() if r.strip()]
    try:
        hlavicka, pocet = radky[-1].rsplit(" ", 1)
        cely = hlavicka == KONEC_MANIFESTU and int(pocet) == len(radky) - 1
    except (IndexError, ValueError):
        cely = False
    if not cely:
        return [MANIFEST]
    chybi = []
    for radek in radky[:-1]:
        rel, _, velikost = radek.rpartition("\t")
        p = slozka_verze / rel
        try:
            if not p.is_file() or p.stat().st_size != int(velikost):
                chybi.append(rel)
        except (OSError, ValueError):
            chybi.append(rel)
    return chybi


def format_dat(data) -> int | None:
    """Číslo formátu z `data/stoly/format-dat.txt`.

    Chybějící soubor = 1 (data ze starší instalace). Nečitelný = None.
    """
    soubor = Path(data) / SOUBOR_FORMATU
    try:
        return int(soubor.read_text(encoding="utf-8-sig").strip())
    except FileNotFoundError:
        return 1
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def problem_formatu(data) -> str | None:
    """Proč tahle verze nesmí s daty pracovat, nebo None, když smí."""
    cislo = format_dat(data)
    if cislo is None or cislo < 1:
        return (f"Soubor {Path(data) / SOUBOR_FORMATU} nejde přečíst, nevím, "
                f"v jakém formátu data jsou. Nic jsem nespustil. {OZVI_SE}")
    if cislo > FORMAT_DAT:
        return (f"Data zapsala novější verze programu (formát dat {cislo}, tahle "
                f"verze umí {FORMAT_DAT}). Nic jsem nespustil, aby se data "
                f"nepoškodila. {OZVI_SE}")
    if cislo < FORMAT_DAT:
        return (f"Data jsou ve starším formátu ({cislo}) a tahle verze je "
                f"neumí převést. Nic jsem nespustil. {OZVI_SE}")
    return None


def zapis_format(data) -> bool:
    """Zapíše formát dat, když ještě zapsaný není. Vrací, jestli zapsal."""
    soubor = Path(data) / SOUBOR_FORMATU
    if soubor.exists():
        return False
    soubor.parent.mkdir(parents=True, exist_ok=True)
    docasny = soubor.with_name(f".{soubor.name}.{os.getpid()}.tmp")
    docasny.write_text(str(FORMAT_DAT), encoding="utf-8")
    os.replace(docasny, soubor)
    return True


def nejdelsi_v_manifestu(slozka_verze) -> int:
    """Délka nejdelší relativní cesty z manifestu verze, bez manifestu 0."""
    try:
        text = (Path(slozka_verze) / MANIFEST).read_text(encoding="utf-8")
    except OSError:
        return 0
    return max((len(r.rpartition("\t")[0]) for r in text.splitlines()
                if "\t" in r), default=0)


def nejdelsi_koren(nejdelsi_relativni: int) -> int:
    """Kolik znaků smí mít složka, aby se pod ni vešla daná relativní cesta."""
    return LIMIT_CESTY - 1 - nejdelsi_relativni


def problem_delky_cest(koren_programu, data, windows: bool | None = None) -> str | None:
    """Text pro obsluhu, když by cesty programu nebo dat přesáhly limit Windows.

    Hlídá se jen na Windows: na Macu má OneDrive jinou a delší cestu,
    limit tam neplatí.
    """
    if windows is None:
        windows = os.name == "nt"
    if not windows:
        return None
    koren_programu = Path(koren_programu)
    nejdelsi = nejdelsi_v_manifestu(koren_programu)
    if nejdelsi and len(str(koren_programu)) > nejdelsi_koren(nejdelsi):
        return (f"Verze programu leží ve složce, jejíž cesta má "
                f"{len(str(koren_programu))} znaků. Nejdelší soubor verze by tak "
                f"měl přes {LIMIT_CESTY} znaků a Windows by ho neotevřel. "
                f"Nic jsem nespustil. {OZVI_SE}")
    data = Path(data)
    if len(str(data)) > nejdelsi_koren(REZERVA_DAT):
        return (f"Složka s daty má cestu dlouhou {len(str(data))} znaků, program "
                f"potřebuje, aby měla nejvýš {nejdelsi_koren(REZERVA_DAT)}. Zálohy "
                f"by měly přes {LIMIT_CESTY} znaků a Windows by je neotevřel ani "
                f"nesmazal. Nic jsem nespustil. {OZVI_SE}")
    return None


def kontrola(koren_programu, data, windows: bool | None = None) -> str | None:
    """Kontrola před spuštěním. Vrací text pro obsluhu, nebo None."""
    koren_programu = Path(koren_programu)
    sdilena = sdilena_slozka(koren_programu)
    if sdilena is not None:
        # Délka cest dřív než úplnost: soubor za limitem Windows by se tvářil
        # jako chybějící a obsluha by zbytečně čekala na OneDrive. Jen ve
        # sdílené složce: stará instalace z jednoho zipu leží hlouběji a
        # běží dál, dokud Fína nepřejde (docs/navod.md, Přechod).
        problem = problem_delky_cest(koren_programu, data, windows)
        if problem:
            return problem
        chybi = chybejici_soubory(koren_programu)
        if chybi:
            return (f"Verze programu {koren_programu.name} není celá (chybí "
                    f"{len(chybi)} souborů, např. {chybi[0]}). Nejspíš ji OneDrive "
                    f"ještě stahuje: počkej pár minut a zkus to znovu. Když to "
                    f"nepomůže, ozvi se Jiřímu.")
    return problem_formatu(data)


def presmeruj_na_aktualni(soubor_skriptu, argv, popen=subprocess.Popen) -> bool:
    """Pro úlohy z Plánovače: pustí stejný skript z aktuální verze.

    Úloha hlídače míří na verzi platnou v den zapnutí hlídání. Když se
    mezitím `aktualni.txt` přepsal, spustí se tentýž skript z nové verze
    (bez čekání) a vrátí True; volající pak hned skončí. Když nová verze
    chybí nebo není celá, vrací False a běží dál ta stará, protože
    hlídač je jen pomocník a ruční spouštěče stejně hlídá kontrola.
    """
    skript = Path(soubor_skriptu).resolve()
    koren_programu = skript.parent.parent
    sdilena = sdilena_slozka(koren_programu)
    if sdilena is None:
        return False
    verze = aktualni_verze(sdilena)
    if not verze or verze == koren_programu.name:
        return False
    nova = sdilena / "program" / verze
    python = nova / "python" / Path(sys.executable).name
    cil = nova / "program" / skript.name
    if not python.is_file() or not cil.is_file() or chybejici_soubory(nova):
        return False
    popen([str(python), "-B", "-X", "utf8", str(cil), *argv])
    return True


def main() -> int:
    from prostredi import koren_dat
    koren_programu = Path(__file__).resolve().parent.parent
    problem = kontrola(koren_programu, koren_dat())
    if problem:
        print(f"\nCHYBA: {problem}\n")
        return 1
    return 0


if __name__ == "__main__":
    for proud in (sys.stdout, sys.stderr):
        try:
            proud.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    raise SystemExit(main())
