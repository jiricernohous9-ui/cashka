"""Konfigurace akcí pro Payments: co se na školní účet platí a za co.

Akce se nezadávají v kódu, ale v sešitu `vstupy/akce.xlsx`. Přidat akci
příští rok znamená přidat řádek, ne volat programátora.

**Proč Excel a ne textový soubor (TOML).** Sešit budou upravovat paní
Jindřichová a studijní oddělení, ne programátor. V Excelu se datum
zadá jako datum a částka jako číslo, zálohy jsou prostě další řádky
a nedá se udělat chyba v syntaxi, kvůli které by se program nespustil.
Textový soubor by šel líp porovnávat verzemi, ale to tu nikdo dělat
nebude; překlep v uvozovce by přitom zastavil celý běh.

Čtyři listy:

    Akce       jeden řádek = jedna akce (i stravné, to vede program na obědy)
    Zálohy     jeden řádek = jedna záloha odeslaná dodavateli
    Nastavení  období plateb a kolik dní předem hlídat termíny
    Ceník      částky, které nejsou obědy (učebnice, sešity, zájezdy)

Specifický symbol se porovnává bez nul na začátku. Banka je u symbolů
občas ořezává, takže „004" a „4" musí být totéž.
"""
from __future__ import annotations

import re
from math import isfinite
from dataclasses import dataclass, field
from pathlib import Path
from datetime import date, datetime

from normalizace import normalizuj
from parovani import SLOVA_PRO, SS_OBEDY
from prostredi import Chyba

LIST_AKCE, LIST_ZALOHY, LIST_NASTAVENI = "Akce", "Zálohy", "Nastavení"
LIST_CENIK = "Ceník"

SLOUPCE_AKCE = ["Akce", "SS", "Částka na žáka", "Splatnost", "Třídy",
                "Seznam účastníků", "Slova ve zprávě", "Doplatit dodavateli do",
                "Poznámka", "Datum akce", "Místo", "Tabulky po třídách do složky",
                "Záloha", "Splatnost zálohy"]
SLOUPCE_ZALOHY = ["Akce", "Datum", "Částka", "Poznámka"]
SLOUPCE_CENIKU = ["Částka", "Popis"]
# Ceník z porovnání září s Fínou (9. 10. 2026, potvrdil Jiří). Jsou to
# částky, které v září přišly bez SS i bez slova a program je připsal
# jako obědy. 827 Kč jsou učebnice ZSV a ČJL dohromady. Další částky
# doplňuje Verča nebo Eva v akce.xlsx, ne kód.
CENIK_NAVRH = [
    (290, "učebnice ZSV"),
    (338, "pracovní sešit ČJL"),
    (537, "učebnice ČJL"),
    (628, "pracovní sešit ČJL a učebnice ZSV"),
    (827, "učebnice ZSV a ČJL"),
    (4800, "adaptační kurz"),
    (5950, "zájezd Polsko"),
]
# Částky přidané do návrhu později (628 potvrdila Fína 21. 10.). Do
# ceníku, který obsluha už má, se doplní, když v něm chybí.
DOPLNIT_DO_CENIKU = [(628, "pracovní sešit ČJL a učebnice ZSV")]
VSECHNY_TRIDY = "všechny"
KLIC_KOPIE_TABULEK = "Kopie tabulek učebnic do složky"
# Složka na OneDrivu, kam Eva ukládá výpisy z George (hlídač, 21. 11.).
KLIC_VYPISY_ZE_SLOZKY = "Výpisy také ze složky"
UPOZORNIT_DNI = 14

# Třída jako v Bakalářích: číslice, tečka, písmeno. Za rovnítkem může
# být částka pro tu třídu, když se u učebnic liší, i víc platných částek
# („1.A=4130 nebo 4030“, učebnice Stodůlek podle jazyka a čipu).
TRIDA_V_POLI = re.compile(
    r"(\d\s*\.\s*[A-Za-zÁČĎÉĚÍŇÓŘŠŤÚŮÝŽáčďéěíňóřšťúůýž])\s*(?:=\s*(\S.*))?")


def normalizuj_ss(hodnota) -> str:
    """Symbol jako řetězec číslic bez nul na začátku. Prázdno, když chybí."""
    if hodnota is None:
        return ""
    if isinstance(hodnota, float) and hodnota.is_integer():
        hodnota = int(hodnota)
    text = re.sub(r"\s+", "", str(hodnota))
    return text.lstrip("0")


SS_STRAVNE = normalizuj_ss(SS_OBEDY)


def symboly_z_bunky(hodnota) -> tuple:
    """Jeden nebo víc SS z buňky: '111', '111, 6', '111 nebo 6', '111 / 6'.

    Škola má pro některé akce vlastní čísla, která rodiče už znají (2. 11.
    2026: 4 zájezd Polsko, 6 a 7 lyžařské kurzy). První číslo se tiskne na
    kartičky a do QR kódu, ostatní jen poznávají platby. Opakované číslo
    se vynechá.
    """
    oddelovac = re.compile(r"[,;/]|\bnebo\b", re.IGNORECASE)
    if isinstance(hodnota, float) and not hodnota.is_integer():
        # „111,6“ bez mezery uloží český Excel jako desetinné číslo.
        raise ValueError(f"{hodnota} vypadá jako desetinné číslo; víc SS odděl "
                         f"čárkou a mezerou („111, 6“)")
    casti = oddelovac.split(hodnota) if isinstance(hodnota, str) else [hodnota]
    for c in casti:
        # Mezera nebo zalomení mezi číslicemi by dvě čísla slepily v jedno.
        if isinstance(c, str) and re.search(r"\d\s+\d", c.strip()):
            raise ValueError(f"{c.strip()!r} má mezeru uprostřed; víc SS odděl "
                             f"čárkou („111, 6“)")
    symboly = []
    for c in casti:
        ss = normalizuj_ss(c)
        if ss and ss not in symboly:
            symboly.append(ss)
    return tuple(symboly)


