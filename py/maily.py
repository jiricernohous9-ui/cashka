"""Koncepty mailů rodičům.

Šablony jsou doslovné podle toho, co Fína posílá dnes; texty pocházejí
ze dvou reálných mailů, které přeposlala 3. 9. 2026.

Generátor **nic neodesílá**. Vyrobí koncepty, které někdo projde a teprve
pak odešle. Chyba v datech tak nedojede k dvaceti rodičům dřív, než si
jí někdo všimne.
"""
import html as html_mod
import re
import unicodedata
from pathlib import Path
from dataclasses import dataclass, field

from evidence import HRANICE_UPOMINKY

# Žádá se celý nesplacený zůstatek, ne jen rozdíl za poslední měsíc
# (rozhodl Jiří 5. 9.). Jinak by se dluh kumuloval donekonečna a číslo
# v mailu by nesouhlasilo s řádkem Celkem na kartičce. Proto "celkem".
NEDOPLATEK = "nedoplatek"
PREPLATEK = "preplatek"
UCET_SKOLY = "3268155349/0800"
SS_OBEDY = "402015"

PREDMETY = {
    NEDOPLATEK: "Nedoplatek ve školní jídelně",
    PREPLATEK: "Přeplatek ve školní jídelně",
}

TELO_NEDOPLATEK = """Vážení rodiče,

k vyúčtování za měsíc {mesic} evidujeme nedoplatek za stravné celkem \
{castka} Kč. Prosím o uhrazení na účet školy:

{platebni_udaje}

{veta_qr}

Pokud jste již zaplatili, tuto zprávu prosím neberte v potaz.

Vyúčtování za {zak} ({trida}) najdete v příloze.

Děkuji za pochopení a spolupráci.

S pozdravem,"""

# Věta o QR. V HTML podobě je QR přímo pod platebními údaji (telo_html),
# v textové podobě jen na kartičce.
VETA_QR = ("Nejjednodušší je naskenovat QR kód v příloze, tím se platba "
           "vyplní sama i se symboly.")
VETA_QR_HTML = ("Nejjednodušší je naskenovat QR kód výše nebo na vyúčtování "
                "v příloze, tím se platba vyplní sama i se symboly.")
QR_PIXELU = 160

TELO_PREPLATEK = """Dobrý den,

dle evidence školního stravování evidujeme u {zak} přeplatek ve výši {castka} Kč.

Vyúčtování najdete v příloze.

Chtěla bych se zeptat, zda si přejete přeplatek vrátit na účet, nebo jej \
ponechat na účtu školní jídelny pro následující školní rok.

V případě vrácení prosím o potvrzení, zda můžeme částku zaslat na účet, \
ze kterého byla provedena poslední platba za stravování.

Děkuji za informaci.

S pozdravem"""


@dataclass
class Koncept:
    zak: str
    trida: str
    typ: str
    castka: float
    komu: list = field(default_factory=list)
    predmet: str = ""
    telo: str = ""
    priloha: str = ""
    chyba: str = ""

    @property
    def lze_odeslat(self) -> bool:
        return bool(self.komu) and not self.chyba


def _bez_diakritiky(text: str) -> str:
    rozlozeno = unicodedata.normalize("NFD", text)
    return "".join(z for z in rozlozeno if unicodedata.category(z) != "Mn")


def nazev_prilohy(zak: str, mesic: str) -> str:
    """Název souboru bez diakritiky a mezer.

    Kartička projde mailem, SharePointem i Windows, takže se v názvu
    nesmí spolehnout na to, že všude přežije 'ř' nebo mezera.
    """
    zaklad = _bez_diakritiky(f"{zak} {mesic}").lower()
    return re.sub(r"[^a-z0-9]+", "-", zaklad).strip("-") + ".pdf"


def _castka(hodnota: float) -> str:
    return f"{hodnota:,.0f}".replace(",", " ")


def nacti_podpis(koren) -> str:
    """Podpis z `podpis.txt` vedle dat.

    Textový soubor schválně, ne konstanta v kódu: při předání Báře
    se mění jeden řádek a nikdo nesahá do programu.
    """
    cesta = Path(koren) / "podpis.txt"
    if not cesta.exists():
        return ""
    return cesta.read_text(encoding="utf-8").strip()


def _platebni_udaje(vs: str, castka: float) -> str:
    """Platební údaje pod sebou, každý na svém řádku.

    Bez symbolů rodič neví, jak platbu označit, ačkoli se to po něm
    chce. V jedné větě se špatně opisují (Fína, 7. 10. 2026). Specifický
    symbol je společný všem, variabilní má každý svůj, a žák bez
    evidenčního čísla (nový, přestup) prostě nemá.
    """
    radky = [f"Číslo účtu: {UCET_SKOLY}"]
    if str(vs or "").strip():
        radky.append(f"Variabilní symbol: {str(vs).strip()}")
    radky += [f"Specifický symbol: {SS_OBEDY}", f"Částka: {_castka(castka)} Kč"]
    return "\n".join(radky)


