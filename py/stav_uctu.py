"""Měsíční stav účtu za obědy rodinám přihlášeným v anketě.

Rozhodnuto 19. 10. 2026 (Jiří): rodina se přihlásí odkazem z mailu
rodičům (anketa ve Forms, viz anketa.py) a každý měsíc pak dostane stav
účtu, i když je v plusu. Vzniká v měsíčním běhu hned po upomínkách:

- jeden koncept na rodinu (`mail_rodicum.rodiny`, adresy z Bakalářů,
  ne z formuláře), v něm řádek za každé přihlášené dítě a jeho kartička
  v příloze, stejná jako u upomínky,
- dítě, které tento měsíc dostává upomínku, se vynechá, kartičku má
  v upomínce; jeho sourozenci stav dostanou,
- na konci odkaz, který ve formuláři předvyplní Ne: odhlášení se načte
  stejně jako přihlášení.

Program nic neodesílá a netipuje. Přihlášené VS, které v evidenci obědů
nejde najít jednoznačně nebo nemá platnou adresu, jde do
`ke-kontrole.txt` spolu s odpověďmi z ankety, kterým program nerozumí.

Výstup do `vystupy/<měsíc>/stav-uctu`:

    maily/*.eml        koncept pro každou rodinu, dvojklik otevře Outlook
    karticky/*.pdf     kartička každého dítěte v mailech
    prehled.xlsx       který mail jde komu a za které děti
    ke-kontrole.txt    co program neposlal a proč
"""
import html as html_mod
import shutil
import sys
from collections import Counter
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import anketa  # noqa: E402
import mail_rodicum  # noqa: E402
import maily  # noqa: E402
import registr as registr_mod  # noqa: E402
from evidence import HRANICE_UPOMINKY  # noqa: E402
from karticka import uloz_karticku  # noqa: E402
from normalizace import normalizuj  # noqa: E402
from prostredi import Chyba, jediny_soubor, vyprazdni_slozku  # noqa: E402

SLOZKA = "stav-uctu"
OBDOBI = "září 2026 - červen 2027"
NEPRIHLASEN = "není přihlášen ke stavu účtu"

VETA_ODHLASENI = ("Pokud už stav účtu dostávat nechcete, klikněte na odkaz "
                  "níže a formulář odešlete.")
ODKAZ_ODHLASENI = "Stav účtu už dostávat nechci"


def _kc(hodnota: float) -> str:
    return f"{hodnota:,.0f}".replace(",", " ")


def _radek(z, stav) -> str:
    if stav.celkem >= 0.5:
        zustatek = f"přeplatek {_kc(stav.celkem)} Kč"
    elif stav.celkem <= -0.5:
        zustatek = f"nedoplatek {_kc(-stav.celkem)} Kč"
    else:
        zustatek = "účet je vyrovnaný"
    radky = [f"{z.jmeno}, třída {z.trida}: {zustatek}"]
    if stav.celkem <= -0.5:
        # Pod hranicí upomínky (nad ní dítě stav nedostane): údaje k úhradě,
        # QR je na kartičce.
        radky += ["Nedoplatek prosíme uhradit s těmito údaji:",
                  maily._platebni_udaje(str(z.vs).strip(), -stav.celkem)]
    return "\n".join(radky)


def koncept(rodina, stavy: dict, mesic: str, karticky: list,
            podpis: str = "", odhlasit=()) -> EmailMessage:
    """Koncept pro jednu rodinu. `stavy` je VS -> StavZaka.

    `odhlasit` jsou VS všech přihlášených dětí rodiny, i těch, které
    tento měsíc mají místo stavu upomínku: odhlášení platí pro rodinu.
    """
    uvod = ["Dobrý den,",
            f"posíláme stav účtu za obědy ve školní jídelně po zaúčtování "
            f"plateb a obědů za {mesic}. Podrobné vyúčtování za každé dítě "
            f"najdete v příloze."]
    deti = [_radek(z, stavy[str(z.vs).strip()]) for z in rodina.deti]
    odkaz = anketa.odkaz(list(odhlasit) or [z.vs for z in rodina.deti], anketa.NE)
    zaver = ["Děkujeme.", "S pozdravem,"]

    casti = uvod + deti + [VETA_ODHLASENI + "\n" + f"{ODKAZ_ODHLASENI}: {odkaz}"] + zaver
    text = "\n\n".join(casti) + (f"\n{podpis.strip()}" if podpis.strip() else "")

    def odstavec(t):
        return "<p>" + "<br>".join(html_mod.escape(r) for r in t.split("\n")) + "</p>"

    obsah = "".join(odstavec(t) for t in uvod + deti + [VETA_ODHLASENI])
    obsah += (f'<p><a href="{html_mod.escape(odkaz)}">'
              f"{html_mod.escape(ODKAZ_ODHLASENI)}</a></p>")
    obsah += "".join(odstavec(t) for t in zaver)
    html = (f'<html><body><div style="{maily.PISMO}">{obsah}</div>'
            f"{maily.podpis_html(podpis)}</body></html>")

    zprava = EmailMessage()
    zprava["To"] = ", ".join(rodina.adresy)
    zprava["Subject"] = f"Stav účtu za obědy za {mesic}"
    # Bez X-Unsent Outlook otevře .eml jen ke čtení a nejde odeslat.
    zprava["X-Unsent"] = "1"
    zprava.set_content(text)
    zprava.add_alternative(html, subtype="html")
    for cesta in karticky:
        zprava.add_attachment(Path(cesta).read_bytes(), maintype="application",
                              subtype="pdf", filename=Path(cesta).name)
    return zprava


