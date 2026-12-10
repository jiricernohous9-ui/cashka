"""Jednorázový informační mail všem rodičům: jak platit obědy.

Rozhodnuto 9. 10. 2026 (Jiří) po porovnání září: kolem osmdesáti plateb
za učebnice a zájezdy přišlo bez SS a program je připsal jako obědy.
Rodiče dostanou jednou mail ve skryté kopii, jak platbu za obědy označit
a že učebnice a akce se platí zvlášť. Text je **návrh ke schválení**
Fíně a Jiřímu.

Nic se neodesílá. Vzniknou koncepty .eml (adresy ve skryté kopii,
nejvýš DAVKA v jednom mailu, ať Outlook ani Exchange nenarazí na limit
příjemců) a ke každému seznam adres k vložení, kdyby Outlook skrytou
kopii z .eml nepřevzal.

Spuštění:
    .venv/bin/python src/hromadny_mail.py
"""
import re
import shutil
import sys
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import maily  # noqa: E402
import nedorucene as nedorucene_mod  # noqa: E402
import novi_zaci as novi_mod  # noqa: E402
import registr as registr_mod  # noqa: E402
from evidence import Evidence  # noqa: E402
from prostredi import Chyba, koren_dat, vyprazdni_slozku  # noqa: E402

SLOZKA = "hromadny-mail"
# Exchange Online pouští 500 příjemců na zprávu, na škole je jich přes
# 440. S rezervou na jiné nastavení serveru se posílá po dvou stech.
DAVKA = 200
ADRESA = nedorucene_mod.ADRESA

PREDMET = "Platby za obědy ve školní jídelně: jak je označit"

TELO = f"""Vážení rodiče,

prosíme Vás, abyste platby za obědy ve školní jídelně posílali vždy \
s těmito údaji:

Číslo účtu: {maily.UCET_SKOLY}
Specifický symbol: {maily.SS_OBEDY}
Variabilní symbol: evidenční číslo Vašeho dítěte
Zpráva pro příjemce: jméno a příjmení dítěte

Podle specifického symbolu poznáme, že jde o obědy, a podle variabilního \
symbolu, za které dítě platíte. Platbu pak připíšeme sami a nemusíme ji \
dohledávat. Evidenční číslo Vašeho dítěte Vám rádi sdělíme na adrese \
stravovani@gmvv.cz.

Platby za učebnice, kurzy a výjezdy prosím posílejte zvlášť, každou \
s vlastním specifickým symbolem podle pokynů k dané platbě. Platbu, \
ve které jsou obědy spojené s něčím jiným, nedokážeme správně rozdělit.

Pokud platíte za více dětí, pošlete prosím za každé dítě samostatnou \
platbu s jeho variabilním symbolem.

Děkujeme za spolupráci.

S pozdravem,"""


def adresy(zaci) -> tuple[list, list]:
    """(platné, vadné) adresy zákonných zástupců, každá jednou.

    V Bakalářích bývají v jednom poli dvě adresy oddělené čárkou nebo
    středníkem (v exportu z 9. 10. jednou), ty se rozdělí.
    """
    platne, vadne = {}, set()
    for z in zaci:
        for _, pole in z.zastupci:
            for mail in (m.strip() for m in re.split(r"[,;]", pole or "")):
                if not mail:
                    continue
                if ADRESA.fullmatch(mail):
                    platne.setdefault(mail.lower(), mail)
                else:
                    vadne.add(mail)
    return sorted(platne.values(), key=str.lower), sorted(vadne)


def koncept(skryta: list, podpis: str = "") -> EmailMessage:
    """Jeden koncept. Adresy jen ve skryté kopii, rodiče se navzájem nevidí."""
    telo = TELO + (f"\n{podpis.strip()}" if podpis.strip() else "")
    zprava = EmailMessage()
    zprava["Bcc"] = ", ".join(skryta)
    zprava["Subject"] = PREDMET
    # Bez X-Unsent Outlook otevře .eml jen ke čtení a nejde odeslat.
    zprava["X-Unsent"] = "1"
    zprava.set_content(telo)
    zprava.add_alternative(maily.telo_html(telo, podpis), subtype="html")
    return zprava


