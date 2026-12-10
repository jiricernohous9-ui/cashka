"""Odkud Payments bere bankovní výpisy.

Dnes se výpisy z České spořitelny stahují ručně jako .xlsx. Do budoucna
se mají brát přes API banky (denně nebo týdně, přístupy drží Šimon).
Zbytek programu proto nesahá na soubory sám, ale ptá se zdroje: cokoli,
co má metodu `platby()` a vrací seznam `Zaznam`, jde místo něj
podstrčit. Nový zdroj = nová třída tady, nic jinde se nemění.

Payments počítá vždy celý rok znovu ze všech výpisů, takže se tentýž
výpis může objevit dvakrát (ve složce výpisů i v archivu obědů) a výpisy
se můžou překrývat. Totožná platba ve dvou souborech se proto počítá
jednou. Dvě totožné platby v jednom souboru jsou ale dvě platby (rodič
omylem zaplatil dvakrát) a sloučit se nesmí.
"""
from __future__ import annotations

import hashlib
import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import vypis
from maily import UCET_SKOLY
from openpyxl.utils.exceptions import InvalidFileException
from prostredi import Chyba


@dataclass(frozen=True)
class Zaznam:
    id: str          # stálý mezi běhy, podle něj se pamatují rozhodnutí
    platba: object
    soubor: str = ""


def otisk(p) -> str:
    """Otisk platby bez čísla řádku, ten se mezi výpisy liší."""
    klic = "|".join(str(x) for x in (p.datum, f"{p.castka:.2f}", p.protiucet,
                                      p.vs, p.ss, p.ks, p.zprava, p.jmeno_platce))
    return hashlib.sha1(klic.encode("utf-8")).hexdigest()[:12]


class ZdrojVypisu:
    """Rozhraní zdroje výpisů."""
    popis = ""

    def platby(self) -> list:
        raise NotImplementedError


class ChybaVypisu(Chyba):
    """Výpis nejde přečíst. Text nese jen název souboru, smí do STAV.txt."""


def normalizuj_ucet(ucet: str) -> str:
    """„000000-3268155349 / 0800“ i „3268155349/0800“ jsou týž účet."""
    text = re.sub(r"\s+", "", str(ucet))
    m = re.search(r"(?:(\d{1,6})-)?(\d{2,10})/(\d{4})", text)
    if not m:
        return text
    predcisli = (m.group(1) or "").lstrip("0")
    return f"{predcisli + '-' if predcisli else ''}{m.group(2).lstrip('0')}/{m.group(3)}"




