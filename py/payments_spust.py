"""Běh Payments: všechny platby na školním účtu k akcím a žákům.

Spouští se kdykoli, třeba každý týden. Pokaždé přepočítá celý rok ze
všech výpisů, hotovosti a rozhodnutí ve frontě, takže nezáleží na tom,
kolikrát se spustí; nic se nezapočte dvakrát.

Nic neodesílá. Upomínky jsou koncepty, které projde člověk a odešle sám.
Stravné nechává programu na obědy, jen ho sečte.

Vstupy (složka data/vstupy):
    akce.xlsx      akce, SS, částky, splatnosti, zálohy (při prvním běhu vznikne vzor)
    seznamy/       seznamy účastníků od garantů, soubor se jmenuje jako akce
    hotovost.xlsx  platby v hotovosti (při prvním běhu vznikne prázdný)
    nedorucene.xlsx  adresy z nedoručenek, v mailech se vynechají (vznikne prázdný)
    vypisy/        bankovní výpisy (.xlsx); čte i archiv programu na obědy
    registr/       export žáků z Bakalářů, stejný jako pro obědy

Spuštění:
    .venv/bin/python src/payments_spust.py
"""
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import akce as akce_mod           # noqa: E402
import evidence                   # noqa: E402
import hotovost as hotovost_mod   # noqa: E402
import karticka_akce              # noqa: E402
import parovani                   # noqa: E402
import payments                   # noqa: E402
import payments_vystupy as vystupy  # noqa: E402
import nedorucene as nedorucene_mod  # noqa: E402
import novi_zaci as novi_mod      # noqa: E402
import registr as registr_mod     # noqa: E402
import ucastnici                  # noqa: E402
import zamek as zamek_mod         # noqa: E402
from eml import nazev_eml, uloz_eml   # noqa: E402
from fronta import Pamet          # noqa: E402
from maily import nacti_podpis, uloz_koncepty  # noqa: E402
from mereni_plne import registr_kaskady  # noqa: E402
from prostredi import (Chyba, koren_dat, uklid_stare,  # noqa: E402
                       vyprazdni_slozku)
from zdroj_vypisu import SlozkyVypisu  # noqa: E402


def cesty(data: Path) -> dict:
    vstupy, vystupy = data / "vstupy", data / "vystupy"
    return {
        "akce": vstupy / "akce.xlsx",
        "seznamy": vstupy / "seznamy",
        "hotovost": vstupy / "hotovost.xlsx",
        "nedorucene": vstupy / nedorucene_mod.SOUBOR,
        "novi": vstupy / novi_mod.SOUBOR,
        "vypisy": vstupy / "vypisy",
        "registr": vstupy / "registr",
        # Výpisy, které už prošly programem na obědy, leží v archivu.
        "vypisy_obedu": [vstupy / "archiv", vstupy / "aktualni"],
        "pamet": vystupy / "pamet.json",
        "cil": vystupy / "payments",
    }


# Zámek běhu je v modulu zamek (systémový na Windows a Macu, v prohlížeči
# ho drží stránka). Jména tady zůstávají kvůli hlídači a testům.
Zamceno = zamek_mod.Zamceno


def zamek_behu(slozka: Path):
    """Zámek běhu nad složkou výstupů, viz `zamek.zamek_behu`."""
    return zamek_mod.zamek_behu(slozka)


def main(data: Path | None = None, dnes: date | None = None, zdroj=None,
         tisk=print, ted: datetime | None = None,
         zamknout: bool = True) -> payments.Vysledek:
    """`zamknout=False` jen pro hlídače, který zámek drží sám i při zápisu stavu."""
    data = data or koren_dat()
    if not zamknout:
        return _main(data, dnes, zdroj, tisk, ted)
    with zamek_behu(data / "vystupy"):
        return _main(data, dnes, zdroj, tisk, ted)