def castka_z_bunky(hodnota) -> float | None:
    """'4 800 Kč', '4800,50' i číslo z Excelu. None, když to číslo není."""
    if hodnota is None or hodnota == "":
        return None
    if isinstance(hodnota, (int, float)):
        return float(hodnota)
    text = str(hodnota).lower().replace("kč", "").replace("kc", "")
    text = text.replace("\xa0", "").replace(" ", "")
    text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def castky_z_bunky(hodnota) -> tuple:
    """Předpis a další platné částky: '537 nebo 338' i '537 / 338'.

    Druhá částka je pro žáka, který část nepotřebuje (učebnici zdědí po
    sourozenci), a kdo ji zaplatí, má zaplaceno celé.
    """
    if isinstance(hodnota, str) and re.search(r"\bnebo\b|/", hodnota):
        castky = [castka_z_bunky(c) for c in re.split(r"\bnebo\b|/", hodnota)]
        if None in castky:
            return None, ()
        return castky[0], tuple(castky[1:])
    return castka_z_bunky(hodnota), ()


def datum_z_bunky(hodnota) -> date | None:
    """Datum z Excelu nebo z textu '15. 10. 2026'. None, když tam není."""
    if hodnota is None or hodnota == "":
        return None
    if isinstance(hodnota, datetime):
        return hodnota.date()
    if isinstance(hodnota, date):
        return hodnota
    text = str(hodnota).strip()
    m = re.fullmatch(r"(\d{1,2})\s*\.\s*(\d{1,2})\s*\.\s*(\d{4})", text)
    if m:
        d, mes, r = (int(x) for x in m.groups())
        return date(r, mes, d)
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        return date(*(int(x) for x in m.groups()))
    raise ValueError(f"nerozumím datu {text!r}, čekám tvar 15. 10. 2026")


def normalizuj_tridu(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).upper()


@dataclass
class Zaloha:
    akce: str
    datum: date | None
    castka: float
    poznamka: str = ""


@dataclass
class Akce:
    nazev: str
    ss: str = ""                         # tiskne se na kartičky a do QR
    jine_ss: tuple = ()                  # další SS, podle kterých se platba pozná
    castka: float = 0.0                  # výchozí předpis na žáka
    jine_castky: tuple = ()              # další částky, které znamenají zaplaceno
    splatnost: date | None = None        # pro rodiče (u akce se zálohou doplatek)
    # Záloha od rodičů (lyžák: 10 000 v září, doplatek v lednu). Částka
    # na žáka je celá cena, doplatek je rozdíl. 0 = akce bez zálohy.
    zaloha: float = 0.0
    splatnost_zalohy: date | None = None
    tridy: dict = field(default_factory=dict)   # třída -> částka, nebo None = výchozí
    # třída -> další částky, které u té třídy znamenají zaplaceno celé
    # (učebnice Stodůlek: jazyk a čip do jídelny, otázka 17)
    jine_castky_tridy: dict = field(default_factory=dict)
    vsechny_tridy: bool = False
    seznam: str = ""                     # název souboru ve vstupy/seznamy
    slova: frozenset = field(default_factory=frozenset)
    doplatit_do: date | None = None      # termín ekonomky vůči dodavateli
    poznamka: str = ""
    stravne: bool = False
    zalohy: list = field(default_factory=list)
    radek: int = 0
    za_kus: bool = False                 # castka je cena jednoho kusu, ne dluh
    datum_akce: date | None = None
    misto: str = ""
    slozka_po_tridach: str = ""

    @property
    def vsechny_ss(self) -> tuple:
        return ((self.ss,) if self.ss else ()) + tuple(self.jine_ss)

    @property
    def symboly(self) -> str:
        """Všechny SS akce pro tabulky, například „111, 6“."""
        return ", ".join(self.vsechny_ss)

    @property
    def doplatek(self) -> float:
        return round(self.castka - self.zaloha, 2) if self.zaloha else 0.0

    @property
    def je_tridni(self) -> bool:
        """Účastníci jsou celé třídy z Bakalářů, ne jednotliví přihlášení."""
        return self.vsechny_tridy or bool(self.tridy)

    @property
    def je_ucebnice(self) -> bool:
        """Třídní akce s názvem začínajícím „učebnice“ po normalizaci.

        Jen učebnice se rozdělují podle přesné částky a jejich tabulky
        se kopírují do sdílené složky. Samotné vyplnění tříd nestačí.
        """
        return (self.je_tridni and not self.za_kus
                and normalizuj(self.nazev).split()[:1] == ["ucebnice"])

    def predpis_pro_tridu(self, trida: str) -> float:
        vlastni = self.tridy.get(normalizuj_tridu(trida))
        return self.castka if vlastni is None else vlastni

    def jine_castky_pro(self, trida: str) -> tuple:
        """Další platné částky žáka té třídy.

        Třída s vlastní částkou má jen své další částky, ty akce k její
        ceně nepatří (338 k 537 neplatí u třídy se 2060).
        """
        t = normalizuj_tridu(trida)
        if self.tridy.get(t) is not None:
            return self.jine_castky_tridy.get(t, ())
        return self.jine_castky

    @property
    def vsechny_jine_castky(self) -> tuple:
        return (*self.jine_castky, *(c for cs in self.jine_castky_tridy.values() for c in cs))

    @property
    def soubor_seznamu(self) -> str:
        """Seznam se jmenuje jako akce, pokud sešit neříká jinak."""
        nazev = self.seznam or self.nazev
        return nazev if nazev.lower().endswith(".xlsx") else f"{nazev}.xlsx"

    @property
    def zalohy_celkem(self) -> float:
        return round(sum(z.castka for z in self.zalohy), 2)


