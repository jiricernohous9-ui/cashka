"""Dořešení fronty: propíše do evidence to, co Fína ve frontě rozhodla.

Bez tohohle kroku je fronta slepá ulička. Běh ji vygeneruje, Fína
vyplní, kdo to je, a nic se nestane: peníze nedorazí na účet žáka,
zůstane dlužníkem a příští měsíc dostane další upomínku za něco, co
dávno zaplatil.

Spouští se **opakovaně**. Fína nevyplní frontu najednou, takže se
pamatuje, které platby už byly připsané, a podruhé se nezapočítají.
Kdyby se počítaly znovu, měl by žák dvojnásobek.

Co která odpověď znamená:

| kde | vyplněné jméno | prázdno |
|---|---|---|
| K dořešení, Sporné | platba patří jemu, připsat | nechat ve frontě, příště znovu |
| Vyloučené | nejsou to obědy, ale žáka znám → připsat | potvrzuje vyloučení |
| Žák tu už není | je to náš žák pod jiným zápisem → připsat | peníze se nejspíš vrací, znovu se připomene |

Potvrzené vyloučení se k účtu zapamatuje jen tehdy, když platba sama
nic neříkala. Když ji vyřadil SS jiné akce nebo slovo o kurzu, prázdné
políčko o účtu nic nevypovídá: rodič platí z téhož účtu obědy i akce
a označit ho jako „ne-obědy" by mu vyřadilo i stravné. S Payments by
se to stalo skoro každému rodiči.

Spuštění:
    .venv/bin/python src/dores.py <měsíc>
"""
import json
import shutil
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import fronta_excel           # noqa: E402
import jmena_jidelny          # noqa: E402
import maily as maily_mod     # noqa: E402
import nedorucene as nedorucene_mod  # noqa: E402
import novi_zaci as novi_mod  # noqa: E402
import parovani               # noqa: E402
import prehled as prehled_mod # noqa: E402
import registr as registr_mod # noqa: E402
import stav_uctu              # noqa: E402
from evidence import MESICE, Evidence, rozpoznej_mesic  # noqa: E402
from fronta import Pamet      # noqa: E402
from eml import QR_CID, nazev_eml, uloz_eml  # noqa: E402
from karticka import uloz_karticku     # noqa: E402
from prostredi import (Chyba, koren_dat, uklid_stare,  # noqa: E402
                       vyprazdni_slozku)

DATA = koren_dat()
VSTUPY, VYSTUPY = DATA / "vstupy", DATA / "vystupy"
REGISTR = VSTUPY / "registr"
STAV = VYSTUPY / "stav-2026-27.json"
PAMET = VYSTUPY / "pamet.json"
JMENA_JIDELNY = VYSTUPY / "jmena-z-jidelny.json"
OBDOBI = "září 2026 - červen 2027"


def _uz_pripsane(cil: Path) -> dict:
    """Platby, které se v tomhle měsíci už započítaly, a kolik."""
    zaznam = cil / "dopsano.json"
    if not zaznam.exists():
        return {}
    return json.loads(zaznam.read_text(encoding="utf-8"))


def klice_polozek(polozky) -> list:
    """Klíč každé položky fronty pro záznam o tom, co už je vyřízené.

    Dřív to bylo číslo účtu. Jenže rodič platí z jednoho účtu obědy
    i akce: potvrzené vyloučení platby za kurz pak zablokovalo jeho
    obědovou platbu z téhož měsíce, když ji Fína vyplnila až napodruhé,
    a peníze se žákovi nepřipsaly. Klíč je proto platba, ne účet.
    Pořadové číslo rozliší dvě jinak shodné platby.
    """
    videno, klice = Counter(), []
    for p in polozky:
        zaklad = (f"{p['list']}|{p['ucet']}|{p.get('datum', '')}|"
                  f"{p['castka']:.2f}")
        videno[zaklad] += 1
        klice.append(f"{zaklad}|{videno[zaklad]}")
    return klice


def vyrizeno(klic: str, ucet: str, hotovo: dict) -> bool:
    """Je položka už vyřízená? Záznam ze starší verze nesl jen účet."""
    return klic in hotovo or (bool(ucet) and ucet in hotovo)


def pripsano(klic: str, ucet: str, hotovo: dict) -> bool:
    """Dostal za tuhle položku už někdo peníze?

    Potvrzené vyloučení je taky vyřízené, ale peníze nikam nešly, takže
    žáka jde doplnit později. Záznam ze starší verze podle účtu se bere
    jako připsaný vždycky: jeden účet mohl mít připsanou platbu i
    vyloučenou a podle záznamu se to rozlišit nedá. Připsat podruhé je
    horší než nepřipsat.
    """
    if klic in hotovo:
        z = hotovo[klic]
        return not isinstance(z, dict) or bool(z.get("zak"))
    return bool(ucet) and ucet in hotovo