def _main(data, dnes, zdroj, tisk, ted) -> payments.Vysledek:
    ted = ted or datetime.now()
    dnes = dnes or ted.date()
    c = cesty(data)
    c["vypisy"].mkdir(parents=True, exist_ok=True)
    c["seznamy"].mkdir(parents=True, exist_ok=True)

    upravene = []
    if not c["hotovost"].exists():
        hotovost_mod.vytvor_vzor(c["hotovost"])
        upravene.append(c["hotovost"])
    if not c["akce"].exists():
        akce_mod.vytvor_vzor(c["akce"])
        raise Chyba(f"Založil jsem vzor {c['akce']}.\nJe v něm všech jedenáct "
                    f"kategorií s navrženými SS. Doplň částky a splatnosti "
                    f"a spusť znovu.")

    # Zálohy, které nechají úpravy starého akce.xlsx vedle, zapsal běh sám:
    # hlídač je proto nesmí příště brát jako změnu vstupů.
    zalohy_pred = set(c["akce"].parent.glob("akce-pred-*.xlsx"))
    if akce_mod.doplnit_cenik(c["akce"]):
        upravene.append(c["akce"])
        tisk(f"Do {c['akce'].name} jsem doplnil list {akce_mod.LIST_CENIK} o návrh "
             f"částek, které nejsou obědy. Původní sešit je vedle jako záloha.")
    if akce_mod.doplnit_sloupce(c["akce"]):
        upravene.append(c["akce"])
        tisk(f"Do {c['akce'].name} jsem doplnil nadpisy sloupců, které ve starém sešitu "
             f"chyběly (datum a místo akce, tabulky po třídách, záloha). "
             f"Původní sešit je vedle jako záloha.")
    if akce_mod.rozdelit_ucebnice(c["akce"]):
        upravene.append(c["akce"])
        tisk(f"V {c['akce'].name} jsem rozdělil učebnice na ČJL a ZSV a do listu "
             f"{akce_mod.LIST_NASTAVENI} přidal řádek pro složku s kopií tabulek "
             f"učebnic. Původní sešit je vedle jako záloha.")
    upravene += sorted(set(c["akce"].parent.glob("akce-pred-*.xlsx")) - zalohy_pred)
    konf = akce_mod.nacti(c["akce"])
    soubor_registru = registr_mod.exporty(c["registr"])
    if not c["nedorucene"].exists():
        upravene.append(c["nedorucene"])      # registr ho založí prázdný
    if not c["novi"].exists():
        upravene.append(c["novi"])            # novi_zaci ho založí prázdný
    # Noví žáci a chybějící evidenční čísla ze sešitu jako u obědů
    # (rozhodnutí 23. 11.: opravy exportu jen v novi-zaci.xlsx).
    registr = registr_mod.nacti(soubor_registru, nedorucene=c["nedorucene"],
                                novi=c["novi"])
    novi_mod.vypis(registr.novi, tisk=tisk)
    # Hranice s obědy: kaskáda bere jména, třídy, VS a jména zástupců,
    # vyřazené adresy (nedorucene) na ni nemají vliv.
    reg_obedy = registr_kaskady(registr)
    pamet = (Pamet.z_json(c["pamet"].read_text(encoding="utf-8"))
             if c["pamet"].exists() else Pamet())
    reg_obedy.naucene = dict(pamet.naucene)
    # Třídy, které vedou obědy (Klamovka), ze stavu evidence obědů. Učebnice
    # se třídami „všechny“ berou jen je (otázka 16) a platba bez SS za dítě
    # ze Stodůlek není stravné (otázka 15). Bez stavu jako dřív.
    tridy_obedu = evidence.tridy_ze_stavu(data)
    reg_obedy_tridy = None
    if tridy_obedu:
        reg_obedy_tridy = registr_kaskady(registr_mod.jen_tridy(registr, tridy_obedu))
        reg_obedy_tridy.naucene = dict(pamet.naucene)
    seznamy = ucastnici.nacti_vse(konf, c["seznamy"], registr, tridy_obedu)

    varovani_vypisu = []
    if zdroj is None:
        slozky = [c["vypisy"], *c["vypisy_obedu"]]
        dalsi = slozka_vypisu(konf)
        if dalsi is not None:
            if dalsi.is_dir():
                slozky.append(dalsi)
            else:
                # Nezakládá se: překlep v cestě by výpisy hledal jinde.
                varovani_vypisu.append(
                    f"Složka výpisů {dalsi} neexistuje, čtu jen místní výpisy. Oprav "
                    f"cestu v akce.xlsx, list Nastavení, řádek {akce_mod.KLIC_VYPISY_ZE_SLOZKY}.")
        zdroj = SlozkyVypisu(slozky)
    zaznamy = zdroj.platby()
    slozka = slozka_vypisu(konf)
    if slozka is not None and not varovani_vypisu and hasattr(zdroj, "nepouzite"):
        # Ve složce, kam Eva ukládá výpisy, je vidět i PDF nebo CSV místo Excelu.
        try:
            for f in sorted(slozka.iterdir()):
                if f.is_file() and f.suffix.lower() in MIMO_EXCEL:
                    zdroj.nepouzite.append((f.name, "není výpis v Excelu (.xlsx)"))
        except OSError:
            pass
    for v in varovani_vypisu:
        tisk(f"  ⚠ {v}")
    if not zaznamy:
        raise Chyba(f"Nenašel jsem žádný bankovní výpis. Ulož výpisy (.xlsx) "
                    f"do {c['vypisy']}.")
    hotove = hotovost_mod.nacti(c["hotovost"])

    cil = c["cil"]
    cil.mkdir(parents=True, exist_ok=True)
    soubor_rozhodnuti = cil / "rozhodnuti.json"
    rozhodnuti = (json.loads(soubor_rozhodnuti.read_text(encoding="utf-8"))
                  if soubor_rozhodnuti.exists() else {})
    zmen = vystupy.nacti_rozhodnuti(cil / "nezarazene.xlsx", rozhodnuti)
    if zmen:
        # Rozhodnutí se ukládají hned, ať se neztratí, ani kdyby výstupy
        # níž spadly (třeba na otevřený soubor).
        if soubor_rozhodnuti.exists():
            shutil.copy2(soubor_rozhodnuti, cil / "rozhodnuti-zaloha.json")
        soubor_rozhodnuti.write_text(json.dumps(rozhodnuti, ensure_ascii=False, indent=2),
                                     encoding="utf-8")

    vysl = payments.zpracuj(zaznamy, hotove, konf, seznamy, registr, reg_obedy,
                            pamet, rozhodnuti, reg_obedy_tridy=reg_obedy_tridy)
    vysl.upravene_vstupy = upravene
    cerstvost = vystupy.popis_cerstvosti(ted, getattr(zdroj, "pokryti_do", None))

    # ── výstupy pro studijní oddělení ───────────────────────────────
    slozka_akci = cil / "akce"
    vyprazdni_slozku(slozka_akci)
    slozka_akci.mkdir()
    for va in vysl.akce.values():
        vystupy.uloz_akci(va, slozka_akci / f"{vystupy.slug(va.akce.nazev)}.xlsx", dnes,
                          stav=cerstvost)
    vystupy.uloz_souhrn(vysl, cil / "souhrn-akci.xlsx", dnes)
    vystupy.uloz_frontu(vysl, cil / "nezarazene.xlsx", konf, seznamy, rozhodnuti)

    upominky = cil / "upominky"
    vyprazdni_slozku(upominky)
    (upominky / "prilohy").mkdir(parents=True)
    (upominky / "maily").mkdir()
    koncepty = vystupy.koncepty_upominek(vysl, konf, dnes, nacti_podpis(data))
    bez_qr = []
    for stav, a, k in koncepty:
        priloha = upominky / "prilohy" / k.priloha
        potiz = karticka_akce.uloz(stav, a, priloha, vs=stav.ucastnik.vs)
        if potiz:
            bez_qr.append(potiz)
        uloz_eml(k, priloha, upominky / "maily" / nazev_eml(k.priloha))
    uloz_koncepty([k for _, _, k in koncepty], upominky / "koncepty.xlsx")
    nedorucene_mod.uloz(registr.nedorucene, upominky / "vadne-adresy.txt")

    # ── výstup pro ekonomku, samostatně ─────────────────────────────
    (cil / "ekonomka").mkdir(exist_ok=True)
    vystupy.uloz_ekonomku(vysl, konf, cil / "ekonomka" / "prehled-akci.xlsx", dnes,
                          stav=cerstvost)

    _souhrn(vysl, konf, seznamy, zdroj, hotove, koncepty, bez_qr, zmen, dnes, cil, tisk)
    nedorucene_mod.vypis(registr.nedorucene, tisk=lambda t: tisk(f"  {t}"),
                         soubor="upominky\\vadne-adresy.txt")
    # Až za souhrnem, ať upozornění na sdílenou složku nezapadne nad ním.
    neulozene = _kopie_tabulek(vysl, konf, slozka_akci, tisk)
    neulozene += _tabulky_po_tridach(vysl, slozka_akci, dnes, tisk, stav=cerstvost)
    vysl.neulozene = neulozene
    text = text_stavu(cerstvost, zdroj, vysl,
                      varovani_vypisu + list(getattr(zdroj, "varovani", [])))
    zapis_stav(cil / SOUBOR_STAVU, text, tisk)
    for slozka in sorted({va.akce.slozka_po_tridach for va in vysl.akce.values()
                          if va.akce.slozka_po_tridach}):
        try:
            existuje = Path(slozka).is_dir()
        except OSError:
            existuje = False     # nepřístupný OneDrive ohlásily už tabulky
        if existuje and not zapis_stav(Path(slozka) / SOUBOR_STAVU, text, tisk):
            vysl.neulozene.append(f"{SOUBOR_STAVU} v {Path(slozka).name}")
    # Odložené výstupy do vystupy\\_stare a tam smazat, co je starší
    # než 14 dní. Až po úspěšném běhu, úklid nesmí shodit hotovou práci.
    uklid_stare(data / "vystupy")
    return vysl


