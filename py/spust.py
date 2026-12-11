"""Měsíční běh agendy obědů.

Spustí celý řetěz: načte bankovní výpis a výkaz od jídelny, spáruje
platby k žákům, zapíše měsíc do evidence, vyrobí kartičky a připraví
koncepty mailů.

Nic neodesílá a nic nepřepisuje bez zálohy. Výsledky skončí ve složce
`vystupy/<měsíc>/`, odkud si je člověk projde a teprve pak s nimi něco
udělá.

Spuštění:
    .venv/bin/python src/spust.py září
"""
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import akce as akce_mod       # noqa: E402
import beh                    # noqa: E402
import bilance as bilance_mod # noqa: E402
import fronta_excel           # noqa: E402
import jidelna                # noqa: E402
import jmena_jidelny          # noqa: E402
import maily as maily_mod     # noqa: E402
import nedorucene as nedorucene_mod  # noqa: E402
import prehled as prehled_mod # noqa: E402
import novi_zaci as novi_mod  # noqa: E402
import registr as registr_mod # noqa: E402
import stav_uctu              # noqa: E402
import vypis                  # noqa: E402
from evidence import MESICE, Evidence, mesic_z_textu, rozpoznej_mesic  # noqa: E402
from fronta import Pamet      # noqa: E402
from eml import QR_CID, nazev_eml, uloz_eml  # noqa: E402
from karticka import uloz_karticku     # noqa: E402
from mereni_plne import registr_kaskady # noqa: E402
from prostredi import (Chyba, jediny_soubor, koren_dat,  # noqa: E402
                       uklid_stare, vyprazdni_slozku,
                       zprava_o_chybejicich_vstupech)

DATA = koren_dat()
VSTUPY, VYSTUPY = DATA / "vstupy", DATA / "vystupy"
# Soubory k právě zpracovávanému měsíci. Jedna složka, dva soubory,
# žádné hádání, který výpis je ten správný. Po úspěšném běhu se
# přesunou do archivu, aby se tentýž měsíc nezpracoval dvakrát.
AKTUALNI = VSTUPY / "aktualni"
ARCHIV = VSTUPY / "archiv"
# Export z Bakalářů. Vlastní složka, protože na rozdíl od výpisu
# a výkazu se nemění každý měsíc a nepatří do archivu.
REGISTR = VSTUPY / "registr"
# Konfigurace akcí pro Payments. Když existuje, obědy z ní vědí, která
# slova a částky patří akcím, a nezapočtou platbu za kurz jako stravné.
AKCE = VSTUPY / "akce.xlsx"
STAV = VYSTUPY / "stav-2026-27.json"
PAMET = VYSTUPY / "pamet.json"
JMENA_JIDELNY = VYSTUPY / "jmena-z-jidelny.json"
OBDOBI = "září 2026 - červen 2027"


def _jediny(vzory, popis: str, slozka: Path | None = None) -> Path:
    try:
        return jediny_soubor(slozka or AKTUALNI, vzory, popis)
    except Chyba as e:
        raise Chyba(str(e) + zprava_o_chybejicich_vstupech(DATA)) from None


def _zeptej_se_na_mesic(obdobi) -> str:
    """Zeptá se, který měsíc se zpracovává. Nikdo nepíše háčky.

    Návrh se bere z období na výkazu od jídelny, takže obvykle stačí
    zmáčknout Enter. Když se měsíc z výkazu vyčíst nedá, vybírá se
    číslem ze seznamu.
    """
    navrh = mesic_z_textu(obdobi)
    if navrh:
        print(f"\nVýkaz od jídelny je za: {obdobi}")
        odpoved = input(f"Zpracovat {navrh}? Potvrď Enterem, jinak napiš n: ")
        if odpoved.strip().lower() in ("", "a", "ano", "y"):
            return navrh
        print("Dobře, vyber měsíc ze seznamu.")
    elif obdobi:
        print(f"\nZ výkazu jsem vyčetl období {obdobi!r}, ale školní měsíc v něm nepoznávám.")
    else:
        print("\nVe výkazu od jídelny nevidím, za jaké je období.")

    print()
    for i, m in enumerate(MESICE, start=1):
        print(f"  {i}. {m}")
    while True:
        volba = input("Číslo měsíce (nebo Enter pro konec): ").strip()
        if not volba:
            raise Chyba("Běh zrušen, měsíc nevybrán.")
        if volba.isdigit() and 1 <= int(volba) <= len(MESICE):
            return MESICE[int(volba) - 1]
        print(f"Napiš číslo 1 až {len(MESICE)}.")