# Podpis v HTML podobě mailu, podle podpisu studijního oddělení
# v Outlooku. Jedno písmo, barevný nadpis a tučné popisky.
BARVA = "#2f86b0"
PISMO = "font-family:Calibri,Arial,sans-serif;font-size:11pt;color:#222"
STYL_POPISKU = f' style="color:{BARVA}"'
_ODKAZ = re.compile(r"([\w.+-]+@[\w-]+(?:\.[\w-]+)+)|((?:https?://)?www\.[\w-]+(?:\.[\w-]+)+)")


def _odkazy(text: str) -> str:
    def nahrad(m):
        if m.group(1):
            return f'<a href="mailto:{m.group(1)}">{m.group(1)}</a>'
        adresa = m.group(2)
        cil = adresa if adresa.startswith("http") else f"https://{adresa}"
        return f'<a href="{cil}">{adresa}</a>'
    return _ODKAZ.sub(nahrad, text)


def _radek_podpisu(radek: str) -> str:
    casti = []
    for cast in radek.split(" | "):
        cast = html_mod.escape(cast.strip())
        popisek, dvojtecka, zbytek = cast.partition(":")
        if dvojtecka and 0 < len(popisek) <= 20 and "@" not in popisek:
            casti.append(f"<b{STYL_POPISKU}>{popisek}:</b>{_odkazy(zbytek)}")
        else:
            casti.append(_odkazy(cast))
    obsah = " | ".join(casti)
    if re.search(r"s\.\s?r\.\s?o\.", radek):
        obsah = f"<b{STYL_POPISKU}>{obsah}</b>"
    return obsah


def podpis_html(podpis: str) -> str:
    """Podpis z podpis.txt jako HTML. První řádek je nadpis."""
    radky = podpis.strip().splitlines()
    if not radky:
        return ""
    vystup = [f'<p style="margin:0 0 8px 0"><b style="color:{BARVA};font-size:14pt">'
              f"{html_mod.escape(radky[0].strip())}</b></p>"]
    odstavec = []
    for radek in radky[1:] + [""]:
        if radek.strip():
            odstavec.append(_radek_podpisu(radek))
        elif odstavec:
            vystup.append('<p style="margin:0 0 8px 0">' + "<br>".join(odstavec) + "</p>")
            odstavec = []
    return f'<div style="{PISMO}">' + "".join(vystup) + "</div>"


def telo_html(telo: str, podpis: str = "", qr_cid: str = "") -> str:
    """HTML podoba mailu: stejný text, podpis naformátovaný.

    S `qr_cid` přijde obrázek QR platby hned pod odstavec s platebními
    údaji (rozhodl Jiří 9. 10. 2026) a věta o QR odkáže nahoru.
    """
    text = telo
    if podpis.strip() and text.rstrip().endswith(podpis.strip()):
        text = text.rstrip()[: -len(podpis.strip())]
    odstavce = [o for o in re.split(r"\n\s*\n", text.strip()) if o.strip()]
    # Bez odstavce s účtem obrázek nemá kam a věta o QR zůstane, jak je.
    s_qr = next((i for i, o in enumerate(odstavce) if "Číslo účtu:" in o), None) \
        if qr_cid else None
    obsah = ""
    for i, o in enumerate(odstavce):
        if s_qr is not None:
            o = o.replace(VETA_QR, VETA_QR_HTML)
        obsah += "<p>" + "<br>".join(_odkazy(html_mod.escape(r))
                                     for r in o.splitlines()) + "</p>"
        if i == s_qr:
            obsah += (f'<p><img src="cid:{qr_cid}" width="{QR_PIXELU}" '
                      f'height="{QR_PIXELU}" alt="QR platba"></p>')
    return (f'<html><body><div style="{PISMO}">{obsah}</div>'
            f"{podpis_html(podpis)}</body></html>")


def qr_upominky(koncept, vs: str = ""):
    """(PNG, důvod) QR platby na dluh z upomínky, stejné jako na kartičce.

    Když se nepovede, mail vznikne bez obrázku a důvod se vrátí nahoru:
    QR je i na kartičce a údaje v textu, ale tiše chybět nesmí.
    """
    from io import BytesIO

    # QR jen k úhradě dluhu. U přeplatku by vyzýval k zaplacení přeplatku.
    if getattr(koncept, "typ", NEDOPLATEK) != NEDOPLATEK or koncept.castka <= 0:
        return None, ""
    try:
        import segno

        import qr_platba

        jmeno = re.sub(r"\s*\([^)]*\)$", "", koncept.zak)
        obraz = BytesIO()
        segno.make(qr_platba.spayd(UCET_SKOLY, koncept.castka, vs=vs,
                                   zprava=f"Obedy {jmeno}"),
                   error="m").save(obraz, kind="png", scale=8, border=2)
        return obraz.getvalue(), ""
    except Exception as e:
        return None, f"QR do mailu se nepodařilo vyrobit: {type(e).__name__}: {e}"


