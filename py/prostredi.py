"""Kde program hledá svá data a jak se ptá na vstupy.

Program běží na dvou různých místech a nesmí to po nikom chtít
nastavovat. Na Jiřího Macu leží data v `~/gmvv-obedy-data`, v zabaleném
programu pro Fínu leží ve složce `data` hned vedle `Obedy.bat`, aby
šlo všechno zkopírovat jako jeden celek.
"""
import os
import re
import warnings
from datetime import datetime
from pathlib import Path

DOMOVSKA = "gmvv-obedy-data"

# Sešit, který obsluha uloží v Excelu, nese rozšíření (ověření dat,
# podmíněné formátování), která openpyxl neumí, a při čtení to hlásí
# anglicky do konzole. Na hodnoty to vliv nemá, ale u Fíny při dořešení
# to vypadalo jako chyba (9. 10. 2026). Ostatní varování zůstávají.
def ztis_varovani_excelu() -> None:
    warnings.filterwarnings(
        "ignore", message=r".* extension is not supported and will be removed",
        category=UserWarning, module=r"openpyxl\.")


ztis_varovani_excelu()


class Chyba(Exception):
    """Chyba, kterou má vidět obsluha, ne stack trace."""


# Jak dlouho čekat, když složku drží jiný program. Testy ji zkracují.
PAUZA_ZAMKU = 1.0


def vyprazdni_slozku(slozka) -> None:
    """Odstraní starou výstupní složku, aby se vyrobila znovu.

    U Fíny leží data na OneDrivu a ten čerstvě vyrobené soubory chvíli
    synchronizuje a drží (2. 11. 2026 tak spadlo dořešení). Proto se
    pokus pár vteřin opakuje a nakonec se složka odloží stranou pod
    jiným jménem. Teprve když nejde ani to, je to chyba pro obsluhu.
    """
    import shutil
    import time
    from datetime import datetime

    slozka = Path(slozka)
    for pokus in range(5):
        if not slozka.exists():
            return
        try:
            shutil.rmtree(slozka)
            return
        except OSError:
            time.sleep(PAUZA_ZAMKU)
    try:
        odloz(slozka, datetime.now())
    except OSError:
        raise Chyba(f"Složku {slozka} drží jiný program nebo synchronizace "
                    f"OneDrivu. Zavři otevřené koncepty, kartičky a okna "
                    f"Průzkumníka v ní, počkej minutu a spusť znovu.") from None


# ── odložené výstupy ─────────────────────────────────────────────────
# Do 2. 11. 2026 se odložené složky (karticky-stare-…, říjen-puvodni-…)
# kladly vedle živých výstupů a Fína se v nich ztrácela, hrozilo, že
# odešle starý koncept. Teď jdou všechny do jedné složky vystupy/_stare
# a po úspěšném běhu se z ní maže, co je starší než DNI_DRZET (Jiří 2. 11.).
STARE = "_stare"
DNI_DRZET = 14
UPOZORNENI_STARE = "NIC ODSUD NEPOSILEJ.txt"
_TEXT_UPOZORNENI = (
    "Tady jsou staré, nahrazené výstupy (kartičky, koncepty mailů, výstupy\r\n"
    "před Zopakovat měsíc). Nic odsud neposílej, platné výstupy jsou ve\r\n"
    "složce měsíce. Program tu po 14 dnech sám maže.\r\n")
# Čas v názvu odložené složky. Od 3. 12. 2026 krátce `261130-1244`
# (Windows neumí cesty nad 260 znaků a sdílená složka sama zabere asi
# 145), do té doby `2026-11-30 124436`; úklid po 14 dnech zná oba.
_CAS_ODLOZENI = "%y%m%d-%H%M"
_CAS_V_NAZVU = re.compile(r" (\d{6}-\d{4}|\d{4}-\d{2}-\d{2} \d{6})(?: \d+)?$")
# Jména, pod kterými se odkládalo do 2. 11. 2026.
_STARE_JMENO = re.compile(r"^(?P<co>.+)-stare-(?P<d>\d{8})-(?P<t>\d{6})$")
_PUVODNI_JMENO = re.compile(r"^(?P<co>.+)-puvodni-(?P<d>\d{8})-(?P<t>\d{4})$")


