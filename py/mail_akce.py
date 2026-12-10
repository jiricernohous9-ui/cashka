"""Koncepty .eml s QR pro akci. Program nic neodesílá.

Spuštění: python src/mail_akce.py "Imatrikulace"
Bez argumentu nabídne akce se SS. Texty škola upravuje ve vstupy/sablony-mailu.
"""
from __future__ import annotations

import html
import re
import sys
from email.message import EmailMessage
from io import BytesIO
from pathlib import Path
from string import Formatter

import akce as akce_mod
import evidence
import mail_rodicum
import maily
import nedorucene
import novi_zaci
import qr_platba
import registr
import ucastnici
from karticka_akce import datum_cesky
from payments_vystupy import slug
from prostredi import Chyba, koren_dat, vyprazdni_slozku

NAVRH = "NÁVRH TEXTU, KE SCHVÁLENÍ ŠKOLOU, tento řádek smažte"
DOPLNIT = {"datum": "[doplnit datum akce v akce.xlsx]",
           "misto": "[doplnit místo v akce.xlsx]"}
POSTUP = """Koncepty mailů k akci

Program nic neodesílá. Nyní posílá Jiří, později třídní učitelé.
Každá třídní složka má vlastní prehled.xlsx a bez-mailu.txt.
Rodiny s účastníky ve více třídách jsou pouze ve složce vice-trid.
Tuto složku rozesílá Jiří. Třídní dostane jen složku své třídy.
Vadné a nedoručitelné adresy jsou v kořeni ve vadne-adresy.txt.

1. Nechte školu schválit texty ve vstupy/sablony-mailu a doplnit podpis.
   Po úpravě šablon vyrobte koncepty znovu.
2. Zkouška na vlastní adresu: otevřete koncept dvojklikem a nahraďte
   všechny adresy v poli Komu svou adresou. Odešlete jej sobě.
3. Načtěte každý QR v bance a ověřte účet, částku, VS dítěte a SS akce.
4. Pak zkontrolujte příjemce a koncepty postupně otevřete a odešlete
   tlačítkem Odeslat. Poznamenejte si poslední odeslané číslo v každé složce.
"""


def _navrh(a, maturant=False):
    imatrikulace = "imatrikulace" in slug(a.nazev)
    uvod = ("srdečně Vás zveme na imatrikulaci prvních ročníků {datum}, {misto}." if imatrikulace
            else "posíláme Vám platební údaje k akci {akce}.")
    if a.za_kus:
        uvod += " Zahajujeme prodej vstupenek, cena je {cena} Kč za lístek."
        platba = ("Vstupenky prosím zaplaťte převodem se specifickým symbolem {ss} "
                  "a variabilním symbolem dítěte uvedeným níže. Počet lístků poznáme "
                  "podle zaplacené částky. Bez specifického symbolu platbu nepoznáme.")
        qr = "Níže najdete QR kódy pro 1 až 4 lístky."
    else:
        platba = ("Platbu prosím pošlete převodem se specifickým symbolem {ss} "
                  "a variabilním symbolem dítěte uvedeným níže. "
                  "Bez specifického symbolu platbu nepoznáme.")
        qr = "K platbě můžete použít QR kód u dítěte."
    if imatrikulace:
        uvod += " Dítě do 10 let má lístek zdarma, lístek pro něj neplaťte."
    odstavce = [NAVRH, "Vážení rodiče,", uvod, platba]
    if maturant:
        odstavce.append("Rodina, jejíž dítě letos maturuje, platí jen jednou. "
                        "Tuto větu prosím upravte podle pravidel schválených školou.")
    odstavce += [qr, "{bloky}", "S případnými dotazy se prosím obraťte na třídního učitele.",
                 "Děkujeme.\n\nS pozdravem\n[podpis]"]
    return "Předmět: {akce}: platební údaje\n\n" + "\n\n".join(odstavce) + "\n"


