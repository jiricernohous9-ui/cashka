"""Normalizace jmen pro porovnávání.

Jména chodí ze tří zdrojů (jídelna, banka, školní tabulka) a pokaždé
vypadají jinak: jiné pořadí, jiná diakritika, jiná velikost písmen,
banka navíc často píše VERZÁLKAMI a bez háčků.
"""
import unicodedata
from difflib import SequenceMatcher

# Znaky, které pdftotext u českých PDF občas splete za vizuálně podobné.
ZAMENY = str.maketrans({"ć": "č", "ĉ": "č", "ŝ": "š", "ĵ": "j"})


def bez_diakritiky(text: str) -> str:
    rozlozeno = unicodedata.normalize("NFD", text)
    return "".join(z for z in rozlozeno if unicodedata.category(z) != "Mn")


def normalizuj(jmeno: str) -> str:
    """Malá písmena, bez diakritiky, jen písmena a mezery."""
    t = (jmeno or "").strip().lower().translate(ZAMENY)
    t = bez_diakritiky(t)
    t = "".join(z if z.isalpha() or z.isspace() else " " for z in t)
    return " ".join(t.split())


def tokeny(jmeno: str) -> frozenset:
    """Jméno jako množina slov, aby nezáleželo na pořadí.

    'Novák Jan' a 'Jan Novák' musí dát stejný výsledek, protože jídelna
    píše příjmení první a banka většinou naopak.
    """
    return frozenset(normalizuj(jmeno).split())


def shoda(a: str, b: str) -> float:
    """Míra podobnosti dvou jmen v rozsahu 0 až 1.

    Shodné množiny slov jsou 1.0. Když se množiny liší, rozhoduje
    podobnost textu, aby překlepy a zkomolená diakritika nebyly fatální.
    """
    ta, tb = tokeny(a), tokeny(b)
    if not ta or not tb:
        return 0.0
    if ta == tb:
        return 1.0
    spolecne = ta & tb
    if spolecne:
        # Aspoň jedno slovo sedí přesně (typicky příjmení).
        pokryti = len(spolecne) / max(len(ta), len(tb))
        return 0.6 + 0.3 * pokryti
    return SequenceMatcher(None, normalizuj(a), normalizuj(b)).ratio() * 0.6


def zaklad_prijmeni(slovo: str) -> str:
    """Srovná mužský a ženský tvar českého příjmení na společný základ.

    'Nováková' a 'Novák' je totéž příjmení, ale jako řetězce se liší.
    Bez tohohle by sourozenci opačného pohlaví vypadali jako dvě
    nesouvisející jména a příjmení by se jevilo jako unikátní, i když
    ho ve škole nosí víc dětí.
    """
    s = slovo
    for koncovka in ("ova", "ová"):
        if s.endswith(koncovka) and len(s) > len(koncovka) + 2:
            return s[: -len(koncovka)]
    return s


def stejne_prijmeni(a: str, b: str) -> bool:
    """Jsou to tvary téhož příjmení?"""
    return zaklad_prijmeni(a) == zaklad_prijmeni(b)


def prijmeni_sedi(a: str, b: str) -> bool:
    """Sdílejí jméno aspoň jedno slovo delší než dva znaky?

    Slouží jako levný předfiltr, ne jako důkaz.
    """
    ta = {t for t in tokeny(a) if len(t) > 2}
    tb = {t for t in tokeny(b) if len(t) > 2}
    return bool(ta & tb)
