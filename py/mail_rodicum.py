"""Mail rodičům o platebních údajích: jeden koncept na rodinu.

Rozhodnuto 13. a 14. 10. 2026 (Jiří): ať platby za obědy chodí správně
označené ještě před upomínkami. Každá rodina dostane jeden mail a v něm
blok za každé své dítě: jméno, třída, účet školy, variabilní a specifický
symbol a QR kód bez částky (částku doplní rodič). Sourozenci jsou pod
sebou v jednom mailu, ne každý zvlášť.

Rodina = děti, které spojuje společná adresa rodiče z Bakalářů (i přes
druhého rodiče). Mail jde na všechny adresy rodiny.

Program nic neodesílá. Vyrobí do `vystupy/mail-rodicum`:

    maily/*.eml        koncept pro každou rodinu, dvojklik otevře Outlook
    prehled.xlsx       který mail jde komu a za které děti
    POSTUP.txt         jak koncepty odeslat
    bez-mailu.txt      děti, kterým mail nepůjde (letos bez obědů, bez VS,
                       sdílený VS, bez adresy)
    vadne-adresy.txt   adresy, které nevypadají jako e-mail

Jen třídy, které vedou obědy (Klamovka), stejně jako upomínky, a v nich
jen děti, které letos obědvají, platí nebo mají zůstatek (Jiří 16. 10.,
návrh, payments.md otázka 14). Word přes hromadnou korespondenci by QR pro
každé dítě nevložil, proto koncepty.

Spuštění:
    .venv/bin/python src/mail_rodicum.py
"""
import html as html_mod
import re
import shutil
from collections import Counter
import sys
from dataclasses import dataclass, field
from email.message import EmailMessage
from io import BytesIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import anketa  # noqa: E402
import maily  # noqa: E402
import novi_zaci as novi_mod  # noqa: E402
import registr as registr_mod  # noqa: E402
from evidence import Evidence  # noqa: E402
import nedorucene as nedorucene_mod  # noqa: E402
from hromadny_mail import ADRESA  # noqa: E402
from normalizace import normalizuj  # noqa: E402
from prostredi import Chyba, koren_dat, vyprazdni_slozku  # noqa: E402

SLOZKA = "mail-rodicum"
PREDMET = "Platby za obědy ve školní jídelně: připomenutí platebních údajů"

# Text jako připomenutí (Jiří 16. 10.): kdo neuvádí VS a SS, ať je uvádí,
# QR kód, doporučení trvalého příkazu a stav účtu na požádání
# (payments.md otázka 14).
UVOD = [
    "Vážení rodiče,",
    "rádi bychom Vám připomněli platební údaje pro obědy ve školní jídelně. "
    "Pokud u plateb za obědy zatím neuvádíte variabilní a specifický symbol, "
    "prosíme, uvádějte je vždy. Podle variabilního symbolu poznáme, za které "
    "dítě platíte, a podle specifického symbolu, že jde o obědy. Platby se "
    "nám tak nepletou s jinými platbami a kdyby se u některé objevil "
    "problém, snáze ji najdeme.",
]
VETA_QR = ("Nejjednodušší je naskenovat QR kód v bankovní aplikaci: vyplní se "
           "účet i oba symboly, doplníte jen částku. Doporučujeme si se stejnými "
           "údaji nastavit trvalý příkaz, pak už na platbu nemusíte myslet.")
# Kde QR není (textová podoba, QR se nepodařilo vyrobit).
VETA_TRVALY = ("Doporučujeme si s těmito údaji nastavit v bance trvalý "
               "příkaz, pak už na platbu nemusíte myslet.")
SOUROZENCI = ("Za každé dítě prosím pošlete samostatnou platbu s jeho "
              "variabilním symbolem.")
# Stav účtu na požádání přes anketu ve Forms (Jiří 19. 10.), odkaz nese
# VS dětí rodiny a odpověď Ano, rodič jen odešle. Viz anketa.py.
VETA_STAV = ("Pokud budete mít zájem, můžeme Vám každý měsíc posílat stav "
             "účtu za obědy: kolik obědů dítě odebralo, co jste zaplatili a "
             "jaký je zůstatek. Stačí kliknout na odkaz níže a formulář odeslat.")
