"""Kartička žáka jako PDF příloha k mailu rodičům.

Kopíruje tabulku, kterou Fína dosud skládala ručně v Excelu:
nadpis, období, jméno, třída, řádek na každý měsíc a součet.

Výpočet je ověřený proti dvěma reálným kartičkám do koruny:
    Kč      = odebráno ks × 52
    rozdíl  = hrazeno − Kč      (měsíční, ne kumulativní)
    celkem  = počáteční zůstatek + součet měsíčních rozdílů
"""
import platform
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from evidence import MESICE, SAZBA_KC

UCET_SKOLY = "3268155349/0800"

SKOLA = "Gymnázium mezinárodních a veřejných vztahů Praha s. r. o."
NAZEV_FONTU = "Obedy"

# Vestavěné fonty reportlabu neumí české znaky (ř, ě, ů), takže se musí
# vzít systémový TTF. Pořadí podle toho, kde to poběží: vývoj na Macu,
# provoz nejspíš na Windows ve škole.
#
# Tučná varianta se hledá zvlášť, protože reportlab bez ní značku <b>
# tiše ignoruje. Jméno žáka a shrnutí dluhu by pak na kartičce splynuly
# se zbytkem a nikdo by si toho nevšiml.
KANDIDATI_FONTU = [
    ("/Library/Fonts/Arial Unicode.ttf",
     "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
     "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial.ttf",
     "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("C:/Windows/Fonts/calibri.ttf", "C:/Windows/Fonts/calibrib.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
     "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
]


def najdi_font():
    """Vrátí cestu k prvnímu fontu, který umí českou diakritiku."""
    for cesta, _ in KANDIDATI_FONTU:
        if Path(cesta).exists():
            return cesta
    return None


def _najdi_tucny(zakladni: str):
    """Tučná varianta k danému fontu, když na stroji je."""
    for cesta, tucny in KANDIDATI_FONTU:
        if cesta == zakladni and tucny and Path(tucny).exists():
            return tucny
    return None


def _zaregistruj_font() -> str:
    if NAZEV_FONTU in pdfmetrics.getRegisteredFontNames():
        return NAZEV_FONTU
    cesta = najdi_font()
    if not cesta:
        raise RuntimeError(
            "Nenašel jsem font s českou diakritikou. Doplň cestu do "
            "KANDIDATI_FONTU v karticka.py, jinak by v kartičce chyběly háčky."
        )
    pdfmetrics.registerFont(TTFont(NAZEV_FONTU, cesta))
    # Když tučná varianta chybí, zaregistruje se pod jejím jménem ta
    # obyčejná. Kartička tím přijde o zvýraznění, ale vznikne, což je
    # pořád lepší než spadnout kvůli fontu.
    tucny = _najdi_tucny(cesta) or cesta
    pdfmetrics.registerFont(TTFont(f"{NAZEV_FONTU}-Bold", tucny))
    pdfmetrics.registerFontFamily(NAZEV_FONTU, normal=NAZEV_FONTU,
                                  bold=f"{NAZEV_FONTU}-Bold",
                                  italic=NAZEV_FONTU,
                                  boldItalic=f"{NAZEV_FONTU}-Bold")
    return NAZEV_FONTU


def _kc(hodnota) -> str:
    """Číslo s mezerou po tisících, jak je zvyklá Fína i rodiče."""
    # round(), ať haléře pod nulou nedají „-0“.
    return f"{round(hodnota):,}".replace(",", "\u00a0")


def uloz_karticku(zak, cesta, obdobi: str, sazba: int = SAZBA_KC,
                  vs: str = "", ucet: str = UCET_SKOLY) -> str:
    """Vyrobí kartičku. Vrací důvod, proč chybí QR, jinak prázdno."""
    font = _zaregistruj_font()
    doc = SimpleDocTemplate(
        str(cesta), pagesize=A4,
        leftMargin=20 * mm, rightMargin=20 * mm,
        topMargin=18 * mm, bottomMargin=18 * mm,
        title=f"Vyúčtování obědů — {zak.jmeno}",
    )
    styl = ParagraphStyle("z", fontName=font, fontSize=10, leading=14)
    nadpis = ParagraphStyle("n", parent=styl, fontSize=14, spaceAfter=2)
    male = ParagraphStyle("m", parent=styl, fontSize=9, textColor=colors.grey)

    # 'odebráno Kč' místo holého 'Kč': tvoří dvojici s 'odebráno ks'
    # a rodič hned vidí, že jde o cenu snědeného, ne o jeho platbu.
    data = [["", "hrazeno/převedeno", "odebráno ks", "odebráno Kč",
             "přeplatek/nedoplatek"]]
    if zak.pocatecni_zustatek:
        data.append(["převod z minulého roku", _kc(zak.pocatecni_zustatek),
                     "", "", _kc(zak.pocatecni_zustatek)])
    for m in MESICE:
        z = zak.mesice.get(m)
        nazev = m.capitalize()
        if z is None:
            data.append([nazev, "", "", "", ""])
        else:
            data.append([nazev, _kc(z.hrazeno), str(z.odebrano),
                         _kc(z.kc), _kc(z.rozdil)])
    data.append(["Celkem",
                 _kc(zak.pocatecni_zustatek + sum(m.hrazeno for m in zak.mesice.values())),
                 str(sum(m.odebrano for m in zak.mesice.values())),
                 _kc(sum(m.kc for m in zak.mesice.values())),
                 _kc(zak.celkem)])

    # Haléřový nedoplatek je po zaokrouhlení nula: bez QR a jako v mailu
    # se stavem účtu (stav_uctu), jinak by si mail a příloha odporovaly.
    zaporny = zak.celkem <= -0.5
    shrnuti = (f"Nedoplatek {_kc(-zak.celkem)} Kč" if zaporny
               else f"Přeplatek {_kc(zak.celkem)} Kč")

    tabulka = Table(data, colWidths=[42 * mm, 34 * mm, 24 * mm, 24 * mm, 40 * mm])
    tabulka.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), font),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#D9D9D9")),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#FFF2CC")),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("BOX", (0, 0), (-1, -1), 1, colors.black),
        ("ALIGN", (1, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))

    prvky = [
        Paragraph("Vyúčtování obědů", nadpis),
        Paragraph(obdobi, male),
        Paragraph(SKOLA, male),
        Paragraph(f"Cena jednoho oběda: {sazba} Kč", male),
        Spacer(1, 8 * mm),
        Paragraph(f"<b>{zak.jmeno}</b>", styl),
        Paragraph(f"Třída: {zak.trida}", styl),
        Spacer(1, 5 * mm),
        tabulka,
        Spacer(1, 5 * mm),
        Paragraph(f"<b>{shrnuti}</b>", styl),
    ]

    # QR jen tomu, kdo má co platit. U přeplatku by mátlo, tam se
    # naopak ptáme rodiče, jestli ho chce vrátit.
    duvod = ""
    if zaporny:
        blok, duvod = _blok_qr(-zak.celkem, zak.jmeno, vs, ucet, styl, male)
        prvky += blok

    doc.build(prvky)
    return duvod