def _sablona(a, slozka, maturant):
    cesta = slozka / (slug(a.nazev) + ("-maturant" if maturant else "") + ".txt")
    if not cesta.exists():
        slozka.mkdir(parents=True, exist_ok=True)
        cesta.write_text(_navrh(a, maturant), encoding="utf-8")
    try:
        obsah = cesta.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise Chyba(f"Šablona {cesta} není v UTF-8. Otevři ji v Poznámkovém bloku "
                    "a přes Uložit jako vyber kódování UTF-8.") from None
    radky = obsah.splitlines()
    if (len(radky) < 3 or not radky[0].startswith("Předmět: ") or radky[1].strip()
            or not radky[0][len("Předmět: "):].strip()):
        raise Chyba(f"Šablona {cesta} musí začínat řádkem Předmět: a prázdným řádkem.")
    predmet, telo = radky[0][len("Předmět: "):], "\n".join(radky[2:])
    if telo.count("{bloky}") != 1 or "{bloky}" in predmet:
        raise Chyba(f"Šablona {cesta} musí mít v těle právě jednu značku {{bloky}}.")
    # Ověřit značky před vyprázdněním výstupu.
    _dosad(predmet, a, "")
    _dosad(telo, a, "")
    return predmet, telo, NAVRH in obsah, cesta


def _cena(castka):
    return akce_mod.castka_textem(castka).replace(" ", "")


def _dosad(text, a, bloky):
    try:
        return text.format(akce=a.nazev, cena=_cena(a.castka),
                           ss=a.ss, bloky=bloky,
                           datum=datum_cesky(a.datum_akce) or DOPLNIT["datum"],
                           misto=a.misto or DOPLNIT["misto"])
    except (KeyError, ValueError, IndexError, AttributeError) as e:
        raise Chyba(f"Neplatná zástupná značka v šabloně: {e}. "
                    "Použij {akce}, {cena}, {ss}, {bloky}, {datum} a {misto}.") from None


def _odstavce(text):
    return "".join("<p>" + html.escape(o).replace("\n", "<br>") + "</p>"
                   for o in re.split(r"\n\s*\n", text) if o.strip())


def _qr(a, z, castka):
    import segno

    obraz = BytesIO()
    segno.make(qr_platba.spayd(maily.UCET_SKOLY, castka, vs=str(z.vs).strip(),
                               ss=a.ss, zprava=f"{a.nazev} {z.jmeno}"),
               error="m").save(obraz, kind="png", scale=8, border=2)
    return obraz.getvalue()


def _s_terminem(text, splatnost):
    return f"{text} do {datum_cesky(splatnost)}" if splatnost else text


def koncept(a, rodina, predpisy, sablona):
    """Text i HTML se řídí stejnou šablonou, obrázky jsou jen v HTML."""
    if not a.ss:
        raise Chyba(f"Akce {a.nazev} nemá SS. Doplň specifický symbol v akce.xlsx.")
    predmet, telo, _, _ = sablona
    texty, html_bloky, obrazky = [], [], []
    for z in rodina.deti:
        udaje = "\n".join([f"Žák: {z.jmeno}, třída {z.trida}",
                           f"Číslo účtu: {maily.UCET_SKOLY}",
                           f"Variabilní symbol: {str(z.vs).strip()}",
                           f"Specifický symbol: {a.ss}"])
        if a.za_kus:
            castky = [(f"{i} {'lístek' if i == 1 else 'lístky'} "
                       f"({_cena(a.castka * i)} Kč)", a.castka * i)
                      for i in range(1, 5)]
        else:
            castka = predpisy[ucastnici.klic_zaka(z)] or None
            castky = [(f"K úhradě: {_cena(castka)} Kč" if castka
                       else "Částku doplňte ručně.", castka)]
            if a.zaloha and castka and castka > a.zaloha:
                # Lyžák: záloha a doplatek, každý s vlastním QR. Sleva ze
                # seznamu od garanta snižuje doplatek, záloha zůstává.
                castky = [(_s_terminem(f"Záloha: {_cena(a.zaloha)} Kč", a.splatnost_zalohy),
                           a.zaloha),
                          (_s_terminem(f"Doplatek: {_cena(castka - a.zaloha)} Kč",
                                       a.splatnost), castka - a.zaloha)]
        text_bloku, html_bloku = [udaje], _odstavce(udaje)
        for popisek, castka in castky:
            cid = f"qr-{len(obrazky)}@gmvv.cz"
            obrazky.append((cid, _qr(a, z, castka)))
            text_bloku.append(popisek)
            html_bloku += (_odstavce(popisek) + f'<p><img src="cid:{cid}" '
                           f'width="{mail_rodicum.QR_PIXELU}" '
                           f'height="{mail_rodicum.QR_PIXELU}" alt="QR platba"></p>')
        if a.za_kus:
            veta = (f"Pro jiný počet lístků zadejte ručně cenu {_cena(a.castka)} Kč "
                    "krát počet lístků se stejnými symboly.")
            text_bloku.append(veta)
            html_bloku += _odstavce(veta)
        texty.append("\n\n".join(text_bloku))
        html_bloky.append(html_bloku)
    zprava = EmailMessage()
    zprava["To"] = ", ".join(rodina.adresy)
    zprava["Subject"] = _dosad(predmet, a, "")
    zprava["X-Unsent"] = "1"
    zprava.set_content(_dosad(telo, a, "\n\n".join(texty)))
    # Nejprve dosadit obyčejný text a escapovat, až pak vložit HTML bloky.
    pred, za = telo.split("{bloky}")
    obsah = (_odstavce(_dosad(pred, a, "")) + "".join(html_bloky)
             + _odstavce(_dosad(za, a, "")))
    zprava.add_alternative(f'<html><body><div style="{maily.PISMO}">{obsah}</div></body></html>',
                           subtype="html")
    for cid, png in obrazky:
        zprava.get_body(("html",)).add_related(
            png, maintype="image", subtype="png", cid=f"<{cid}>",
            disposition="inline", filename=cid.split("@")[0] + ".png")
    return zprava


