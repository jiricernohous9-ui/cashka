"""Hotový koncept mailu jako soubor .eml.

Bez tohohle dostane obsluha tabulku se čtyřiceti řádky a ke každému
musí ručně založit mail, zkopírovat předmět, zkopírovat tělo a najít
správnou přílohu. Kromě hodiny klikání je tam riziko, které nejde
uhlídat: **přiložit kartičku cizího dítěte znamená poslat cizí rodině
cizí finanční údaje.**

Soubor .eml se dvojklikem otevře v Outlooku jako rozepsaný mail
i s přílohou. Zbývá zkontrolovat a odeslat, žádné kopírování.

Odesílatel se schválně nevyplňuje: Outlook použije účet, pod kterým
je uživatel přihlášený. Až bude sdílená schránka, dá se předat.
"""
from email.message import EmailMessage
from pathlib import Path

# Content-ID obrázku s QR platbou. Stačí jedinečný v rámci jednoho mailu,
# HTML se na něj odkazuje jako cid:qr-platba@gmvv.cz.
QR_CID = "qr-platba@gmvv.cz"


def uloz_eml(koncept, priloha: Path, cesta: Path, odesilatel: str = "",
             html: str = "", qr_png: bytes | None = None) -> Path:
    """Zapíše jeden koncept i s přílohou. `html` je volitelná HTML podoba.

    `qr_png` je obrázek QR platby do těla mailu. Přibalí se k HTML jako
    multipart/related pod `QR_CID`, takže ho Outlook ukáže přímo v textu
    a nepočítá ho mezi přílohy. HTML na něj musí odkazovat (telo_html).
    """
    priloha = Path(priloha)
    if not priloha.exists():
        # Upomínka bez vyúčtování by rodiče jen zmátla a musel by si
        # o něj napsat. Radši spadnout hlasitě.
        raise FileNotFoundError(
            f"Chybí příloha {priloha}, mail bez vyúčtování posílat nechci.")

    zprava = EmailMessage()
    if odesilatel:
        zprava["From"] = odesilatel
    if koncept.komu:
        zprava["To"] = ", ".join(koncept.komu)
    zprava["Subject"] = koncept.predmet
    # Bez X-Unsent Outlook otevře .eml jen ke čtení a nejde odeslat.
    zprava["X-Unsent"] = "1"
    zprava.set_content(koncept.telo)
    if html:
        zprava.add_alternative(html, subtype="html")
        if qr_png:
            zprava.get_body(("html",)).add_related(
                qr_png, maintype="image", subtype="png", cid=f"<{QR_CID}>",
                disposition="inline", filename="qr-platba.png")
    zprava.add_attachment(priloha.read_bytes(), maintype="application",
                          subtype="pdf", filename=priloha.name)

    cesta = Path(cesta)
    cesta.parent.mkdir(parents=True, exist_ok=True)
    cesta.write_bytes(bytes(zprava))
    return cesta


def nazev_eml(priloha_pdf: str) -> str:
    """Ke kartičce 'novakova-eva-zari.pdf' patří 'novakova-eva-zari.eml'."""
    return Path(priloha_pdf).with_suffix(".eml").name