@dataclass
class Nastaveni:
    platby_od: date | None = None
    platby_do: date | None = None
    upozornit_dni: int = UPOZORNIT_DNI
    # Složka synchronizovaná OneDrivem, kam se po běhu uloží i tabulky
    # učebnic pro kancelář (sdílení C, 21. 10.). Prázdná = nekopírovat.
    kopie_tabulek: str = ""
    maturitni_tridy: tuple = ()
    # Výpisy se čtou i odsud (OneDrive), vedle vstupy/vypisy. Prázdná = jen místní.
    vypisy_ze_slozky: str = ""


@dataclass
class Konfigurace:
    akce: list = field(default_factory=list)
    nastaveni: Nastaveni = field(default_factory=Nastaveni)
    varovani: list = field(default_factory=list)
    # Částka -> popis z listu Ceník. Platba bez SS obědů a bez slova
    # o obědech s takovou částkou se obědům nepřipíše (beh.mesicni_beh).
    cenik: dict = field(default_factory=dict)

    @property
    def platebni(self) -> list:
        """Akce, které páruje Payments. Stravné vede program na obědy."""
        return [a for a in self.akce if not a.stravne]

    def podle_ss(self, ss: str):
        ss = normalizuj_ss(ss)
        return next((a for a in self.platebni if ss and ss in a.vsechny_ss), None)

    def podle_nazvu(self, nazev: str):
        klic = normalizuj(nazev)
        return next((a for a in self.akce if normalizuj(a.nazev) == klic), None)

    def podle_slov(self, slova) -> list:
        """Akce, jejichž slovo je ve zprávě. Může jich být víc (LK I a II)."""
        return [a for a in self.platebni if a.slova & slova]

    @property
    def slova_proti(self) -> frozenset:
        """Všechna slova akcí. Program na obědy je bere jako „není oběd"."""
        vse = set()
        for a in self.platebni:
            vse |= a.slova
        return frozenset(vse)

    @property
    def ceny_akci(self) -> frozenset:
        """Předpisy všech akcí a ceník, pro pojistku v programu na obědy."""
        ceny = set(self.cenik)
        for a in self.platebni:
            if a.za_kus:
                continue
            if a.castka > 0:
                ceny.add(round(a.castka, 2))
            ceny.update(round(c, 2) for c in a.tridy.values() if c)
            ceny.update(round(c, 2) for c in a.vsechny_jine_castky if c)
            if a.zaloha:
                ceny.update((round(a.zaloha, 2), a.doplatek))
        return frozenset(ceny)

    def v_obdobi(self, datum) -> bool:
        n = self.nastaveni
        if datum is None:
            return True
        if isinstance(datum, datetime):
            datum = datum.date()
        if n.platby_od and datum < n.platby_od:
            return False
        if n.platby_do and datum > n.platby_do:
            return False
        return True


def _najdi_hlavicku(list_, povinny: str):
    """Řádek s nadpisy, první nemusí být (nad ním bývá vysvětlivka)."""
    for radek in list_.iter_rows(min_row=1, max_row=6):
        mapa = {}
        for b in radek:
            if b.value is not None:
                mapa[normalizuj(str(b.value))] = b.column - 1
        if normalizuj(povinny) in mapa:
            return radek[0].row, mapa
    raise Chyba(f"V listu {list_.title!r} v akce.xlsx chybí sloupec {povinny!r}.")


def _bunka(radek, mapa, nazev):
    i = mapa.get(normalizuj(nazev))
    return radek[i] if i is not None and i < len(radek) else None


def _text(hodnota) -> str:
    if hodnota is None:
        return ""
    if isinstance(hodnota, float) and hodnota.is_integer():
        return str(int(hodnota))
    return str(hodnota).strip()


def _tridy(text: str, kde: str):
    """'1.A, 5.A=2060 nebo 1900' -> ({'1.A': None, '5.A': 2060.0}, False, {'5.A': (1900.0,)})."""
    text = _text(text)
    if not text:
        return {}, False, {}
    if normalizuj(text) in (normalizuj(VSECHNY_TRIDY), "vse", "cela skola"):
        return {}, True, {}
    tridy, jine = {}, {}
    for kus in re.split(r"[,;]", text):
        kus = kus.strip()
        if not kus:
            continue
        m = TRIDA_V_POLI.fullmatch(kus)
        if not m:
            raise Chyba(f"{kde}: nerozumím třídě {kus!r}. Piš třeba 1.A nebo 5.A=2060.")
        trida = normalizuj_tridu(m.group(1))
        castka, dalsi = castky_z_bunky(m.group(2).strip()) if m.group(2) else (None, ())
        if m.group(2) and (castka is None or not all(isfinite(c) for c in (castka, *dalsi))
                           or castka < 0 or any(c <= 0 for c in dalsi)):
            raise Chyba(f"{kde}: nerozumím částce u třídy {trida} ({m.group(2).strip()!r}). "
                        f"Piš třeba 5.A=2060 nebo 1.A=4130 nebo 4030.")
        if trida in tridy:
            raise Chyba(f"{kde}: třída {trida} je ve sloupci Třídy dvakrát.")
        if len(set((castka, *dalsi))) != 1 + len(dalsi):
            raise Chyba(f"{kde}: u třídy {trida} je stejná částka dvakrát.")
        if any(c > castka for c in dalsi):
            raise Chyba(f"{kde}: u třídy {trida} patří největší částka na začátek "
                        f"(celý předpis), například 1.A=4130 nebo 4030.")
        tridy[trida] = castka
        if dalsi:
            jine[trida] = tuple(dalsi)
    return tridy, False, jine