SOUBOR_STAVU = "STAV.txt"
# Co Eva omylem stáhne z George místo Excelu.
MIMO_EXCEL = {".pdf", ".csv", ".xls", ".txt", ".xml", ".abo", ".gpc", ".ods"}


def slozka_vypisu(konf) -> Path | None:
    """Složka výpisů na OneDrivu z listu Nastavení, nebo None."""
    cesta = konf.nastaveni.vypisy_ze_slozky
    return Path(cesta) if cesta else None


def text_stavu(stav: str, zdroj, vysl, varovani=()) -> str:
    """STAV.txt pro Evu: jen počty a názvy souborů, žádná jména ani účty rodičů."""
    pr = payments.pocty(vysl)["převody"]
    radky = [f"Payments, {stav}",
             f"výpisů použito: {getattr(zdroj, 'souboru', '?')}",
             f"plateb ve frontě (čekají na člověka): {pr['nezařazené'] + pr['akce bez žáka']}"]
    # Akce se sdílenou složkou (Eva, třídní): kolik čeká právě u ní a proč
    # může být její tabulka prázdná (třída chybí v exportu). Varování
    # seznamu nesou jen počty, třídy a názvy souborů, žádná jména.
    sdilene = [va for va in getattr(vysl, "akce", {}).values()
               if getattr(va.akce, "slozka_po_tridach", "")]
    radky += [f"z toho k akci {va.akce.nazev} (chybí žák): {len(va.bez_zaka)}"
              for va in sdilene]
    varovani = list(varovani) + [v for va in sdilene
                                 for v in getattr(va.seznam, "varovani", [])]
    nepouzite = getattr(zdroj, "nepouzite", [])
    if nepouzite:
        radky.append("")
        radky.append("Tyto soubory jsem nepoužil:")
        radky += [f"  {soubor}: {duvod}" for soubor, duvod in nepouzite]
    neulozene = getattr(vysl, "neulozene", [])
    if neulozene:
        radky.append("")
        radky += [f"Pozor: tabulku {n} jsem neuložil (je u někoho otevřená nebo složka "
                  f"nejde zapsat). Zkusím to znovu při dalším hlídání." for n in neulozene]
    if varovani:
        radky.append("")
        radky += [f"Pozor: {v}" for v in varovani]
    return "\r\n".join(radky) + "\r\n"