def _koren_vystupu(slozka: Path) -> Path:
    """Nejbližší nadřazená složka `vystupy`, jinak složka, kde to leží."""
    for predek in slozka.parents:
        if predek.name == "vystupy":
            return predek
    return slozka.parent


# Windows bez dlouhých cest neotevře ani nesmaže soubor s cestou nad
# 259 znaků (stejné číslo jako verze_dat.LIMIT_CESTY).
LIMIT_CESTY = 259
NA_WINDOWS = os.name == "nt"


def _nejdelsi_po_presunu(slozka: Path, cil: Path) -> int:
    """Délka nejdelší cesty souboru, až bude obsah `slozka` v `cil`."""
    zaklad = len(str(cil))
    return max((zaklad + 1 + len(str(p.relative_to(slozka)))
                for p in slozka.rglob("*") if p.is_file()), default=zaklad)


def _do_stare(slozka: Path, popis: str, cas: datetime,
              hlidat_delku: bool | None = False) -> Path:
    """Přesune složku do `_stare`.

    S `hlidat_delku` (None = jen na Windows) nejdřív spočítá, jak dlouhé
    cesty po přesunu vzniknou, a nad limitem skončí chybou dřív, než
    cokoli změní: soubor za limitem by Průzkumník neotevřel a úklid
    nesmazal.
    """
    stare = _koren_vystupu(slozka) / STARE
    cil = stare / f"{popis} {cas:{_CAS_ODLOZENI}}"
    n = 2
    while cil.exists():
        cil = stare / f"{popis} {cas:{_CAS_ODLOZENI}} {n}"
        n += 1
    if hlidat_delku is None:
        hlidat_delku = NA_WINDOWS
    if hlidat_delku:
        delka = _nejdelsi_po_presunu(slozka, cil)
        if delka > LIMIT_CESTY:
            raise Chyba(f"Záloha složky {slozka.name} by měla cesty dlouhé "
                        f"{delka} znaků, Windows zvládne {LIMIT_CESTY}. Nic jsem "
                        f"nezměnil. Ozvi se Jiřímu.")
    stare.mkdir(parents=True, exist_ok=True)
    upozorneni = stare / UPOZORNENI_STARE
    if not upozorneni.exists():
        upozorneni.write_text(_TEXT_UPOZORNENI, encoding="utf-8")
    slozka.rename(cil)
    return cil


def odloz(slozka, ted: datetime | None = None) -> Path:
    """Přesune výstupní složku do vystupy/_stare a vrátí, kam.

    Název nese cestu pod `vystupy` a čas, třeba `říjen karticky
    261102-1133`, aby bylo vidět, odkud to je. Když přejmenování
    nejde (OneDrive, otevřený sešit), propadne OSError volajícímu.
    """
    slozka = Path(slozka)
    koren = _koren_vystupu(slozka)
    popis = " ".join(slozka.relative_to(koren).parts)
    return _do_stare(slozka, popis, ted or datetime.now())


def _cas_odlozeni(polozka: Path) -> datetime:
    m = _CAS_V_NAZVU.search(polozka.name)
    if m:
        try:
            tvar = "%Y-%m-%d %H%M%S" if " " in m.group(1) else _CAS_ODLOZENI
            return datetime.strptime(m.group(1), tvar)
        except ValueError:
            pass
    return datetime.fromtimestamp(polozka.stat().st_mtime)