ODKAZ_STAV = "Ano, chci každý měsíc dostávat stav účtu"
ZAVER = [
    "Platby za učebnice, kurzy a výjezdy prosím posílejte zvlášť, každou "
    "s vlastním specifickým symbolem podle pokynů k dané platbě.",
    "Děkujeme za spolupráci.",
    "S pozdravem,",
]
QR_PIXELU = 150

POSTUP = """Mail rodičům o platebních údajích
=================================

Ve složce maily je jeden koncept pro každou rodinu. Sourozenci jsou
v jednom mailu, každé dítě se svým variabilním symbolem a QR kódem.
Který mail jde komu, je v prehled.xlsx.

1. Zkouška: otevřete dvojklikem první koncept, v poli Komu dočasně
   nahraďte adresy svou a odešlete. Na mobilu zkuste QR kód načíst
   v bankovní aplikaci: musí se vyplnit účet a oba symboly.
2. Pak koncepty postupně otevírejte dvojklikem a klikněte Odeslat.
   Jsou očíslované, posílejte popořadě. Když přestanete, poznamenejte
   si číslo posledního odeslaného.
3. Odeslané maily najdete v Odeslané poště.

Dětem v bez-mailu.txt mail nepůjde (letos neobědvají, chybí nebo je
sdílené evidenční číslo, nebo rodič nemá platnou adresu). Vadné adresy jsou ve vadne-adresy.txt,
opravují se v Bakalářích.
"""


@dataclass
class Rodina:
    deti: list = field(default_factory=list)      # registr.Zak, podle jména
    adresy: list = field(default_factory=list)    # každá jednou, podle abecedy
    vsichni: list = field(default_factory=list)   # i děti bez bloku, jen pro rozhodování


def _adresy_ditete(z, vadne: list) -> list:
    vysledek, videne = [], set()
    for _, pole in z.zastupci:
        for mail in (m.strip() for m in re.split(r"[,;]", pole or "")):
            if not mail:
                continue
            if not ADRESA.fullmatch(mail):
                vadne.append(f"{mail} ({z.jmeno}, {z.trida})")
            elif mail.lower() not in videne:
                videne.add(mail.lower())
                vysledek.append(mail)
    return vysledek


def _obedva(s) -> bool:
    if abs(s.pocatecni_zustatek) > 0.005 or abs(s.celkem) > 0.005:
        return True
    return any(m.odebrano > 0 or m.hrazeno for m in s.mesice.values())


BEZ_OBEDU = "letos bez obědů"
NEJASNY = "v evidenci obědů nejde jednoznačně najít"


def duvod_bez_obedu(evidence, zaci=()):
    """Funkce žák z Bakalářů -> důvod, proč mail nedostane ('' = dostane).

    Strávník letos obědvá, platí nebo má nenulový zůstatek. Žák se hledá
    podle jména jako v Evidence.doplni_nove. Jmenovci (víc stejných jmen
    v evidenci nebo v `zaci` z Bakalářů) navíc podle třídy; bez shody je
    to NEJASNY, ne tip. Kdo v evidenci není, letos neobědval.
    """
    podle_jmena = {}
    for s in evidence.zaci.values():
        podle_jmena.setdefault(normalizuj(s.jmeno), []).append(s)
    v_registru = Counter(normalizuj(z.jmeno) for z in zaci)

    def duvod(z) -> str:
        jmeno = normalizuj(z.jmeno)
        kandidati = podle_jmena.get(jmeno, [])
        if kandidati and (len(kandidati) > 1 or v_registru[jmeno] > 1):
            kandidati = [s for s in kandidati
                         if registr_mod._trida(s.trida) == registr_mod._trida(z.trida)]
            if len(kandidati) != 1:
                return NEJASNY
        if kandidati and _obedva(kandidati[0]):
            return ""
        return BEZ_OBEDU
    return duvod