def zapis_stav(cesta: Path, text: str, tisk) -> bool:
    """Bezpečně jako tabulky: celý nový soubor, pak přejmenování."""
    return _sdilena_tabulka(cesta, lambda p: p.write_text(text, encoding="utf-8"), tisk)


def _kopie_tabulek(vysl, konf, slozka_akci, tisk) -> list:
    """Tabulky učebnic i do sdílené složky pro kancelář (sdílení C).

    Složku program nezakládá: překlep v cestě by tabulky ukládal mimo
    OneDrive a kancelář by měla staré. Nepovedená kopie běh neshodí,
    výstupy ve složce vystupy jsou hotové; jen se to řekne.
    """
    cesta = konf.nastaveni.kopie_tabulek
    if not cesta:
        return []
    cil = Path(cesta)
    if not cil.is_dir():
        tisk(f"  ⚠ Složka pro sdílené tabulky učebnic {cil} neexistuje, nic jsem "
             f"tam neuložil. Oprav cestu v akce.xlsx, list Nastavení.")
        return []
    selhalo = []
    ulozeno, otevrene = 0, []
    for va in vysl.akce.values():
        if not va.akce.je_ucebnice:
            continue
        nazev = f"{vystupy.slug(va.akce.nazev)}.xlsx"
        try:
            shutil.copy2(slozka_akci / nazev, cil / nazev)
            ulozeno += 1
        except PermissionError:
            otevrene.append(nazev)
        except OSError as e:
            # OneDrive nejede, dlouhá cesta, cíl je přímo vystupy\akce…
            tisk(f"  ⚠ Tabulku {nazev} jsem do sdílené složky neuložil: {e}")
            selhalo.append(nazev)
    if ulozeno:
        tisk(f"  Tabulky učebnic ve sdílené složce: {ulozeno} ({cil})")
    if otevrene:
        tisk(f"  ⚠ Ve sdílené složce je otevřená tabulka {', '.join(otevrene)}, "
             f"zůstala stará. Ať ji zavřou a spusť Payments znovu.")
    return selhalo + otevrene


