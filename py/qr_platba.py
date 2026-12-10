"""QR platba podle českého standardu SPAYD.

Rodič naskenuje kód v bankovní aplikaci a má předvyplněný účet,
částku, variabilní i specifický symbol. Tím se řeší dvě věci najednou:
rodič nemusí nic opisovat a **platba dorazí správně označená**.

To druhé je důležitější, než vypadá. Specifický symbol 402015 je
v pořadí jistoty úplně nahoře, takže platbu z QR kódu kaskáda pozná
na první pokus a nikdy neskončí ve frontě. Dnešní upomínka přitom
rodiči neříká ani variabilní symbol, takže si část nespárovaných
plateb děláme sami.

IBAN se počítá podle ISO 13616 a hned se ověřuje zpětně, protože
chyba tady pošle peníze někam jinam.
"""
import re
import unicodedata

SS_OBEDY = "402015"
DELKA_CZ_IBAN = 24

# Znaky, které SPAYD ve zprávě připouští. Zbytek se zahazuje, hlavně
# hvězdička, která je oddělovačem polí a rozbila by celý řetězec.
POVOLENE_VE_ZPRAVE = re.compile(r"[^A-Z0-9 .,:/-]")


def _kontrolni_cislice(bban: str) -> str:
    """Dvě číslice podle ISO 7064 mod 97-10."""
    # 'CZ00' na konec, písmena na čísla (C=12, Z=35), pak mod 97.
    zaklad = bban + "123500"
    return f"{98 - int(zaklad) % 97:02d}"


def iban_z_uctu(ucet: str) -> str:
    """Převede české číslo účtu ('19-2000145399/0800') na IBAN."""
    text = re.sub(r"\s+", "", str(ucet or ""))
    shoda = re.fullmatch(r"(?:(\d{1,6})-)?(\d{1,10})/(\d{4})", text)
    if not shoda:
        raise ValueError(
            f"Nerozumím číslu účtu {ucet!r}. Čekám tvar 12345-678901234/0800.")
    predcisli, cislo, banka = shoda.groups()
    bban = f"{banka}{int(predcisli or 0):06d}{int(cislo):010d}"
    iban = f"CZ{_kontrolni_cislice(bban)}{bban}"

    # Zpětná kontrola. Platný IBAN dává mod 97 zbytek 1.
    presunuto = iban[4:] + iban[:4]
    prevedeno = "".join(str(ord(z) - 55) if z.isalpha() else z
                        for z in presunuto)
    if len(iban) != DELKA_CZ_IBAN or int(prevedeno) % 97 != 1:
        raise ValueError(f"Spočítaný IBAN {iban} neprošel vlastní kontrolou.")
    return iban


def _ocisti_zpravu(text: str) -> str:
    bez_hacku = "".join(
        z for z in unicodedata.normalize("NFKD", str(text or ""))
        if not unicodedata.combining(z)
    )
    return POVOLENE_VE_ZPRAVE.sub("", bez_hacku.upper()).strip()[:60]


def spayd(ucet: str, castka: float | None, vs: str = "", zprava: str = "",
          ss: str = SS_OBEDY) -> str:
    """Řetězec, který se vykreslí do QR kódu.

    Specifický symbol se doplňuje vždy, i když variabilní chybí:
    aspoň se pozná, že jde o obědy. Payments sem posílá SS své akce;
    akce, která SS ještě nemá, ho vynechá (`ss=""`), protože cizí SS
    by platbu poslal do špatného střediska.
    """
    if castka is not None and castka <= 0:
        raise ValueError(f"Částka musí být kladná, dostal jsem {castka}.")
    # Bez částky (None) ji rodič doplní sám, banky to u QR platby umí.
    # Tak to chodí v mailu rodičům o platebních údajích.
    pole = ["SPD", "1.0", f"ACC:{iban_z_uctu(ucet)}"]
    if castka is not None:
        pole.append(f"AM:{castka:.2f}")
    pole.append("CC:CZK")
    if str(vs or "").strip():
        pole.append(f"X-VS:{str(vs).strip()}")
    if str(ss or "").strip():
        pole.append(f"X-SS:{str(ss).strip()}")
    cista = _ocisti_zpravu(zprava)
    if cista:
        pole.append(f"MSG:{cista}")
    return "*".join(pole)


def do_png(retezec: str, cesta, velikost: int = 8) -> None:
    """Vykreslí QR kód do souboru."""
    import segno

    segno.make(retezec, error="m").save(str(cesta), scale=velikost, border=2)