def uklid_stare(vystupy, ted: datetime | None = None) -> dict:
    """Uklidí odložené výstupy, volá se na konci úspěšného běhu.

    1. Složky odložené pod starými jmény (`…-stare-…`, `…-puvodni-…`)
       přesune do `_stare`.
    2. V `_stare` smaže složky starší než DNI_DRZET dní.

    Co drží OneDrive nebo otevřený program, tiše přeskočí a zkusí to
    příště. Úklid nikdy neshodí běh, který už doběhl.
    """
    import shutil
    from datetime import timedelta

    vystupy = Path(vystupy)
    ted = ted or datetime.now()
    vysl = {"odklizeno": 0, "smazano": 0, "nesmazano": 0}
    if not vystupy.is_dir():
        return vysl
    stare = vystupy / STARE

    nalezene = []
    for koren, slozky, _ in os.walk(vystupy):
        koren = Path(koren)
        if koren == stare:
            slozky[:] = []
            continue
        for jmeno in list(slozky):
            m = _STARE_JMENO.match(jmeno) or _PUVODNI_JMENO.match(jmeno)
            if m:
                nalezene.append((koren / jmeno, m))
                slozky.remove(jmeno)  # dovnitř nelézt
    for cesta, m in nalezene:
        cas = m.group("t").ljust(6, "0")
        try:
            kdy = datetime.strptime(m.group("d") + cas, "%Y%m%d%H%M%S")
            nad = cesta.parent.relative_to(vystupy).parts
            if m.re is _PUVODNI_JMENO:
                popis = " ".join((*nad, m.group("co"), "puvodni"))
            else:
                popis = " ".join((*nad, m.group("co")))
            _do_stare(cesta, popis, kdy)
            vysl["odklizeno"] += 1
        except (OSError, ValueError):
            continue

    try:
        polozky = sorted(stare.iterdir()) if stare.is_dir() else []
    except OSError:
        polozky = []
    if polozky:
        hranice = ted - timedelta(days=DNI_DRZET)
        for polozka in polozky:
            if not polozka.is_dir():
                continue
            try:
                if _cas_odlozeni(polozka) >= hranice:
                    continue
                shutil.rmtree(polozka)
                vysl["smazano"] += 1
            except OSError:
                vysl["nesmazano"] += 1
    return vysl


def koren_dat(modul=None) -> Path:
    """Vrátí složku s daty.

    Pořadí: proměnná `GMVV_DATA` (nastavuje ji `Obedy.bat`), pak složka
    `data` sdílené složky, když program běží z `program/<verze>/`
    (úlohy hlídače GMVV_DATA nemají), pak složka `data` vedle programu,
    pak `~/gmvv-obedy-data` pro vývoj na Macu.
    """
    z_prostredi = os.environ.get("GMVV_DATA")
    if z_prostredi:
        return Path(z_prostredi)
    koren_programu = Path(modul or __file__).resolve().parent.parent
    rodic = koren_programu.parent
    if rodic.name.lower() == "program" and (rodic / "aktualni.txt").is_file():
        return rodic.parent / "data"
    vedle = koren_programu / "data"
    if vedle.is_dir():
        return vedle
    return Path.home() / DOMOVSKA


def jediny_soubor(slozka: Path, vzory, popis: str) -> Path:
    """Najde ve složce právě jeden soubor daného typu.

    Když jich je víc, radši se zeptá, než aby si vybral sám. Špatně
    zvolený výpis by zapsal cizí měsíc a přišlo by se na to pozdě.
    """
    slozka.mkdir(parents=True, exist_ok=True)
    soubory = sorted(f for v in vzory for f in slozka.glob(v)
                     if not f.name.startswith("~$"))
    if not soubory:
        raise Chyba(f"Do složky {slozka} chybí {popis} ({', '.join(vzory)}).")
    if len(soubory) > 1:
        jmena = "\n  ".join(f.name for f in soubory)
        raise Chyba(f"Ve složce {slozka} je víc souborů typu {popis}:\n  {jmena}\n"
                    f"Nech tam jen ten, který se má zpracovat.")
    return soubory[0]


def zprava_o_chybejicich_vstupech(koren) -> str:
    """Dovětek pro případ, že měsíc už proběhl.

    Běh po sobě přesune vstupy do archivu, takže druhé kliknutí nemá
    co zpracovat. Samotné „chybí bankovní výpis" zní jako chyba
    obsluhy, přestože je všechno v pořádku a měsíc je hotový.
    """
    archiv = Path(koren) / "vstupy" / "archiv"
    if not archiv.is_dir():
        return ""
    hotove = sorted(p.name for p in archiv.iterdir() if p.is_dir())
    if not hotove:
        return ""
    return (f"\n\nZpracované měsíce: {', '.join(hotove)}. "
            f"Jejich vstupy jsou v archivu a výsledky ve složce vystupy, "
            f"takže je nejspíš všechno v pořádku a jen není co dělat.")