def _nazev_tridy(trida: str) -> str:
    """Bez teček, oddělovačů cest a rezervovaných názvů Windows."""
    nazev = vystupy.slug(trida).replace("-", "").upper()
    if not nazev:
        raise ValueError(f"Třída {trida!r} nemá bezpečný název složky.")
    if nazev in {"EKONOMKA", "CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(10)),
                 *(f"LPT{i}" for i in range(10))}:
        nazev = "TRIDA_" + nazev
    return nazev


def _odkaz(p: Path) -> bool:
    """Symbolický odkaz nebo junction (Windows), přes které by se psalo jinam."""
    return p.is_symlink() or getattr(p, "is_junction", lambda: False)()


def _sdilena_tabulka(cesta, zapis, tisk) -> bool:
    """Nejprve celý nový soubor, pak přejmenování. Chyba zachová původní.

    Dočasný soubor leží přímo v cílové složce (přejmenování tak zůstane
    v jedné složce) a začíná `~$`, takže ho OneDrive nesynchronizuje.
    Úklid je oddělený: když selže až po přejmenování, tabulka uložená je.
    """
    docasna = None
    try:
        if _odkaz(cesta.parent) or _odkaz(cesta):
            raise OSError("složka nebo soubor je symbolický odkaz nebo junction")
        cesta.parent.mkdir(exist_ok=True)
        fd, jmeno = tempfile.mkstemp(prefix="~$", suffix=cesta.suffix, dir=cesta.parent)
        os.close(fd)
        docasna = Path(jmeno)
        zapis(docasna)
        docasna.replace(cesta)
        return True
    except PermissionError:
        tisk(f"  ⚠ Tabulka {cesta} je otevřená nebo do ní nelze zapisovat, "
             "zůstala stará. Zavři ji a spusť Payments znovu.")
    except (OSError, Chyba) as e:
        tisk(f"  ⚠ Tabulku {cesta} jsem do sdílené složky neuložil: {e}")
    finally:
        if docasna is not None:
            try:
                docasna.unlink(missing_ok=True)
            except OSError:
                pass
    return False