def _slova(text: str) -> frozenset:
    # Krátká slova z víceslovného zápisu jsou předložky („kurz v Alpách“),
    # samostatně zapsaná zkratka („čj“) ale platí.
    slova = set()
    for zapis in _text(text).replace(";", ",").split(","):
        cast = normalizuj(zapis).split()
        slova.update(s for s in cast if len(s) > 2 or (len(cast) == 1 and len(s) == 2))
    return frozenset(slova)


def nacti(cesta) -> Konfigurace:
    """Načte akce.xlsx. Chyba v sešitu se hlásí s číslem řádku."""
    from openpyxl import load_workbook

    try:
        wb = load_workbook(cesta, data_only=True)
    except FileNotFoundError:
        raise Chyba(f"Chybí sešit {cesta}. Doplň akce.xlsx do složky vstupy.") from None
    except PermissionError:
        raise Chyba(f"Sešit {cesta} je otevřený jinde, zavři ho a spusť znovu.") from None
    if LIST_AKCE not in wb.sheetnames:
        raise Chyba(f"V {cesta} chybí list {LIST_AKCE!r}.")
    konf = Konfigurace()

    list_ = wb[LIST_AKCE]
    hlavicka, mapa = _najdi_hlavicku(list_, "Akce")
    for cislo, radek in enumerate(list_.iter_rows(min_row=hlavicka + 1, values_only=True),
                                  start=hlavicka + 1):
        nazev = _text(_bunka(radek, mapa, "Akce"))
        if not nazev:
            continue
        kde = f"akce.xlsx, list Akce, řádek {cislo}"
        try:
            symboly = symboly_z_bunky(_bunka(radek, mapa, "SS"))
        except ValueError as e:
            raise Chyba(f"{kde}: specifický symbol {e}.") from None
        for s in symboly:
            if not s.isdigit():
                raise Chyba(f"{kde}: specifický symbol {s!r} musí být jen číslice.")
        ss, jine_ss = (symboly[0], symboly[1:]) if symboly else ("", ())
        zapis_castky = _bunka(radek, mapa, "Částka na žáka")
        kus = re.fullmatch(r"(.+?)\s+za\s+(?:kus|lístek|listek)",
                          str(zapis_castky or "").strip(), re.IGNORECASE)
        za_kus = kus is not None
        cena = kus[1] if za_kus else zapis_castky
        castka, jine_castky = castky_z_bunky(cena)
        if ((str(zapis_castky or "").strip() and castka is None)
                or (castka is not None and not all(isfinite(c) for c in (castka, *jine_castky)))
                or (castka is not None and (castka < 0 or any(c <= 0 for c in jine_castky)))
                or (za_kus and (not castka or castka <= 0 or jine_castky))):
            raise Chyba(f"{kde}: nerozumím částce na žáka, zadej například „400“, "
                        f"„537 nebo 338“ nebo „400 za kus“ (kladná cena jednoho kusu).")
        if castka is not None and any(c > castka for c in jine_castky):
            raise Chyba(f"{kde}: u více částek patří největší na začátek "
                        f"(celý předpis), například „537 nebo 338“.")
        try:
            splatnost = datum_z_bunky(_bunka(radek, mapa, "Splatnost"))
            doplatit = datum_z_bunky(_bunka(radek, mapa, "Doplatit dodavateli do"))
            datum_akce = datum_z_bunky(_bunka(radek, mapa, "Datum akce"))
            splatnost_zalohy = datum_z_bunky(_bunka(radek, mapa, "Splatnost zálohy"))
        except ValueError as e:
            raise Chyba(f"{kde}: {e}") from None
        tridy, vsechny, jine_tridy = _tridy(_bunka(radek, mapa, "Třídy"), kde)
        zapis_zalohy = _bunka(radek, mapa, "Záloha")
        zaloha = castka_z_bunky(zapis_zalohy)
        if str(zapis_zalohy or "").strip() and (
                zaloha is None or not isfinite(zaloha) or zaloha <= 0 or za_kus
                or not castka or zaloha >= castka or jine_castky or jine_tridy
                or any(c is not None for c in tridy.values())):
            raise Chyba(f"{kde}: nerozumím záloze. Záloha je kladná a menší než celá "
                        f"cena ve sloupci Částka na žáka (lyžák: cena 19 450, záloha "
                        f"10 000); akce za kus, víc částek ani vlastní částka u třídy "
                        f"ji mít nemohou.")
        if splatnost_zalohy and not zaloha:
            raise Chyba(f"{kde}: splatnost zálohy bez zálohy, doplň i částku zálohy.")
        if splatnost_zalohy and splatnost and splatnost_zalohy > splatnost:
            raise Chyba(f"{kde}: záloha je splatná až po doplatku. Splatnost zálohy "
                        f"a Splatnost (doplatku) nejsou prohozené?")
        if za_kus and any(c is not None for c in tridy.values()):
            raise Chyba(f"{kde}: akce za kus nemůže mít vlastní částku u třídy. "
                        "Ve sloupci Třídy piš jen třídy, například 1.A, 1.E.")
        stravne = ss == SS_STRAVNE or normalizuj(nazev) in ("stravne", "obedy")
        slova = _slova(_bunka(radek, mapa, "Slova ve zprávě"))
        obedova = slova & SLOVA_PRO
        if obedova and not stravne:
            raise Chyba(f"{kde}: slovo {sorted(obedova)[0]!r} patří obědům, "
                        f"u akce by platby za obědy odvádělo pryč.")
        konf.akce.append(Akce(
            nazev=nazev, ss=ss, jine_ss=jine_ss, castka=castka or 0.0,
            zaloha=zaloha or 0.0, splatnost_zalohy=splatnost_zalohy,
            jine_castky=jine_castky,
            splatnost=splatnost,
            tridy=tridy, vsechny_tridy=vsechny, jine_castky_tridy=jine_tridy,
            seznam=_text(_bunka(radek, mapa, "Seznam účastníků")),
            slova=slova, doplatit_do=doplatit,
            poznamka=_text(_bunka(radek, mapa, "Poznámka")),
            stravne=stravne, radek=cislo, za_kus=za_kus,
            datum_akce=datum_akce, misto=_text(_bunka(radek, mapa, "Místo")),
            # Cesta zkopírovaná z Průzkumníka bývá v uvozovkách.
            slozka_po_tridach=_text(_bunka(
                radek, mapa, "Tabulky po třídách do složky")).strip('"').strip(),
        ))

    _zkontroluj(konf)
    if LIST_ZALOHY in wb.sheetnames:
        _nacti_zalohy(wb[LIST_ZALOHY], konf)
    if LIST_NASTAVENI in wb.sheetnames:
        _nacti_nastaveni(wb[LIST_NASTAVENI], konf)
    if LIST_CENIK in wb.sheetnames:
        _nacti_cenik(wb[LIST_CENIK], konf)
    wb.close()
    return konf