@dataclass
class SlozkyVypisu(ZdrojVypisu):
    """Všechny .xlsx výpisy z daných složek, i z podsložek (archiv obědů).

    Výpisy se stahují z George ručně, i několikrát denně. Dvě ochrany:
    výpis jiného účtu se nepoužije a ze dvou výpisů se stejným začátkem
    období se použije jen novější (pozdější konec, při shodě později
    uložený). Ranní a odpolední výpis téhož období by jinak mohly tutéž
    platbu započíst dvakrát, kdyby ji banka mezitím doplnila. Nepoužité
    soubory se nemažou, jen se vyjmenují v `nepouzite`.
    """
    slozky: list
    ucet_skoly: str = UCET_SKOLY
    preskocene: list = field(default_factory=list)   # soubory, které výpis nejsou
    nepouzite: list = field(default_factory=list)    # (soubor, důvod česky)
    varovani: list = field(default_factory=list)     # věty pro STAV.txt
    souboru: int = 0
    _pokryti: list = field(default_factory=list, repr=False)

    @property
    def popis(self) -> str:
        return ", ".join(str(s) for s in self.slozky)

    @property
    def pokryti_do(self):
        """Do kterého dne sahají použité výpisy (konec období, jinak poslední platba)."""
        return max(self._pokryti, default=None)

    def soubory(self) -> list:
        videno, vse = set(), []
        for s in self.slozky:
            s = Path(s)
            if not s.is_dir():
                continue
            for f in sorted(s.rglob("*.xlsx")):
                if f.name.startswith("~$") or f.resolve() in videno:
                    continue
                videno.add(f.resolve())
                vse.append(f)
        return vse

    def _vyber(self) -> list:
        """Soubory k použití s hlavičkou a skutečným koncem období.

        Vyřadí výpis jiného účtu a výpis, jehož období leží celé uvnitř
        jiného výpisu (při stejném období ten starší). Částečný překryv
        jen ohlásí, platby v něm sloučí otisk.
        """
        nactene = []
        for f in self.soubory():
            try:
                h = vypis.hlavicka(f)
            except (ValueError, KeyError, IndexError):
                # Čitelný sešit, který není výpis (třeba registr).
                self.preskocene.append(f.name)
                self.nepouzite.append((f.name, "není výpis z účtu (nenašel jsem hlavičku)"))
                continue
            except (OSError, zipfile.BadZipFile, InvalidFileException) as e:
                # Otevřený v Excelu nebo ještě nedosynchronizovaný. Přeskočit
                # ho by přepsalo tabulky bez jeho plateb.
                raise ChybaVypisu(f"Výpis {f.name} teď nejde přečíst (je otevřený nebo se "
                            f"ještě stahuje): {type(e).__name__}. Zkusím to příště znovu; "
                            f"když je soubor poškozený, stáhněte ho znovu.") from None
            if h.ucet and normalizuj_ucet(h.ucet) != normalizuj_ucet(self.ucet_skoly):
                self.nepouzite.append((f.name, "výpis jiného účtu, než je účet školy"))
                continue
            ulozeno = datetime.fromtimestamp(f.stat().st_mtime)
            do = h.do
            # Konec období v budoucnu (Eva nechala „do konce měsíce“): platby
            # sahají jen do dne uložení. Soubor uložený před začátkem svého
            # období (vymyšlená data, rozhozené hodiny) se nechá být.
            if do and h.od and h.od <= ulozeno.date() < do:
                self.varovani.append(f"{f.name}: konec období {do:%d. %m. %Y} je v budoucnu, "
                                     f"počítám s platbami do dne uložení "
                                     f"{ulozeno:%d. %m. %Y}.")
                do = ulozeno.date()
            nactene.append((f, h, do, ulozeno))
        s_obdobim = [x for x in nactene if x[1].od is not None]
        # Pořadí „novosti“: pozdější konec, pak později uložený, pak název.
        poradi = {x[0]: (x[2] or x[1].od, x[3], x[0].name) for x in s_obdobim}
        vyrazene = set()
        for f, h, do, ulozeno in s_obdobim:
            konec = do or h.od
            for g, h2, do2, ulozeno2 in s_obdobim:
                if g == f or g in vyrazene:
                    continue
                konec2 = do2 or h2.od
                if not (h2.od <= h.od and konec2 >= konec):
                    continue
                stejne = (h2.od, konec2) == (h.od, konec)
                if stejne and poradi[g] < poradi[f]:
                    continue
                vyrazene.add(f)
                if stejne and f.read_bytes() == g.read_bytes():
                    break           # bajtově stejná kopie (archiv obědů)
                if stejne or ulozeno2 >= ulozeno:
                    duvod = f"nahradil ho novější výpis téhož období {g.name}"
                    if not stejne:
                        duvod = f"jeho období obsahuje novější výpis {g.name}"
                else:
                    duvod = (f"je novější, ale kratší než {g.name}; použil jsem {g.name}. "
                             f"Stáhněte z George znovu celý měsíc od prvního do dneška.")
                self.nepouzite.append((f.name, duvod))
                break
        zbyle = [x for x in s_obdobim if x[0] not in vyrazene]
        for i, (f, h, do, _) in enumerate(zbyle):
            for g, h2, do2, _ in zbyle[i + 1:]:
                if h.od <= (do2 or h2.od) and h2.od <= (do or h.od):
                    self.varovani.append(
                        f"Výpisy {f.name} a {g.name} se částečně překrývají. Když banka "
                        f"platbu mezi staženími upravila, může být dvakrát; stáhněte "
                        f"raději celý měsíc od prvního do dneška.")
        return [(f, h, do) for f, h, do, _ in nactene if f not in vyrazene]

    def platby(self) -> list:
        # Klíč je otisk a pořadí v souboru. Stejná platba ve dvou
        # výpisech má v obou pořadí 1, takže se sejde pod jedním
        # klíčem; druhá stejná platba v jednom výpisu má pořadí 2.
        self.preskocene, self.nepouzite, self._pokryti, self.souboru = [], [], [], 0
        self.varovani = []
        zaznamy = {}            # (otisk, pořadí) -> Zaznam
        for f, h, do in self._vyber():
            try:
                platby, _ = vypis.nacti(f)
            except (ValueError, KeyError, IndexError):
                self.preskocene.append(f.name)
                self.nepouzite.append((f.name, "není výpis z účtu (nenašel jsem hlavičku)"))
                continue
            self.souboru += 1
            posledni = max((_den(p.datum) for p in platby if p.datum), default=None)
            if do or posledni:
                self._pokryti.append(do or posledni)
            v_souboru = Counter()
            for p in platby:
                o = otisk(p)
                v_souboru[o] += 1
                klic = (o, v_souboru[o])
                if klic not in zaznamy:
                    zaznamy[klic] = Zaznam(id=f"{o}-{v_souboru[o]}", platba=p,
                                           soubor=f.name)
        return sorted(zaznamy.values(), key=lambda z: (str(z.platba.datum), z.id))


class CeskaSporitelnaApi(ZdrojVypisu):
    """Místo pro napojení na API České spořitelny. Zatím není.

    Až budou přístupy, stačí tu vrátit `Zaznam` s tímtéž `id` jako
    `otisk()`, aby rozhodnutí z fronty platila dál i po přechodu.
    """
    popis = "API České spořitelny"

    def platby(self) -> list:
        raise NotImplementedError("Napojení na API České spořitelny zatím není.")


def _den(d):
    """Výpis vrací datum někdy jako datetime; pokrytí se počítá ve dnech."""
    return d.date() if hasattr(d, "date") and callable(d.date) else d
