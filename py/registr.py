"""Registr žáků z exportu Bakalářů.

Export nese jméno žáka, třídu, evidenční číslo (= variabilní symbol,
ověřeno proti reálným platbám) a jména i e-maily zákonných zástupců.
Čísla účtů v něm NEJSOU, ta se musí odvodit z historie plateb.

Export se do složky registr vkládá tak, jak vyjde z Bakalářů: jeden za
celou školu, nebo víc po pobočkách (23. 11. 2026 přišly Klamovka
a Stodůlky zvlášť). Sloupce se najdou podle hlavičky, nadpis nad
tabulkou a řádek s počtem pod ní se přeskočí. Export se ručně
neupravuje; co v Bakalářích ještě není, patří do novi-zaci.xlsx.
"""
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import nedorucene as nedorucene_mod
import novi_zaci as novi_mod
from normalizace import normalizuj, tokeny
from prostredi import Chyba

POPIS_EXPORTU = "export žáků z Bakalářů"


@dataclass(frozen=True)
class Zak:
    jmeno: str
    trida: str
    vs: str
    zastupci: tuple           # ((jméno, e-mail), ...)
    # Adresy vynechané podle nedorucene.xlsx. Do mailu nejdou, jen podle
    # nich mail rodičům spojí sourozence jako dřív.
    nedorucitelne: tuple = ()

    @property
    def maily(self):
        return tuple(m for _, m in self.zastupci if m)


@dataclass
class Registr:
    zaci: list = field(default_factory=list)
    vs_na_zaka: dict = field(default_factory=dict)
    ucet_na_zaka: dict = field(default_factory=dict)   # naučená mapa
    _tokeny_zaka: dict = field(default_factory=dict)
    _tokeny_rodicu: dict = field(default_factory=dict)
    potize_vs: object = None
    nedorucene: object = None   # nedorucene.Vynechani, co se vynechalo z adres
    novi: object = None         # novi_zaci.Slouceni, co přibylo ze sešitu nových žáků

    def rejstriky(self):
        """Předpočítá množiny slov, aby se hledalo rychle."""
        for z in self.zaci:
            self._tokeny_zaka[z.jmeno] = tokeny(z.jmeno)
            for jm, _ in z.zastupci:
                if jm:
                    self._tokeny_rodicu.setdefault(jm, []).append(z)


@dataclass
class PotizeSVS:
    """Co je s variabilními symboly v registru v nepořádku."""
    duplicitni: dict = field(default_factory=dict)   # VS -> [jména]
    bez_vs: list = field(default_factory=list)

    @property
    def sedi(self) -> bool:
        return not self.duplicitni


def zkontroluj_vs(zaci) -> PotizeSVS:
    """Najde sdílené variabilní symboly a žáky, kteří žádný nemají.

    Sdílený VS je vážný: párování ho bere jako nejtvrdší důkaz
    s jistotou 1.0, takže by platba připadla cizímu dítěti a nikdo
    by se nedozvěděl proč. Fína jeden takový pár nahlásila 8. 9.
    """
    podle_vs = {}
    potize = PotizeSVS()
    for z in zaci:
        if not z.vs:
            potize.bez_vs.append(z.jmeno)
            continue
        podle_vs.setdefault(z.vs, []).append(z.jmeno)
    potize.duplicitni = {v: jm for v, jm in podle_vs.items() if len(jm) > 1}
    return potize


def mapa_vs(zaci) -> dict:
    """Mapa variabilní symbol -> žák, bez sporných.

    Sporný VS se do mapy nedostane, takže platba s ním projde dál
    kaskádou a nejspíš skončí ve frontě. To je správně: radši ať
    rozhodne člověk, než aby peníze dostalo cizí dítě.
    """
    sporne = set(zkontroluj_vs(zaci).duplicitni)
    mapa = {z.vs: z.jmeno for z in zaci if z.vs and z.vs not in sporne}
    # varianta bez vodicích nul, banka je občas ořezává
    for z in zaci:
        if z.vs and z.vs not in sporne:
            mapa.setdefault(z.vs.lstrip("0"), z.jmeno)
    return mapa


def exporty(slozka) -> list:
    """Všechny exporty žáků ve složce registr, seřazené podle jména.

    Jeden soubor za školu, nebo víc po pobočkách. Zamykací soubory
    otevřeného Excelu (~$…) se přeskočí. Starý formát .xls program
    nečte, tak to řekne místo hlášky, že export chybí.
    """
    slozka = Path(slozka)
    slozka.mkdir(parents=True, exist_ok=True)
    soubory = sorted(f for f in slozka.glob("*.xlsx") if not f.name.startswith("~$"))
    if soubory:
        return soubory
    xls = sorted(f.name for f in slozka.glob("*.xls") if not f.name.startswith("~$"))
    if xls:
        raise Chyba(f"Ve složce {slozka} je export ve formátu .xls ({', '.join(xls)}), "
                    f"ten program nečte. Otevřete ho v Excelu a uložte jako sešit .xlsx "
                    f"(Soubor, Uložit jako), nebo v Bakalářích zvolte export do .xlsx.")
    raise Chyba(f"Do složky {slozka} chybí {POPIS_EXPORTU} (*.xlsx).")


