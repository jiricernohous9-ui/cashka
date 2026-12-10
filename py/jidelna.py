"""Parser měsíčního výkazu od jídelny (PDF i XLS).

Dodavatel posílá 'Podklady k fakturaci' ze Střediska praktického vyučování.
Je to fakturační formulář, ne stravovací sestava, proto ty sloupce FKSP
a režie. Sloupec 'počet' je počet odebraných obědů, 'FKSP' je sazba
za oběd a 'Celkem FKSP' je počet krát sazba.

Dodavatel (river food) umí posílat PDF, .xls nebo .rtf. Z toho je
.xls nejlepší, protože nese skutečné číselné buňky místo textu
vytaženého z layoutu. `nacti()` pozná formát podle přípony.

Jídelna posílá PDF, ale umí i Excel (`.xls`, starý binární formát).
Excel je lepší: čísla jsou skutečná čísla, ne text vytažený z layoutu,
a odpadá závislost na `pdftotext` (poppler), který na Windows ani
v Power Automate není. Data z obou formátů jsou ověřeně shodná.

Pozice sloupců nejsou spolehlivé, v reálném souboru je jeden řádek
ze 119 posunutý. Kotvou je proto kategorie strávníka (`GKS`), ne pozice.
"""
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

RADEK = re.compile(
    r"^(?P<jmeno>.+?)\s+"
    r"(?P<kategorie>[A-ZÁČĎÉĚÍŇÓŘŠŤÚŮÝŽ]{2,6})\s+"
    r"(?P<pocet>\d+)\s+"
    r"(?P<sazba>\d[\d\s]*,\d{2})\s*Kč"
)
OBDOBI = re.compile(r"za\s+obdob\w*\s+(?P<obdobi>.+?)\s*$", re.IGNORECASE)
CASTKA = re.compile(r"(\d[\d\s]*,\d{2})\s*Kč")


def _cislo(text: str) -> float:
    return float(text.replace("\xa0", "").replace(" ", "").replace(",", "."))


@dataclass(frozen=True)
class Odber:
    jmeno: str
    kategorie: str
    pocet: int
    sazba: float
    celkem: float

    @property
    def sedi_soucet(self) -> bool:
        return abs(self.pocet * self.sazba - self.celkem) < 0.01


KATEGORIE = re.compile(r"^[A-ZÁČĎÉĚÍŇÓŘŠŤÚŮÝŽ]{2,6}$")

# Výkaz končí součtovým řádkem, který vypadá jako datový: má kategorii
# i čísla, jen jsou to součty za celou tabulku. Bez téhle pojistky se
# všechno započítá dvakrát. Meze jsou věcné, ne odhadnuté: víc obědů
# než dní v měsíci nejde odebrat a oběd nestojí tisíce.
MAX_OBEDU_ZA_MESIC = 31
MAX_SAZBA_KC = 1000


def _jako_cislo(hodnota):
    """Vrátí číslo, nebo None. Excel od jídelny ukládá počet obědů jako
    text, takže se nedá spolehnout na typ buňky."""
    if isinstance(hodnota, bool):
        return None
    if isinstance(hodnota, (int, float)):
        return float(hodnota)
    if isinstance(hodnota, str):
        t = hodnota.strip().replace("\xa0", "").replace(" ", "").replace(",", ".")
        try:
            return float(t)
        except ValueError:
            return None
    return None


def odber_z_bunek(bunky):
    """Poskládá jeden odběr z buněk řádku, ať jsou kdekoli.

    Hledá kategorii strávníka jako kotvu; co je před ní, je jméno,
    co za ní, jsou čísla. Počet je první z nich, sazba ta, která se
    opakuje u všech (52 Kč), celkem je součin. Když celkem chybí,
    dopočítá se, místo aby se vrátila nula.
    """
    hodnoty = [b for b in bunky if b not in (None, "")]
    kotva = next(
        (i for i, b in enumerate(hodnoty)
         if isinstance(b, str) and KATEGORIE.match(b.strip())),
        None,
    )
    if kotva is None:
        return None

    jmeno = " ".join(
        str(b).strip() for b in hodnoty[:kotva]
        if isinstance(b, str) and _jako_cislo(b) is None
    )
    if not jmeno or jmeno.lower().startswith("jméno"):
        return None

    cisla = [c for c in (_jako_cislo(b) for b in hodnoty[kotva + 1:]) if c is not None]
    if not cisla:
        return None

    pocet = int(cisla[0])
    # Sazba je ta hodnota, pro kterou počet krát sazba taky leží v řádku.
    # Spolehlivější než brát první kladné číslo, protože pořadí sloupců
    # se v jednom řádku ze 119 liší.
    sazba = next(
        (c for c in cisla[1:] if c > 0 and round(pocet * c, 2) in cisla),
        next((c for c in cisla[1:] if c > 0), 0.0),
    )
    if pocet > MAX_OBEDU_ZA_MESIC or sazba > MAX_SAZBA_KC:
        return None      # součtový řádek, ne strávník

    ocekavane = round(pocet * sazba, 2)
    if ocekavane and ocekavane in cisla:
        celkem = ocekavane
    else:
        po_sazbe = [c for c in cisla[cisla.index(sazba) + 1:] if c] if sazba in cisla else []
        celkem = po_sazbe[-1] if po_sazbe else ocekavane
    return Odber(jmeno, hodnoty[kotva].strip(), pocet, sazba, celkem)


