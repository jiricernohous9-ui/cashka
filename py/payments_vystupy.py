"""Výstupy Payments: co dostane studijní oddělení a co ekonomka.

Studijní oddělení (složka `vystupy/payments/`):

    souhrn-akci.xlsx      jedna řádka na akci: kolik žáků zaplatilo, kolik ne
    akce/<akce>.xlsx      za každou akci žák, kolik zaplatil, kolik zbývá, stav;
                          místo ručního „ano" částka, aby šlo sčítat
    nezarazene.xlsx       fronta: co program nezařadil, s rozbalovátky
    upominky/             koncepty mailů (.eml) s přílohou a QR, nic se neodesílá

Ekonomka (složka `vystupy/payments/ekonomka/`, samostatný soubor):

    prehled-akci.xlsx     vybráno, zálohy dodavatelům, zbývá odeslat, termíny

Zálohy a termíny dodavatelů jsou jen v souboru ekonomky. Přála si to
7. 9. výslovně: „Tohle nechci, aby měly holky."
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from akce import castka_textem, normalizuj_ss, normalizuj_tridu
from karticka_akce import datum_cesky
from maily import UCET_SKOLY, Koncept
from normalizace import tokeny
from parovani import _symboly
from payments import JINE, PODLE_UCTU, STRAVNE, den, pocet_kusu
from prostredi import Chyba

SEDA = PatternFill("solid", fgColor="D9D9D9")
ZLUTA = PatternFill("solid", fgColor="FFF2CC")
ZELENA = PatternFill("solid", fgColor="C6EFCE")
CERVENA = PatternFill("solid", fgColor="FFC7CE")
ORANZOVA = PatternFill("solid", fgColor="FFD8A8")
MODRA = PatternFill("solid", fgColor="DDEBF7")
KC = "#,##0"
DATUM = "d. m. yyyy"

BARVA_STAVU = {"zaplaceno": ZELENA, "částečně": ZLUTA, "přeplatek": MODRA,
               "k ověření": ORANZOVA}


def slug(text: str) -> str:
    """Název souboru bez diakritiky a mezer, jako u kartiček obědů."""
    rozlozeno = unicodedata.normalize("NFD", text)
    bez = "".join(z for z in rozlozeno if unicodedata.category(z) != "Mn").lower()
    return re.sub(r"[^a-z0-9]+", "-", bez).strip("-")


def _uloz(wb, cesta) -> None:
    try:
        wb.save(cesta)
    except PermissionError:
        raise Chyba(f"Soubor {cesta.name} je otevřený v Excelu. Zavři ho a spusť "
                    f"znovu, jinak ho nejde přepsat.") from None


def _hlavicka(sh, radek, nazvy, sirky):
    for j, (h, s) in enumerate(zip(nazvy, sirky), start=1):
        b = sh.cell(row=radek, column=j, value=h)
        b.font, b.fill = Font(bold=True), SEDA
        b.alignment = Alignment(wrap_text=True, vertical="center")
        sh.column_dimensions[get_column_letter(j)].width = s


def _datum_bunka(b, d):
    if isinstance(d, date):
        b.value = d
        b.number_format = DATUM


# ── tabulka jedné akce ──────────────────────────────────────────────
def popis_cerstvosti(ted, do) -> str:
    """Kdy se tabulka přepočítala a do kterého dne sahá poslední výpis."""
    text = f"aktualizováno {datum_cesky(ted)} {ted:%H:%M}"
    if do is not None:
        text += f", platby z výpisu do {datum_cesky(do)}"
    return text


def uloz_akci(va, cesta, dnes: date, trida: str | None = None, stav: str = "") -> None:
    """Celá akce, nebo přehled a úhrady jediné třídy bez údajů jiných dětí."""
    a = va.akce
    wb = Workbook()
    sh = wb.active
    sh.title = "Přehled"
    popis = f"{a.nazev}"
    if a.ss:
        popis += f", SS {a.symboly}"
    if a.za_kus:
        popis += f", {castka_textem(a.castka)} Kč za kus"
    elif a.zaloha:
        # Lyžák: záloha a doplatek s vlastními termíny (Eva 19. 11.).
        popis += f", záloha {castka_textem(a.zaloha)} Kč"
        if a.splatnost_zalohy:
            popis += f" do {datum_cesky(a.splatnost_zalohy)}"
        popis += f", doplatek {castka_textem(a.doplatek)} Kč"
        if a.splatnost:
            popis += f" do {datum_cesky(a.splatnost)}"
    elif a.splatnost:
        popis += f", splatnost {datum_cesky(a.splatnost)}"
    if trida is not None:
        popis += f", třída {trida}"
    if stav:
        popis += f" · {stav}"
    sh.cell(row=1, column=1, value=popis).font = Font(bold=True, size=12)
    # Sloučit a zalomit, jinak Excel čerstvost usekne o poznámku v F1.
    sh.merge_cells("A1:E1")
    sh["A1"].alignment = Alignment(wrap_text=True, vertical="center")
    if stav:
        sh.row_dimensions[1].height = 34
    poznamky = []
    if a.za_kus:
        poznamky.append("Výchozí pořadí: nahoře to, co čeká na člověka. Filtrem lze přeřadit.")
    if not va.seznam.ma_seznam:
        poznamky.append("Seznam od garanta chybí, jsou tu jen žáci, kteří zaplatili s VS.")
    if poznamky:
        sh.cell(row=1, column=6, value=" ".join(poznamky)).font = Font(italic=True)
        if a.za_kus:
            sh.merge_cells("F1:H1")
            sh["F1"].alignment = Alignment(wrap_text=True, vertical="center")
            sh.row_dimensions[1].height = 45 if len(poznamky) > 1 else 30
    hlavicky = ["třída", "žák", "předpis Kč", "zaplaceno Kč", "zbývá Kč", "stav",
                "poslední platba", "způsob", "poznámka"]
    sirky = [8, 30, 12, 13, 11, 14, 14, 16, 30]
    if a.za_kus:
        hlavicky = ["třída", "žák", "zaplaceno Kč", "lístků", "stav",
                    "poslední platba", "způsob", "poznámka"]
        sirky = [8, 30, 13, 8, 14, 14, 16, 60]
    _hlavicka(sh, 2, hlavicky, sirky)
    k_stav, k_datum = (5, 6) if a.za_kus else (6, 7)
    souctove = (3, 4) if a.za_kus else (3, 4, 5)
    po_splatnosti = bool(not a.za_kus and a.splatnost and dnes > a.splatnost)

    if trida is None:
        stavy = sorted(va.vsichni(), key=lambda s: (s.ucastnik.trida, s.ucastnik.jmeno))
        klic = va.seznam.klic
    else:
        stavy = sorted((s for s in va.vsichni()
                        if normalizuj_tridu(s.ucastnik.trida) == normalizuj_tridu(trida)),
                       key=lambda s: (normalizuj_tridu(s.ucastnik.trida), s.ucastnik.jmeno))
        # Jmenovce rozlišuje jen uvnitř třídy, jinak by třída v závorce
        # prozradila, že stejně se jmenuje někdo z jiné třídy.
        jmena = [tokeny(s.ucastnik.jmeno) for s in stavy]

        def klic(u):
            if jmena.count(tokeny(u.jmeno)) > 1:
                return va.seznam.klic(u)
            return u.jmeno
    if a.za_kus:
        poradi = {"k ověření": 0, "nezaplaceno": 1, "zaplaceno": 2}
        stavy.sort(key=lambda s: poradi[s.stav])
    r = 3
    for s in stavy:
        u = s.ucastnik
        zpusoby = sorted({h.zpusob for h in s.uhrady})
        pozn = []
        if u.zak is None:
            pozn.append("není v exportu z Bakalářů")
        if s.zaloha_zaplacena is False:
            pozn.append("chybí záloha" + (f" (splatná {datum_cesky(a.splatnost_zalohy)})"
                                          if a.splatnost_zalohy else ""))
        elif s.zaloha_zaplacena and s.zbyva >= 0.5:
            pozn.append("záloha zaplacena, chybí doplatek")
        if a.za_kus and s.stav == "k ověření":
            pozn.append(f"částka {castka_textem(s.zaplaceno)} Kč není násobek ceny "
                        f"lístku {castka_textem(a.castka)} Kč, ověřit")
        hodnoty = [u.trida, klic(u), s.predpis, s.zaplaceno, s.zbyva,
                   s.stav, None, ", ".join(zpusoby), "; ".join(pozn)]
        if a.za_kus:
            hodnoty = [u.trida, klic(u), s.zaplaceno, s.listku,
                       s.stav, None, ", ".join(zpusoby), "; ".join(pozn)]
        for j, v in enumerate(hodnoty, start=1):
            b = sh.cell(row=r, column=j, value=v)
            if j in souctove:
                b.number_format = KC
        _datum_bunka(sh.cell(row=r, column=k_datum), s.posledni)
        barva = BARVA_STAVU.get(s.stav)
        if s.stav == "nezaplaceno" and po_splatnosti:
            barva = CERVENA
        if barva:
            sh.cell(row=r, column=k_stav).fill = barva
        r += 1
    sh.cell(row=r + 1, column=2, value="CELKEM").font = Font(bold=True)
    for j in souctove:
        sl = get_column_letter(j)
        b = sh.cell(row=r + 1, column=j, value=f"=SUM({sl}3:{sl}{max(r - 1, 3)})")
        b.font, b.fill, b.number_format = Font(bold=True), ZLUTA, KC
    sh.freeze_panes = "C3"
    sh.auto_filter.ref = f"A2:{get_column_letter(len(hlavicky))}{max(2, r - 1)}"

    pl = wb.create_sheet("Platby")
    hlavicky_plateb = ["datum", "částka Kč", "plátce", "zpráva pro příjemce", "VS", "SS",
                       "žák", "třída", "způsob", "podle čeho",
                       "účet plátce (jen u přiřazení podle účtu)"]
    sirky_plateb = [12, 12, 26, 40, 12, 12, 30, 8, 12, 22, 32]
    if trida is not None:
        # Minimalizace dat: plátce, zpráva i účet můžou prozradit sourozence
        # nebo rodinu. Úplné údaje má jen celá tabulka u ekonomky.
        hlavicky_plateb = ["datum", "částka Kč", "VS", "SS", "žák", "třída",
                           "způsob", "podle čeho"]
        sirky_plateb = [12, 12, 12, 12, 30, 8, 12, 22]
    if a.za_kus:
        hlavicky_plateb.append("lístků za tuto platbu")
        sirky_plateb.append(16)
    _hlavicka(pl, 1, hlavicky_plateb, sirky_plateb)
    pl.row_dimensions[1].height = 32
    uhrady = [(s, h) for s in stavy for h in s.uhrady]
    uhrady.sort(key=lambda dvojice: den(dvojice[1].datum) or date.max)
    for i, (s, h) in enumerate(uhrady, start=2):
        p = h.platba
        if trida is None:
            hodnoty = [None, h.castka, getattr(p, "jmeno_platce", ""),
                       getattr(p, "zprava", ""), getattr(p, "vs", ""), getattr(p, "ss", ""),
                       va.seznam.klic(s.ucastnik), s.ucastnik.trida, h.zpusob, h.podle,
                       getattr(p, "protiucet", "") if h.podle == PODLE_UCTU else None]
        else:
            # Do SS rodič občas omylem napíše VS sourozence: jen SS akce.
            p_ss = normalizuj_ss(getattr(p, "ss", ""))
            ss = p_ss if p_ss and p_ss in a.vsechny_ss else None
            hodnoty = [None, h.castka, _vs_zaka(getattr(p, "vs", ""), s.ucastnik.vs),
                       ss, klic(s.ucastnik), s.ucastnik.trida, h.zpusob, h.podle]
        if a.za_kus:
            hodnoty.append(pocet_kusu(h.castka, a.castka))
        for j, hodnota in enumerate(hodnoty, start=1):
            pl.cell(row=i, column=j, value=hodnota)
        _datum_bunka(pl.cell(row=i, column=1), h.datum)
        pl.cell(row=i, column=2).number_format = KC
    pl.auto_filter.ref = f"A1:{get_column_letter(len(hlavicky_plateb))}{max(1, len(uhrady) + 1)}"
    pl.freeze_panes = "A2"

    if trida is None and va.bez_zaka:
        bz = wb.create_sheet("Bez žáka")
        bz.cell(row=1, column=1, value="Platby této akce, u kterých není jisté, "
                "za koho jsou. Rozhoduje se v nezarazene.xlsx.").font = Font(italic=True)
        _hlavicka(bz, 2, ["datum", "částka Kč", "plátce", "zpráva", "VS", "SS", "důvod"],
                  [12, 12, 26, 34, 10, 12, 40])
        for i, n in enumerate(va.bez_zaka, start=3):
            p = n.platba
            _datum_bunka(bz.cell(row=i, column=1), p.datum)
            bz.cell(row=i, column=2, value=p.castka).number_format = KC
            bz.cell(row=i, column=3, value=p.jmeno_platce)
            bz.cell(row=i, column=4, value=p.zprava)
            bz.cell(row=i, column=5, value=p.vs)
            bz.cell(row=i, column=6, value=p.ss)
            bz.cell(row=i, column=7, value=n.duvod)
        bz.auto_filter.ref = f"A2:G{len(va.bez_zaka) + 2}"
        bz.freeze_panes = "A3"
    _uloz(wb, cesta)


def _vs_zaka(bankovni: str, vs_zaka: str) -> str | None:
    """VS žáka, jen když ho banka u platby opravdu nese.

    Bankovní VS může obsahovat i symbol sourozence z jiné třídy, ten se
    do tabulky třídy nedostane. Platba přiřazená jinak (jménem, účtem)
    má VS prázdný.
    """
    vlastni = str(vs_zaka or "").lstrip("0")
    if vlastni and any(s.lstrip("0") == vlastni for s in _symboly(str(bankovni or ""))):
        return vs_zaka
    return None


def uloz_souhrn(vysledek, cesta, dnes: date) -> None:
    """Jedna řádka na akci, pro studijní oddělení. Bez záloh a termínů dodavatelů."""
    wb = Workbook()
    sh = wb.active
    sh.title = "Akce"
    sh.cell(row=1, column=1, value=f"Stav k {datum_cesky(dnes)}").font = Font(bold=True)
    _hlavicka(sh, 2, ["akce", "SS", "splatnost", "žáků", "zaplaceno", "částečně",
                      "nezaplaceno", "zbývá vybrat Kč", "plateb bez žáka", "k ověření", "lístků"],
              [30, 8, 12, 8, 11, 10, 12, 15, 14, 12, 8])
    for i, va in enumerate(vysledek.akce.values(), start=3):
        stavy = va.vsichni()
        pocty = {k: sum(1 for s in stavy if s.stav == k)
                 for k in ("zaplaceno", "částečně", "nezaplaceno", "přeplatek", "k ověření")}
        hodnoty = [va.akce.nazev, va.akce.symboly, None, len(stavy),
                   pocty["zaplaceno"] + pocty["přeplatek"], pocty["částečně"],
                   pocty["nezaplaceno"], va.zbyva_vybrat, len(va.bez_zaka),
                   pocty["k ověření"], va.listku if va.akce.za_kus else None]
        for j, v in enumerate(hodnoty, start=1):
            b = sh.cell(row=i, column=j, value=v)
            if j == 8:
                b.number_format = KC
        if not va.akce.za_kus:
            _datum_bunka(sh.cell(row=i, column=3), va.akce.splatnost)
    _uloz(wb, cesta)


# ── fronta nezařazených ─────────────────────────────────────────────
LIST_KAM, LIST_ZA_KOHO, LIST_ROZHODNUTE = "Kam patří", "Za koho", "Rozhodnuté"
SLOUPCE_FRONTY = ["datum", "částka", "plátce", "zpráva pro příjemce", "VS", "SS",
                  "účet", "akce (je-li jistá)", "důvod", "návrh akce", "návrh žáka",
                  "KAM PATŘÍ", "ŽÁK", "poznámka", "ID"]
SIRKY_FRONTY = [11, 10, 24, 34, 10, 8, 18, 22, 34, 22, 22, 24, 26, 26, 22]
K_KAM, K_ZAK, K_POZN, K_ID, K_AKCE = 12, 13, 14, 15, 8


def uloz_frontu(vysledek, cesta, konf, seznamy, rozhodnuti: dict) -> None:
    """Sešit k ručnímu rozhodnutí. Rozhodnutí se čtou při dalším běhu."""
    wb = Workbook()
    wb.remove(wb.active)
    volby = wb.create_sheet("_volby")
    akce = [a.nazev for a in konf.platebni] + [STRAVNE, JINE]
    for i, n in enumerate(akce, start=1):
        volby.cell(row=i, column=1, value=n)
    jmena = sorted({s.klic(u) for s in seznamy.values() for u in s.ucastnici})
    for i, n in enumerate(jmena, start=1):
        volby.cell(row=i, column=2, value=n)
    volby.sheet_state = "hidden"
    rozsah_akci = f"'_volby'!$A$1:$A${len(akce)}"
    rozsah_zaku = f"'_volby'!$B$1:$B${max(len(jmena), 1)}"

    bez_zaka = [n for va in vysledek.akce.values() for n in va.bez_zaka]
    podle_id = {n.id: n for n in vysledek.nezarazene + bez_zaka}
    listy = [
        (LIST_KAM, vysledek.nezarazene,
         "Program neví, kam platba patří. Vyber akci v KAM PATŘÍ, a když víš, "
         "i žáka. Stravné = platba patří programu na obědy."),
        (LIST_ZA_KOHO, bez_zaka,
         "Akce je jistá, jen nevím, za koho. Vyber žáka; akci vyplňovat nemusíš."),
        (LIST_ROZHODNUTE, [],
         "Co už bylo rozhodnuto. Když tu něco změníš nebo smažeš obě políčka, "
         "příští běh to vezme v potaz."),
    ]
    for nazev, polozky, popis in listy:
        sh = wb.create_sheet(nazev)
        sh.cell(row=1, column=1, value=popis).font = Font(italic=True, size=10)
        _hlavicka(sh, 2, SLOUPCE_FRONTY, SIRKY_FRONTY)
        for k in (K_KAM, K_ZAK, K_POZN):
            sh.cell(row=2, column=k).fill = ZLUTA
        radky = []
        if nazev == LIST_ROZHODNUTE:
            for id_, r in rozhodnuti.items():
                n = podle_id.get(id_)
                radky.append((n.platba if n else None, n, id_, r))
        else:
            radky = [(n.platba, n, n.id, rozhodnuti.get(n.id, {})) for n in polozky]
        for i, (p, n, id_, r) in enumerate(radky, start=3):
            if p is not None:
                _datum_bunka(sh.cell(row=i, column=1), p.datum)
                sh.cell(row=i, column=2, value=p.castka).number_format = KC
                sh.cell(row=i, column=3, value=p.jmeno_platce or
                        ("hotovost" if n and n.hotovost else ""))
                sh.cell(row=i, column=4, value=p.zprava)
                sh.cell(row=i, column=5, value=p.vs)
                sh.cell(row=i, column=6, value=p.ss)
                sh.cell(row=i, column=7, value=p.ucet_klic)
            if n is not None:
                sh.cell(row=i, column=K_AKCE, value=n.akce.nazev if n.akce else "")
                sh.cell(row=i, column=9, value=n.duvod)
                sh.cell(row=i, column=10, value=", ".join(n.navrhy_akce[:3]))
                sh.cell(row=i, column=11, value=", ".join(n.navrhy_zaka[:3]))
            elif nazev == LIST_ROZHODNUTE:
                sh.cell(row=i, column=9, value="platba je zařazená podle rozhodnutí")
            sh.cell(row=i, column=K_KAM, value=r.get("akce", "")).fill = ZLUTA
            sh.cell(row=i, column=K_ZAK, value=r.get("zak", "")).fill = ZLUTA
            sh.cell(row=i, column=K_POZN, value=r.get("poznamka", "")).fill = ZLUTA
            sh.cell(row=i, column=K_ID, value=id_).font = Font(color="999999", size=8)
        if radky:
            posledni = len(radky) + 2
            dv = DataValidation(type="list", formula1=rozsah_akci, allow_blank=True)
            dv.error = "Vyber akci ze seznamu, jinak ji program nepozná."
            sh.add_data_validation(dv)
            dv.add(f"{get_column_letter(K_KAM)}3:{get_column_letter(K_KAM)}{posledni}")
            dz = DataValidation(type="list", formula1=rozsah_zaku, allow_blank=True,
                                showErrorMessage=False)
            sh.add_data_validation(dz)
            dz.add(f"{get_column_letter(K_ZAK)}3:{get_column_letter(K_ZAK)}{posledni}")
        sh.freeze_panes = "A3"
    _uloz(wb, cesta)


def nacti_rozhodnuti(cesta, rozhodnuti: dict) -> int:
    """Doplní do `rozhodnuti` to, co člověk vyplnil ve frontě. Vrací počet změn.

    List Rozhodnuté se čte první, ať oprava ve frontě vyhraje nad starým
    zápisem. Prázdné obě políčka v Rozhodnutých znamenají „zapomeň to".
    """
    if not cesta.exists():
        return 0
    try:
        wb = load_workbook(cesta, data_only=True)
    except PermissionError:
        raise Chyba(f"Soubor {cesta.name} je otevřený v Excelu. Ulož ho, zavři "
                    f"a spusť znovu.") from None
    zmen = 0
    for nazev in (LIST_ROZHODNUTE, LIST_KAM, LIST_ZA_KOHO):
        if nazev not in wb.sheetnames:
            continue
        for radek in wb[nazev].iter_rows(min_row=3, values_only=True):
            if not radek or len(radek) < K_ID or not radek[K_ID - 1]:
                continue
            id_ = str(radek[K_ID - 1]).strip()
            kam = str(radek[K_KAM - 1] or "").strip()
            zak = str(radek[K_ZAK - 1] or "").strip()
            pozn = str(radek[K_POZN - 1] or "").strip()
            if nazev == LIST_ZA_KOHO and not kam and zak:
                kam = str(radek[K_AKCE - 1] or "").strip()
            if not kam and not zak:
                if nazev == LIST_ROZHODNUTE and id_ in rozhodnuti:
                    del rozhodnuti[id_]
                    zmen += 1
                continue
            nove = {"akce": kam, "zak": zak, "poznamka": pozn}
            if rozhodnuti.get(id_) != nove:
                rozhodnuti[id_] = nove
                zmen += 1
    wb.close()
    return zmen


# ── ekonomka ────────────────────────────────────────────────────────
def _termin(d, zbyva: float, dnes: date, upozornit: int, hotovo: str = "hotovo"):
    """(text, barva) pro termín. Hlídá se jen tam, kde ještě něco zbývá."""
    if not isinstance(d, date):
        return "", None
    dni = (d - dnes).days
    if zbyva < 0.5:
        return hotovo, ZELENA
    if dni < 0:
        return f"PO TERMÍNU ({-dni} dní)", CERVENA
    if dni <= upozornit:
        return f"za {dni} dní", ORANZOVA
    return f"za {dni} dní", None


def uloz_ekonomku(vysledek, konf, cesta, dnes: date, stav: str = "") -> None:
    wb = Workbook()
    sh = wb.active
    sh.title = "Akce"
    up = konf.nastaveni.upozornit_dni
    sh.cell(row=1, column=1, value=f"Payments, přehled pro ekonomku, stav k "
            f"{datum_cesky(dnes)}" + (f" · {stav}" if stav else "")
            ).font = Font(bold=True, size=12)
    sh.cell(row=1, column=8, value=f"oranžově termín do {up} dní, červeně po termínu"
            ).font = Font(italic=True, size=9)
    sh.merge_cells("A1:G1")
    sh["A1"].alignment = Alignment(wrap_text=True, vertical="center")
    if stav:
        sh.row_dimensions[1].height = 34
    hl = ["akce", "SS", "předpis celkem", "vybráno", "z toho hotově",
          "z toho bez žáka", "zbývá vybrat od rodičů", "zálohy dodavateli",
          "zbývá odeslat dodavateli", "DOPLATIT DO", "termín dodavatele",
          "splatnost pro rodiče", "rodiče", "lístků", "k ověření"]
    _hlavicka(sh, 2, hl, [30, 7, 13, 12, 11, 11, 14, 13, 15, 13, 17, 13, 17, 8, 11])
    sh.row_dimensions[2].height = 32
    r = 3
    for va in vysledek.akce.values():
        a = va.akce
        zbyva_odeslat = round(va.vybrano - a.zalohy_celkem, 2)
        # Záporné „zbývá odeslat" znamená, že zálohy převýšily, co se
        # zatím vybralo. Hotovo to není, jen vybrané peníze už odešly.
        t_dod, b_dod = _termin(a.doplatit_do, zbyva_odeslat, dnes, up,
                               hotovo="vybrané už odešlo")
        splatnost = None if a.za_kus else a.splatnost
        t_rod, b_rod = _termin(splatnost, va.zbyva_vybrat, dnes, up, hotovo="vybráno")
        k_overeni = sum(s.stav == "k ověření" for s in va.vsichni()) if a.za_kus else None
        hodnoty = [a.nazev, a.symboly, None if a.za_kus else va.predpis, va.vybrano, va.hotove,
                   va.vybrano_bez_zaka, None if a.za_kus else va.zbyva_vybrat, a.zalohy_celkem,
                   zbyva_odeslat, None, t_dod, None, t_rod, va.listku if a.za_kus else None,
                   k_overeni]
        for j, v in enumerate(hodnoty, start=1):
            b = sh.cell(row=r, column=j, value=v)
            if 3 <= j <= 9:
                b.number_format = KC
        dod = sh.cell(row=r, column=10)
        _datum_bunka(dod, a.doplatit_do)
        dod.font = Font(bold=True, size=12)
        _datum_bunka(sh.cell(row=r, column=12), splatnost)
        for sl, barva in ((10, b_dod), (11, b_dod), (12, b_rod), (13, b_rod)):
            if barva:
                sh.cell(row=r, column=sl).fill = barva
        r += 1
    sh.cell(row=r, column=1, value="CELKEM akce").font = Font(bold=True)
    for j in (*range(3, 10), 14, 15):
        sl = get_column_letter(j)
        b = sh.cell(row=r, column=j, value=f"=SUM({sl}3:{sl}{r - 1})")
        b.font, b.fill, b.number_format = Font(bold=True), ZLUTA, KC

    r += 2
    ostatni = [
        (f"{STRAVNE} (vede program na obědy)", vysledek.stravne),
        ("Nezařazené středisko (čeká na rozhodnutí)", [n.platba for n in vysledek.nezarazene]),
        (JINE, vysledek.jine),
    ]
    sh.cell(row=r, column=1, value="Další střediska").font = Font(bold=True)
    sh.cell(row=r, column=3, value="plateb").font = Font(bold=True)
    sh.cell(row=r, column=4, value="Kč").font = Font(bold=True)
    for nazev, platby in ostatni:
        r += 1
        sh.cell(row=r, column=1, value=nazev)
        sh.cell(row=r, column=3, value=len(platby))
        sh.cell(row=r, column=4, value=round(sum(p.castka for p in platby), 2)
                ).number_format = KC
    sh.freeze_panes = "B3"

    # Termíny zvlášť a seřazené, ať je nejbližší nahoře a nedá se přehlédnout.
    tm = wb.create_sheet("Termíny")
    _hlavicka(tm, 1, ["datum", "akce", "co", "zbývá Kč", "stav"], [13, 30, 26, 13, 20])
    terminy = []
    for va in vysledek.akce.values():
        a = va.akce
        if a.doplatit_do:
            terminy.append((a.doplatit_do, a.nazev, "doplatit dodavateli",
                            round(va.vybrano - a.zalohy_celkem, 2)))
        if a.splatnost and not a.za_kus:
            terminy.append((a.splatnost, a.nazev, "splatnost pro rodiče", va.zbyva_vybrat))
    for i, (d, nazev, co, zbyva) in enumerate(sorted(terminy), start=2):
        text, barva = _termin(d, zbyva, dnes, up, hotovo="vybrané už odešlo"
                              if co.startswith("doplatit") else "vybráno")
        _datum_bunka(tm.cell(row=i, column=1), d)
        tm.cell(row=i, column=1).font = Font(bold=True)
        tm.cell(row=i, column=2, value=nazev)
        tm.cell(row=i, column=3, value=co)
        tm.cell(row=i, column=4, value=zbyva).number_format = KC
        tm.cell(row=i, column=5, value=text)
        if barva:
            for j in range(1, 6):
                tm.cell(row=i, column=j).fill = barva

    zl = wb.create_sheet("Zálohy")
    _hlavicka(zl, 1, ["akce", "datum", "částka Kč", "poznámka"], [30, 12, 13, 40])
    i = 2
    for a in konf.platebni:
        for z in a.zalohy:
            zl.cell(row=i, column=1, value=a.nazev)
            _datum_bunka(zl.cell(row=i, column=2), z.datum)
            zl.cell(row=i, column=3, value=z.castka).number_format = KC
            zl.cell(row=i, column=4, value=z.poznamka)
            i += 1
    _uloz(wb, cesta)


# ── upomínky ────────────────────────────────────────────────────────
TELO_UPOMINKY = """Vážení rodiče,