def rodiny(zaci, sporne_vs=frozenset(), duvod=None, vybrane=None) -> tuple[list, list, list]:
    """(rodiny, děti bez mailu, vadné adresy).

    Dítě bez VS nebo s VS, který v Bakalářích sdílí víc dětí, se vynechá:
    rodina by dostala symbol, se kterým se platba nepřiřadí. Stejně dítě,
    kterému `duvod` (viz duvod_bez_obedu) vrátí neprázdný důvod. Rodiny se
    přesto skládají ze všech dětí s adresou, ať sourozence spojí i dítě,
    které mail nedostane. Mail jde jen na adresy dětí v mailu a rodina
    bez nich mail nedostane.

    `vybrane` omezí bloky a hlášení na množinu dvojic (jméno, třída).
    Spojení rodin pořád používá celou školu. `vsichni` v každé rodině
    zachová i vynechané děti pro rozpoznání sourozence maturanta.
    """
    bez_vs, vadne, deti = [], [], []
    for z in zaci:
        vybran = vybrane is None or (z.jmeno, z.trida) in vybrane
        adresy = _adresy_ditete(z, vadne if vybran else [])
        # Vynechané adresy (nedorucene.xlsx) do mailu nejdou, ale spojí
        # sourozence, jako je spojovaly dřív.
        spojky = ([nedorucene_mod.klic(a) for a in adresy]
                  + [nedorucene_mod.klic(a) for a in getattr(z, "nedorucitelne", ())])
        vs = str(z.vs or "").strip()
        proc = duvod(z) if duvod else ""
        if not vybran:
            pass
        elif proc:
            bez_vs.append(f"{z.jmeno} ({z.trida}), {proc}")
        elif not vs:
            bez_vs.append(f"{z.jmeno} ({z.trida})" +
                          (", chybí VS" if vybrane is not None else ""))
        elif vs in sporne_vs:
            bez_vs.append(f"{z.jmeno} ({z.trida}), VS má v Bakalářích víc dětí")
        elif not spojky:
            bez_vs.append(f"{z.jmeno} ({z.trida}), bez platné adresy rodiče")
        if spojky:
            deti.append((z, adresy, spojky,
                         vybran and not proc and vs and vs not in sporne_vs))

    # Spojení dětí přes společnou adresu (i přes druhého rodiče).
    otec = list(range(len(deti)))

    def koren(i):
        while otec[i] != i:
            otec[i] = otec[otec[i]]
            i = otec[i]
        return i

    prvni = {}
    for i, (_, _, spojky, _) in enumerate(deti):
        for a in spojky:
            j = prvni.setdefault(a, i)
            otec[koren(i)] = koren(j)

    skupiny = {}
    for i, (z, adresy, _, do_mailu) in enumerate(deti):
        if not do_mailu:
            continue
        r = skupiny.setdefault(koren(i), Rodina())
        r.deti.append(z)
        for a in adresy:
            if a.lower() not in {x.lower() for x in r.adresy}:
                r.adresy.append(a)
    # Rodina, které zbyly jen nedoručitelné adresy, mail nedostane.
    for k, r in list(skupiny.items()):
        if not r.adresy:
            bez_vs += [f"{z.jmeno} ({z.trida}), bez platné adresy rodiče "
                       f"(adresa je v {nedorucene_mod.SOUBOR})" for z in r.deti]
            del skupiny[k]
    for i, (z, _, _, _) in enumerate(deti):
        if koren(i) in skupiny:
            skupiny[koren(i)].vsichni.append(z)
    vysledek = []
    for r in skupiny.values():
        r.deti.sort(key=lambda z: normalizuj(z.jmeno))
        r.adresy.sort(key=str.lower)
        vysledek.append(r)
    vysledek.sort(key=lambda r: normalizuj(r.deti[0].jmeno))
    return vysledek, bez_vs, vadne


def _udaje(z) -> list:
    return [f"Žák: {z.jmeno}, třída {z.trida}",
            f"Číslo účtu: {maily.UCET_SKOLY}",
            f"Variabilní symbol: {str(z.vs).strip()}",
            f"Specifický symbol: {maily.SS_OBEDY}"]