def _hlavicka(v) -> str:
    text = unicodedata.normalize("NFKD", str(v or "")).encode("ascii", "ignore").decode()
    return " ".join(text.split()).casefold()


def _mapa_sloupcu(rows):
    """(řádek hlavičky, sloupce) podle názvů v hlavičce, nebo None.

    Sloupce v pořadí jméno, třída, VS, zástupce 1, e-mail 1, zástupce 2,
    e-mail 2 (chybějící zástupce je None). Hlavička je řádek s buňkou
    „Třída“ v prvních patnácti řádcích. Jméno žáka je sloupec se slovem
    jméno nebo žák před třídou, VS přednostně evidenční číslo, pak
    variabilní symbol, pak jiný sloupec s „číslo“. Zástupci jsou sloupce se
    jménem nebo slovem zástupce za třídou a páruji se s e-maily podle
    pořadí (zástupce 1 s prvním e-mailem). Bez toho všeho None a sešit se
    čte po staru podle pořadí sloupců.
    """
    for i, r in enumerate(rows[:15]):
        h = [_hlavicka(v) for v in (r or ())]
        if "trida" not in h:
            continue
        t = h.index("trida")
        vs = next((c for slovo in ("evidencni", "variabil", "cislo")
                   for c, v in enumerate(h) if slovo in v), None)
        jmeno = next((c for c in range(t) if c != vs and ("jmen" in h[c] or "zak" in h[c])),
                     next((c for c in range(t) if h[c] and c != vs), None))
        maily = [c for c in range(t + 1, len(h)) if "mail" in h[c]]
        zastupci = [c for c in range(t + 1, len(h)) if c != vs and "mail" not in h[c]
                    and ("jmen" in h[c] or "zastup" in h[c])]
        if jmeno is None or vs is None or not maily:
            return None
        sloupce = [jmeno, t, vs]
        for k, m in enumerate(maily[:2]):
            sloupce += [zastupci[k] if k < len(zastupci) else None, m]
        sloupce += [None] * (7 - len(sloupce))
        return i, sloupce
    return None


def _radky_exportu(cesta) -> list:
    """Řádky jednoho exportu jako seznamy [jméno, třída, VS, z1, e1, z2, e2]."""
    from openpyxl import load_workbook

    wb = load_workbook(cesta, read_only=True, data_only=True)
    rows = [tuple(r) for r in wb[wb.sheetnames[0]].iter_rows(values_only=True)]
    wb.close()
    mapa = _mapa_sloupcu(rows)
    if mapa is None:
        return [list(r) for r in rows[1:]]
    hlavicka, sloupce = mapa
    radky = [[r[c] if c is not None and c < len(r) else None for c in sloupce]
             for r in rows[hlavicka + 1:]]
    radky = [r for r in radky if _txt(r[0])]
    # Pata s počtem žáků pod tabulkou má vyplněný jen první sloupec. Žák
    # jen se jménem uprostřed tabulky zůstane, jako dřív.
    while radky and not any(_txt(v) for v in radky[-1][1:]):
        radky.pop()
    return radky


def _txt(v) -> str:
    return str(v).strip() if v not in (None, "") else ""


def _nacti_exporty(cesty) -> list:
    """Řádky všech exportů. Žák ve dvou souborech program zastaví.

    Dva exporty s tímtéž žákem znamenají starý export vedle nového nebo
    jeden export dvakrát; ze kterého brát adresy, program nehádá.
    """
    radky, kde, spory = [], {}, []
    for cesta in cesty:
        for r in _radky_exportu(cesta):
            if not _txt(r[0] if r else ""):
                continue     # prázdný řádek, registr ho stejně nepoužije
            klice = [("jmeno", normalizuj(_txt(r[0])), _trida(r[1] if len(r) > 1 else ""))]
            if len(r) > 2 and _txt(r[2]).lstrip("0"):
                klice.append(("vs", _txt(r[2]).lstrip("0")))
            for k in klice:
                jinde = kde.setdefault(k, cesta)
                if jinde != cesta:
                    spory.append((jinde.name, cesta.name, f"{_txt(r[0])} ({_txt(r[1])})"))
                    break
            radky.append(r)
    if spory:
        soubory = sorted({s for a, b, _ in spory for s in (a, b)})
        priklady = "\n  ".join(sorted({z for _, _, z in spory})[:5])
        raise Chyba(f"Stejní žáci jsou ve víc exportech ({', '.join(soubory)}), "
                    f"například:\n  {priklady}\nNejspíš je ve složce registr starý export "
                    f"vedle nového nebo jeden export dvakrát. Nechte tam jen aktuální "
                    f"exporty z Bakalářů.")
    return radky