u akce {akce} evidujeme u {zak}{trida} k dnešnímu dni úhradu {zaplaceno} Kč \
z celkové částky {predpis} Kč. Zbývá uhradit {zbyva} Kč{splatnost}.

Prosíme o úhradu na účet školy {ucet}{symboly}. Nejjednodušší je naskenovat \
QR kód v příloze, tím se platba vyplní sama i se symboly.

Pokud jste již zaplatili, tuto zprávu prosím neberte v potaz.

Přehled plateb najdete v příloze.

Děkujeme za spolupráci.

S pozdravem,"""


def _kc_text(x: float) -> str:
    return f"{x:,.0f}".replace(",", " ")


def koncepty_upominek(vysledek, konf, dnes: date, podpis: str = "") -> list:
    """Upomínky u akcí, kterým se blíží nebo prošla splatnost.

    Nic se neodesílá. Kdo nemá e-mail (žák není v exportu z Bakalářů),
    se nezahodí, jen dostane vyplněný problém, ať je vidět, že mu nikdo
    nenapsal.
    """
    hotove = []
    up = konf.nastaveni.upozornit_dni
    for va in vysledek.akce.values():
        a = va.akce
        if a.za_kus or not a.splatnost or (a.splatnost - dnes).days > up:
            continue
        # Slova jmen, která ve frontě navrhuje nějaká platba této akce.
        # Upomínka žákovi, jehož platba teprve čeká na rozhodnutí (třeba
        # hotovost s překlepem ve jméně), by rodiče urazila.
        ve_fronte = set()
        for n in vysledek.fronta:
            if n.akce is a or a.nazev in n.navrhy_akce:
                for jm in n.navrhy_zaka:
                    ve_fronte |= {t for t in tokeny(jm) if len(t) > 2}
        for s in va.vsichni():
            if s.zbyva < 1:
                continue
            u = s.ucastnik
            symboly = ""
            if u.vs:
                symboly += f", variabilní symbol {u.vs}"
            if a.ss:
                symboly += f", specifický symbol {a.ss}"
            splatnost = (f" do {datum_cesky(a.splatnost)}" if dnes <= a.splatnost
                         else f", splatnost byla {datum_cesky(a.splatnost)}")
            problemy = []
            if not u.maily:
                problemy.append("chybí e-mail na zákonného zástupce"
                                + ("" if u.zak else ", žák není v exportu z Bakalářů"))
            if tokeny(u.jmeno) & ve_fronte:
                problemy.append("ve frontě čeká platba, která může být jeho; "
                                "nejdřív dořeš frontu")
            if not podpis.strip():
                problemy.append("chybí podpis (podpis.txt)")
            hotove.append((s, a, Koncept(
                zak=u.jmeno, trida=u.trida, typ="akce", castka=s.zbyva,
                komu=list(u.maily),
                predmet=f"Platba za akci {a.nazev} – {u.jmeno}"
                        + (f" ({u.trida})" if u.trida else ""),
                telo=TELO_UPOMINKY.format(
                    akce=a.nazev, zak=u.jmeno,
                    trida=f" ({u.trida})" if u.trida else "",
                    zaplaceno=_kc_text(s.zaplaceno), predpis=_kc_text(s.predpis),
                    zbyva=_kc_text(s.zbyva), splatnost=splatnost,
                    ucet=UCET_SKOLY, symboly=symboly)
                     + (f"\n{podpis.strip()}" if podpis.strip() else ""),
                priloha=f"{slug(a.nazev)}-{slug(u.jmeno)}.pdf",
                chyba="; ".join(problemy),
            )))
    return hotove