def _qr(z):
    """(PNG, důvod) QR bez částky: účet, VS a SS obědů."""
    try:
        import segno

        import qr_platba

        obraz = BytesIO()
        segno.make(qr_platba.spayd(maily.UCET_SKOLY, None, vs=str(z.vs).strip(),
                                   zprava=f"Obedy {z.jmeno}"),
                   error="m").save(obraz, kind="png", scale=8, border=2)
        return obraz.getvalue(), ""
    except Exception as e:
        return None, f"QR se nepodařilo vyrobit: {type(e).__name__}: {e}"


def koncept(rodina: Rodina, podpis: str = "") -> tuple[EmailMessage, str]:
    """(koncept, důvod chybějícího QR) pro jednu rodinu."""
    qr = [_qr(z) for z in rodina.deti]
    obrazky = [png for png, _ in qr]
    duvod = next((d for _, d in qr if d), "")
    vice = len(rodina.deti) > 1

    # Textová podoba: bez QR, ty jsou jen v HTML.
    casti = UVOD + ["\n".join(_udaje(z)) for z in rodina.deti]
    casti.append(VETA_TRVALY)
    if vice:
        casti.append(SOUROZENCI)
    vs = [z.vs for z in rodina.deti]
    casti.append(VETA_STAV + "\n" + f"{ODKAZ_STAV}: {anketa.odkaz(vs)}")
    casti += ZAVER
    text = "\n\n".join(casti) + (f"\n{podpis.strip()}" if podpis.strip() else "")

    def odstavec(t):
        return "<p>" + "<br>".join(html_mod.escape(r) for r in t.split("\n")) + "</p>"

    obsah = "".join(odstavec(t) for t in UVOD)
    for i, (z, png) in enumerate(zip(rodina.deti, obrazky)):
        obsah += odstavec("\n".join(_udaje(z)))
        if png:
            obsah += (f'<p><img src="cid:qr-{i}@gmvv.cz" width="{QR_PIXELU}" '
                      f'height="{QR_PIXELU}" alt="QR platba"></p>')
    obsah += odstavec(VETA_QR if any(obrazky) else VETA_TRVALY)
    if vice:
        obsah += odstavec(SOUROZENCI)
    obsah += odstavec(VETA_STAV)
    obsah += (f'<p><a href="{html_mod.escape(anketa.odkaz(vs))}">'
              f"{html_mod.escape(ODKAZ_STAV)}</a></p>")
    obsah += "".join(odstavec(t) for t in ZAVER)
    html = (f'<html><body><div style="{maily.PISMO}">{obsah}</div>'
            f"{maily.podpis_html(podpis)}</body></html>")

    zprava = EmailMessage()
    zprava["To"] = ", ".join(rodina.adresy)
    zprava["Subject"] = PREDMET
    # Bez X-Unsent Outlook otevře .eml jen ke čtení a nejde odeslat.
    zprava["X-Unsent"] = "1"
    zprava.set_content(text)
    zprava.add_alternative(html, subtype="html")
    cast_html = zprava.get_body(("html",))
    for i, png in enumerate(obrazky):
        if png:
            cast_html.add_related(png, maintype="image", subtype="png",
                                  cid=f"<qr-{i}@gmvv.cz>", disposition="inline",
                                  filename=f"qr-{i}.png")
    return zprava, duvod


def _nazev(i: int, rodina: Rodina) -> str:
    slovo = "-".join(normalizuj(rodina.deti[0].jmeno).split()) or "rodina"
    return f"{i:03d}-{slovo}.eml"