def _tabulky_po_tridach(vysl, slozka_akci, dnes, tisk, stav: str = "") -> list:
    """Volba patří jednotlivé akci. Kořen OneDrivu musí připravit škola.

    Vrátí názvy tabulek, které se do sdílené složky uložit nepovedlo.
    """
    selhalo = []
    for va in vysl.akce.values():
        if not va.akce.slozka_po_tridach:
            continue
        cil = Path(va.akce.slozka_po_tridach)
        try:
            existuje = cil.is_dir()
        except OSError as e:
            tisk(f"  ⚠ Složku pro tabulky akce {va.akce.nazev} {cil} nelze otevřít: {e}")
            continue
        if not existuje:
            tisk(f"  ⚠ Složka pro tabulky akce {va.akce.nazev} {cil} neexistuje, "
                 "nic jsem tam neuložil. Oprav cestu v akce.xlsx, list Akce.")
            continue
        nazev = vystupy.slug(va.akce.nazev)
        cela = _sdilena_tabulka(cil / "ekonomka" / f"{nazev}.xlsx",
                               lambda p: shutil.copy2(slozka_akci / f"{nazev}.xlsx", p), tisk)
        if not cela:
            selhalo.append(f"ekonomka/{nazev}.xlsx")
        # „1. a“ a „1.A“ je táž třída, jinak by se jejich složky srazily.
        tridy = sorted({akce_mod.normalizuj_tridu(u.trida) for u in va.seznam.ucastnici})
        podle_slozky = {}
        for trida in tridy:
            try:
                slozka = _nazev_tridy(trida)
            except ValueError as e:
                tisk(f"  ⚠ Tabulku třídy akce {va.akce.nazev} v {cil} neukládám: {e}")
                continue
            podle_slozky.setdefault(slozka, []).append(trida)
        slozky = {s: t[0] for s, t in podle_slozky.items() if len(t) == 1}
        kolize = {s for s, t in podle_slozky.items() if len(t) > 1}
        for slozka in sorted(kolize):
            tisk(f"  ⚠ Tabulku akce {va.akce.nazev} v {cil / slozka} neukládám: "
                 f"různé třídy {', '.join(podle_slozky[slozka])} mají stejný název "
                 "složky. Sjednoť zápis třídy v seznamu.")
        ulozeno = 0
        for slozka, trida in slozky.items():
            if _sdilena_tabulka(cil / slozka / f"{nazev}-{slozka}.xlsx",
                               lambda p: vystupy.uloz_akci(va, p, dnes, trida=trida, stav=stav),
                               tisk):
                ulozeno += 1
            else:
                selhalo.append(f"{slozka}/{nazev}-{slozka}.xlsx")
        # Jen přesný název naší tabulky v podsložce zaniklé třídy.
        # Cizí soubory, podsložky a symbolické odkazy se nemění. Windows
        # i macOS nerozlišují velikost písmen: složka „1a“ je aktivní „1A“.
        aktivni = {s.upper() for s in (*slozky, *kolize, "ekonomka")}
        try:
            podslozky = list(cil.iterdir())
        except OSError as e:
            tisk(f"  ⚠ Staré tabulky akce {va.akce.nazev} v {cil} nelze projít: {e}")
            podslozky = []
        for slozka in podslozky:
            velke = slozka.name.upper()
            if (velke in aktivni
                    or not re.fullmatch(r"(?:[A-Z0-9]+|TRIDA_[A-Z0-9]+)", velke)):
                continue
            stara = slozka / f"{nazev}-{velke}.xlsx"
            # Chyba jedné podsložky (práva, OneDrive) úklid ostatních nezastaví.
            try:
                if (_odkaz(slozka) or not slozka.is_dir()
                        or _odkaz(stara) or not stara.is_file()):
                    continue
                stara.unlink()
            except OSError as e:
                tisk(f"  ⚠ Starou tabulku {stara} jsem nesmazal: {e}")
        tisk(f"  Tabulky akce {va.akce.nazev} v {cil}: uloženo {ulozeno} tříd "
             f"z {len(tridy)}, celá tabulka pro ekonomku: {'ano' if cela else 'ne'}.")
    return selhalo


