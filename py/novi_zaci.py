"""Žáci, kteří nastoupili po posledním exportu z Bakalářů.

Rozhodnuto 2. 11. 2026 (Jiří) po říjnovém běhu u Fíny: ve výkazu jídelny
byla žákyně, která nastoupila po zářijovém exportu. Jiří ji přidal ručně
řádkem do exportu ve `vstupy/registr`. To je křehké: další export řádek
přepíše, formát sloupců hádá obsluha a celý měsíc se musel zopakovat.

Obsluha proto zapíše nového žáka do `vstupy/novi-zaci.xlsx` se stejnými
sloupci jako export (jméno, třída, evidenční číslo, zástupci a e-maily).
Registr ho při každém načtení přičte k exportu, export se nemění.

Až žák přijde v dalším exportu, platí export:
- stejné jméno ve stejné třídě: řádek ze sešitu se nepoužije a program
  řekne, že jde smazat,
- podobné jméno ve stejné třídě (jedno jméno je částí druhého, třeba
  druhé křestní jméno navíc), stejné jméno v jiné třídě, evidenční
  číslo, které v exportu patří žákovi jiného jména, chybějící třída:
  řádek se nepoužije a jde k rozhodnutí člověka. Program netipuje,
  jestli je to tentýž žák.

Shoda jen v jednom slově podobnost není: ve třídě bývá víc dětí
stejného křestního jména a sourozenci mají stejné příjmení.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from normalizace import normalizuj, tokeny
from prostredi import Chyba

SOUBOR = "novi-zaci.xlsx"
LIST = "Noví žáci"
SLOUPCE = ["Jméno žáka (Příjmení Jméno)", "Třída", "Evidenční číslo",
           "Zástupce 1", "E-mail 1", "Zástupce 2", "E-mail 2", "Poznámka"]
SIRKY = [32, 8, 16, 28, 30, 28, 30, 30]


@dataclass
class Slouceni:
    """Co se stalo s řádky ze sešitu nových žáků."""
    pridani: list = field(default_factory=list)       # jména přičtená k exportu
    v_exportu: list = field(default_factory=list)     # texty: řádek jde smazat
    nejisti: list = field(default_factory=list)       # texty: rozhodne člověk
    # Žák je v exportu, ale bez evidenčního čísla, a sešit ho nese.
    # (jméno, třída, VS) přesně jak je v exportu; registr VS doplní.
    doplneno_vs: list = field(default_factory=list)

    @property
    def neco(self) -> bool:
        return bool(self.pridani or self.v_exportu or self.nejisti or self.doplneno_vs)


def nacti(cesta) -> list:
    """Řádky ze sešitu ve stejném pořadí sloupců jako export (A až G).

    Když sešit chybí, založí se prázdný vzor s návodem v hlavičce.
    Hlavička je ve druhém řádku, žáci od třetího.
    """
    from openpyxl import load_workbook

    cesta = Path(cesta)
    if not cesta.exists():
        vytvor_vzor(cesta)
        return []
    try:
        wb = load_workbook(cesta, read_only=True, data_only=True)
    except PermissionError:
        raise Chyba(f"Sešit {cesta.name} je otevřený jinde, zavři ho a spusť znovu.") from None
    list_ = wb[LIST] if LIST in wb.sheetnames else wb[wb.sheetnames[0]]
    radky = list(list_.iter_rows(min_row=3, values_only=True))
    wb.close()
    return [tuple(r[:7]) for r in radky if r and r[0] not in (None, "")]


def vytvor_vzor(cesta) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    cesta = Path(cesta)
    cesta.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    sh = wb.active
    sh.title = LIST
    sh.cell(row=1, column=1, value=(
        "Žáci, kteří nastoupili po posledním exportu z Bakalářů. Jeden řádek = "
        "jeden žák, jméno napište stejně jako v Bakalářích (příjmení, pak jméno), "
        "třídu jako v exportu (např. 2.A). Program je přičte k exportu. Až žák "
        "přijde v novém exportu, program to řekne a řádek smažte.")).font = Font(
            italic=True, size=10)
    for j, h in enumerate(SLOUPCE, start=1):
        c = sh.cell(row=2, column=j, value=h)
        c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="D9D9D9")
    for j, s in enumerate(SIRKY, start=1):
        sh.column_dimensions[get_column_letter(j)].width = s
    sh.freeze_panes = "A3"
    wb.save(cesta)


def _txt(v) -> str:
    return str(v).strip() if v not in (None, "") else ""


def _trida(text) -> str:
    return "".join(str(text or "").split()).upper()


def _vs(text) -> str:
    return _txt(text).lstrip("0")


def rozdel(radky, zaci_exportu) -> tuple:
    """Které řádky ze sešitu přičíst k exportu. Vrací (řádky, Slouceni).

    `zaci_exportu` jsou žáci z exportu (objekty s jmeno, trida, vs).
    """
    sl = Slouceni()
    podle_vs = {_vs(z.vs): z for z in zaci_exportu if _vs(z.vs)}
    pouzit, videna = [], set()
    for r in radky:
        jmeno = _txt(r[0] if len(r) > 0 else "")
        trida = _txt(r[1] if len(r) > 1 else "")
        vs = _vs(r[2] if len(r) > 2 else "")
        if not jmeno:
            continue
        if not trida:
            sl.nejisti.append(f"{jmeno}: chybí třída, doplňte ji v {SOUBOR}")
            continue
        klic = (normalizuj(jmeno), _trida(trida))
        if klic in videna:
            sl.nejisti.append(f"{jmeno} ({trida}): v {SOUBOR} je dvakrát, "
                              f"nechte jeden řádek")
            continue
        videna.add(klic)

        stejne = [z for z in zaci_exportu if normalizuj(z.jmeno) == klic[0]]
        tentyz = next((z for z in stejne if _trida(z.trida) == klic[1]), None)
        if tentyz is not None and vs and not _vs(tentyz.vs):
            # Export žáka zná, jen bez evidenčního čísla (nový žák,
            # kterému ho škola ještě nepřidělila do Bakalářů). Číslo ze
            # sešitu se doplní, adresy zůstanou z exportu. Číslo jiného
            # žáka se nepoužije, to musí rozhodnout člověk.
            if vs in podle_vs:
                z = podle_vs[vs]
                sl.nejisti.append(
                    f"{jmeno} ({trida}): evidenční číslo má v exportu {z.jmeno} "
                    f"({z.trida}), nedoplněno. Opravte evidenční číslo")
            else:
                sl.doplneno_vs.append((tentyz.jmeno, tentyz.trida, _txt(r[2])))
                podle_vs[vs] = tentyz    # stejné číslo podruhé už ne
            continue
        if tentyz is not None:
            sl.v_exportu.append(f"{jmeno} ({trida})")
            continue
        if vs and vs in podle_vs:
            # Jméno nesedí (shoda jména je výš), takže je to buď tentýž
            # žák jinak zapsaný, nebo překlep či číslo sourozence. Obojí
            # musí rozhodnout člověk: v prvním případě je potřeba opravit
            # jméno ve stavu roku, jinak se evidence s registrem rozejde.
            z = podle_vs[vs]
            sl.nejisti.append(
                f"{jmeno} ({trida}): evidenční číslo má v exportu {z.jmeno} "
                f"({z.trida}), nepřidáno. Je-li to tentýž žák, ozvěte se Jiřímu "
                f"kvůli jménu ve stavu roku, jinak opravte evidenční číslo")
            continue
        if stejne:
            jinde = ", ".join(sorted({z.trida for z in stejne}))
            sl.nejisti.append(f"{jmeno} ({trida}): v exportu je stejné jméno ve "
                              f"třídě {jinde}, nepřidáno")
            continue
        slova = tokeny(jmeno)
        podobny = next((z for z in zaci_exportu
                        if _trida(z.trida) == klic[1] and tokeny(z.jmeno)
                        and (tokeny(z.jmeno) <= slova or slova <= tokeny(z.jmeno))),
                       None)
        if podobny:
            sl.nejisti.append(f"{jmeno} ({trida}): v exportu je ve stejné třídě "
                              f"{podobny.jmeno}, nepřidáno")
            continue
        pouzit.append(r)
        sl.pridani.append(jmeno)
    return pouzit, sl


def jen_tridy(sl, zaci_obedu):
    """Sloučení jen pro žáky obědů.

    Přičtený žák, jehož třídu obědy nevedou (překlep ve třídě, Stodůlky),
    by z registru obědů tiše vypadl. Přesune se proto k rozhodnutí.
    """
    if sl is None:
        return None
    jmena = {z.jmeno for z in zaci_obedu}
    venku = [j for j in sl.pridani if j not in jmena]
    return Slouceni(
        pridani=[j for j in sl.pridani if j in jmena],
        doplneno_vs=[d for d in sl.doplneno_vs if d[0] in jmena],
        v_exportu=list(sl.v_exportu),
        nejisti=list(sl.nejisti) + [
            f"{j}: třídu ze sešitu obědy nevedou, opravte ji podle exportu"
            for j in venku])


def vypis(sl, tisk=print) -> None:
    """Co se ze sešitu nových žáků použilo a co ne."""
    if sl is None or not sl.neco:
        return
    if sl.pridani:
        tisk(f"Ze sešitu {SOUBOR} přičteno k exportu: {len(sl.pridani)}")
    if sl.doplneno_vs:
        tisk(f"Ze sešitu {SOUBOR} doplněno evidenční číslo, které export nemá "
             f"(řádek smažte, až ho bude mít export z Bakalářů): {len(sl.doplneno_vs)}")
        for jmeno, trida, vs in sl.doplneno_vs:
            tisk(f"     {jmeno} ({trida}): {vs}")
    if sl.v_exportu:
        tisk(f"Už jsou v exportu z Bakalářů, řádek v {SOUBOR} smažte: "
             f"{len(sl.v_exportu)}")
        for t in sl.v_exportu:
            tisk(f"     {t}")
    if sl.nejisti:
        tisk(f"⚠ Řádky v {SOUBOR}, které program nepoužil (rozhodněte, "
             f"případně se ozvěte Jiřímu): {len(sl.nejisti)}")
        for t in sl.nejisti:
            tisk(f"     {t}")