def _slozka_tridy(trida):
    # Tečky, mezery i znaky zakázané ve Windows pryč, systémové názvy s prefixem.
    nazev = re.sub(r"[^a-zA-Z0-9]", "", slug(akce_mod.normalizuj_tridu(trida))).upper()
    if not nazev or re.fullmatch(r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", nazev):
        nazev = "trida" + nazev
    return nazev


def _prehled(radky, cesta):
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    sh = wb.active
    sh.title = "Maily"
    sh.append(["Mail", "Komu", "Děti (třída, VS)", "Varianta"])
    for c in sh[1]:
        c.font = Font(bold=True)
    for r in radky:
        sh.append(r)
    for sloupec, sirka in zip("ABCD", (34, 50, 70, 18)):
        sh.column_dimensions[sloupec].width = sirka
    wb.save(cesta)


def vyrob(a, reg, seznam, cil, sablony, maturitni_tridy=()):
    """Zapíše výhradně koncepty a přehledy, nikdy nic neodesílá."""
    if not a.ss:
        raise Chyba(f"Akce {a.nazev} nemá SS. Doplň specifický symbol v akce.xlsx.")
    if not seznam.ma_seznam:
        raise Chyba(f"Akci {a.nazev} chybí seznam účastníků.")
    z_reg = {ucastnici.klic_zaka(z): z for z in reg.zaci}
    ucast = {u.zak: u for u in seznam.ucastnici if u.zak in z_reg}
    deti = [z_reg[k] for k in ucast]
    vybrane = {(z.jmeno, z.trida) for z in deti}
    sporne = set(reg.potize_vs.duplicitni) if reg.potize_vs else set()
    rodiny, bez, vadne = mail_rodicum.rodiny(reg.zaci, sporne, vybrane=vybrane)
    # U spárovaných dětí používají bloky i složky aktuální třídu z registru.
    tridy = {akce_mod.normalizuj_tridu(z_reg[u.zak].trida if u.zak in z_reg else u.trida)
             for u in seznam.ucastnici}
    slozky = {t: _slozka_tridy(t) for t in tridy}
    if len(set(slozky.values())) != len(slozky):
        raise Chyba("Názvy tříd by vytvořily stejnou složku. Oprav třídy v seznamu.")
    bez_trid = {s: [] for s in slozky.values()}
    for z in deti:
        zacatek = f"{z.jmeno} ({z.trida})"
        bez_trid[slozky[akce_mod.normalizuj_tridu(z.trida)]] += [
            r for r in bez if r == zacatek or r.startswith(zacatek + ", ")]
    for u in seznam.ucastnici:
        if u.zak not in z_reg:
            bez_trid[slozky[akce_mod.normalizuj_tridu(u.trida)]].append(
                f"{u.jmeno} ({u.trida}), není v exportu z Bakalářů, chybí VS")
    maturitni = {akce_mod.normalizuj_tridu(t) for t in maturitni_tridy}
    chybejici_maturitni = sorted(maturitni - {akce_mod.normalizuj_tridu(z.trida) for z in reg.zaci})
    ma_maturantni = ("imatrikulace" in slug(a.nazev) or
                    (sablony / (slug(a.nazev) + "-maturant.txt")).is_file())
    varianty = [ma_maturantni and any(akce_mod.normalizuj_tridu(z.trida) in maturitni
                                     for z in r.vsichni if z not in r.deti)
                for r in rodiny]
    sab = {v: _sablona(a, sablony, v) for v in set(varianty) or {False}}
    pouzite = {pole for s in sab.values() for text in s[:2]
               for _, pole, _, _ in Formatter().parse(text)}
    chybejici_udaje = [DOPLNIT[k] for k, hodnota in (
        ("datum", a.datum_akce), ("misto", a.misto)) if not hodnota and k in pouzite]
    # Všechny koncepty připravit před přepsáním výstupu. Chyba QR běh zastaví.
    try:
        koncepty = [koncept(a, r, {k: u.predpis for k, u in ucast.items()}, sab[v])
                    for r, v in zip(rodiny, varianty)]
    except Exception as e:
        if isinstance(e, Chyba):
            raise
        raise Chyba(f"Koncepty se nepodařilo připravit, ověř QR a údaje akce: {e}") from None
    radky = {s: [] for s in slozky.values()}
    pocet_maturant = 0
    try:
        vyprazdni_slozku(cil)
        cil.mkdir(parents=True, exist_ok=True)
        for r, v, zprava in zip(rodiny, varianty, koncepty):
            tridy_rodiny = {akce_mod.normalizuj_tridu(z.trida) for z in r.deti}
            slozka = slozky[next(iter(tridy_rodiny))] if len(tridy_rodiny) == 1 else "vice-trid"
            prehled = radky.setdefault(slozka, [])
            nazev = f"{len(prehled) + 1:03d}-{slug(r.deti[0].jmeno) or 'rodina'}.eml"
            misto = cil / slozka
            misto.mkdir(exist_ok=True)
            (misto / nazev).write_bytes(bytes(zprava))
            prehled.append([nazev, ", ".join(r.adresy),
                            "; ".join(f"{z.jmeno} ({z.trida}, {z.vs})" for z in r.deti),
                            "maturant" if v else "běžná"])
            pocet_maturant += v
        for slozka, hodnoty in radky.items():
            misto = cil / slozka
            misto.mkdir(exist_ok=True)
            _prehled(hodnoty, misto / "prehled.xlsx")
            (misto / "bez-mailu.txt").write_text("\n".join(bez_trid.get(slozka, [])), encoding="utf-8")
        (cil / "POSTUP.txt").write_text(POSTUP, encoding="utf-8")
        # jen() zachovává nepoužité adresy celé školy, ty sem nepatří.
        vynechani = reg.nedorucene.jen(deti) if reg.nedorucene else None
        if vynechani:
            vynechani.nepouzite = []
        # Rodiny už vyhodnotilo rodiny() přes celou školu, výsledek je
        # v bez-mailu.txt. Samotná podmnožina by ztratila spojovací sourozence.
        nedorucene.uloz(vynechani, cil / "vadne-adresy.txt", vadne, hlas_rodiny=False)
    except OSError:
        raise Chyba(f"Složku {cil} nejde přepsat. Některý koncept nebo přehled je "
                    "nejspíš otevřený. Zavři ho a spusť znovu.") from None
    return {"po_tridach": {s: len(r) for s, r in sorted(radky.items())},
            "mailu": len(rodiny), "maturant": pocet_maturant,
            "bez_mailu": sum(len(r) for r in bez_trid.values()),
            "vadnych": len(vadne),
            "nedorucitelnych": len(vynechani.k_oprave()) if vynechani else 0,
            "chybejici_maturitni_tridy": chybejici_maturitni,
            "chybejici_udaje": chybejici_udaje,
            "neschvalene": [str(s[3]) for s in sab.values() if s[2]]}


def main(argv=None, data=None, tisk=print):
    argv = sys.argv[1:] if argv is None else argv
    data = Path(data) if data is not None else koren_dat()
    cesta_akci = data / "vstupy/akce.xlsx"
    if cesta_akci.exists() and akce_mod.doplnit_sloupce(cesta_akci):
        tisk(f"Do {cesta_akci.name} jsem doplnil nadpisy sloupců, které ve starém sešitu "
             f"chyběly (datum a místo akce, tabulky po třídách, záloha). Vyplň datum "
             f"a místo akce a spusť znovu, jinak bude v mailu značka. Původní sešit "
             f"je vedle jako záloha.")
    konf = akce_mod.nacti(cesta_akci)
    if argv:
        a = konf.podle_nazvu(" ".join(argv))
        if a is None:
            raise Chyba(f"Akce {' '.join(argv)} není v akce.xlsx.")
    else:
        nabidka = [a for a in konf.platebni if a.ss]
        if not nabidka:
            raise Chyba("V akce.xlsx není žádná akce se SS.")
        for i, a in enumerate(nabidka, 1):
            tisk(f"{i}. {a.nazev} (SS {a.ss})")
        try:
            cislo = int(input("Vyber číslo akce: "))
            if not 1 <= cislo <= len(nabidka):
                raise ValueError
        except (ValueError, EOFError):
            raise Chyba("Zadej číslo z nabídky akcí.") from None
        except KeyboardInterrupt:
            tisk("Výběr akce byl zrušen.")
            return 130
        a = nabidka[cislo - 1]
    if not a.ss:
        raise Chyba(f"Akce {a.nazev} nemá SS. Doplň specifický symbol v akce.xlsx.")
    if a.stravne:
        raise Chyba("Pro obědy použij Mail rodičům.")
    export = registr.exporty(data / "vstupy/registr")
    reg = registr.nacti(export, nedorucene=data / "vstupy" / nedorucene.SOUBOR,
                        novi=data / "vstupy" / novi_zaci.SOUBOR)
    novi_zaci.vypis(reg.novi, tisk=tisk)
    vybrana_konf = akce_mod.Konfigurace(akce=[a], nastaveni=konf.nastaveni)
    seznam = ucastnici.nacti_vse(vybrana_konf, data / "vstupy/seznamy", reg,
                                 evidence.tridy_ze_stavu(data))[a.nazev]
    cil = data / "vystupy/payments" / f"maily-{slug(a.nazev)}"
    try:
        s = vyrob(a, reg, seznam, cil, data / "vstupy/sablony-mailu", konf.nastaveni.maturitni_tridy)
    except OSError as e:
        raise Chyba(f"Soubor nebo složku nelze přečíst či zapsat: {e}. Zavři otevřené soubory.") from None
    for varovani in konf.varovani + seznam.varovani:
        tisk(f"Upozornění: {varovani}")
    for znacka in s["chybejici_udaje"]:
        tisk(f"Upozornění: šablona používá chybějící údaj, dosazeno {znacka}.")
    for slozka, pocet in s["po_tridach"].items():
        tisk(f"Konceptů ve složce {slozka}: {pocet}.")
    if "vice-trid" not in s["po_tridach"]:
        tisk("Konceptů ve složce vice-trid: 0.")
    tisk(f"Konceptů celkem: {s['mailu']}, s variantou maturant: {s['maturant']}.")
    tisk(f"Dětí bez mailu: {s['bez_mailu']}. Seznamy jsou u jednotlivých tříd.")
    if s["vadnych"]:
        tisk(f"Upozornění: adresy, které nevypadají jako e-mail: {s['vadnych']}, "
             f"seznam je ve {cil / 'vadne-adresy.txt'}.")
    if s["nedorucitelnych"]:
        tisk(f"Upozornění: Nedoručitelné adresy vynechané v mailech: {s['nedorucitelnych']}. "
             f"Oprav je v Bakalářích, seznam je ve {cil / 'vadne-adresy.txt'}.")
    if not konf.nastaveni.maturitni_tridy:
        tisk("Upozornění: chybí maturitní třídy v Nastavení akce.xlsx. Varianta maturant se nepoužije.")
    if s["chybejici_maturitni_tridy"]:
        tisk("Upozornění: maturitní třídy nejsou v exportu z Bakalářů: "
             + ", ".join(s["chybejici_maturitni_tridy"]) + ". Ověř Nastavení akce.xlsx.")
    for cesta in s["neschvalene"]:
        tisk(f"Upozornění: neschválená šablona {cesta}. Koncepty obsahují řádek NÁVRH TEXTU.")
    tisk(f"Nic se neodeslalo. Výstupy: {cil}. Před odesláním projdi POSTUP.txt.")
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