def _zkontroluj(konf: Konfigurace) -> None:
    """Dvě akce s jedním SS nebo jménem by si braly platby navzájem."""
    videne_ss, videne_nazvy = {}, {}
    for a in konf.akce:
        klic = normalizuj(a.nazev)
        if klic in videne_nazvy:
            raise Chyba(f"akce.xlsx: akce {a.nazev!r} je tam dvakrát "
                        f"(řádky {videne_nazvy[klic]} a {a.radek}).")
        videne_nazvy[klic] = a.radek
        if a.stravne:
            if a.jine_ss:
                raise Chyba(f"akce.xlsx: řádek {a.nazev!r} smí mít jen SS obědů, "
                            f"další čísla ({', '.join(a.jine_ss)}) patří akcím.")
            continue
        if not a.ss:
            konf.varovani.append(f"{a.nazev}: nemá specifický symbol, pozná se jen "
                                 f"podle slov ve zprávě")
            continue
        if SS_STRAVNE in a.jine_ss:
            raise Chyba(f"akce.xlsx: akce {a.nazev!r} má SS obědů {SS_STRAVNE}. "
                        f"Ten patří jen řádku Stravné.")
        for ss in a.vsechny_ss:
            _zkontroluj_tvar(ss, a, konf)
            if ss in videne_ss:
                raise Chyba(f"akce.xlsx: SS {ss} mají dvě akce, {videne_ss[ss]!r} "
                            f"a {a.nazev!r}. Každá akce musí mít vlastní.")
            videne_ss[ss] = a.nazev


def _zkontroluj_tvar(ss: str, a, konf: Konfigurace) -> None:
    """Tvar SS podle schématu (docs/plany/2026-11-21-schema-ss.md).

    Akce: školní rok a třímístný kód (27006), letos ještě krátké 4 až 10.
    Učebnice: 301 až 303 bez roku. Banka i QR berou nejvýš 10 číslic.
    Neobvyklý tvar je jen varování, rozhoduje Jiří.
    """
    if len(ss) > 10:
        raise Chyba(f"akce.xlsx, řádek {a.radek}: SS {ss} má víc než 10 číslic, "
                    f"banka ani QR platba ho nepřenesou.")
    if len(ss) == 4:
        konf.varovani.append(
            f"{a.nazev}: SS {ss} má čtyři číslice a vypadá jako školní rok (2627 psali "
            f"rodiče u učebnic). Akce mají pět číslic, rok a kód akce (27006).")
    elif len(ss) == 5 and 300 <= int(ss[2:]) <= 399:
        konf.varovani.append(
            f"{a.nazev}: SS {ss} má kód akce {ss[2:]}, rozsah 300 až 399 patří učebnicím "
            f"(301 bez roku); rodič, který vynechá rok, by trefil učebnice.")


def kod_akce(ss: str) -> str:
    """Třímístný kód akce ze SS: 27006 -> 006, letošní krátký 6 -> 006.

    Učebnice (301 až 303) a jiné třímístné SS kód akce nemají, stejně jako
    čtyřmístné a delší než pět číslic. Prázdný text, když kód není.
    """
    ss = normalizuj_ss(ss)
    if not ss.isdigit():
        return ""
    if len(ss) <= 2:
        return ss.zfill(3)
    if len(ss) == 5:
        return ss[2:]
    return ""


def _nacti_zalohy(list_, konf: Konfigurace) -> None:
    hlavicka, mapa = _najdi_hlavicku(list_, "Akce")
    for cislo, radek in enumerate(list_.iter_rows(min_row=hlavicka + 1, values_only=True),
                                  start=hlavicka + 1):
        nazev = _text(_bunka(radek, mapa, "Akce"))
        if not nazev:
            continue
        kde = f"akce.xlsx, list Zálohy, řádek {cislo}"
        akce = konf.podle_nazvu(nazev)
        if akce is None or akce.stravne:
            raise Chyba(f"{kde}: akci {nazev!r} v listu Akce nenacházím.")
        castka = castka_z_bunky(_bunka(radek, mapa, "Částka"))
        if castka is None:
            raise Chyba(f"{kde}: chybí částka zálohy.")
        try:
            datum = datum_z_bunky(_bunka(radek, mapa, "Datum"))
        except ValueError as e:
            raise Chyba(f"{kde}: {e}") from None
        akce.zalohy.append(Zaloha(akce.nazev, datum, castka,
                                  _text(_bunka(radek, mapa, "Poznámka"))))