def nacti(cesta, nedorucene=None, novi=None) -> Registr:
    """Registr z exportu. `nedorucene` je cesta k nedorucene.xlsx.

    `cesta` je jeden export, nebo seznam exportů (po pobočkách), viz
    exporty().

    Nedoručitelné adresy se vynechají hned tady, takže je nedostane žádný
    koncept. Chybějící sešit se založí jako prázdný vzor.

    `novi` je cesta k novi-zaci.xlsx: žáci, kteří nastoupili po exportu,
    se přičtou k exportu (viz novi_zaci). Kdo už v exportu je, se znovu
    nepřidá, export má přednost. Žákovi z exportu bez evidenčního čísla
    ho sešit doplní.
    """
    cesty = [Path(c) for c in cesta] if isinstance(cesta, (list, tuple)) else [Path(cesta)]
    vyradit = nedorucene_mod.nacti(nedorucene) if nedorucene is not None else {}
    vynechani = nedorucene_mod.Vynechani()
    pouzite = set()
    rows = _nacti_exporty(cesty)
    txt = _txt

    zaci = []

    def pridej(r):
        jmeno = txt(r[0] if len(r) > 0 else "")
        if not jmeno:
            return
        vs = txt(r[2] if len(r) > 2 else "")
        zastupci = []
        for j, m in ((3, 4), (5, 6)):
            jm = txt(r[j] if len(r) > j else "")
            ml = txt(r[m] if len(r) > m else "")
            if jm or ml:
                zastupci.append((jm, ml))
        zastupci, vynechane = nedorucene_mod.vycisti(zastupci, vyradit)
        zak = Zak(jmeno, txt(r[1] if len(r) > 1 else ""), vs, zastupci, tuple(vynechane))
        zaci.append(zak)
        if vynechane:
            vynechani.zaci.append((zak, vynechane))
            pouzite.update(nedorucene_mod.klic(a) for a in vynechane)

    slouceni, radky_novych = None, []
    if novi is not None:
        nahled = [SimpleNamespace(jmeno=txt(r[0]), trida=txt(r[1]), vs=txt(r[2]))
                  for r in rows if txt(r[0])]
        radky_novych, slouceni = novi_mod.rozdel(novi_mod.nacti(novi), nahled)
        doplnit = {(jm, tr): vs for jm, tr, vs in slouceni.doplneno_vs}
        for r in rows:
            vs = doplnit.get((txt(r[0]), txt(r[1])))
            if vs:
                r[2] = vs
    for r in rows:
        pridej(r)
    for r in radky_novych:
        pridej(r)
    vynechani.nepouzite = [vyradit[k] for k in sorted(vyradit) if k not in pouzite]
    vynechani.vsichni = zaci

    reg = Registr(zaci=zaci, nedorucene=vynechani, novi=slouceni)
    reg.vs_na_zaka = mapa_vs(zaci)
    reg.potize_vs = zkontroluj_vs(zaci)
    reg.rejstriky()
    return reg


def _trida(text) -> str:
    return "".join(str(text or "").split()).upper()


def jen_tridy(reg: Registr, tridy) -> Registr:
    """Jen žáci zadaných tříd, pro program na obědy.

    Export z Bakalářů může být za celou školu, protože Payments potřebuje
    i Stodůlky (učebnice, kurzy). Obědy na Stodůlkách vede jídelna sama
    (Jiří 9. 10. 2026), takže obědy berou jen třídy své evidence. Jinak
    by děti ze Stodůlek dostaly kartu obědů a jejich platby za učebnice
    s VS by se připsaly jako stravné.

    VS se bere z mapy celé školy: sdílený VS mezi budovami zůstane
    blokovaný a VS jmenovce ze Stodůlek se nepřenese na dítě z Klamovky.
    Bez tříd (prázdná evidence) nepustí nikoho: celá škola v obědech
    by se z evidence už nedostala.
    """
    tridy = {_trida(t) for t in tridy if _trida(t)}
    zaci = [z for z in reg.zaci if _trida(z.trida) in tridy]
    # Dvojice (VS, jméno) žáků obědů, i ve tvaru bez nul na začátku.
    platne = {(v, z.jmeno) for z in zaci if z.vs for v in (z.vs, z.vs.lstrip("0"))}
    cela_mapa = getattr(reg, "vs_na_zaka", None) or mapa_vs(reg.zaci)
    vysledek = Registr(zaci=zaci)
    vysledek.vs_na_zaka = {v: j for v, j in cela_mapa.items() if (v, j) in platne}
    # Potíže s VS jen ty, které se týkají žáků obědů. Sdílený VS se
    # Stodůlkami se hlásí dál, je v něm i dítě z Klamovky.
    potize = getattr(reg, "potize_vs", None)
    if potize is not None:
        vs_obedu = {z.vs for z in zaci if z.vs}
        jmena = {z.jmeno for z in zaci}
        vysledek.potize_vs = PotizeSVS(
            duplicitni={v: j for v, j in potize.duplicitni.items() if v in vs_obedu},
            bez_vs=[j for j in potize.bez_vs if j in jmena])
    if getattr(reg, "nedorucene", None) is not None:
        vysledek.nedorucene = reg.nedorucene.jen(zaci)
    vysledek.novi = novi_mod.jen_tridy(getattr(reg, "novi", None), zaci)
    vysledek.rejstriky()
    return vysledek
