"""Export fronty do Excelu a načtení vyplněné zpátky.

Fína dostane jeden sešit se třemi listy. U každé položky vybere žáka
z rozbalovátka, ne aby ho psala ručně, protože překlep by rozhodnutí
uložil na neexistující jméno.

Sloupec, do kterého se vyplňuje, je vždycky žlutý a jmenuje se
'KDO TO JE'. Všechno ostatní je jen podklad k rozhodnutí.
"""
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from fronta import Fronta

ZLUTA = PatternFill("solid", fgColor="FFF2CC")
SEDA = PatternFill("solid", fgColor="D9D9D9")
LISTY = [
    ("K dořešení", "k_doreseni",
     "Platby za obědy, které systém neumí přiřadit. Vyber žáka z rozbalovátka."),
    ("Sporné", "sporne",
     "Signály si odporují, třeba variabilní symbol sedí, ale zpráva mluví o kurzu."),
    ("Vyloučené", "vyloucene",
     "Nejsou to obědy. Nech prázdné, když to sedí. Když to oběd JE, vyber žáka a vrátí se zpátky."),
    ("Žák tu už není", "mimo_evidenci",
     "Platba za obědy pro někoho, kdo na škole není, typicky nezrušený trvalý příkaz. "
     "Peníze se nejspíš budou vracet. Když je to náš žák jen pod jiným zápisem jména, vyber ho."),
]
SLOUPCE = ["datum", "částka", "plátce", "zpráva pro příjemce", "VS",
           "účet", "důvod", "návrh 1", "návrh 2", "návrh 3", "KDO TO JE",
           "poznámka"]


def _datum(platba):
    d = getattr(platba, "datum", None)
    return d.strftime("%d.%m.%Y") if hasattr(d, "strftime") else ""


def uloz(fronta: Fronta, cesta, zaci: list) -> None:
    wb = Workbook()
    wb.remove(wb.active)
    # Seznam žáků pro rozbalovátko musí být v sešitě, jinak Excel
    # dlouhý seznam v definici validace odmítne.
    pomocny = wb.create_sheet("_žáci")
    for i, z in enumerate(sorted(zaci), start=1):
        pomocny.cell(row=i, column=1, value=z)
    pomocny.sheet_state = "hidden"
    rozsah = f"'_žáci'!$A$1:$A${max(len(zaci), 1)}"

    for nazev, atribut, popis in LISTY:
        polozky = getattr(fronta, atribut)
        sh = wb.create_sheet(nazev)
        sh.cell(row=1, column=1, value=popis).font = Font(italic=True, size=10)
        for j, hlavicka in enumerate(SLOUPCE, start=1):
            b = sh.cell(row=2, column=j, value=hlavicka)
            b.font = Font(bold=True)
            b.fill = ZLUTA if hlavicka == "KDO TO JE" else SEDA

        for i, p in enumerate(polozky, start=3):
            n = [x[0] for x in p.navrhy[:3]] + ["", "", ""]
            sh.cell(row=i, column=1, value=_datum(p.platba))
            sh.cell(row=i, column=2, value=getattr(p.platba, "castka", 0))
            sh.cell(row=i, column=3, value=getattr(p.platba, "jmeno_platce", ""))
            sh.cell(row=i, column=4, value=getattr(p.platba, "zprava", ""))
            sh.cell(row=i, column=5, value=getattr(p.platba, "vs", ""))
            sh.cell(row=i, column=6, value=p.ucet)
            sh.cell(row=i, column=7, value=p.duvod)
            for k in range(3):
                sh.cell(row=i, column=8 + k, value=n[k])
            sh.cell(row=i, column=11, value=p.rozhodnuti).fill = ZLUTA
            sh.cell(row=i, column=12, value=p.poznamka).fill = ZLUTA

        if polozky:
            # Rozbalovátko je nápověda, ne mříž. Žák, který v exportu
            # z Bakalářů chybí (nový, přestup, opožděný zápis), musí jít
            # zapsat ručně, jinak nemá Fína co dělat a platba visí.
            dv = DataValidation(type="list", formula1=rozsah, allow_blank=True,
                                showErrorMessage=False)
            dv.promptTitle = "Kdo to je"
            dv.prompt = ("Vyber ze seznamu. Když žák v seznamu není, napiš "
                         "jméno ručně a do poznámky napiš proč.")
            dv.showInputMessage = True
            sh.add_data_validation(dv)
            dv.add(f"K3:K{len(polozky) + 2}")

        for j, sirka in enumerate([11, 10, 26, 34, 10, 18, 26, 22, 22, 22, 26, 30], start=1):
            sh.column_dimensions[get_column_letter(j)].width = sirka
        sh.freeze_panes = "A3"
        sh.cell(row=1, column=1).alignment = Alignment(vertical="center")

    wb.save(cesta)


def nacti(cesta, fronta: Fronta) -> int:
    """Načte vyplněný sešit zpátky do fronty. Vrací počet rozhodnutí.

    Páruje se podle čísla účtu, ne podle pořadí řádků, aby to přežilo
    i to, že si Fína řádky seřadí nebo smaže.
    """
    wb = load_workbook(cesta, data_only=True)
    nalezeno = 0
    for nazev, atribut, _ in LISTY:
        if nazev not in wb.sheetnames:
            continue
        podle_uctu = {}
        for radek in wb[nazev].iter_rows(min_row=3, values_only=True):
            if not radek or len(radek) < 11:
                continue
            ucet, rozhodnuti = radek[5], radek[10]
            poznamka = radek[11] if len(radek) > 11 else None
            if ucet and rozhodnuti:
                podle_uctu[str(ucet).strip()] = (str(rozhodnuti).strip(),
                                                 str(poznamka or "").strip())
        for p in getattr(fronta, atribut):
            if p.ucet in podle_uctu:
                p.rozhodnuti, p.poznamka = podle_uctu[p.ucet]
                nalezeno += 1
    wb.close()
    return nalezeno


def nacti_rozhodnuti(cesta) -> list:
    """Přečte vyplněný sešit bez toho, aby k němu existovala Fronta.

    Po měsíčním běhu už objekt fronty nikde není, zůstal jen sešit.
    Dořešení proto čte rovnou z něj: v listu je všechno potřebné,
    tedy účet, částka a co k ní Fína napsala.

    Vrací seznam slovníků, ať se s tím dá pracovat bez znalosti
    pořadí sloupců.
    """
    wb = load_workbook(cesta, data_only=True)
    polozky = []
    for nazev, atribut, _ in LISTY:
        if nazev not in wb.sheetnames:
            continue
        for radek in wb[nazev].iter_rows(min_row=3, values_only=True):
            if not radek or len(radek) < 11 or not radek[5]:
                continue
            polozky.append({
                "list": nazev,
                "atribut": atribut,
                "ucet": str(radek[5]).strip(),
                "castka": float(radek[1] or 0),
                "datum": str(radek[0] or "").strip(),
                "duvod": str(radek[6] or "").strip(),
                "rozhodnuti": str(radek[10] or "").strip(),
                "poznamka": str(radek[11] or "").strip() if len(radek) > 11 else "",
            })
    wb.close()
    return polozky
