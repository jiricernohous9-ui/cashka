"""Parser bankovního výpisu z České spořitelny (.xlsx).

Výpis je za celý školní podnikatelský účet, ne jen za obědy, takže
prvním krokem je vždycky odfiltrovat, které transakce se obědů týkají.

Sloupce se mapují **podle názvů hlaviček, ne podle pořadí**. Export je
konfigurovatelný a bude se měnit: srpen 2026 měl 11 sloupců bez
specifického symbolu, od září se SS přidává. Parser proto nesmí
předpokládat pevné pořadí ani počet sloupců.
"""
import re
import warnings
from dataclasses import dataclass
from datetime import date, timedelta

from openpyxl import load_workbook

# Výpis z ČS nemá v sešitu výchozí styl a openpyxl to hlásí varováním.
# Na čtení to nemá vliv a obsluhu by to jen strašilo.
warnings.filterwarnings("ignore", message="Workbook contains no default style")

# Kanonický název -> názvy hlaviček, pod kterými se může objevit.
ALIASY = {
    "datum": ["datum zaúčtování", "datum splatnosti", "datum"],
    "jmeno_platce": ["název protiúčtu", "název protiuctu", "protistrana", "název partnera"],
    "protiucet": ["protiúčet", "číslo protiúčtu", "účet protistrany"],
    "kod_banky": ["bankovní kód protiúčtu", "kód banky protiúčtu", "kód banky"],
    "iban": ["iban"],
    "castka": ["částka", "castka", "objem"],
    # Novější export z ČS rozděluje částku na dva sloupce místo jednoho.
    "castka_prichozi": ["příchozí částka", "prichozi castka"],
    "castka_odchozi": ["odchozí částka", "odchozi castka"],
    "mena": ["měna", "mena"],
    "vs": ["variabilní symbol", "var. symbol", "vs"],
    "ss": ["specifický symbol", "spec. symbol", "ss"],
    "ks": ["konstantní symbol", "konst. symbol", "ks"],
    "zprava": ["zpráva pro příjemce", "poznámka", "popis", "zpráva"],
}
EXCEL_EPOCHA = date(1899, 12, 30)


def _klic(hodnota) -> str:
    return str(hodnota or "").strip().lower()


def _datum(hodnota):
    if hodnota is None or hodnota == "":
        return None
    if isinstance(hodnota, date):
        return hodnota
    try:
        return EXCEL_EPOCHA + timedelta(days=float(hodnota))
    except (TypeError, ValueError):
        return None


def _symbol(hodnota) -> str:
    """Symboly jsou identifikátory, ne čísla. Excel je ale vrací jako
    float, takže 402015.0 je potřeba srovnat zpátky na '402015'."""
    if hodnota is None:
        return ""
    if isinstance(hodnota, float) and hodnota.is_integer():
        return str(int(hodnota))
    return str(hodnota).strip()


@dataclass(frozen=True)
class Platba:
    radek: int
    datum: date | None
    jmeno_platce: str
    protiucet: str
    castka: float
    vs: str
    ss: str
    ks: str
    zprava: str

    @property
    def je_prichozi(self) -> bool:
        return self.castka > 0

    @property
    def ucet_klic(self) -> str:
        """Identita účtu pro naučenou mapu. Prázdný, když účet chybí."""
        return self.protiucet.strip() or ""


def _castka(radek, bunka):
    """Sjednotí obě varianty exportu na jedno znaménkové číslo.

    Starší výpisy mají jeden sloupec `Částka` (odchozí jsou záporné),
    novější dva: `Příchozí částka` a `Odchozí částka`.
    """
    def cislo(kanonicky):
        try:
            hodnota = bunka(radek, kanonicky)
            return float(hodnota) if hodnota not in (None, "") else None
        except (TypeError, ValueError):
            return None

    jedna = cislo("castka")
    if jedna is not None:
        return jedna
    prichozi, odchozi = cislo("castka_prichozi"), cislo("castka_odchozi")
    if prichozi:
        return abs(prichozi)
    if odchozi:
        return -abs(odchozi)
    return None