def _uloz_prehled(radky, cesta: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Maily"
    ws.append(["Mail", "Komu", "Děti (třída, VS)"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in radky:
        ws.append(r)
    for sloupec, sirka in zip("ABC", (34, 50, 70)):
        ws.column_dimensions[sloupec].width = sirka
    wb.save(cesta)


def vyrob(zaci, cil: Path, podpis: str = "", sporne_vs=frozenset(),
          evidence=None, nedorucene=None) -> dict:
    """Zapíše koncepty, přehled a postup do `cil`. Vrací souhrn.

    S evidencí obědů dostanou mail jen rodiny strávníků. Nedoručitelné
    adresy už v `zaci` nejsou (registr.nacti), `nedorucene` se jen dopíše
    do vadne-adresy.txt.
    """
    duvod = duvod_bez_obedu(evidence, zaci) if evidence is not None else None
    seznam, bez_vs, vadne = rodiny(zaci, sporne_vs, duvod)
    # Nejasné párování se počítá k varováním, ne k běžným nestrávníkům.
    bez_obedu = sum(1 for z in zaci if duvod and duvod(z) == BEZ_OBEDU)
    try:
        vyprazdni_slozku(cil)
        (cil / "maily").mkdir(parents=True)
    except OSError:
        raise Chyba(f"Složku {cil} nejde přepsat, nejspíš je některý koncept nebo "
                    f"přehled otevřený. Zavři ho a spusť znovu.") from None
    radky, bez_qr = [], ""
    for i, rodina in enumerate(seznam, start=1):
        zprava, duvod = koncept(rodina, podpis)
        bez_qr = bez_qr or duvod
        nazev = _nazev(i, rodina)
        (cil / "maily" / nazev).write_bytes(bytes(zprava))
        radky.append([nazev, ", ".join(rodina.adresy),
                      "; ".join(f"{z.jmeno} ({z.trida}, {z.vs})" for z in rodina.deti)])
    _uloz_prehled(radky, cil / "prehled.xlsx")
    (cil / "POSTUP.txt").write_text(POSTUP, encoding="utf-8")
    if bez_vs:
        (cil / "bez-mailu.txt").write_text("\n".join(bez_vs), encoding="utf-8")
    nedorucene_mod.uloz(nedorucene, cil / "vadne-adresy.txt", vadne)
    return {"mailu": len(seznam), "deti": sum(len(r.deti) for r in seznam),
            "bez_vs": len(bez_vs) - bez_obedu, "bez_obedu": bez_obedu, "vadnych": len(vadne),
            "bez_qr": bez_qr,
            "nedorucitelnych": len(nedorucene.k_oprave()) if nedorucene else 0}


def main() -> int:
    data = koren_dat()
    soubor = registr_mod.exporty(data / "vstupy" / "registr")
    stav = data / "vystupy" / "stav-2026-27.json"
    if not stav.exists():
        raise Chyba(f"Chybí {stav}, bez evidence obědů nevím, kterých tříd se mail týká.")
    evidence = Evidence.z_json(stav.read_text(encoding="utf-8"))
    tridy = {z.trida for z in evidence.zaci.values()}
    cely = registr_mod.nacti(soubor, nedorucene=data / "vstupy" / nedorucene_mod.SOUBOR,
                             novi=data / "vstupy" / novi_mod.SOUBOR)
    reg = registr_mod.jen_tridy(cely, tridy)
    zaci = reg.zaci
    sporne = set(cely.potize_vs.duplicitni) if cely.potize_vs else set()
    cil = data / "vystupy" / SLOZKA
    s = vyrob(zaci, cil, maily.nacti_podpis(data), sporne, evidence, reg.nedorucene)
    print(f"Konceptů (rodin): {s['mailu']}, dětí v nich: {s['deti']}.")
    if s["bez_obedu"]:
        print(f"Dětí, které letos neobědvají (mail nedostanou): {s['bez_obedu']}. "
              f"Seznam je v bez-mailu.txt.")
    if s["bez_vs"]:
        print(f"⚠ Dalším dětem bez mailu: {s['bez_vs']} (bez VS, sdílený VS, bez "
              f"adresy nebo nejasné v evidenci obědů). Seznam je v bez-mailu.txt.")
    if s["vadnych"]:
        print(f"⚠ Adresy, které nevypadají jako e-mail: {s['vadnych']}, seznam je "
              f"ve vadne-adresy.txt.")
    nedorucene_mod.vypis(reg.nedorucene)
    if s["bez_qr"]:
        print(f"⚠ Maily jsou bez QR kódu: {s['bez_qr']}")
    if not s["mailu"]:
        print("Žádná platná adresa, není komu psát.")
        return 1
    print("Nic se neodeslalo. Postup je v POSTUP.txt: nejdřív zkouška na sebe, "
          "pak koncepty ze složky maily otevírat a odesílat.")
    print(f"Výstupy: {cil}")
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
