"""Kdo má za akci platit: seznam od garanta, nebo celé třídy.

Garanti akcí vedou seznamy v Excelu na OneDrive. Tvar, který paní
Jindřichová ukázala 7. 9. u adaptačního kurzu: jméno dítěte a sloupec,
kam se ručně píše „ano". Ten sloupec se nečte. Co kdo zaplatil, ví
banka a pokladna, a dvojí zdroj by se rozešel; výstup Payments pak
místo „ano" nese částku.

Seznam se ukládá do `vstupy/seznamy/` pod jménem akce. Sloupce se hledají
podle nadpisů, ne podle pořadí, protože každý garant má seznam trochu
jiný: jméno v jednom sloupci nebo zvlášť příjmení a jméno, třída ano
nebo ne, někdy i částka, když se u někoho liší.

Učebnice jsou jiné: neplatí přihlášení, ale celé třídy, takže seznam
se sestaví z exportu Bakalářů.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from akce import castka_z_bunky, normalizuj_tridu
from normalizace import normalizuj, tokeny
from prostredi import Chyba

JMENO = ["jmeno", "zak", "jmeno a prijmeni", "prijmeni a jmeno", "jmeno zaka",
         "student", "dite", "ucastnik", "jmeno ditete"]
PRIJMENI = ["prijmeni"]
KRESTNI = ["krestni jmeno", "jmeno"]
TRIDA = ["trida", "tr", "tridy"]
CASTKA = ["castka", "predpis", "cena", "kc", "k uhrade", "castka kc"]
VS = ["vs", "variabilni symbol", "var symbol", "var. symbol", "variabilni"]
SOUCTY = {"celkem", "soucet", "suma"}


def klic_zaka(z) -> str:
    """Jednoznačný klíč žáka z registru. Jméno samo nestačí, škola má
    jmenovce a platba podle VS by jinak mohla připadnout tomu druhému."""
    return f"{z.jmeno} ({z.trida})"


@dataclass
class Ucastnik:
    jmeno: str                  # jak ho vede seznam (u tříd jak ho vedou Bakaláři)
    trida: str = ""
    predpis: float = 0.0
    zak: str | None = None      # klíč žáka v registru (klic_zaka), když ho tam najdu
    vs: str = ""
    zastupci: tuple = ()
    radek: int | None = None

    @property
    def maily(self) -> tuple:
        return tuple(m for _, m in self.zastupci if m)

    @property
    def identita(self) -> str:
        """Pod čím je žák vedený napříč akcemi: registr, jinak seznam."""
        return self.zak or self.jmeno


@dataclass
class Seznam:
    akce: object
    ucastnici: list = field(default_factory=list)
    ma_seznam: bool = True      # False = soubor od garanta zatím chybí
    varovani: list = field(default_factory=list)

    def podle_jmena(self, jmeno: str, trida: str = "") -> list:
        """Účastníci se shodnou množinou slov jména, případně i třídou."""
        slova = tokeny(jmeno)
        if not slova:
            return []
        shodni = [u for u in self.ucastnici if tokeny(u.jmeno) == slova]
        if trida and len(shodni) > 1:
            shodni = [u for u in shodni
                      if normalizuj_tridu(u.trida) == normalizuj_tridu(trida)]
        return shodni

    def pridej_z_registru(self, zak_registru) -> Ucastnik:
        """Akce bez seznamu: žáka s tvrdým důkazem (VS) zapíše sama."""
        u = _z_registru(zak_registru, self.akce.predpis_pro_tridu(zak_registru.trida))
        self.ucastnici.append(u)
        return u

    def klic(self, u: Ucastnik) -> str:
        """Jméno do tabulek. Jmenovci na jednom seznamu dostanou třídu."""
        stejni = [x for x in self.ucastnici if tokeny(x.jmeno) == tokeny(u.jmeno)]
        return f"{u.jmeno} ({u.trida})" if len(stejni) > 1 and u.trida else u.jmeno


def _z_registru(z, predpis: float) -> Ucastnik:
    return Ucastnik(jmeno=z.jmeno, trida=z.trida, predpis=predpis, zak=klic_zaka(z),
                    vs=z.vs, zastupci=tuple(z.zastupci))


def najdi_v_registru(jmeno: str, trida: str, registr):
    """Žák z registru pro jméno ze seznamu, jen když je volba jednoznačná.

    Přesná shoda slov jména, u jmenovců rozhodne třída. Když garant
    píše dítě bez prostředního jména, které Bakaláři mají, pomůže
    podmnožina, ale jen s jediným kandidátem. Nový žák, který v exportu
    ještě není (typicky prvák na adaptačním kurzu), se nenajde a to je
    v pořádku: na seznamu zůstane, jen bez VS a bez e-mailu.
    """
    slova = tokeny(jmeno)
    if not slova:
        return None
    presne = [z for z in registr.zaci if tokeny(z.jmeno) == slova]
    if len(presne) > 1 and trida:
        presne = [z for z in presne if normalizuj_tridu(z.trida) == normalizuj_tridu(trida)]
    if len(presne) == 1:
        return presne[0]
    if presne:
        return None
    castecne = [z for z in registr.zaci
                if tokeny(z.jmeno) and (tokeny(z.jmeno) < slova or slova < tokeny(z.jmeno))
                and len(tokeny(z.jmeno) & slova) >= 2]
    if trida:
        castecne = [z for z in castecne
                    if normalizuj_tridu(z.trida) == normalizuj_tridu(trida)]
    return castecne[0] if len(castecne) == 1 else None


def _najdi_sloupce(list_):
    """Najde řádek s nadpisy a v něm sloupce jména, třídy a částky."""
    for radek in list_.iter_rows(min_row=1, max_row=10):
        nadpisy = {normalizuj(str(b.value)): b.column - 1
                   for b in radek if b.value is not None}
        prijmeni = next((nadpisy[k] for k in PRIJMENI if k in nadpisy), None)
        krestni = next((nadpisy[k] for k in KRESTNI if k in nadpisy), None)
        cele = next((nadpisy[k] for k in JMENO if k in nadpisy), None)
        if prijmeni is not None and krestni is not None and krestni != prijmeni:
            jmeno = (prijmeni, krestni)
        elif cele is not None:
            jmeno = (cele,)
        elif prijmeni is not None:
            jmeno = (prijmeni,)
        else:
            continue
        return (radek[0].row, jmeno,
                next((nadpisy[k] for k in TRIDA if k in nadpisy), None),
                next((nadpisy[k] for k in CASTKA if k in nadpisy), None),
                next((nadpisy[k] for k in VS if k in nadpisy), None))
    return None


def _vs_z_bunky(hodnota) -> str:
    """VS ze seznamu jako text bez mezer; Excel z něj rád udělá číslo."""
    if hodnota is None:
        return ""
    if isinstance(hodnota, float) and hodnota.is_integer():
        hodnota = int(hodnota)
    text = "".join(str(hodnota).split())
    return text if text.isdigit() and text.lstrip("0") else ""


def nacti_seznam(cesta: Path, akce, registr) -> Seznam:
    from openpyxl import load_workbook

    seznam = Seznam(akce=akce)
    try:
        wb = load_workbook(cesta, read_only=True, data_only=True)
    except PermissionError:
        raise Chyba(f"Seznam {cesta.name} je otevřený jinde, zavři ho a spusť znovu.") from None
    list_ = wb[wb.sheetnames[0]]
    nalez = _najdi_sloupce(list_)
    if nalez is None:
        wb.close()
        raise Chyba(f"V seznamu {cesta.name} nenacházím sloupec se jménem. První "
                    f"řádek má mít nadpisy, třeba Jméno a Třída.")
    hlavicka, sl_jmeno, sl_trida, sl_castka, sl_vs = nalez

    def hodnota(radek, i):
        return radek[i] if i is not None and i < len(radek) else None

    jiny_vs = cizi_vs = 0
    # Všechna VS z Bakalářů, i sdílená: ta v registr.vs_na_zaka chybí.
    vs_registru = {x.vs.strip().lstrip("0") for x in registr.zaci if x.vs} - {""}
    for cislo, radek in enumerate(list_.iter_rows(min_row=hlavicka + 1, values_only=True),
                                  start=hlavicka + 1):
        kusy = [str(hodnota(radek, i) or "").strip() for i in sl_jmeno]
        jmeno = " ".join(k for k in kusy if k)
        if not jmeno or normalizuj(jmeno) in SOUCTY:
            continue
        trida = normalizuj_tridu(hodnota(radek, sl_trida) or "")
        vlastni = castka_z_bunky(hodnota(radek, sl_castka))
        predpis = vlastni if vlastni else (akce.predpis_pro_tridu(trida) if trida
                                           else akce.castka)
        z = najdi_v_registru(jmeno, trida, registr)
        vs_seznamu = _vs_z_bunky(hodnota(radek, sl_vs))
        if vs_seznamu and z is None and vs_seznamu.lstrip("0") in vs_registru:
            # VS jiného žáka z Bakalářů (garant se posunul o řádek): nepoužít.
            cizi_vs += 1
            vs_seznamu = ""
        u = Ucastnik(jmeno=jmeno, trida=trida or (z.trida if z else ""),
                     predpis=predpis, radek=cislo, vs=vs_seznamu)
        if z is not None:
            # VS z Bakalářů má přednost, garant se mohl přepsat.
            if vs_seznamu and vs_seznamu.lstrip("0") != z.vs.lstrip("0"):
                jiny_vs += 1
            u.zak, u.vs, u.zastupci = klic_zaka(z), z.vs, tuple(z.zastupci)
            if not trida:
                u.trida = z.trida
        seznam.ucastnici.append(u)
    wb.close()

    bez_registru = [u for u in seznam.ucastnici if u.zak is None]
    if bez_registru:
        bez_vs = sum(1 for u in bez_registru if not u.vs)
        seznam.varovani.append(
            f"{akce.nazev}: {len(bez_registru)} účastníků není v exportu z Bakalářů"
            + (f", z toho {bez_vs} bez VS v seznamu (jejich platby jdou do fronty)"
               if bez_vs else ", platby se přiřadí podle VS ze seznamu"))
    if cizi_vs:
        seznam.varovani.append(f"{akce.nazev}: u {cizi_vs} účastníků mimo Bakaláře je "
                               f"v seznamu VS jiného žáka, nepoužiju ho")
    if jiny_vs:
        seznam.varovani.append(f"{akce.nazev}: u {jiny_vs} účastníků se VS v seznamu liší "
                               f"od Bakalářů, platí VS z Bakalářů")
    bez_castky = sum(1 for u in seznam.ucastnici if not u.predpis)
    if bez_castky:
        seznam.varovani.append(f"{akce.nazev}: {bez_castky} účastníků nemá částku")
    return seznam


def seznam_trid(akce, registr, tridy_obedu=None) -> Seznam:
    """Učebnice: všichni žáci vybraných tříd, částka podle třídy.

    U učebnic znamená „všechny“ třídy, které vedou obědy (`tridy_obedu`,
    Klamovka podle stavu evidence obědů). Export z Bakalářů nese celou
    školu a učebnice Klamovky i kopie jejich tabulek do sdílené složky
    by jinak nesly i Stodůlky (otázka 16, návrh 23. 11. 2026). Vypsané
    třídy platí, jak jsou zapsané, jiná třídní akce bere celou školu.
    """
    seznam = Seznam(akce=akce)
    jen_obedy = None
    if akce.vsechny_tridy and akce.je_ucebnice:
        tridy = {normalizuj_tridu(t) for t in (tridy_obedu or ()) if normalizuj_tridu(t)}
        if tridy:
            jen_obedy = tridy
        else:
            seznam.varovani.append(
                f"{akce.nazev}: třídy „všechny“ beru za celou školu, protože chybí stav "
                f"evidence obědů; učebnice ponesou i Stodůlky")
    for z in sorted(registr.zaci, key=lambda z: (z.trida, z.jmeno)):
        trida = normalizuj_tridu(z.trida)
        if jen_obedy is not None:
            patri = trida in jen_obedy
        else:
            patri = akce.vsechny_tridy or trida in akce.tridy
        if patri:
            seznam.ucastnici.append(_z_registru(z, akce.predpis_pro_tridu(z.trida)))
    chybi = [t for t in akce.tridy
             if not any(normalizuj_tridu(z.trida) == t for z in registr.zaci)]
    if chybi:
        seznam.varovani.append(f"{akce.nazev}: třídy {', '.join(chybi)} nejsou "
                               f"v exportu z Bakalářů")
    return seznam


def nacti_vse(konf, slozka: Path, registr, tridy_obedu=None) -> dict:
    """Seznamy všech akcí. Chybějící seznam není chyba, jen se ohlásí.

    `tridy_obedu` jsou třídy Klamovky pro učebnice se třídami „všechny“
    (evidence.tridy_ze_stavu), viz seznam_trid."""
    slozka.mkdir(parents=True, exist_ok=True)
    seznamy = {}
    for a in konf.platebni:
        if a.je_tridni:
            seznamy[a.nazev] = seznam_trid(a, registr, tridy_obedu)
            continue
        cesta = slozka / a.soubor_seznamu
        if cesta.exists():
            seznamy[a.nazev] = nacti_seznam(cesta, a, registr)
        else:
            s = Seznam(akce=a, ma_seznam=False)
            s.varovani.append(f"{a.nazev}: chybí seznam účastníků ({a.soubor_seznamu}). "
                              f"Žáka přiřadím podle VS, celého jména ve zprávě nebo "
                              f"jména rodiče; kdo není v Bakalářích, zůstane ve frontě")
            seznamy[a.nazev] = s
    return seznamy
