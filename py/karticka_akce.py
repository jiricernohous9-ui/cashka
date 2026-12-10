"""Příloha k upomínce za akci: co žák za akci platí, co zaplatil a QR.

Stejná myšlenka jako kartička obědů: rodič vidí jednotlivé platby, ne
jen dluh, a QR kód mu vyplní účet, částku i oba symboly. Díky SS akce
v QR se jeho platba příště pozná sama a nespadne do fronty.
"""
from __future__ import annotations

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from karticka import SKOLA, UCET_SKOLY, _kc, _zaregistruj_font


def datum_cesky(d) -> str:
    """'15. 10. 2026'. Bez %-d, to Windows neumí."""
    if not hasattr(d, "strftime"):
        return ""
    return f"{d.day}. {d.month}. {d.year}"


def uloz(stav, akce, cesta, vs: str = "", ucet: str = UCET_SKOLY) -> str:
    """Vyrobí PDF. Vrací důvod, proč chybí QR, jinak prázdno."""
    font = _zaregistruj_font()
    u = stav.ucastnik
    doc = SimpleDocTemplate(str(cesta), pagesize=A4,
                            leftMargin=20 * mm, rightMargin=20 * mm,
                            topMargin=18 * mm, bottomMargin=18 * mm,
                            title=f"{akce.nazev} — {u.jmeno}")
    styl = ParagraphStyle("z", fontName=font, fontSize=10, leading=14)
    nadpis = ParagraphStyle("n", parent=styl, fontSize=14, spaceAfter=2)
    male = ParagraphStyle("m", parent=styl, fontSize=9, textColor=colors.grey)

    data = [["datum", "způsob", "zaplaceno"]]
    for h in sorted(stav.uhrady, key=lambda x: str(x.datum)):
        data.append([datum_cesky(h.datum), h.zpusob, _kc(h.castka)])
    if len(data) == 1:
        data.append(["", "zatím žádná platba", ""])
    data.append(["Celkem zaplaceno", "", _kc(stav.zaplaceno)])
    tabulka = Table(data, colWidths=[50 * mm, 60 * mm, 40 * mm])
    tabulka.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), font),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#D9D9D9")),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#FFF2CC")),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("ALIGN", (2, 0), (2, -1), "RIGHT"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))

    prvky = [
        Paragraph(f"Platba za akci: {akce.nazev}", nadpis),
        Paragraph(SKOLA, male),
        Spacer(1, 8 * mm),
        Paragraph(f"<b>{u.jmeno}</b>", styl),
        Paragraph(f"Třída: {u.trida}", styl) if u.trida else Spacer(1, 0),
        Spacer(1, 4 * mm),
        Paragraph(f"Cena akce pro žáka: {_kc(stav.predpis)} Kč", styl),
    ]
    if akce.splatnost:
        prvky.append(Paragraph(f"Splatnost: {datum_cesky(akce.splatnost)}", styl))
    prvky += [Spacer(1, 4 * mm), tabulka, Spacer(1, 5 * mm),
              Paragraph(f"<b>Zbývá zaplatit {_kc(stav.zbyva)} Kč</b>", styl)]

    duvod = ""
    if stav.zbyva > 0:
        blok, duvod = _blok_qr(stav.zbyva, u.jmeno, akce, vs, ucet, styl, male)
        prvky += blok
    doc.build(prvky)
    return duvod


def _blok_qr(castka, jmeno, akce, vs, ucet, styl, male):
    """Stejně jako u obědů: když QR nevyjde, příloha vznikne bez něj
    a důvod se vrátí nahoru, ať se to neztratí."""
    from io import BytesIO

    from reportlab.platypus import Image

    try:
        import segno

        from qr_platba import spayd

        obraz = BytesIO()
        segno.make(spayd(ucet, castka, vs=vs, zprava=f"{akce.nazev} {jmeno}",
                         ss=akce.ss), error="m").save(obraz, kind="png", scale=8, border=2)
        obraz.seek(0)
    except Exception as e:
        return [], f"QR se nepodařilo vyrobit: {type(e).__name__}: {e}"

    popis = f"Účet {ucet}"
    if akce.ss:
        popis += f", specifický symbol {akce.ss}"
    if str(vs or "").strip():
        popis += f", variabilní symbol {str(vs).strip()}"
    return [
        Spacer(1, 6 * mm),
        Paragraph("Zaplatit naskenováním v bankovní aplikaci:", styl),
        Spacer(1, 2 * mm),
        Image(obraz, width=32 * mm, height=32 * mm, hAlign="LEFT"),
        Spacer(1, 2 * mm),
        Paragraph(popis, male),
    ], ""