def _vyber(evidence, zaci, prihlasene, hranice):
    """(VS -> klíč evidence, kolik s upomínkou, ke kontrole).

    Žák z Bakalářů se k evidenci páruje podle jména i třídy (obojí
    normalizovaně), ne přes maily.adresar: tam samotné jméno stačí, když
    v Bakalářích nemá jmenovce, a po odchodu jmenovce z jiné třídy by
    rodina dostala zůstatek a kartičku cizího dítěte. Co nesedí na
    právě jednoho, jde ke kontrole.
    """
    def klic(jmeno, trida):
        return normalizuj(jmeno), registr_mod._trida(trida)

    podle = {}
    for k, s in evidence.zaci.items():
        podle.setdefault(klic(s.jmeno, s.trida), []).append(k)
    v_registru = Counter(klic(z.jmeno, z.trida) for z in zaci)
    zaci_vs = {}
    for z in zaci:
        zaci_vs.setdefault(str(z.vs or "").strip(), []).append(z)
    vybrane, s_upominkou, kontrola = {}, 0, []
    for vs in sorted(prihlasene):
        nalezeni = zaci_vs.get(vs, [])
        if len(nalezeni) != 1:
            kontrola.append(f"VS {vs}: v Bakalářích {'není' if not nalezeni else 'má víc dětí'}")
            continue
        z = nalezeni[0]
        klice = podle.get(klic(z.jmeno, z.trida), [])
        if len(klice) != 1 or v_registru[klic(z.jmeno, z.trida)] != 1:
            kontrola.append(f"{z.jmeno} ({z.trida}), VS {vs}: v evidenci obědů "
                            f"nejde jednoznačně najít")
        elif evidence.stav(klice[0]).dluh >= hranice:
            s_upominkou += 1
        else:
            vybrane[vs] = klice[0]
    return vybrane, s_upominkou, kontrola