def _souhrn(vysl, konf, seznamy, zdroj, hotove, koncepty, bez_qr, zmen, dnes, cil,
            tisk) -> None:
    """Na obrazovku jen počty. Jména jsou v souborech, ne v okně."""
    pocty = payments.pocty(vysl)
    pr, ho = pocty["převody"], pocty["hotovost"]
    tisk(f"\n── Payments, stav k {dnes.day}. {dnes.month}. {dnes.year} ──")
    tisk(f"  výpisů přečteno:          {getattr(zdroj, 'souboru', '?')}")
    tisk(f"  příchozích plateb:        {sum(pr.values())}"
         + (f" (a {vysl.mimo_obdobi} mimo období)" if vysl.mimo_obdobi else ""))
    tisk(f"    stravné (vedou obědy):  {pr[payments.STRAVNE]}")
    tisk(f"    k akci i se žákem:      {pr['akce se žákem']}")
    tisk(f"    k akci, chybí žák:      {pr['akce bez žáka']}")
    tisk(f"    nezařazené:             {pr['nezařazené']}")
    if pr[payments.JINE]:
        tisk(f"    jiné (rozhodnuto):      {pr[payments.JINE]}")
    chybna = sum(ho.values()) - ho["akce se žákem"]
    tisk(f"  hotovost:                 {len(hotove)} zápisů"
         + (f", {chybna} s chybou (jsou ve frontě)" if chybna else ""))
    if zmen:
        tisk(f"  z fronty převzato:        {zmen} rozhodnutí")
    tisk(f"  upomínek připraveno:      {len(koncepty)}"
         + (f", z toho bez e-mailu {sum(1 for _, _, k in koncepty if not k.komu)}"
            if any(not k.komu for _, _, k in koncepty) else ""))
    if bez_qr:
        tisk(f"  ⚠ příloh bez QR platby:   {len(bez_qr)} — {bez_qr[0]}")
    varovani = list(konf.varovani)
    for s in seznamy.values():
        varovani += s.varovani
    nezname = {sl for a in konf.platebni for sl in a.slova} - parovani.SLOVA_PROTI \
        - parovani.ZKRATKY_PROTI
    if nezname:
        varovani.append(f"slova {', '.join(sorted(nezname))} program na obědy nezná; "
                        f"platby bez SS s nimi zůstanou u obědů. Nová akce potřebuje SS.")
    if getattr(zdroj, "preskocene", None):
        varovani.append(f"{len(zdroj.preskocene)} souborů ve složce výpisů není výpis")
    if vysl.rozhodnuti_bez_platby:
        varovani.append(f"{vysl.rozhodnuti_bez_platby} rozhodnutí ve frontě se týká "
                        f"platby, kterou teď nevidím")
    varovani += payments.napoveda_neznamych_ss(vysl)
    for v in varovani:
        tisk(f"  ⚠ {v}")
    tisk(f"\nVýstupy: {cil}")
    tisk(f"Pro ekonomku zvlášť: {cil / 'ekonomka'}")
    tisk("Nic se neodeslalo. Upomínky jsou ve složce upominky\\maily, dvojklik je otevře.")


if __name__ == "__main__":
    for proud in (sys.stdout, sys.stderr):
        try:
            proud.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    print("Payments GMVV — platby za akce")
    try:
        main()
        raise SystemExit(0)
    except Chyba as e:
        print(f"\nCHYBA: {e}")
        raise SystemExit(1)
    except KeyboardInterrupt:
        print("\nPřerušeno.")
        raise SystemExit(1)