def _nacti_cenik(list_, konf: Konfigurace) -> None:
    """Stejná částka na dvou řádcích je v pořádku (učebnice dvou
    předmětů za stejnou cenu), popisy se spojí."""
    hlavicka, mapa = _najdi_hlavicku(list_, "Částka")
    for cislo, radek in enumerate(list_.iter_rows(min_row=hlavicka + 1, values_only=True),
                                  start=hlavicka + 1):
        hodnota = _bunka(radek, mapa, "Částka")
        popis = _text(_bunka(radek, mapa, "Popis"))
        if hodnota is None or hodnota == "":
            continue
        castka = castka_z_bunky(hodnota)
        if castka is None or castka <= 0:
            raise Chyba(f"akce.xlsx, list {LIST_CENIK}, řádek {cislo}: částce "
                        f"{_text(hodnota)!r} nerozumím. Piš číslo, třeba 537.")
        castka = round(castka, 2)
        if castka in konf.cenik:
            popis = ", ".join(x for x in (konf.cenik[castka], popis) if x)
        konf.cenik[castka] = popis


def _zapis_cenik(wb, radky) -> None:
    from openpyxl.styles import Font, PatternFill

    c = wb.create_sheet(LIST_CENIK)
    c.cell(row=1, column=1, value=(
        "Částky, které na školní účet chodí za něco jiného než obědy. Platba "
        "bez SS obědů a bez slova o obědech s takovou částkou se obědům "
        "nepřipíše. Nepiš sem částky, které rodiče běžně posílají za obědy "
        "(500, 800, 1 000 Kč).")).font = Font(italic=True, size=10)
    for j, h in enumerate(SLOUPCE_CENIKU, start=1):
        b = c.cell(row=2, column=j, value=h)
        b.font, b.fill = Font(bold=True), PatternFill("solid", fgColor="D9D9D9")
    for i, (castka, popis) in enumerate(radky, start=3):
        cislo = isinstance(castka, (int, float))
        # Haléře jen tam, kde jsou, jinak by 150,50 Kč vypadalo jako 151.
        c.cell(row=i, column=1, value=castka).number_format = (
            "#,##0.00" if cislo and round(castka % 1, 2) else "#,##0")
        c.cell(row=i, column=2, value=popis)
    c.column_dimensions["A"].width = 14
    c.column_dimensions["B"].width = 40


def castka_textem(castka: float) -> str:
    """'4 800' nebo '150,50': haléře jen tam, kde jsou."""
    text = f"{castka:,.2f}" if round(castka % 1, 2) else f"{castka:,.0f}"
    return text.replace(",", " ").replace(".", ",")


def doplnit_cenik(cesta) -> bool:
    """Doplní do starého akce.xlsx list Ceník s návrhem, do starého ceníku
    částky z DOPLNIT_DO_CENIKU, které v něm chybí. Vrací, jestli něco
    doplnil.

    Sešit u obsluhy vznikl před ceníkem a nový program se posílá bez dat.
    Ruční doplnění listu by byl krok navíc, na který se zapomene, a pak
    by ceník tiše neplatil. Původní sešit zůstane vedle jako záloha.
    """
    import shutil
    from datetime import datetime as _dt

    from openpyxl import load_workbook

    cesta = Path(cesta)
    try:
        wb = load_workbook(cesta)
    except PermissionError:
        raise Chyba(f"Sešit {cesta} je otevřený jinde, zavři ho a spusť znovu.") from None
    chybi = None
    if LIST_CENIK in wb.sheetnames:
        mame = {castka_z_bunky(r[0]) for r in wb[LIST_CENIK].iter_rows(
            min_row=3, max_col=1, values_only=True)}
        chybi = [(c, popis) for c, popis in DOPLNIT_DO_CENIKU if c not in mame]
        if not chybi:
            wb.close()
            return False
    zaloha = cesta.with_name(f"akce-pred-cenikem-{_dt.now():%Y%m%d-%H%M%S}.xlsx")
    shutil.copy2(cesta, zaloha)
    if chybi is None:
        _zapis_cenik(wb, CENIK_NAVRH)
    else:
        c = wb[LIST_CENIK]
        for castka, popis in chybi:
            radek = c.max_row + 1
            c.cell(row=radek, column=1, value=castka).number_format = "#,##0"
            c.cell(row=radek, column=2, value=popis)
    try:
        wb.save(cesta)
    except PermissionError:
        zaloha.unlink(missing_ok=True)
        raise Chyba(f"Sešit {cesta} je otevřený jinde, zavři ho a spusť znovu.") from None
    return True


def doplnit_sloupce(cesta) -> bool:
    """Doplní do hlavičky listu Akce nadpisy ze SLOUPCE_AKCE, které ve
    starém sešitu chybí, na konec řádku. Data nemění. Vrací, jestli
    něco doplnil.

    Fínin sešit vznikl před sloupci Datum akce, Místo, Tabulky po třídách
    do složky a zálohou (zkouška imatrikulace 23. 11. 2026). Chybějící
    sloupec se čte jako prázdný, takže by se tabulky po třídách tiše
    neukládaly. Původní sešit zůstane vedle jako záloha.
    """
    import shutil
    from copy import copy
    from datetime import datetime as _dt

    from openpyxl import load_workbook

    cesta = Path(cesta)
    try:
        wb = load_workbook(cesta)
    except PermissionError:
        raise Chyba(f"Sešit {cesta} je otevřený jinde, zavři ho a spusť znovu.") from None
    if LIST_AKCE not in wb.sheetnames:
        wb.close()
        return False
    list_ = wb[LIST_AKCE]
    hlavicka, mapa = _najdi_hlavicku(list_, "Akce")
    chybi = [h for h in SLOUPCE_AKCE if normalizuj(h) not in mapa]
    if not chybi:
        wb.close()
        return False
    zaloha = cesta.with_name(f"akce-pred-sloupci-{_dt.now():%Y%m%d-%H%M%S}.xlsx")
    shutil.copy2(cesta, zaloha)
    vzor = list_.cell(row=hlavicka, column=max(mapa.values()) + 1)
    # Za poslední sloupec s čímkoli, ať se nepřepíše poznámka obsluhy.
    prvni = list_.max_column + 1
    for i, nazev in enumerate(chybi):
        b = list_.cell(row=hlavicka, column=prvni + i, value=nazev)
        b.font, b.fill, b.alignment = copy(vzor.font), copy(vzor.fill), copy(vzor.alignment)
    try:
        wb.save(cesta)
    except PermissionError:
        zaloha.unlink(missing_ok=True)
        raise Chyba(f"Sešit {cesta} je otevřený jinde, zavři ho a spusť znovu.") from None
    return True