def chce_znovu(argv) -> bool:
    """Má se jen přegenerovat, i když ve frontě nic nového není?

    Podpis a text mailu se dají upravit až po běhu, ale měsíc už je
    zapsaný a spustit ho podruhé nejde. Bez tohohle by se podpis
    musel trefit napoprvé.
    """
    return "--znovu" in argv


def zpracuj_rozhodnuti(polozky, zaci: set, pamet: Pamet, hotovo: dict,
                       potvrdit_vyloucene: bool = True):
    """Projde vyplněnou frontu. Vrací (připsat, znovu, vyloučit, neznámí).

    `hotovo` se doplňuje na místě, ať se druhé spuštění nezapočítá.
    `potvrdit_vyloucene=False` (stránka Cashka): prázdné řádky listu Vyloučené
    nechá být. Stránka ten list neukazuje, prázdno tam tedy nikdo nepotvrdil.
    """
    pripsat, znovu, vyloucit, nezname = {}, 0, 0, []
    for p, klic in zip(polozky, klice_polozek(polozky)):
        rozhodnuti, ucet = p["rozhodnuti"], p["ucet"]
        if not rozhodnuti:
            # Prázdno u vyloučených je taky odpověď: potvrzuje, že to
            # obědy nejsou. K účtu se to zapamatuje, jen když platba
            # sama nic neříkala, viz úvod souboru.
            if (potvrdit_vyloucene and p["atribut"] == "vyloucene"
                    and not vyrizeno(klic, ucet, hotovo)):
                duvod = p.get("duvod", "")
                if not (duvod == parovani.DUVOD_NENI_OBED
                        or duvod.startswith(parovani.DUVOD_PAYMENTS)):
                    pamet.potvrd_neni_obed(ucet)
                hotovo[klic] = {"zak": None, "castka": 0.0}
                vyloucit += 1
            continue
        if pripsano(klic, ucet, hotovo):
            znovu += 1
            continue
        if rozhodnuti not in zaci:
            nezname.append(rozhodnuti)
            continue
        pripsat[rozhodnuti] = pripsat.get(rozhodnuti, 0) + p["castka"]
        pamet.potvrd_zaka(ucet, rozhodnuti)
        hotovo[klic] = {"zak": rozhodnuti, "castka": p["castka"]}
    return pripsat, znovu, vyloucit, nezname


