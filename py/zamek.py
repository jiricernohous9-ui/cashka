"""Zámek běhu, ať nad jednou složkou neběží dva přepočty naráz.

Na Windows a Macu drží zámek systém nad otevřeným souborem
(`msvcrt`, `fcntl`), stejně jako dřív. Systém ho uvolní i po pádu
procesu, takže nic neexpiruje ani se nemaže.

V prohlížeči (Pyodide) systémový zámek není a ani by nepomohl: data
leží na OneDrivu a druhý běh může jet v jiném prohlížeči. Tam zámek
drží stránka (`vystupy/web.zamek` založený přes Graph tak, že druhé
založení selže) a Pythonu ho předá přes `nastav(VnejsiZamek(...))`.

Když systémový zámek chybí a náhradu nikdo nenastavil, běh se
nespustí. Program nikdy neběží odemčený potichu.
"""
import os
from contextlib import contextmanager
from pathlib import Path

from prostredi import Chyba

SOUBOR = "payments.zamek"


class Zamceno(Chyba):
    """Běh už jede (hlídač, jiné okno nebo jiný prohlížeč)."""


class ZamekNedostupny(Chyba):
    """Na tomhle prostředí není čím zamknout a náhrada není nastavená."""


def _systemovy_modul():
    """`msvcrt` nebo `fcntl`, None když tu žádný není (prohlížeč)."""
    try:
        if os.name == "nt":
            import msvcrt
            return msvcrt
        import fcntl
        return fcntl
    except ImportError:
        return None


def systemovy_k_dispozici() -> bool:
    return _systemovy_modul() is not None


class SystemovyZamek:
    """Zámek systému nad otevřeným souborem: druhý běh hned skončí."""

    def __init__(self, soubor: str = SOUBOR):
        self.soubor = soubor

    @contextmanager
    def __call__(self, slozka: Path):
        modul = _systemovy_modul()
        if modul is None:
            raise ZamekNedostupny("Na tomhle počítači nejde zamknout běh, nespouštím.")
        slozka = Path(slozka)
        slozka.mkdir(parents=True, exist_ok=True)
        f = open(slozka / self.soubor, "a+b")
        try:
            try:
                if os.name == "nt":
                    f.seek(0)
                    modul.locking(f.fileno(), modul.LK_NBLCK, 1)
                else:
                    modul.flock(f.fileno(), modul.LOCK_EX | modul.LOCK_NB)
            except OSError:
                raise Zamceno("Payments už běží (hlídač nebo jiné okno). Počkej, "
                              "až doběhne, a spusť znovu.") from None
            try:
                yield
            finally:
                try:
                    if os.name == "nt":
                        f.seek(0)
                        modul.locking(f.fileno(), modul.LK_UNLCK, 1)
                    else:
                        modul.flock(f.fileno(), modul.LOCK_UN)
                except OSError:
                    pass
        finally:
            f.close()


class VnejsiZamek:
    """Zámek drží někdo mimo Python (stránka přes Graph).

    `drzi` je funkce bez argumentů, která řekne, jestli zámek opravdu
    drží. Když ne, běh se nespustí: stránka mohla zámek ztratit (vypršel,
    někdo ho smazal), a pak by mohly jet dva běhy naráz.
    """

    def __init__(self, popis: str, drzi=lambda: True):
        self.popis = popis
        self.drzi = drzi

    @contextmanager
    def __call__(self, slozka: Path):
        if not self.drzi():
            raise Zamceno(f"Zámek běhu ({self.popis}) teď nedržím, nespouštím. "
                          f"Obnov stránku a zkus to znovu.")
        yield


_nahrada = None


def nastav(zamek) -> None:
    """Náhrada systémového zámku pro celý proces (None vrátí systémový)."""
    global _nahrada
    _nahrada = zamek


def zamek_behu(slozka: Path):
    """Zámek běhu nad složkou: nastavená náhrada, jinak systémový.

    Bez systémového zámku a bez náhrady vyhodí `ZamekNedostupny` dřív,
    než se cokoli spočítá.
    """
    if _nahrada is not None:
        return _nahrada(slozka)
    if not systemovy_k_dispozici():
        raise ZamekNedostupny(
            "Tady (nejspíš v prohlížeči) není systémový zámek běhu a stránka "
            "žádný jiný nepředala. Nic jsem nespustil.")
    return SystemovyZamek()(slozka)