# Učebnice z návštěvy u Fíny 21. 10. 2026: čeština a ZSV jsou dvě třídní
# akce, rozliší je přesná částka. SS 302 je návrh k potvrzení školou.
UCEBNICE_ROZDELENE = [
    # název, SS, částka, třídy, slova, poznámka
    ("Učebnice ČJL", "301", "537 nebo 338", VSECHNY_TRIDY,
     "učebnice, učebnic, čeština, češtiny, čj, čjl",
     "537 učebnice, 338 jen pracovní sešit"),
    ("Učebnice ZSV", "302", 290, "5.A, 2.D, 3.E",
     "učebnice, učebnic, zsv", "SS je návrh k potvrzení"),
]


def rozdelit_ucebnice(cesta) -> bool:
    """Ve starém akce.xlsx nahradí obecný řádek Učebnice (bez částky)
    dvěma řádky ČJL a ZSV a do Nastavení přidá prázdný řádek pro složku
    s kopií tabulek učebnic. Vrací, jestli něco změnil.

    Řádek s vyplněnou částkou, nebo sešit, který už ČJL či ZSV má, nechá
    být: to už obsluha upravila sama. Původní sešit zůstane vedle jako
    záloha.
    """
    import shutil
    from datetime import datetime as _dt

    from openpyxl import load_workbook

    cesta = Path(cesta)
    try:
        wb = load_workbook(cesta)
    except PermissionError:
        raise Chyba(f"Sešit {cesta} je otevřený jinde, zavři ho a spusť znovu.") from None
    if LIST_AKCE not in wb.sheetnames:
        wb.close()
        return False
    list_ = wb[LIST_AKCE]
    hlavicka, mapa = _najdi_hlavicku(list_, "Akce")
    sloupec = {h: mapa.get(normalizuj(h)) for h in SLOUPCE_AKCE}
    obecny, rozdelene = None, False
    for radek in list_.iter_rows(min_row=hlavicka + 1):
        hodnoty = [b.value for b in radek]
        nazev = normalizuj(_text(_bunka(hodnoty, mapa, "Akce")))
        if nazev.startswith("ucebnice "):
            rozdelene = True
        elif nazev == "ucebnice" and _bunka(hodnoty, mapa, "Částka na žáka") in (None, ""):
            obecny = radek[0].row
    zmena_akce = obecny is not None and not rozdelene

    nastaveni = wb[LIST_NASTAVENI] if LIST_NASTAVENI in wb.sheetnames else None
    zmena_nastaveni = nastaveni is not None and not any(
        r[0] is not None and normalizuj(str(r[0])).startswith("kopie tabulek")
        for r in nastaveni.iter_rows(min_row=1, max_col=1, values_only=True))

    if not (zmena_akce or zmena_nastaveni):
        wb.close()
        return False
    zaloha = cesta.with_name(f"akce-pred-ucebnicemi-{_dt.now():%Y%m%d-%H%M%S}.xlsx")
    shutil.copy2(cesta, zaloha)
    if zmena_akce:
        list_.insert_rows(obecny + 1)
        for i, (nazev, ss, castka, tridy, slova, pozn) in enumerate(UCEBNICE_ROZDELENE):
            r = obecny + i
            for h, v in (("Akce", nazev), ("SS", ss), ("Částka na žáka", castka),
                         ("Třídy", tridy), ("Slova ve zprávě", slova),
                         ("Seznam účastníků", None), ("Splatnost", None),
                         ("Doplatit dodavateli do", None), ("Poznámka", pozn)):
                if sloupec[h] is not None:
                    list_.cell(row=r, column=sloupec[h] + 1, value=v)
    if zmena_nastaveni:
        from openpyxl.styles import Font
        nastaveni.cell(row=nastaveni.max_row + 1, column=1,
                       value=KLIC_KOPIE_TABULEK).font = Font(bold=True)
    try:
        wb.save(cesta)
    except PermissionError:
        zaloha.unlink(missing_ok=True)
        raise Chyba(f"Sešit {cesta} je otevřený jinde, zavři ho a spusť znovu.") from None
    return True


def _nacti_nastaveni(list_, konf: Konfigurace) -> None:
    n = konf.nastaveni
    for radek in list_.iter_rows(min_row=1, values_only=True):
        if not radek or radek[0] is None:
            continue
        klic, hodnota = normalizuj(str(radek[0])), radek[1] if len(radek) > 1 else None
        try:
            if klic == "platby od":
                n.platby_od = datum_z_bunky(hodnota)
            elif klic == "platby do":
                n.platby_do = datum_z_bunky(hodnota)
            elif klic.startswith("upozornit"):
                n.upozornit_dni = int(castka_z_bunky(hodnota) or UPOZORNIT_DNI)
            elif klic.startswith("kopie tabulek"):
                n.kopie_tabulek = str(hodnota or "").strip().strip('"')
            elif klic.startswith("vypisy take ze slozky"):
                n.vypisy_ze_slozky = str(hodnota or "").strip().strip('"')
            elif klic == "maturitni tridy":
                n.maturitni_tridy = tuple(dict.fromkeys(
                    normalizuj_tridu(t) for t in re.split(r"[,;\n]|\s+(?=\d)", str(hodnota or ""))
                    if t.strip()))
        except ValueError as e:
            raise Chyba(f"akce.xlsx, list Nastavení, {radek[0]}: {e}") from None