def _nacti_xls(cesta):
    import xlrd

    wb = xlrd.open_workbook(str(cesta))
    sh = wb.sheet_by_index(0)
    odbery, obdobi = [], None
    for r in range(sh.nrows):
        bunky = [sh.cell_value(r, c) for c in range(sh.ncols)]
        if obdobi is None:
            for b in bunky:
                if isinstance(b, str) and "obdob" in b.lower():
                    m = OBDOBI.search(b)
                    if m:
                        obdobi = m.group("obdobi").strip()
        o = odber_z_bunek(bunky)
        if o:
            odbery.append(o)
    return odbery, obdobi


class VykazNecitelny(Exception):
    """Výkaz se přečíst dá, ale výsledku se nedá věřit."""


class PdfNedostupne(Exception):
    """PDF se na tomhle stroji přečíst nedá."""


def cizi_sazby(odbery, ocekavana: float) -> dict:
    """Sazby z výkazu, které nesedí na tu, se kterou běh počítá.

    Vrací mapu sazba -> počet řádků. Prázdná mapa znamená, že je
    všechno v pořádku.

    Běh počítá `Kč = odebráno ks × sazba` z uloženého stavu školního
    roku, kdežto jídelna fakturuje podle své. Když se rozejdou, jsou
    kartičky špatně u všech žáků a kontrolní součty to nechytí, protože
    porovnávají počty obědů, ne peníze. Nový školní rok je přesně ten
    okamžik, kdy jídelna cenu mění.
    """
    nesedi = {}
    for o in odbery:
        # Řádek bez odebraného oběda nemusí nést smysluplnou sazbu.
        if o.pocet <= 0:
            continue
        if abs(o.sazba - ocekavana) >= 0.01:
            nesedi[o.sazba] = nesedi.get(o.sazba, 0) + 1
    return nesedi


def text_z_pdf(cesta) -> str:
    try:
        hotovo = subprocess.run(
            ["pdftotext", "-layout", str(cesta), "-"],
            capture_output=True, text=True, check=True,
        )
    except FileNotFoundError:
        # Na Windows poppler není a nebude. Jídelna umí poslat .xls,
        # což je stejně lepší vstup: čísla jsou čísla, ne text z layoutu.
        raise PdfNedostupne(
            f"Výkaz {Path(cesta).name} je PDF a to na tomhle počítači přečíst "
            f"neumím.\nPoproš jídelnu (Šárka Petržilková, klamovka@sspv.cz) "
            f"o stejný výkaz ve formátu .xls."
        ) from None
    return hotovo.stdout


# Písmena, která pdftotext nedokáže z fontu přeložit, nahrazuje
# řídicím znakem. Změřeno na reálných výkazech: takhle poškozených
# je 34 až 38 % jmen v každém měsíci, zatímco `.xls` téhož měsíce je
# čistý. V provozu by takové jméno nesedlo na registr, žák by se
# nenaúčtoval a skončil v nesedici-jmena, aniž by to cokoli řeklo.
RIDICI_ZNAKY = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
# Nad tenhle podíl poškozených jmen se výsledku nedá věřit vůbec.
MEZ_POSKOZENYCH = 0.05


def _zkontroluj_kvalitu(odbery, text: str) -> None:
    """Odmítne výkaz, jehož jména nejsou k použití."""
    if not odbery:
        if "stravovac" in text.lower() and "arch" in text.lower():
            raise VykazNecitelny(
                "Tohle jsou staré Stravovací archy (do ledna 2026), které "
                "program vědomě nepodporuje.\nPoproš jídelnu o dnešní "
                "Podklady k fakturaci, nejlépe jako .xls."
            )
        raise VykazNecitelny(
            "Ve výkazu jsem nenašel ani jeden řádek se strávníkem.\n"
            "Buď to není výkaz od jídelny, nebo má jinou strukturu. "
            "Poproš jídelnu o .xls."
        )
    poskozenych = sum(1 for o in odbery if RIDICI_ZNAKY.search(o.jmeno))
    if poskozenych / len(odbery) > MEZ_POSKOZENYCH:
        raise VykazNecitelny(
            f"V PDF je poškozených {poskozenych} jmen ze {len(odbery)}: "
            f"chybí v nich písmena, protože se z fontu nedají přečíst.\n"
            f"Takoví žáci by se nenaúčtovali a nikdo by si toho nevšiml.\n\n"
            f"Poproš jídelnu (Šárka Petržilková, klamovka@sspv.cz) o stejný "
            f"výkaz ve formátu .xls, ten je v pořádku."
        )


def nacti(cesta) -> tuple[list[Odber], str | None]:
    """Vrátí odběry a období, za které výkaz je. Pozná PDF i XLS."""
    if str(cesta).lower().endswith((".xls", ".xlsx")):
        return _nacti_xls(cesta)
    text = text_z_pdf(cesta)
    odbery, obdobi = [], None

    for radek in text.splitlines():
        if obdobi is None and "obdob" in radek.lower():
            m = OBDOBI.search(radek)
            if m:
                obdobi = m.group("obdobi").strip()

        m = RADEK.match(radek.rstrip())
        if not m:
            continue
        jmeno = m.group("jmeno").strip()
        # Hlavičkový řádek vypadá jako datový, zahodíme ho.
        if jmeno.lower().startswith("jméno"):
            continue

        sazba = _cislo(m.group("sazba"))
        pocet = int(m.group("pocet"))
        # 'Celkem' je ta částka na řádku, která odpovídá počet krát sazba.
        ocekavane = round(pocet * sazba, 2)
        castky = [_cislo(c) for c in CASTKA.findall(radek)]
        celkem = ocekavane if ocekavane in castky else (castky[-1] if castky else 0.0)

        odbery.append(Odber(jmeno, m.group("kategorie"), pocet, sazba, celkem))

    _zkontroluj_kvalitu(odbery, text)
    return odbery, obdobi