def _najdi_hlavicku(list_):
    """Hlavička nemusí být na prvním řádku, výpis má nad ní název účtu."""
    nejlepsi, nejlepsi_shoda = None, 0
    for radek in list_.iter_rows(min_row=1, max_row=15):
        mapa, shoda = {}, 0
        for bunka in radek:
            k = _klic(bunka.value)
            for kanonicky, varianty in ALIASY.items():
                if k in varianty and kanonicky not in mapa:
                    mapa[kanonicky] = bunka.column - 1
                    shoda += 1
        if shoda > nejlepsi_shoda:
            nejlepsi, nejlepsi_shoda = (radek[0].row, mapa), shoda
    if not nejlepsi or nejlepsi_shoda < 3:
        raise ValueError("Hlavičku výpisu se nepodařilo najít")
    return nejlepsi


def nacti(cesta) -> tuple[list[Platba], set[str]]:
    """Vrátí platby a množinu kanonických sloupců, které výpis nesl.

    Ta množina je důležitá: říká, jestli export obsahuje specifický
    symbol, nebo ne.
    """
    wb = load_workbook(cesta, read_only=True, data_only=True)
    list_ = wb[wb.sheetnames[0]]
    radek_hlavicky, mapa = _najdi_hlavicku(list_)

    def bunka(radek, kanonicky):
        i = mapa.get(kanonicky)
        return radek[i] if i is not None and i < len(radek) else None

    platby = []
    for cislo, radek in enumerate(
        list_.iter_rows(min_row=radek_hlavicky + 1, values_only=True),
        start=radek_hlavicky + 1,
    ):
        if not radek or all(b is None or b == "" for b in radek):
            continue
        castka = _castka(radek, bunka)
        if castka is None or castka == 0:
            continue
        platby.append(Platba(
            radek=cislo,
            datum=_datum(bunka(radek, "datum")),
            jmeno_platce=str(bunka(radek, "jmeno_platce") or "").strip(),
            protiucet=_symbol(bunka(radek, "protiucet")),
            castka=castka,
            vs=_symbol(bunka(radek, "vs")),
            ss=_symbol(bunka(radek, "ss")),
            ks=_symbol(bunka(radek, "ks")),
            zprava=str(bunka(radek, "zprava") or "").strip(),
        ))
    wb.close()
    return platby, set(mapa)


@dataclass(frozen=True)
class HlavickaVypisu:
    """Co výpis z George říká o sobě: čí účet a za jaké období."""
    ucet: str
    od: date | None
    do: date | None


_UCET = re.compile(r"(?:\d{1,6}\s*-\s*)?\d{2,10}\s*/\s*\d{4}")
_OBDOBI = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})\s*-\s*(\d{1,2})\.(\d{1,2})\.(\d{4})")


def hlavicka(cesta) -> HlavickaVypisu:
    """Číslo účtu a období z řádků nad tabulkou, účet případně ze sloupce.

    Starší a ukázkové výpisy úvodní řádky nemají, pak jsou hodnoty
    prázdné a výpis se bere jako dřív.
    """
    wb = load_workbook(cesta, read_only=True, data_only=True)
    try:
        list_ = wb[wb.sheetnames[0]]
        radek_hlavicky, _ = _najdi_hlavicku(list_)
        ucet, od, do = "", None, None
        radky = list(list_.iter_rows(min_row=1, max_row=radek_hlavicky + 1, values_only=True))
        for radek in radky[:radek_hlavicky - 1]:
            text = str((radek[0] if radek else None) or "").strip()
            m_ucet = _UCET.search(text)
            if not ucet and m_ucet and not _OBDOBI.search(text):
                ucet = m_ucet.group(0)
            m = _OBDOBI.search(text)
            if m and od is None:
                d, mo, r, d2, mo2, r2 = (int(x) for x in m.groups())
                try:
                    od, do = date(r, mo, d), date(r2, mo2, d2)
                except ValueError:
                    od = do = None
        if not ucet and len(radky) > radek_hlavicky:
            nazvy = [_klic(b) for b in radky[radek_hlavicky - 1]]
            if "číslo účtu vlastníka" in nazvy:
                prvni = radky[radek_hlavicky]
                i = nazvy.index("číslo účtu vlastníka")
                if prvni and i < len(prvni) and prvni[i]:
                    ucet = str(prvni[i]).strip()
        return HlavickaVypisu(ucet, od, do)
    finally:
        wb.close()