def main(mesic: str, znovu: bool = False, potvrdit_vyloucene: bool = True) -> int:
    mesic = rozpoznej_mesic(mesic) or mesic
    if mesic not in MESICE:
        raise Chyba(f"Neznámý měsíc {mesic!r}. Použij jeden z: {', '.join(MESICE)}")
    if not STAV.exists():
        raise Chyba(f"Chybí {STAV}. Nejdřív musí proběhnout měsíční běh.")

    cil = VYSTUPY / mesic
    sesit = cil / f"fronta-{mesic}.xlsx"
    if not sesit.exists():
        raise Chyba(f"Chybí {sesit}.\nNejdřív musí proběhnout běh za {mesic}.")

    evidence = Evidence.z_json(STAV.read_text(encoding="utf-8"))
    pamet = Pamet.z_json(PAMET.read_text(encoding="utf-8")) if PAMET.exists() else Pamet()
    if mesic not in evidence.zapsane_mesice:
        raise Chyba(f"Měsíc {mesic} není v evidenci zapsaný, není k čemu "
                    f"přičítat. Nejdřív spusť měsíční běh.")

    # Registr hned na začátku, ať se noví žáci (nový export nebo sešit
    # novi-zaci.xlsx) dostanou do evidence dřív, než se čte fronta a
    # nesedící jména. Dřív se doplňovali až na konci, takže obědy ani
    # platbu novému žákovi přes dořešení připsat nešlo a musel se
    # opakovat celý měsíc (2. 11. 2026 u Fíny).
    cely_registr = registr_mod.nacti(
        registr_mod.exporty(REGISTR),
        nedorucene=VSTUPY / nedorucene_mod.SOUBOR,
        novi=VSTUPY / novi_mod.SOUBOR)
    zdroj_registr = registr_mod.jen_tridy(
        cely_registr, {z.trida for z in evidence.zaci.values()})
    novi_mod.vypis(getattr(zdroj_registr, "novi", None))
    pribyli, nejisti = evidence.doplni_nove(
        [(z.jmeno, z.trida) for z in zdroj_registr.zaci])
    if pribyli:
        print(f"Noví žáci v evidenci (začínají na nule): {len(pribyli)}")
        for j in pribyli:
            print(f"     {j}")
    if nejisti:
        print(f"⚠ {len(nejisti)} žáků vypadá jako přejmenování, nepřidal jsem je:")
        for j in nejisti:
            print(f"     {j}")
        print("  Když je to přejmenování, oprav jméno v tabulce stavu roku.")
        print("  Když je to opravdu nový žák, ozvi se Jiřímu.")

    polozky = fronta_excel.nacti_rozhodnuti(sesit)
    hotovo = _uz_pripsane(cil)
    # Příznak --znovu zvlášť: proměnná `znovu` níž je počet dřív
    # připsaných plateb a dřív ho přepsala, takže „Vyrobit maily znovu“
    # bez předchozího dořešení skončilo hláškou „nic nového“.
    vynutit = znovu
    pripsat, znovu, vyloucit, nezname = zpracuj_rozhodnuti(
        polozky, set(evidence.zaci), pamet, hotovo, potvrdit_vyloucene)

    # Obědy žáků, které jídelna napsala jinak a obsluha je přiřadila
    # v sešitu nesedících jmen.
    sesit_jmen = cil / f"nesedici-jmena-{mesic}.xlsx"
    soubor_obedu = cil / "obedy-dopsana.json"
    mapa_jmen = jmena_jidelny.nacti_mapu(JMENA_JIDELNY)
    hotove_obedy = jmena_jidelny.nacti_mapu(soubor_obedu)
    obedy, varovani_jmen = {}, []
    if sesit_jmen.exists():
        try:
            radky_jmen, stary = jmena_jidelny.nacti_sesit(sesit_jmen)
            stara_nabidka = (not stary and radky_jmen and
                             jmena_jidelny.chybi_v_nabidce(sesit_jmen, evidence.zaci))
            if stary:
                # Sešit z dřívější verze nemá výběr žáka, vyrobí se znovu.
                jmena_jidelny.vyrob_sesit(
                    [(r["jmeno"], r["pocet"], r["kc"]) for r in radky_jmen],
                    evidence.zaci, sesit_jmen)
                varovani_jmen.append(
                    f"Sešit nesedici-jmena-{mesic}.xlsx má teď výběr žáka ve "
                    f"sloupci E. Vyberte žáky, uložte, zavřete a spusťte "
                    f"dořešení znovu.")
            else:
                if stara_nabidka:
                    # Rozbalovátko ve sloupci E zná jen žáky z doby, kdy
                    # sešit vznikl. Vyrobí se znovu i s novými žáky,
                    # dosavadní výběry a poznámky zůstanou.
                    jmena_jidelny.vyrob_sesit(
                        [(r["jmeno"], r["pocet"], r["kc"]) for r in radky_jmen],
                        evidence.zaci, sesit_jmen,
                        vybery={r["jmeno"]: r["vyber"] for r in radky_jmen},
                        poznamky={r["jmeno"]: r["poznamka"] for r in radky_jmen})
                    varovani_jmen.append(
                        f"Sešit nesedici-jmena-{mesic}.xlsx nabízí ve sloupci E "
                        f"i nové žáky. Když je některé jméno nový žák, vyberte ho, "
                        f"uložte, zavřete a spusťte dořešení znovu.")
                obedy, varovani = jmena_jidelny.dores(
                    evidence, mesic, radky_jmen, mapa_jmen, hotove_obedy)
                varovani_jmen += varovani
        except PermissionError:
            raise Chyba(f"Sešit {sesit_jmen.name} je otevřený v Excelu. "
                        f"Zavřete ho a spusťte dořešení znovu.") from None

    def vypis_jmena():
        if obedy:
            print(f"  obědů z nesedících jmen: {sum(obedy.values())} "
                  f"(žáků {len(obedy)})")
        for v in varovani_jmen:
            print(f"  ⚠ {v}")

    if (not pripsat and not vyloucit and not znovu and not obedy and not vynutit
            and not pribyli):
        vypis_jmena()
        print(f"Ve frontě za {mesic} není nic nového k dořešení.")
        if znovu:
            print(f"({znovu} plateb už bylo připsáno dřív, znovu se nepočítají.)")
        if nezname:
            print(f"\n⚠ {len(nezname)} jmen není v evidenci, nepřipsáno:")
            for j in sorted(set(nezname)):
                print(f"     {j}")
            print("  Buď je to překlep, nebo žák, kterého evidence nemá.")
        return 0

    if pripsat or obedy or pribyli:
        # Záloha až tady, aby nevznikala při běhu, který nic nepřipisuje.
        # Obědy jsou v evidenci v paměti už přičtené, na disku zatím ne.
        shutil.copy2(STAV, VYSTUPY / f"stav-zaloha-pred-doresenim-{mesic}.json")
    if pripsat:
        evidence.pripis_platby(mesic, pripsat)

    # Kartičky a koncepty se dělají znovu celé: připsáním se někdo
    # přestal být dlužníkem a někomu se změnila částka.
    maily_zaku, vs_zaku = maily_mod.adresar(zdroj_registr.zaci)

    karticky = cil / "karticky"
    vyprazdni_slozku(karticky)
    karticky.mkdir(parents=True)

    podpis = maily_mod.nacti_podpis(DATA)
    koncepty = maily_mod.koncepty(evidence, maily_zaku, mesic=mesic,
                                  typ=maily_mod.NEDOPLATEK, vs_zaku=vs_zaku,
                                  podpis=podpis)
    maily_slozka = cil / "maily"
    vyprazdni_slozku(maily_slozka)
    maily_slozka.mkdir(parents=True)
    bez_qr = []
    for k in koncepty:
        priloha = karticky / k.priloha
        vs = maily_mod.najdi_v_adresari(vs_zaku, k.zak, evidence.stav(k.zak), "")
        potiz = uloz_karticku(evidence.stav(k.zak), priloha, obdobi=OBDOBI, vs=vs)
        qr, potiz_qr = maily_mod.qr_upominky(k, vs)
        if potiz or potiz_qr:
            bez_qr.append("; ".join(x for x in (potiz, potiz_qr) if x))
        uloz_eml(k, priloha, maily_slozka / nazev_eml(k.priloha),
                 html=maily_mod.telo_html(k.telo, podpis, qr_cid=QR_CID if qr else ""),
                 qr_png=qr)
    maily_mod.uloz_koncepty(koncepty, cil / f"koncepty-{mesic}.xlsx")
    prehled_mod.uloz_prehled(evidence, cil / f"kontrola-{mesic}.xlsx", mesic=mesic)

    STAV.write_text(evidence.do_json(), encoding="utf-8")
    PAMET.write_text(pamet.do_json(), encoding="utf-8")
    (cil / "dopsano.json").write_text(
        json.dumps(hotovo, ensure_ascii=False, indent=2), encoding="utf-8")
    if obedy:
        jmena_jidelny.uloz_mapu(soubor_obedu, hotove_obedy)
        jmena_jidelny.uloz_mapu(JMENA_JIDELNY, mapa_jmen)

    if (znovu or vynutit) and not pripsat:
        print(f"── {mesic}: maily a kartičky vyrobené znovu ──")
        print("  (ve frontě nebylo nic nového, jen se přegenerovaly výstupy)")
    print(f"── dořešení {mesic} ──" if pripsat or vyloucit else "")
    print(f"  připsáno žákům:        {len(pripsat)} "
          f"({sum(pripsat.values()):,.0f} Kč)".replace(",", " "))
    if vyloucit:
        print(f"  potvrzeno jako ne-obědy: {vyloucit}")
    if znovu:
        print(f"  přeskočeno (už připsáno): {znovu}")
    if nezname:
        print(f"  ⚠ jmen mimo evidenci:  {len(nezname)}")
        for j in sorted(set(nezname)):
            print(f"       {j}")
    vypis_jmena()
    print(f"  upomínek nově:         {len(koncepty)}")
    if bez_qr:
        print(f"  ⚠ upomínek bez QR platby: {len(bez_qr)}, {bez_qr[0]}")
    nedorucene_mod.uloz(zdroj_registr.nedorucene, cil / "vadne-adresy.txt")
    nedorucene_mod.vypis(zdroj_registr.nedorucene, tisk=lambda t: print(f"  {t}"))
    # Připsáním se mění i zůstatky ve stavu účtu přihlášeným rodinám.
    stav_uctu.v_behu(DATA, evidence, zdroj_registr, mesic, cil, podpis)
    print()
    print(f"Kartičky a koncepty přepsané: {cil}")
    print("Frontu můžeš vyplňovat dál, tenhle krok jde spustit znovu.")
    # Odložené výstupy do vystupy\\_stare a tam smazat, co je starší
    # než 14 dní. Až po úspěšném běhu, úklid nesmí shodit hotovou práci.
    uklid_stare(VYSTUPY)
    return 0


if __name__ == "__main__":
    for proud in (sys.stdout, sys.stderr):
        try:
            proud.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    if len(sys.argv) < 2:
        print(f"Použití: python src/dores.py <měsíc>\nMěsíce: {', '.join(MESICE)}")
        raise SystemExit(2)
    try:
        raise SystemExit(main(sys.argv[1], znovu=chce_znovu(sys.argv[1:])))
    except Chyba as e:
        print(f"\nCHYBA: {e}")
        raise SystemExit(1)