def nacti_akce():
    """Konfigurace akcí, nebo None, když Payments ještě neběží.

    Poškozený sešit zastaví i obědy. Payments bere za hranici s obědy
    to, co v něm stojí, a kdyby obědy běžely bez něj, mohla by se platba
    za akci započíst dvakrát: jednou jako stravné, jednou jako akce.
    """
    if not AKCE.exists():
        return None
    try:
        if akce_mod.doplnit_cenik(AKCE):
            print(f"\nDo {AKCE.name} jsem doplnil list {akce_mod.LIST_CENIK} o návrh "
                  f"částek, které nejsou obědy. Původní sešit je vedle jako záloha.")
        if akce_mod.doplnit_sloupce(AKCE):
            print(f"\nDo {AKCE.name} jsem doplnil nadpisy sloupců, které ve starém sešitu "
                  f"chyběly (datum a místo akce, tabulky po třídách, záloha). "
                  f"Původní sešit je vedle jako záloha.")
        if akce_mod.rozdelit_ucebnice(AKCE):
            print(f"\nV {AKCE.name} jsem rozdělil učebnice na ČJL a ZSV a do listu "
                  f"{akce_mod.LIST_NASTAVENI} přidal řádek pro složku s kopií tabulek "
                  f"učebnic. Původní sešit je vedle jako záloha.")
        return akce_mod.nacti(AKCE)
    except Chyba as e:
        raise Chyba(f"{e}\nOprav akce.xlsx a spusť znovu. Obědy bez něj nepouštím, "
                    f"platby za akce by se mohly započíst jako stravné.") from None


def nacti_stav_a_pamet():
    if not STAV.exists():
        raise Chyba(f"Chybí {STAV}. Nejdřív je potřeba založit školní rok.")
    evidence = Evidence.z_json(STAV.read_text(encoding="utf-8"))
    pamet = Pamet.z_json(PAMET.read_text(encoding="utf-8")) if PAMET.exists() else Pamet()
    return evidence, pamet