def adresar(zaci_registru):
    """(adresy, VS) z exportu z Bakalářů, klíčované jako evidence.

    Jmenovci mají klíč se třídou ('Malá Tereza (6.C)'), stejně jako
    v Evidence.pridej_zaka. Podle samotného jména by vyhrál ten druhý
    a upomínka prvního by šla cizím rodičům s cizím VS.
    """
    from collections import Counter
    kolik = Counter(z.jmeno for z in zaci_registru)
    adresy, vs = {}, {}
    for z in zaci_registru:
        # Každý žák i pod jménem se třídou: evidence ho tak vede, když
        # měl jmenovce, i když ten mezitím odešel. Samotné jméno jen
        # u jedinečných, jinak by vyhrál jeden z jmenovců.
        klice = [f"{z.jmeno} ({z.trida})"] + ([z.jmeno] if kolik[z.jmeno] == 1 else [])
        for klic in klice:
            adresy[klic] = list(z.zastupci)
            vs[klic] = z.vs
    return adresy, vs


def najdi_v_adresari(mapa: dict, klic: str, zak, vychozi=None):
    """Údaj žáka podle klíče evidence, jinak podle jména a třídy."""
    if klic in mapa:
        return mapa[klic]
    return mapa.get(f"{zak.jmeno} ({zak.trida})", vychozi)


def koncepty(evidence, maily_zaku: dict, mesic: str, typ: str,
             hranice: float = HRANICE_UPOMINKY,
             vs_zaku: dict | None = None, podpis: str = "") -> list:
    """Vyrobí koncepty pro daný typ vyúčtování.

    `maily_zaku` je mapa jméno žáka -> [(jméno zástupce, e-mail), …],
    `vs_zaku` jméno žáka -> evidenční číslo, ze kterého se stane
    variabilní symbol. Žák bez e-mailu se **nezahodí**, ale vrátí se
    s vyplněnou chybou, aby bylo vidět, že mu nikdo nenapsal.
    """
    vs_zaku = vs_zaku or {}
    chybi_podpis = "" if podpis.strip() else "chybí podpis (podpis.txt)"
    if typ == NEDOPLATEK:
        vybrani = evidence.dluznici(hranice=hranice)
    else:
        vybrani = evidence.preplatky()

    klice = {id(z): k for k, z in evidence.zaci.items()}
    hotove = []
    for zak in vybrani:
        # Klíč evidence, u jmenovců se třídou. Podle něj adresy, VS
        # i název kartičky, ať se jmenovci nepoplete nic z toho.
        klic = klice.get(id(zak), zak.jmeno)
        adresy = [m for _, m in najdi_v_adresari(maily_zaku, klic, zak, []) if m]
        castka = zak.dluh if typ == NEDOPLATEK else zak.celkem
        sablona = TELO_NEDOPLATEK if typ == NEDOPLATEK else TELO_PREPLATEK
        hotove.append(Koncept(
            zak=klic,
            trida=zak.trida,
            typ=typ,
            castka=castka,
            komu=adresy,
            # Jméno v předmětu, ne v oslovení: rodič se dvěma dětmi
            # jinak dostane dva shodné maily a nepozná, který je který.
            # V 1. pádě za dvojtečkou, takže se nic neskloňuje a nehrozí
            # trapas typu "pane Novák" nebo "pane Němec".
            predmet=f"{PREDMETY[typ]}: {zak.jmeno} ({zak.trida})",
            telo=sablona.format(
                mesic=mesic, castka=_castka(castka), ucet=UCET_SKOLY, veta_qr=VETA_QR,
                zak=zak.jmeno, trida=zak.trida,
                platebni_udaje=_platebni_udaje(
                    najdi_v_adresari(vs_zaku, klic, zak, ""), castka)) + (
                    f"\n{podpis.strip()}" if podpis.strip() else ""),
            priloha=nazev_prilohy(klic, mesic),
            chyba="; ".join(x for x in [
                "" if adresy else "chybí e-mail na zákonného zástupce",
                chybi_podpis,
            ] if x),
        ))
    return hotove


def uloz_koncepty(koncepty, cesta) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    sh = wb.active
    sh.title = "Koncepty"
    hlavicky = ["žák", "třída", "komu", "předmět", "částka", "příloha", "problém", "tělo"]
    for j, h in enumerate(hlavicky, start=1):
        sh.cell(row=1, column=j, value=h).font = Font(bold=True)
    for i, k in enumerate(koncepty, start=2):
        for j, v in enumerate([k.zak, k.trida, "; ".join(k.komu), k.predmet,
                               k.castka, k.priloha, k.chyba, k.telo], start=1):
            sh.cell(row=i, column=j, value=v)
    for j, s in enumerate([26, 8, 34, 30, 10, 30, 28, 90], start=1):
        sh.column_dimensions[chr(64 + j)].width = s
    sh.freeze_panes = "A2"
    wb.save(cesta)