# ── vzor ─────────────────────────────────────────────────────────────
# Seznam akcí pro 2026/27 dodala paní Jindřichová 7. 9. Čísla SS jsou
# NÁVRH k potvrzení školou (viz docs/payments.md), stejně jako třídy
# u učebnic. Částky vzor nezná, doplní je škola.
VZOR = [
    # název, SS, třídy, slova
    ("Adaptační kurz", "101", "", "adaptační, adaptak, adaptačního, AK"),
    ("Učebnice", "301", VSECHNY_TRIDY, "učebnice, učebnic"),
    ("Lyžařský kurz I", "111", "", "lyžařský, lyžák, lyžařák, lyže"),
    ("Lyžařský kurz II", "112", "", "lyžařský, lyžák, lyžařák, lyže"),
    ("Vodácký kurz I", "121", "", "vodácký, vodácké, vodácká, vodák"),
    ("Vodácký kurz II", "122", "", "vodácký, vodácké, vodácká, vodák"),
    ("Skialpinismus", "131", "", "skialpinismus, skialp, skialpový, skialpy, Harrachov"),
    ("Cyklisticko-turistický kurz", "141", "", "cyklistický, cyklisticko, cyklokurz, turistický"),
    ("Výjezd Marktredwitz", "201", "", "Marktredwitz"),
    ("Výjezd Córdoba", "202", "", "Córdoba, Kordoba"),
]


def vytvor_vzor(cesta, akce=None, zalohy=(), nastaveni=None, cenik=None) -> None:
    """Založí akce.xlsx se všemi jedenácti kategoriemi.

    `akce` jsou řádky (název, SS, částka, splatnost, třídy, slova,
    doplatit do, poznámka, datum akce, místo); poslední položky jsou
    nepovinné. Bez řádků se použije VZOR bez částek. Generátor
    ukázkových dat sem posílá vymyšlené částky. `cenik` jsou řádky
    (částka, popis); bez nich návrh CENIK_NAVRH.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    seda = PatternFill("solid", fgColor="D9D9D9")
    wb = Workbook()
    sh = wb.active
    sh.title = LIST_AKCE
    sh.cell(row=1, column=1, value=(
        "Jeden řádek = jedna akce. Nová akce = nový řádek. SS jsou návrh "
        "k potvrzení. Třídy vyplň jen u plateb za celé třídy (učebnice), "
        "jinak se čte seznam účastníků od garanta ze složky vstupy/seznamy.")
    ).font = Font(italic=True, size=10)
    for j, h in enumerate(SLOUPCE_AKCE, start=1):
        b = sh.cell(row=2, column=j, value=h)
        b.font, b.fill = Font(bold=True), seda
    radky = [("Stravné", SS_OBEDY, None, None, "", "", None,
              "vede program na obědy, nepárovat v Payments")]
    if akce is None:
        radky += [(n, ss, None, None, tr, sl, None, "SS je návrh, doplnit částku")
                  for n, ss, tr, sl in VZOR]
    else:
        radky += [tuple(r) for r in akce]
    for i, radek in enumerate(radky, start=3):
        (nazev, ss, castka, splatnost, tridy, slova, doplatit, pozn, datum, misto, slozka,
         zaloha, spl_zalohy) = tuple(radek) + (None,) * (13 - len(radek))
        hodnoty = [nazev, ss, castka, splatnost, tridy, "", slova, doplatit, pozn,
                   datum, misto, slozka, zaloha, spl_zalohy]
        for j, v in enumerate(hodnoty, start=1):
            b = sh.cell(row=i, column=j, value=v)
            if j in (4, 8, 10, 14) and v:
                b.number_format = "d. m. yyyy"
            if j in (3, 13):
                b.number_format = "#,##0"
    for j, s in enumerate([30, 10, 14, 12, 18, 22, 44, 16, 40, 14, 30, 50, 12, 14],
                          start=1):
        sh.column_dimensions[chr(64 + j)].width = s
    sh.freeze_panes = "A3"

    z = wb.create_sheet(LIST_ZALOHY)
    z.cell(row=1, column=1, value="Zálohy odeslané dodavatelům. Jeden řádek = "
           "jedna platba dodavateli.").font = Font(italic=True, size=10)
    for j, h in enumerate(SLOUPCE_ZALOHY, start=1):
        b = z.cell(row=2, column=j, value=h)
        b.font, b.fill = Font(bold=True), seda
    for i, (nazev, datum, castka, pozn) in enumerate(zalohy, start=3):
        for j, v in enumerate([nazev, datum, castka, pozn], start=1):
            b = z.cell(row=i, column=j, value=v)
            if j == 2:
                b.number_format = "d. m. yyyy"
    for j, s in enumerate([30, 12, 14, 40], start=1):
        z.column_dimensions[chr(64 + j)].width = s

    n = wb.create_sheet(LIST_NASTAVENI)
    nast = nastaveni or Nastaveni()
    for i, (k, v) in enumerate([("Platby od", nast.platby_od),
                                ("Platby do", nast.platby_do),
                                ("Upozornit dní před termínem", nast.upozornit_dni),
                                (KLIC_KOPIE_TABULEK, nast.kopie_tabulek or None),
                                ("Maturitní třídy", ", ".join(nast.maturitni_tridy) or None),
                                (KLIC_VYPISY_ZE_SLOZKY, nast.vypisy_ze_slozky or None)],
                               start=1):
        n.cell(row=i, column=1, value=k).font = Font(bold=True)
        b = n.cell(row=i, column=2, value=v)
        if isinstance(v, date):
            b.number_format = "d. m. yyyy"
    n.column_dimensions["A"].width = 30
    n.column_dimensions["B"].width = 14

    _zapis_cenik(wb, CENIK_NAVRH if cenik is None else cenik)
    wb.save(cesta)