def main(mesic: str | None = None) -> int:
    if mesic is not None:
        mesic = rozpoznej_mesic(mesic) or mesic
    if mesic is not None and mesic not in MESICE:
        raise Chyba(f"Neznámý měsíc {mesic!r}. Použij jeden z: {', '.join(MESICE)}")

    evidence, pamet = nacti_stav_a_pamet()
    # Zapsaný měsíc se hlásí hned, ne až po kontrole vstupů (jinak by opakovaný běh
    # bez nového výpisu hlásil „chybí bankovní výpis“, i když jde o dvojí zápis).
    if mesic is not None and mesic in evidence.zapsane_mesice:
        raise Chyba(f"Měsíc {mesic} už je zapsaný. Dvojí zápis by započetl "
                    f"platby dvakrát; pokud ho chceš přepsat, obnov zálohu stavu.")

    try:
        soubor_registru = registr_mod.exporty(REGISTR)
    except Chyba as e:
        raise Chyba(str(e) + zprava_o_chybejicich_vstupech(DATA)) from None
    # Export může být za celou školu (Payments potřebuje i Stodůlky),
    # obědy berou jen třídy své evidence, viz registr.jen_tridy.
    cely_registr = registr_mod.nacti(soubor_registru,
                                     nedorucene=VSTUPY / nedorucene_mod.SOUBOR,
                                     novi=VSTUPY / novi_mod.SOUBOR)
    zdroj_registr = registr_mod.jen_tridy(
        cely_registr, {z.trida for z in evidence.zaci.values()})
    novi_mod.vypis(zdroj_registr.novi)
    registr = registr_kaskady(zdroj_registr)
    maily_zaku, vs_zaku = maily_mod.adresar(zdroj_registr.zaci)
    if len(zdroj_registr.zaci) < len(cely_registr.zaci):
        print(f"Žáků z jiných tříd, než vedou obědy (Stodůlky): "
              f"{len(cely_registr.zaci) - len(zdroj_registr.zaci)}, obědy je vynechají.")

    # Sdílený variabilní symbol je nejnebezpečnější vada registru:
    # kaskáda ho bere s jistotou 1.0, takže by platba připadla cizímu
    # dítěti. Do párování se takový VS nepustí, ale musí se ozvat.
    potize = zdroj_registr.potize_vs
    if potize and potize.duplicitni:
        print()
        print(f"⚠ V registru sdílí {len(potize.duplicitni)} variabilních "
              f"symbolů víc žáků. Na párování se nepoužijí:")
        for vs, jmena in sorted(potize.duplicitni.items()):
            print(f"     VS {vs}: {', '.join(jmena)}")
        print("  Oprav to v Bakalářích a udělej nový export.")

    # Žáci, kteří nastoupili během roku. Bez tohohle by jim kaskáda
    # platbu přiřadila, ale evidence by je neznala.
    pribyli, nejisti = evidence.doplni_nove(
        [(z.jmeno, z.trida) for z in zdroj_registr.zaci])
    if pribyli:
        print()
        print(f"Noví žáci v evidenci (začínají na nule): {len(pribyli)}")
        for j in pribyli:
            print(f"     {j}")
    if nejisti:
        print()
        print(f"⚠ {len(nejisti)} žáků vypadá jako přejmenování, nepřidal jsem je:")
        for j in nejisti:
            print(f"     {j}")
        print("  Když je to přejmenování, oprav jméno v tabulce stavu roku.")
        print("  Když je to opravdu nový žák, ozvi se Jiřímu.")

    soubor_banka = _jediny(["*.xlsx"], "bankovní výpis")
    soubor_jidelna = _jediny(["*.xls", "*.pdf"], "výkaz od jídelny")
    print(f"registr: {', '.join(p.name for p in soubor_registru)}")
    print(f"banka:   {soubor_banka.name}")
    print(f"jídelna: {soubor_jidelna.name}")

    platby, _ = vypis.nacti(soubor_banka)
    try:
        odbery_seznam, obdobi_vykazu = jidelna.nacti(soubor_jidelna)
    except jidelna.PdfNedostupne as e:
        raise Chyba(str(e)) from None

    # Měsíc se ptá až tady, protože návrh přichází z výkazu.
    if mesic is None:
        mesic = _zeptej_se_na_mesic(obdobi_vykazu)
    print(f"\nZpracovávám {mesic} (výkaz za {obdobi_vykazu}).")

    if mesic in evidence.zapsane_mesice:
        raise Chyba(f"Měsíc {mesic} už je zapsaný. Dvojí zápis by započetl "
                    f"platby dvakrát; pokud ho chceš přepsat, obnov zálohu stavu.")

    # Sazba se ověřuje dřív, než se cokoli zapíše. Kdyby jídelna
    # zdražila, byly by kartičky špatně u všech žáků a kontrolní součty
    # by to nechytily, protože porovnávají počty obědů, ne peníze.
    nesedi = jidelna.cizi_sazby(odbery_seznam, evidence.sazba)
    if nesedi:
        rozpis = ", ".join(f"{s:.2f} Kč u {n} řádků" for s, n in sorted(nesedi.items()))
        raise Chyba(
            f"Výkaz od jídelny počítá s jinou cenou oběda, než se kterou vede "
            f"evidence.\n"
            f"  evidence: {evidence.sazba:.2f} Kč\n"
            f"  výkaz:    {rozpis}\n\n"
            f"Nic jsem nezapsal. Jestli jídelna zdražila, musí se sazba změnit "
            f"i ve stavu školního roku, a to není úprava na jedno kliknutí, "
            f"protože už zapsané měsíce zůstávají na staré ceně. Ozvi se Jiřímu."
        )

    # Jména z jídelny se srovnají na tvar z registru, ať sedí na evidenci.
    # Jídelna vede některé žáky s prostředním jménem navíc, viz
    # Evidence.najdi_zaka.
    # Jména, která jídelna píše jinak, jsou v mapě, kterou obsluha
    # potvrdila v sešitu nesedících jmen při dřívějším dořešení.
    odbery, nesedici = jmena_jidelny.prirad(
        odbery_seznam, evidence, jmena_jidelny.nacti_mapu(JMENA_JIDELNY))

    # Co se kaskáda naučila minule, se vrací zpátky do kaskády. Bez
    # tohohle by každý měsíc začínal nastudeno a fronta byla zbytečně
    # delší, protože rodič, který napsal jméno jednou, ho podruhé
    # napsat nemusí.
    registr.naucene = dict(pamet.naucene)
    znamych_pred = len(registr.naucene)

    konf = nacti_akce()
    if konf is not None:
        registr.slova_proti_navic = konf.slova_proti
    vysledek = beh.mesicni_beh(
        mesic, platby, odbery, registr, evidence, pamet,
        ceny_akci=konf.ceny_akci if konf else frozenset(),
        slova_akci=konf.slova_proti if konf else frozenset(),
        cenik=konf.cenik if konf else None)

    naucenych = pamet.zapamatuj_naucene(registr.naucene)

    # ── výstupy ──────────────────────────────────────────────────────
    cil = VYSTUPY / mesic
    vyprazdni_slozku(cil)
    (cil / "karticky").mkdir(parents=True)

    fronta_excel.uloz(vysledek.fronta, cil / f"fronta-{mesic}.xlsx",
                      zaci=sorted(evidence.zaci))
    # Rozpis připsaných plateb po žácích (detail žáka na stránce Cashka).
    # Dořešené platby sem nepatří, ty jsou ve frontě a v dopsano.json.
    (cil / f"platby-{mesic}.json").write_text(
        json.dumps(vysledek.prirazene, ensure_ascii=False, indent=1), encoding="utf-8")

    # Jména z jídelny, která nesedí na registr. Vypisují se do souboru,
    # ne na obrazovku: musí se s nimi něco udělat, protože za ty obědy
    # škola jídelně zaplatí, ale nikomu je nenaúčtuje.
    if nesedici:
        radky = {}
        for o in odbery_seznam:
            if o.jmeno in nesedici:
                pocet, kc = radky.get(o.jmeno, (0, 0.0))
                radky[o.jmeno] = (pocet + o.pocet, kc + o.celkem)
        jmena_jidelny.vyrob_sesit([(j, p, k) for j, (p, k) in radky.items()],
                                  evidence.zaci, cil / f"nesedici-jmena-{mesic}.xlsx")
    prehled_mod.uloz_prehled(evidence, cil / f"kontrola-{mesic}.xlsx", mesic=mesic)

    podpis = maily_mod.nacti_podpis(DATA)
    koncepty = maily_mod.koncepty(evidence, maily_zaku, mesic=mesic,
                                  typ=maily_mod.NEDOPLATEK, vs_zaku=vs_zaku,
                                  podpis=podpis)
    maily_slozka = cil / "maily"
    maily_slozka.mkdir(parents=True, exist_ok=True)
    bez_qr = []
    for k in koncepty:
        zak = evidence.stav(k.zak)
        priloha = cil / "karticky" / k.priloha
        vs = maily_mod.najdi_v_adresari(vs_zaku, k.zak, evidence.stav(k.zak), "")
        potiz = uloz_karticku(zak, priloha, obdobi=OBDOBI, vs=vs)
        # QR i přímo v těle mailu, ať rodič nemusí otevírat přílohu.
        qr, potiz_qr = maily_mod.qr_upominky(k, vs)
        if potiz or potiz_qr:
            bez_qr.append("; ".join(x for x in (potiz, potiz_qr) if x))
        # Hotový mail i s přílohou. Dvojklik ho otevře v Outlooku.
        uloz_eml(k, priloha, maily_slozka / nazev_eml(k.priloha),
                 html=maily_mod.telo_html(k.telo, podpis, qr_cid=QR_CID if qr else ""),
                 qr_png=qr)

    maily_mod.uloz_koncepty(koncepty, cil / f"koncepty-{mesic}.xlsx")

    # Stav se ukládá až nakonec, aby po pádu nezůstal napůl zapsaný.
    if STAV.exists():
        shutil.copy2(STAV, VYSTUPY / f"stav-zaloha-pred-{mesic}.json")
    STAV.write_text(evidence.do_json(), encoding="utf-8")
    PAMET.write_text(pamet.do_json(), encoding="utf-8")

    # ── shrnutí ──────────────────────────────────────────────────────
    # Účetní rovnice: nic se nesmí cestou ztratit.
    kontrola = bilance_mod.zkontroluj(
        platby, vysledek, evidence, mesic, odbery=odbery,
        obedu_ve_vykazu=sum(o.pocet for o in odbery_seznam),
    )

    print()
    print(kontrola.shrnuti())
    print()
    print(f"── {mesic} ──")
    print(f"  plateb zapsáno:        {vysledek.zapsano_plateb}")
    print(f"  k dořešení ve frontě:  {len(vysledek.fronta.k_doreseni)}")
    print(f"  sporné:                {len(vysledek.fronta.sporne)}")
    print(f"  vyloučené (ne obědy):  {len(vysledek.fronta.vyloucene)}")
    if konf is not None:
        do_payments = sum(1 for p in vysledek.fronta.vyloucene
                          if p.duvod.startswith("patří do Payments"))
        if do_payments:
            print(f"     z toho pro Payments:  {do_payments}")
    if vysledek.cenik_u_obedu:
        rozpis = ", ".join(f"{akce_mod.castka_textem(c)} Kč {n}×"
                           for c, n in sorted(vysledek.cenik_u_obedu.items()))
        print(f"  ⚠ částky z ceníku se SS obědů: {rozpis}. Připsaly se jako obědy.")
        print("     Když zpráva mluví o učebnici nebo akci, rodič spletl symbol.")
        print("     Když jsou to opravdu obědy, ta částka do ceníku nepatří.")
    if vysledek.fronta.mimo_evidenci:
        castka = sum(p.platba.castka for p in vysledek.fronta.mimo_evidenci)
        print(f"  ⚠ žák tu už není:      {len(vysledek.fronta.mimo_evidenci)} "
              f"({castka:,.0f} Kč k vrácení)".replace(",", " "))
    print(f"  obědů zapsáno:         {sum(odbery.values())}")
    print(f"  naučených účtů:        {len(pamet.naucene)} "
          f"(z toho {naucenych} nových, před během {znamych_pred})")
    if nesedici:
        ztraceno = sum(o.pocet for o in odbery_seznam if o.jmeno in nesedici)
        print(f"  ⚠ jména z jídelny mimo evidenci: {len(nesedici)} "
              f"({ztraceno} obědů za {ztraceno * 52:,.0f} Kč)".replace(",", " "))
        print(f"     seznam je v nesedici-jmena-{mesic}.xlsx: když je to náš žák")
        print("     jinak napsaný, vyber ho ve sloupci E a spusť Doresit frontu.bat")
    if vysledek.neznami_z_jidelny:
        print(f"  ⚠ neznámí z výkazu: {len(vysledek.neznami_z_jidelny)}")
    print(f"  upomínek k odeslání:   {len(koncepty)}")
    print(f"     hotové maily jsou ve složce maily\\, dvojklik je otevře")
    if bez_qr:
        print(f"  ⚠ upomínek bez QR platby: {len(bez_qr)}")
        print(f"     {bez_qr[0]}")
        print("     Vyúčtování je správné, jen rodič nemá co naskenovat.")
    bez_mailu = [k for k in koncepty if not k.lze_odeslat]
    if bez_mailu:
        print(f"  ⚠ z toho bez e-mailu:  {len(bez_mailu)}")
    nedorucene_mod.uloz(zdroj_registr.nedorucene, cil / "vadne-adresy.txt")
    nedorucene_mod.vypis(zdroj_registr.nedorucene, tisk=lambda t: print(f"  {t}"))
    # Stav účtu rodinám přihlášeným v anketě (Jiří 19. 10.), až je stav
    # roku uložený: nic v něm nesmí shodit už zapsaný měsíc.
    stav_uctu.v_behu(DATA, evidence, zdroj_registr, mesic, cil, podpis)
    # Zpracované vstupy pryč ze složky, ať se měsíc nezpracuje dvakrát.
    archiv_mesice = ARCHIV / mesic
    archiv_mesice.mkdir(parents=True, exist_ok=True)
    for f in (soubor_banka, soubor_jidelna):
        shutil.move(str(f), str(archiv_mesice / f.name))

    print()
    if not kontrola.sedi:
        print("⚠ Kontrolní součty nesedí, projdi je dřív, než něco odešleš.")
    print(f"Výstupy: {cil}")
    print(f"Zpracované vstupy přesunuty do {archiv_mesice}")
    # Odložené výstupy do vystupy\\_stare a tam smazat, co je starší
    # než 14 dní. Až po úspěšném běhu, úklid nesmí shodit hotovou práci.
    uklid_stare(VYSTUPY)
    return 0


if __name__ == "__main__":
    # Windows umí konzoli v cp1250, což by rozsypalo háčky.
    for proud in (sys.stdout, sys.stderr):
        try:
            proud.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    print("Obědy GMVV — měsíční běh")
    print(f"Data: {DATA}")
    try:
        raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else None))
    except Chyba as e:
        print(f"\nCHYBA: {e}")
        raise SystemExit(1)
    except KeyboardInterrupt:
        print("\nPřerušeno, nic se nezapsalo.")
        raise SystemExit(1)