def _blok_qr(castka: float, jmeno: str, vs: str, ucet: str, styl, male):
    """QR platba pod shrnutí, ať rodič nic neopisuje.

    Vrací (prvky, důvod). Když se kód nepovede, kartička vznikne bez
    něj, protože přijít kvůli QR o celé vyúčtování by bylo horší a
    údaje k zaplacení jsou i v textu upomínky. **Důvod se ale musí
    vrátit nahoru**: u Fíny chybělo v balíčku segno, kartičky vyšly
    bez QR a nic to neohlásilo, takže si toho nikdo nevšiml.
    """
    from io import BytesIO

    from reportlab.platypus import Image

    try:
        import segno

        from qr_platba import spayd

        obraz = BytesIO()
        segno.make(spayd(ucet, castka, vs=vs, zprava=f"Obedy {jmeno}"),
                   error="m").save(obraz, kind="png", scale=8, border=2)
        obraz.seek(0)
    except Exception as e:
        return [], f"QR se nepodařilo vyrobit: {type(e).__name__}: {e}"

    # Každý údaj na svém řádku, v jedné větě se špatně opisují (Fína 7. 10.).
    radky = [f"Číslo účtu: {ucet}"]
    if str(vs or "").strip():
        radky.append(f"Variabilní symbol: {str(vs).strip()}")
    radky.append("Specifický symbol: 402015")
    radky.append(f"Částka: {castka:,.0f} Kč".replace(",", "\xa0"))
    popis = "<br/>".join(radky)
    return [
        Spacer(1, 6 * mm),
        Paragraph("Zaplatit naskenováním v bankovní aplikaci:", styl),
        Spacer(1, 2 * mm),
        Image(obraz, width=32 * mm, height=32 * mm, hAlign="LEFT"),
        Spacer(1, 2 * mm),
        Paragraph(popis, male),
    ], ""