def vyrob(zaci, cil: Path, podpis: str = "", nedorucene=None) -> dict:
    """Zapíše koncepty a seznamy adres do `cil`. Vrací souhrn.

    Nedoručitelné adresy už v `zaci` nejsou (registr.nacti), `nedorucene`
    se jen dopíše do vadne-adresy.txt.
    """
    platne, vadne = adresy(zaci)
    try:
        vyprazdni_slozku(cil)
        cil.mkdir(parents=True)
    except OSError:
        raise Chyba(f"Složku {cil} nejde přepsat, nejspíš je některý koncept "
                    f"otevřený v Outlooku. Zavři ho a spusť znovu.") from None
    davky = [platne[i:i + DAVKA] for i in range(0, len(platne), DAVKA)]
    for i, davka in enumerate(davky, start=1):
        (cil / f"hromadny-mail-{i}.eml").write_bytes(bytes(koncept(davka, podpis)))
        (cil / f"adresy-{i}.txt").write_text("; ".join(davka), encoding="utf-8")
    nedorucene_mod.uloz(nedorucene, cil / "vadne-adresy.txt", vadne)
    (cil / "text.txt").write_text(f"{PREDMET}\n\n{TELO}\n{podpis.strip()}\n",
                                  encoding="utf-8")
    return {"adres": len(platne), "mailu": len(davky), "vadnych": len(vadne),
            "nedorucitelnych": len(nedorucene.k_oprave()) if nedorucene else 0}


def main() -> int:
    data = koren_dat()
    soubor = registr_mod.exporty(data / "vstupy" / "registr")
    # Mail je o obědech, takže jen rodiče tříd, které obědy vedou
    # (Klamovka). Export může být za celou školu, viz registr.jen_tridy.
    stav = data / "vystupy" / "stav-2026-27.json"
    if not stav.exists():
        raise Chyba(f"Chybí {stav}, bez evidence obědů nevím, kterých tříd se mail týká.")
    tridy = {z.trida for z in Evidence.z_json(stav.read_text(encoding="utf-8")).zaci.values()}
    reg = registr_mod.jen_tridy(registr_mod.nacti(
        soubor, nedorucene=data / "vstupy" / nedorucene_mod.SOUBOR,
        novi=data / "vstupy" / novi_mod.SOUBOR), tridy)
    cil = data / "vystupy" / SLOZKA
    souhrn = vyrob(reg.zaci, cil, maily.nacti_podpis(data), reg.nedorucene)
    print(f"Adres rodičů: {souhrn['adres']}, konceptů: {souhrn['mailu']} "
          f"(nejvýš {DAVKA} adres v jednom, všechny ve skryté kopii).")
    if souhrn["vadnych"]:
        print(f"⚠ Adresy, které nevypadají jako e-mail: {souhrn['vadnych']}. Nejsou "
              f"v žádném konceptu, seznam je ve vadne-adresy.txt, oprav je v Bakalářích.")
    nedorucene_mod.vypis(reg.nedorucene)
    if not souhrn["mailu"]:
        print("V exportu z Bakalářů není žádná platná adresa, koncept nevznikl.")
        return 1
    print("Nic se neodeslalo. Dvojklik na hromadny-mail-1.eml ho otevře v Outlooku.")
    print("Když v otevřeném mailu chybí adresy ve skryté kopii, vlož tam obsah "
          "adresy-1.txt (a stejně u dalších).")
    print(f"Výstupy: {cil}")
    return 0


if __name__ == "__main__":
    for proud in (sys.stdout, sys.stderr):
        try:
            proud.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    try:
        raise SystemExit(main())
    except Chyba as e:
        print(f"\nCHYBA: {e}")
        raise SystemExit(1)