def _uloz_prehled(radky, cesta: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Stav účtu"
    ws.append(["Mail", "Komu", "Děti (třída, VS)"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in radky:
        ws.append(r)
    for sloupec, sirka in zip("ABC", (34, 50, 70)):
        ws.column_dimensions[sloupec].width = sirka
    wb.save(cesta)


def vyrob(evidence, zaci, prihlasene, mesic: str, cil: Path, podpis: str = "",
          sporne_vs=frozenset(), hranice: float = HRANICE_UPOMINKY,
          kontrola_ankety=()) -> dict:
    """Zapíše koncepty, kartičky, přehled a seznam ke kontrole do `cil`.

    `zaci` jsou žáci z Bakalářů z tříd s obědy, `prihlasene` VS z ankety.
    """
    cil = Path(cil)
    prihlasene = {str(v).strip() for v in prihlasene}
    vybrane, s_upominkou, kontrola = _vyber(evidence, zaci, prihlasene, hranice)
    # Rodiny ze všech přihlášených, ať odkaz na odhlášení nese i dítě,
    # které tento měsíc má upomínku. Mail jde jen za vybrané děti.
    seznam = []
    for r in mail_rodicum.rodiny(
            zaci, sporne_vs,
            lambda z: "" if str(z.vs).strip() in prihlasene else NEPRIHLASEN)[0]:
        deti = [z for z in r.deti if str(z.vs).strip() in vybrane]
        if deti:
            seznam.append((mail_rodicum.Rodina(deti, r.adresy),
                           [z.vs for z in r.deti]))
    v_mailu = {str(z.vs).strip() for r, _ in seznam for z in r.deti}
    for z in zaci:
        vs = str(z.vs).strip()
        if vs in vybrane and vs not in v_mailu:
            proc = ("VS má v Bakalářích víc dětí" if vs in sporne_vs
                    else "bez platné adresy rodiče")
            kontrola.append(f"{z.jmeno} ({z.trida}), VS {vs}: {proc}")
    try:
        vyprazdni_slozku(cil)
        (cil / "maily").mkdir(parents=True)
        (cil / "karticky").mkdir()
    except OSError:
        raise Chyba(f"Složku {cil} nejde přepsat, nejspíš je některý koncept nebo "
                    f"kartička otevřená. Zavři ji a spusť znovu.") from None

    radky, bez_qr = [], ""
    for i, (rodina, odhlasit) in enumerate(seznam, start=1):
        stavy, karticky = {}, []
        for z in rodina.deti:
            vs = str(z.vs).strip()
            klic = vybrane[vs]
            stavy[vs] = evidence.stav(klic)
            cesta = cil / "karticky" / maily.nazev_prilohy(klic, mesic)
            bez_qr = uloz_karticku(stavy[vs], cesta, obdobi=OBDOBI, vs=vs) or bez_qr
            karticky.append(cesta)
        nazev = mail_rodicum._nazev(i, rodina)
        zprava = koncept(rodina, stavy, mesic, karticky, podpis, odhlasit)
        (cil / "maily" / nazev).write_bytes(bytes(zprava))
        radky.append([nazev, ", ".join(rodina.adresy),
                      "; ".join(f"{z.jmeno} ({z.trida}, {z.vs})" for z in rodina.deti)])
    _uloz_prehled(radky, cil / "prehled.xlsx")
    kontrola += list(kontrola_ankety)
    if kontrola:
        (cil / "ke-kontrole.txt").write_text("\n".join(kontrola), encoding="utf-8")
    return {"mailu": len(seznam), "deti": len(v_mailu), "s_upominkou": s_upominkou,
            "ke_kontrole": len(kontrola), "bez_qr": bez_qr}


def z_behu(data, evidence, zaci, sporne_vs, mesic: str, cil: Path, podpis: str = ""):
    """Stav účtu v měsíčním běhu. Bez exportu ankety vrátí None.

    Známé VS jsou žáci tříd s obědy bez sdílených, jako v anketa.main.
    """
    slozka = Path(data) / "vstupy" / "anketa"
    if not any(f for f in slozka.glob("*.xlsx") if not f.name.startswith("~$")):
        return None
    soubor = jediny_soubor(slozka, ["*.xlsx"], "export odpovědí z ankety o stavu účtu")
    zname = {str(z.vs).strip() for z in zaci
             if str(z.vs or "").strip() and str(z.vs).strip() not in sporne_vs}
    odpovedi = anketa.nacti(soubor, zname)
    kontrola = ([f"Anketa, číslo mezi strávníky není nebo je sdílené: {r}"
                 for r in odpovedi.nezname]
                + [f"Anketa, odpověď k ruční kontrole: {r}" for r in odpovedi.nejasne])
    s = vyrob(evidence, zaci, odpovedi.prihlasene, mesic, cil, podpis,
              sporne_vs, kontrola_ankety=kontrola)
    s.update(soubor=soubor.name, nezname=odpovedi.nezname, nejasne=odpovedi.nejasne)
    return s


def v_behu(data, evidence, registr, mesic: str, cil_mesice: Path,
           podpis: str = "") -> None:
    """Stav účtu z měsíčního běhu nebo dořešení fronty, se shrnutím.

    Nikdy nespadne: volá se, až je měsíc zapsaný, a pád by přeskočil
    archivaci vstupů. Problém jen ohlásí, upomínky a stav roku platí dál.
    """
    sporne = set(registr.potize_vs.duplicitni) if registr.potize_vs else set()
    try:
        s = z_behu(data, evidence, registr.zaci, sporne, mesic,
                   Path(cil_mesice) / SLOZKA, podpis)
    except Exception as e:
        print(f"  ⚠ Stav účtu nevznikl: {e}")
        print("     Zkontroluj export ankety ve vstupy\\anketa a spusť "
              "Vyrobit maily znovu.bat.")
        return
    if s is None:
        print("  stav účtu: ve vstupy\\anketa chybí export ankety, nevznikl")
        return
    print(f"  stav účtu přihlášeným: {s['mailu']} mailů ({s['deti']} dětí), "
          f"složka {SLOZKA}\\maily")
    if s["s_upominkou"]:
        print(f"     bez stavu, protože mají upomínku: {s['s_upominkou']} dětí")
    if s["ke_kontrole"]:
        print(f"  ⚠ stav účtu ke kontrole: {s['ke_kontrole']}, seznam je "
              f"v {SLOZKA}\\ke-kontrole.txt")
    if s["bez_qr"]:
        print(f"  ⚠ kartičky stavu účtu bez QR: {s['bez_qr']}")
