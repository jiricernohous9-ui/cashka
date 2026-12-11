"""Payments: párování všech plateb na školním účtu k akcím a žákům.

Program na obědy řeší stravné. Payments řeší všechno ostatní, co chodí
na účet školy: kurzy, výjezdy, učebnice. Každá příchozí platba skončí
v jednom ze středisek:

    stravné        vede ho program na obědy, Payments ho jen sečte
    akce X         platba patří akci; žák je buď jistý, nebo ve frontě
    nezařazené     není jisté, kam patří, rozhodne člověk

**Zařadí se jen jistota.** Falešně zařazená platba je v účetnictví horší
než položka ve frontě, stejně jako u obědů. Přijímají se jen tyto
kombinace důkazů, všechno ostatní jde do fronty:

    kam patří      specifický symbol akce, nebo slovo, které patří jen
                   akci (u plateb, které letos běží bez SS), nebo přesná
                   částka účastníka akce se seznamem, jehož celé jméno
                   je ve zprávě a který ještě nic nezaplatil, nebo částka
                   z ceníku, která sedí na předpis žáka (VS, jméno, rodič)
                   na seznamu právě jedné akce a na žádnou jinou akci
    za koho        variabilní symbol (rodič má VS dítěte), číslo účtu,
                   které už dřív zaplatilo s VS za právě jedno dítě na
                   seznamu, celé jméno účastníka ve zprávě, nebo jméno
                   rodiče z Bakalářů s právě jedním dítětem na seznamu

A k tomu se nic nesmí bít: jméno ve zprávě jiného dítěte než VS, třída
ve zprávě jiná než žákova, obědy i akce v jedné zprávě.

**Hranice s obědy.** Co je stravné, rozhoduje dál filtr programu na obědy
beze změny (`parovani.je_za_obedy`). Payments si bere jen platby, které
obědy vyřadí nebo označí jako sporné. Proto se jedna platba nikdy
nezapočte dvakrát: obědy nezapíšou nic, co nese SS akce nebo slovo akce,
a Payments nezařadí nic, co by obědy zapsaly.

Payments počítá pokaždé celý rok znovu ze všech výpisů, hotovosti
a rozhodnutí. Nic se nepřičítá k minulému stavu, takže nejde nic
započítat dvakrát, ani když se běh spustí desetkrát.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime

import parovani
from akce import castka_textem, kod_akce, normalizuj_ss, normalizuj_tridu, SS_STRAVNE
from normalizace import normalizuj, tokeny
from ucastnici import klic_zaka, najdi_v_registru

# Platba bez SS za dítě ze Stodůlek (otázka 15): obědy ji nespárují,
# stravné to není.
DUVOD_STODULKY = "dítě ze Stodůlek, obědy tam vede jídelna"

STRAVNE = "Stravné"
JINE = "Jiné (vrátit, mimo akce)"

# Podle čeho se poznalo, kam platba patří a za koho je.
PODLE_SS = "specifický symbol"
PODLE_SLOVA = "slovo ve zprávě"
PODLE_SLOVA_CASTKY = "slovo ve zprávě a částka"
PODLE_CASTKY = "částka akce"
PODLE_VS = "variabilní symbol"
PODLE_UCTU = "číslo účtu"
PODLE_JMENA = "jméno ve zprávě"
PODLE_RODICE = "jméno rodiče"
PODLE_CLOVEKA = "rozhodnutí ve frontě"
HOTOVE = "hotovost"


def den(d):
    """Datum bez času. Výpis nese datetime, hotovost date; porovnat jdou jen stejné."""
    return d.date() if isinstance(d, datetime) else d


def pocet_kusu(castka: float, cena: float) -> int | None:
    """Jen kladný celý násobek ceny, s tolerancí menší než 0,5 Kč."""
    if castka <= 0 or cena <= 0:
        return None
    pocet = round(castka / cena)
    return pocet if pocet > 0 and abs(castka - pocet * cena) < 0.5 else None


@dataclass
class Uhrada:
    id: str
    datum: object
    castka: float
    zpusob: str          # převod / hotovost
    podle: str           # čím se poznalo, za koho je
    platba: object = None


@dataclass
class StavUcastnika:
    ucastnik: object
    uhrady: list = field(default_factory=list)
    jine_castky: tuple = ()      # z akce: další částky, které znamenají zaplaceno
    cena_za_kus: float = 0.0      # z akce: kladná cena, jinak běžný předpis
    zaloha: float = 0.0           # z akce: záloha od rodičů, 0 = bez zálohy

    @property
    def zaplaceno(self) -> float:
        return round(sum(u.castka for u in self.uhrady), 2)

    @property
    def predpis(self) -> float:
        if self.cena_za_kus:
            return self.zaplaceno if self.listku else 0.0
        # Kdo zaplatil přesně jinou platnou částku (učebnici zdědil po
        # sourozenci), má předpis podle ní, tedy zaplaceno celé.
        zaplaceno = self.zaplaceno
        for c in self.jine_castky:
            if zaplaceno and abs(zaplaceno - c) < 0.5:
                return c
        return self.ucastnik.predpis

    @property
    def zbyva(self) -> float:
        if self.cena_za_kus:
            return 0.0
        return round(max(0.0, self.predpis - self.zaplaceno), 2)

    @property
    def preplatek(self) -> float:
        if self.cena_za_kus:
            return 0.0
        return round(max(0.0, self.zaplaceno - self.predpis), 2) if self.predpis else 0.0

    @property
    def stav(self) -> str:
        if self.cena_za_kus:
            if not self.zaplaceno:
                return "nezaplaceno"
            return "zaplaceno" if self.listku else "k ověření"
        if not self.predpis:
            return "bez předpisu" if not self.zaplaceno else "zaplaceno, bez předpisu"
        if self.zaplaceno <= 0:
            return "nezaplaceno"
        if self.zbyva >= 0.5:
            return "částečně"
        if self.preplatek >= 0.5:
            return "přeplatek"
        return "zaplaceno"

    @property
    def zaloha_zaplacena(self) -> bool | None:
        """Zaplatil aspoň zálohu? None u akce bez zálohy."""
        # Sleva ze seznamu od garanta až na zálohu nebo pod ni: záloha
        # se nesleduje, stačí stav (stejná hranice jako v mail_akce).
        if not self.zaloha or self.cena_za_kus or self.predpis <= self.zaloha:
            return None
        return self.zaplaceno >= self.zaloha - 0.5

    @property
    def listku(self) -> int | None:
        if not self.cena_za_kus:
            return None
        if not self.zaplaceno:
            return 0
        return pocet_kusu(self.zaplaceno, self.cena_za_kus)

    @property
    def posledni(self):
        data = [u.datum for u in self.uhrady if u.datum]
        return max(data) if data else None


@dataclass
class Nezarazena:
    """Platba, kterou musí posoudit člověk."""
    id: str
    platba: object
    duvod: str
    akce: object = None          # známá akce, když chybí jen žák
    navrhy_akce: list = field(default_factory=list)
    navrhy_zaka: list = field(default_factory=list)
    hotovost: bool = False


@dataclass
class VysledekAkce:
    akce: object
    seznam: object
    stavy: dict = field(default_factory=dict)      # id(ucastnik) -> StavUcastnika
    bez_zaka: list = field(default_factory=list)   # Nezarazena se známou akcí

    def stav(self, u) -> StavUcastnika:
        s = self.stavy.get(id(u))
        if s is None:
            s = self.stavy[id(u)] = StavUcastnika(
                u, jine_castky=self.akce.jine_castky_pro(u.trida),
                cena_za_kus=self.akce.castka if self.akce.za_kus else 0.0,
                zaloha=self.akce.zaloha)
        return s

    def vsichni(self) -> list:
        """Stav každého účastníka v pořadí seznamu, i těch bez platby."""
        return [self.stav(u) for u in self.seznam.ucastnici]

    @property
    def predpis(self) -> float:
        return round(sum(s.predpis for s in self.vsichni()), 2)

    @property
    def listku(self) -> int:
        return sum(s.listku for s in self.vsichni()
                   if s.stav == "zaplaceno" and s.listku is not None)

    @property
    def vybrano_od_zaku(self) -> float:
        return round(sum(s.zaplaceno for s in self.stavy.values()), 2)

    @property
    def vybrano_bez_zaka(self) -> float:
        return round(sum(n.platba.castka for n in self.bez_zaka), 2)

    @property
    def vybrano(self) -> float:
        return round(self.vybrano_od_zaku + self.vybrano_bez_zaka, 2)

    @property
    def hotove(self) -> float:
        return round(sum(u.castka for s in self.stavy.values() for u in s.uhrady
                         if u.zpusob == HOTOVE), 2)

    @property
    def zbyva_vybrat(self) -> float:
        return round(sum(s.zbyva for s in self.vsichni()), 2)


@dataclass
class Vysledek:
    akce: dict = field(default_factory=dict)       # název -> VysledekAkce
    nezarazene: list = field(default_factory=list)
    stravne: list = field(default_factory=list)    # platby, vede je program na obědy
    jine: list = field(default_factory=list)       # rozhodnuto: nepatří nikam
    mimo_obdobi: int = 0
    odchozich: int = 0
    rozhodnuti_bez_platby: int = 0
    # Co běh nedokázal uložit do sdílených složek (jen názvy souborů).
    neulozene: list = field(default_factory=list)
    # Vstupy, které běh sám upravil nebo založil (hlídač je nebere jako změnu).
    upravene_vstupy: list = field(default_factory=list)
    podle: Counter = field(default_factory=Counter)
    # id platby -> (středisko, [identita žáka, …]). Pro měření a testy.
    zarazeni: dict = field(default_factory=dict)

    @property
    def fronta(self) -> list:
        """Všechno, co čeká na člověka: nezařazené i platby akce bez žáka."""
        bez = [n for v in self.akce.values() for n in v.bez_zaka]
        return self.nezarazene + bez


@dataclass
class _Zaver:
    """Mezivýsledek: kam platba patří a za koho, nebo proč to nevím."""
    akce: object = None
    ucastnici: list = field(default_factory=list)   # [(Ucastnik, částka)]
    podle_akce: str = ""
    podle_zaka: str = ""
    duvod: str = ""
    navrhy_akce: list = field(default_factory=list)
    navrhy_zaka: list = field(default_factory=list)
    stravne: bool = False
    jine: bool = False
    dalsi: list = field(default_factory=list)       # [(akce, Ucastnik, částka)] druhá akce


class Parovac:
    """Drží stav jednoho průchodu rokem: seznamy, registr, naučené účty."""

    def __init__(self, konf, seznamy: dict, registr, reg_obedy, pamet_obedu,
                 reg_obedy_tridy=None):
        self.konf = konf
        # Registr kaskády jen tříd evidence obědů (Klamovka), tedy to, s čím
        # páruje program na obědy. Podle něj se pozná dítě ze Stodůlek.
        # Bez něj (stav evidence chybí) se chová jako dřív.
        self.reg_obedy_tridy = (replace(reg_obedy_tridy, slova_proti_navic=frozenset())
                                if reg_obedy_tridy is not None else None)
        self.tridy_obedu = ({normalizuj_tridu(t) for ts in reg_obedy_tridy.tridy.values()
                             for t in ts}
                            if reg_obedy_tridy is not None else set())
        self.seznamy = seznamy
        self.registr = registr                    # registr.Registr (Bakaláři)
        # Hranice s obědy se určuje pevným filtrem, bez slov z konfigurace.
        # Program na obědy je s konfigurací jen opatrnější (vyřadí víc),
        # takže co je tady mimo obědy, obědy nikdy nezapíšou, ať běžely
        # s akce.xlsx, nebo bez něj. Opačně by to neplatilo.
        self.reg_obedy = replace(reg_obedy, slova_proti_navic=frozenset())
        # Obědy běží se slovy akcí z akce.xlsx, takže SS obědů se slovem
        # akce z konfigurace dají mezi sporné. Tady se podle toho jen
        # nezařadí do stravného, horší je to jen o položku ve frontě.
        self.reg_obedy_s_akcemi = replace(reg_obedy, slova_proti_navic=konf.slova_proti)
        self.pamet = pamet_obedu
        self.ucty = {}                            # účet -> identita žáka (jen z VS)
        self.vysledek = Vysledek()
        for a in konf.platebni:
            self.vysledek.akce[a.nazev] = VysledekAkce(a, seznamy[a.nazev])

        self.podle_vs = {}
        self.podle_klice = {klic_zaka(z): z for z in registr.zaci}
        for z in registr.zaci:
            if z.vs and z.vs in registr.vs_na_zaka:
                self.podle_vs[z.vs] = z
                self.podle_vs.setdefault(z.vs.lstrip("0"), z)
        rodice = defaultdict(set)
        for z in registr.zaci:
            for jm, _ in z.zastupci:
                if jm:
                    rodice[normalizuj(jm)].add(klic_zaka(z))
        self.rodice = rodice
        self.sourozenci = defaultdict(set)
        for deti in rodice.values():
            for d in deti:
                self.sourozenci[d] |= deti - {d}

    # ── kam platba patří ────────────────────────────────────────────
    def _stredisko(self, p) -> _Zaver:
        ss = normalizuj_ss(p.ss)
        if ss:
            if ss == SS_STRAVNE:
                # SS obědů se slovem akce dají obědy mezi sporné, takže
                # stravné to být nemusí. Rozhodne člověk ve frontě obědů.
                if parovani.je_za_obedy(p, self.reg_obedy_s_akcemi) == parovani.NEJISTE:
                    slova = parovani.slova_platby(p)
                    return _Zaver(duvod="SS obědů, ale zpráva mluví o akci; obědy "
                                        "ji dají mezi sporné",
                                  navrhy_akce=[a.nazev for a in self.konf.podle_slov(slova)])
                return _Zaver(stravne=True)
            a = self.konf.podle_ss(ss)
            if a is not None:
                spor = self._ss_proti_zprave(p, a)
                if spor is not None:
                    return spor
                return _Zaver(akce=[a], podle_akce=PODLE_SS)
            # Číslo do důvodu nepatří, je ve sloupci SS. Rodiče sem občas
            # píšou vlastní čísla a důvody se sčítají do měření.
            jiny_rok = self._jiny_rok(ss)
            if jiny_rok is not None:
                return _Zaver(duvod=f"specifický symbol nepatří žádné akci; kód akce má "
                                    f"{jiny_rok.nazev}, ale jiný školní rok",
                              navrhy_akce=[jiny_rok.nazev],
                              navrhy_zaka=self._jmena_podle_vs(p))
            ucebnice = self._ucebnice_s_rokem(ss)
            if ucebnice is not None:
                return _Zaver(duvod=f"specifický symbol nepatří žádné akci; vypadá jako SS "
                                    f"{ucebnice.nazev} s rokem, učebnice mají SS bez roku",
                              navrhy_akce=[ucebnice.nazev],
                              navrhy_zaka=self._jmena_podle_vs(p))
            return _Zaver(duvod="specifický symbol nepatří žádné akci")

        slova = parovani.slova_platby(p)
        kandidati = self.konf.podle_slov(slova)
        verdikt = parovani.je_za_obedy(p, self.reg_obedy)
        ucet = p.ucet_klic
        if verdikt in (parovani.OBED, parovani.NEROZHODNUTO):
            # Částka z ceníku: obědy ji vyřadí (beh, pravidlo 5), takže
            # stravné to není. Ke které akci patří, ceník neříká.
            castka = round(p.castka, 2)
            if (castka in self.konf.cenik
                    and not slova & (parovani.SLOVA_PRO - parovani.SLABA_PRO)):
                popis = self.konf.cenik[castka]
                kc = castka_textem(castka)
                duvod = (f"částka {kc} Kč je v ceníku" + (f" ({popis})" if popis else "")
                         + ", obědy ji nepočítají")
                # Učebnice, na které částka přesně sedí; slovo ve zprávě
                # výběr jen zúží.
                ucebnice = self._ucebnice_podle_castky(castka)
                if kandidati:
                    ucebnice = [a for a in ucebnice if a in kandidati]
                # Akce se seznamem od garanta, na jejíž předpis částka sedí
                # (adaptační kurz 4 800, Osvětim 5 950 Kč jsou v ceníku).
                # Jen právě jedna a žádná jiná akce s toutéž částkou; žáka
                # a jeho předpis ověří stejné pravidlo jako u učebnic: VS,
                # celé jméno nebo rodič, účet ne.
                se_seznamem = self._akce_se_seznamem_podle_castky(castka)
                if kandidati:
                    se_seznamem = [a for a in se_seznamem if a in kandidati]
                if ucebnice and not se_seznamem:
                    return _Zaver(akce=ucebnice, podle_akce=PODLE_CASTKY, duvod=duvod)
                if (len(se_seznamem) == 1 and not ucebnice
                        and not self._jine_akce_s_castkou(castka, se_seznamem)):
                    return _Zaver(akce=se_seznamem, podle_akce=PODLE_CASTKY, duvod=duvod)
                return _Zaver(duvod=duvod,
                              navrhy_akce=[a.nazev for a in (kandidati or ucebnice + se_seznamem)],
                              navrhy_zaka=self._jmena_podle_vs(p))
            # Bez signálu akce si platbu bere program na obědy.
            if verdikt == parovani.NEROZHODNUTO and self.pamet.je_znamy_neobed(ucet):
                return _Zaver(duvod="bez symbolu i bez slova o akci, obědy účet "
                                    "vedou jako ne-obědy")
            stodulky = self._stodulky(p, ucet, slova)
            if stodulky is not None:
                return stodulky
            if not self.pamet.zak_pro_ucet(ucet):
                # Přesná částka akce a obědy nemají tvrdý důkaz (VS, účet):
                # nejspíš je to akce bez SS i bez slova. Sám to nezařadí
                # nikdo, ale ať je to vidět tady, ne jen ve frontě obědů.
                r = parovani.paruj(p, self.reg_obedy)
                tvrde = r.sparovano and (bool(r.rozdeleni) or r.jistota >= 0.95)
                castka = round(p.castka, 2)
                if not tvrde and castka in self.konf.ceny_akci:
                    podle_castky = self._podle_castky(p, castka, slova)
                    if podle_castky is not None:
                        return podle_castky
                    stejne = [a.nazev for a in self.konf.platebni
                              if not a.za_kus and castka in self._castky_akce(a)]
                    duvod = ("obědy ji dají mezi sporné: částka jako u akce, žák jen "
                             "podle jména" if r.zak else
                             "částka jako u akce, obědy ji nespárují (mají ji ve frontě)")
                    return _Zaver(duvod=duvod, navrhy_akce=stejne,
                                  navrhy_zaka=[r.zak] if r.zak else
                                  [n for n, _ in r.navrhy[:2]])
            return _Zaver(stravne=True)

        if slova & (parovani.SLOVA_PRO - parovani.SLABA_PRO):
            return _Zaver(duvod="zpráva mluví o obědech i o akci",
                          navrhy_akce=[a.nazev for a in kandidati])
        if not kandidati:
            # Obědy platbu odmítly kvůli zkratce učebnic (čj, ps), akci ale
            # slovo neurčí. Přesná částka učebnic ji určí jako u ceníku,
            # žáka dál jen VS, celé jméno nebo rodič. Jiné slovo proti
            # obědům (kurz, výlet, AK) mluví o jiné akci, to rozhodne člověk.
            castka = round(p.castka, 2)
            jine = slova & (parovani.SLOVA_PROTI | (parovani.ZKRATKY_PROTI
                                                    - parovani.ZKRATKY_UCEBNIC))
            ucebnice = ([] if jine or not tokeny(p.zprava) & parovani.ZKRATKY_UCEBNIC
                        else self._ucebnice_podle_castky(castka))
            if ucebnice:
                return _Zaver(akce=ucebnice, podle_akce=PODLE_CASTKY,
                              duvod=f"částka {castka_textem(castka)} Kč sedí na "
                                    "učebnice, ve zprávě je jen zkratka")
            return _Zaver(duvod="nejsou to obědy, akci ale ve zprávě nepoznávám")
        return self._slovo_a_castka(kandidati, p.castka)

    def _slovo_a_castka(self, kandidati, castka) -> _Zaver:
        """Slovo sedí na víc akcí bez seznamu (lyžák I a II): rozhodne částka.

        Se seznamem rozhodne seznam, kde žák je. Bez něj vybere akci přesná
        částka (celá cena, záloha nebo doplatek), jen když sedí právě na
        jednu z nich. Jiná částka nechá obě akce a žák pak rozhodne, nebo fronta.
        """
        if len(kandidati) > 1 and not any(
                a.je_tridni or self.seznamy[a.nazev].ma_seznam for a in kandidati) \
                and all(self._castky_akce(a) for a in kandidati):
            castka = round(castka, 2)
            sedi = [a for a in kandidati if castka in self._castky_akce(a)]
            if len(sedi) == 1:
                # Celý výběr zůstane v návrzích: žák, který už platil na
                # jinou z těch akcí, jde do fronty (banka).
                return _Zaver(akce=sedi, podle_akce=PODLE_SLOVA_CASTKY,
                              navrhy_akce=[a.nazev for a in kandidati])
        return _Zaver(akce=kandidati, podle_akce=PODLE_SLOVA)

    def _jiny_rok(self, ss: str):
        """Akce se stejným kódem jako pětimístný SS, ale jiným rokem.

        27006 je lyžák I ve 2027/28; letos má lyžák I krátký SS 6 (kód 006).
        Platba se nezařadí (záloha na příští rok nebo překlep v roce), jen
        důvod ve frontě řekne, o kterou akci asi jde. Víc akcí se stejným
        kódem: nic.
        """
        # Jen roky 25 až 39 (pětimístná VS žáků jsou pod 25 000), ne VS
        # žáka a ne jednorázové výjezdy 100 až 199, které se každý rok
        # číslují znovu.
        kod = (kod_akce(ss) if len(ss) == 5 and ss.isdigit() and 25 <= int(ss[:2]) <= 39
               else "")
        if not kod or 100 <= int(kod) <= 199 or ss in self.podle_vs:
            return None
        akce = [a for a in self.konf.platebni
                if any(kod_akce(s) == kod for s in a.vsechny_ss)]
        return akce[0] if len(akce) == 1 else None

    def _ucebnice_s_rokem(self, ss: str):
        """Učebnice, jejíž SS bez roku (301 až 399) rodič doplnil rokem: 26301.

        Učebnice mají SS bez roku (schéma SS, Jiří 21. 11. 2026), akce rok
        mají, takže rodič může rok připsat i k učebnicím. Platba se
        nezařadí, jen důvod ve frontě řekne, o kterou učebnici asi jde.
        Stejné meze jako u jiného roku akce: rok 25 až 39, ne VS žáka.
        """
        if len(ss) != 5 or not ss.isdigit() or not 25 <= int(ss[:2]) <= 39 \
                or ss in self.podle_vs:
            return None
        kod = ss[2:]
        if not 300 <= int(kod) <= 399:
            return None
        akce = [a for a in self.konf.platebni if kod in a.vsechny_ss]
        return akce[0] if len(akce) == 1 else None

    def _ss_proti_zprave(self, p, a) -> _Zaver | None:
        """SS akce a zpráva, která mluví o něčem jiném: rozhodne člověk.

        Září 2026: čtyři učebnice se SS 2627 (Córdoba) a jedna se SS 4
        (Osvětim). SS je krátký a rodiče ho pletou, slovo ve zprávě je
        stejně věrohodné. Hledá se jen ve zprávě, ne ve jménu plátce
        (AK tam bývá advokátní kancelář). Slovo, které má i akce podle
        SS (lyžák u LK I i II), spor není; jiné slovo vedle něj ano
        („učebnice ZSV" se SS učebnic ČJL). Žák z VS jde do návrhu, ať
        upomínka pozná, že na něj ve frontě čeká platba.
        """
        slova = tokeny(p.zprava)
        if not slova:
            return None
        navrhy_zaka = self._jmena_podle_vs(p)
        jine = [b for b in self.konf.podle_slov(slova - a.slova) if b is not a]
        if jine:
            return _Zaver(duvod="SS jedné akce, zpráva mluví o jiné",
                          navrhy_akce=[a.nazev] + [b.nazev for b in jine],
                          navrhy_zaka=navrhy_zaka)
        if slova & (parovani.SLOVA_PRO - parovani.SLABA_PRO):
            return _Zaver(duvod="SS akce, ale zpráva mluví o obědech",
                          navrhy_akce=[a.nazev], navrhy_zaka=navrhy_zaka)
        # Zkratka, kterou akce nemá mezi slovy (AK u lyžáku). Zkratky
        # učebnic (čj, ps) u učebnic spor nejsou.
        zkratky = (slova & parovani.ZKRATKY_PROTI) - a.slova
        if a.je_ucebnice:
            zkratky -= parovani.ZKRATKY_UCEBNIC
        if zkratky:
            return _Zaver(duvod="SS akce, ale zpráva nese zkratku jiné akce",
                          navrhy_akce=[a.nazev], navrhy_zaka=navrhy_zaka)
        return None

    def _stodulky(self, p, ucet: str, slova) -> _Zaver | None:
        """Platba bez SS a bez slova akce za dítě ze Stodůlek (otázka 15).

        Kaskáda nad celou školou ji dá jen dětem ze Stodůlek a obědy se
        svými třídami ji nespárují, takže stravné to není. K akci ji dá
        jen pravidlo jako u každé platby, kterou obědy nespárují (přesný
        předpis účastníka a celé jméno). Jinak rozhodne člověk, s návrhem
        žáka a akcí, na které částka sedí. Program netipuje.
        """
        if self.reg_obedy_tridy is None or self.pamet.zak_pro_ucet(ucet):
            return None
        if parovani.paruj(p, self.reg_obedy_tridy).sparovano:
            return None
        r = parovani.paruj(p, self.reg_obedy)
        deti = [z for z, _ in r.rozdeleni] if r.rozdeleni else ([r.zak] if r.zak else [])
        if not deti or any(normalizuj_tridu(t) in self.tridy_obedu
                           for d in deti for t in self._tridy_ditete(p, d)):
            return None
        castka = round(p.castka, 2)
        if castka in self.konf.ceny_akci:
            podle_castky = self._podle_castky(p, castka, slova)
            if podle_castky is not None:
                return podle_castky
        navrhy = [a.nazev for a in self.konf.platebni
                  if (a.za_kus and a.castka > 0 and pocet_kusu(castka, a.castka))
                  or (not a.za_kus and castka in self._castky_akce(a))]
        return _Zaver(duvod=DUVOD_STODULKY, navrhy_akce=navrhy, navrhy_zaka=deti)

    def _tridy_ditete(self, p, jmeno: str) -> list:
        """Třídy dítěte, ke kterému kaskáda platbu dala.

        Kaskáda vede žáky podle jména, jmenovci mají třídy sloučené. Nese-li
        platba VS právě toho dítěte, platí jeho třída; jmenovec z Klamovky
        pak platbu za dítě ze Stodůlek nezdrží ve stravném.
        """
        podle_vs = [z.trida for s in parovani._symboly(p.vs)
                    for z in [self.podle_vs.get(s) or self.podle_vs.get(s.lstrip("0"))]
                    if z is not None and z.jmeno == jmeno]
        return podle_vs or self.reg_obedy.tridy.get(jmeno, [])

    def _jmena_podle_vs(self, p) -> list:
        """Jména žáků, jejichž VS platba nese. Jen do návrhu ve frontě."""
        jmena = []
        for s in parovani._symboly(p.vs):
            z = self.podle_vs.get(s) or self.podle_vs.get(s.lstrip("0"))
            if z is not None and z.jmeno not in jmena:
                jmena.append(z.jmeno)
        return jmena

    def _podle_castky(self, p, castka: float, slova):
        """Letošní platba bez SS i bez slova: částka a jméno účastníka.

        Brief pro letošek jmenuje „zprávu, částku a třídu". Samotná částka
        nestačí (2 000 Kč je i běžná platba za obědy), proto jen akce se
        seznamem od garanta, přesný předpis toho žáka, jeho celé jméno ve
        zprávě a žádná dřívější platba. Obědy takovou platbu samy nezapíšou
        (dají ji mezi sporné nebo k dořešení), takže se nezapočte dvakrát.
        """
        if slova & (parovani.SLOVA_PRO - parovani.SLABA_PRO):
            return None
        kandidati = [a for a in self.konf.platebni
                     if not a.je_tridni and not a.za_kus and self.seznamy[a.nazev].ma_seznam
                     and any(abs(u.predpis - castka) < 0.01
                             for u in self.seznamy[a.nazev].ucastnici)]
        if not kandidati:
            return None
        zaver = self._zak(p, kandidati)
        if len(zaver.ucastnici) != 1:
            return None
        u = zaver.ucastnici[0][0]
        # Celé jméno, nebo VS ze seznamu u žáka mimo Bakaláře (obědy ho neznají).
        if not (zaver.podle_zaka == PODLE_JMENA
                or (zaver.podle_zaka == PODLE_VS and u.zak is None)):
            return None
        if abs(u.predpis - castka) >= 0.01 or \
                self.vysledek.akce[zaver.akce.nazev].stav(u).zaplaceno:
            return None
        zaver.podle_akce = PODLE_CASTKY
        return zaver

    def _akce_se_seznamem_podle_castky(self, castka: float) -> list:
        """Netřídní akce se seznamem, kde má někdo přesně tuhle platnou částku."""
        return [a for a in self.konf.platebni
                if not a.je_tridni and not a.za_kus and self.seznamy[a.nazev].ma_seznam
                and any(abs(c - castka) < 0.01 for u in self.seznamy[a.nazev].ucastnici
                        for c in self._platne_castky(a, u))]

    def _jine_akce_s_castkou(self, castka: float, vybrane) -> list:
        """Jiné akce, za které by platba s touhle částkou mohla být taky.

        Částka akce nebo třídy, předpis účastníka na seznamu, násobek
        ceny u akce za kus. Učebnice se tu nepočítají, ty rozhoduje
        `_ucebnice_podle_castky`.
        """
        jine = []
        for b in self.konf.platebni:
            if b in vybrane or b.je_ucebnice:
                continue
            ucastnici = self.seznamy[b.nazev].ucastnici
            if (castka in self._castky_akce(b)
                    or (b.za_kus and b.castka > 0 and pocet_kusu(castka, b.castka))
                    or any(abs(c - castka) < 0.01 for u in ucastnici
                           for c in self._platne_castky(b, u))):
                jine.append(b)
        return jine

    # ── učebnice Klamovky podle částky ─────────────────────────────
    @staticmethod
    def _castky_akce(a) -> set:
        return {round(c, 2) for c in (a.castka, *a.vsechny_jine_castky, *a.tridy.values(),
                                      a.zaloha, a.doplatek) if c}

    def _ucebnice_podle_castky(self, castka: float) -> list:
        """Učebnice, na jejichž částku nebo součet dvou platba přesně sedí."""
        ucebnice = [a for a in self.konf.platebni if a.je_ucebnice]
        kandidati = [a for a in ucebnice if castka in self._castky_akce(a)]
        for i, a in enumerate(ucebnice):
            for b in ucebnice[i + 1:]:
                if any(abs(x + y - castka) < 0.01
                       for x in self._castky_akce(a) for y in self._castky_akce(b)):
                    kandidati += [c for c in (a, b) if c not in kandidati]
        return kandidati

    @staticmethod
    def _platne_castky(a, u) -> list:
        return list(dict.fromkeys(c for c in (u.predpis, *a.jine_castky_pro(u.trida)) if c))

    def _rozdel_podle_castky(self, p, trefy) -> _Zaver | None:
        """Žák podle VS je na víc učebnicích: rozhodne přesná částka.

        Sedí-li platba přesně na platnou částku jedné akce, nebo na součet
        po jedné částce ze dvou akcí, a to jen jedním způsobem, zapíše se
        tak. Akce, na kterou už žák něco zaplatil, se nepočítá: druhá
        platba může patřit jinam, rozhodne člověk.
        """
        castka = round(p.castka, 2)
        # Jen učebnice. Žák na dvou seznamech jiných akcí
        # je spíš chyba v seznamech, na tu má upozornit fronta.
        if not all(a.je_ucebnice for a, _ in trefy):
            return None
        otevrene = [(a, u) for a, u in trefy
                    if not self.vysledek.akce[a.nazev].stav(u).zaplaceno]
        moznosti = [[(a, u, c)] for a, u in otevrene
                    for c in self._platne_castky(a, u) if abs(c - castka) < 0.01]
        for i, (a, u) in enumerate(otevrene):
            for b, w in otevrene[i + 1:]:
                if a is b:
                    continue
                moznosti += [[(a, u, x), (b, w, y)]
                             for x in self._platne_castky(a, u)
                             for y in self._platne_castky(b, w)
                             if abs(x + y - castka) < 0.01]
        if len(moznosti) != 1:
            return None
        (a, u, c), *dalsi = moznosti[0]
        return _Zaver(akce=a, ucastnici=[(u, c)], dalsi=dalsi)

    def _rozdel_a_over(self, p, trefy, podle: str, sedi) -> _Zaver | None:
        """Rozdělení podle částky, jen když zpráva nemá spor třídy ani jména."""
        rozdeleno = self._rozdel_podle_castky(p, trefy)
        if rozdeleno is None:
            return None
        rozdeleno.podle_zaka = podle
        kontrola = sedi(rozdeleno.akce, rozdeleno.ucastnici[0][0], podle)
        return rozdeleno if kontrola.ucastnici else kontrola

    def _podle_castky_ucebnic(self, p, z_ceniku: _Zaver, se_slovem: bool = False) -> _Zaver:
        """Platba z ceníku bez SS i slova: akci určí částka.

        Učebnice podle částky, nebo jediná akce se seznamem od garanta,
        na jejíž předpis částka sedí (žák pak musí být na seznamu a ještě
        nic nezaplatit). Žáka musí určit VS, celé jméno ve zprávě nebo rodič jediného
        dítěte. Číslo účtu samo nestačí, říká jen, čí je účet; se slovem
        akce ve zprávě stačí jako u ostatních akcí.
        """
        zaver = self._zak(p, z_ceniku.akce, s_uctem=se_slovem)
        znamy = None if se_slovem else self._zak_uctu(p)
        if znamy:
            if not zaver.ucastnici and not zaver.navrhy_zaka:
                zaver.navrhy_zaka = list(dict.fromkeys(
                    u.jmeno for _, u in self._ucastnici_zaka(znamy, z_ceniku.akce)))
            elif zaver.ucastnici:
                u = zaver.ucastnici[0][0]
                if znamy != u.identita and znamy not in self.sourozenci.get(u.identita, set()):
                    # Účet rodiny jiného dítěte než to, které určil důkaz.
                    majitel = self.podle_klice.get(znamy)
                    return _Zaver(duvod="číslo účtu patří jinému dítěti",
                                  navrhy_akce=[a.nazev for a in z_ceniku.akce],
                                  navrhy_zaka=[u.jmeno] + ([majitel.jmeno] if majitel else []))
        dukazy = (PODLE_VS, PODLE_JMENA, PODLE_RODICE) + ((PODLE_UCTU,) if se_slovem else ())
        if zaver.ucastnici and zaver.podle_zaka in dukazy:
            if zaver.dalsi:
                zaver.podle_akce = PODLE_CASTKY
                return zaver
            # Platba za sourozence (dva VS): ověřit každého, ne jen prvního.
            va = self.vysledek.akce[zaver.akce.nazev]
            if all(not va.stav(u).zaplaceno
                   and any(abs(c - castka) < 0.01 for c in self._platne_castky(zaver.akce, u))
                   for u, castka in zaver.ucastnici):
                zaver.podle_akce = PODLE_CASTKY
                return zaver
        return _Zaver(duvod=z_ceniku.duvod,
                      navrhy_akce=[a.nazev for a in z_ceniku.akce],
                      navrhy_zaka=zaver.navrhy_zaka or [u.jmeno for u, _ in zaver.ucastnici])

    # ── za koho je ──────────────────────────────────────────────────
    def _ucastnici_zaka(self, identita: str, kandidati) -> list:
        """[(akce, účastník)] pro žáka napříč kandidátními akcemi."""
        vse = []
        for a in kandidati:
            s = self.seznamy[a.nazev]
            shodni = [u for u in s.ucastnici if u.identita == identita]
            vse += [(a, u) for u in shodni]
        return vse

    def _jmena_ve_zprave(self, text: str, kandidati):
        """Účastníci a ostatní žáci, jejichž celé jméno je v textu.

        Celé znamená aspoň dvě slova, typicky jméno a příjmení. Samotné
        příjmení nestačí, sourozenci ho mají stejné.
        """
        slova = tokeny(text)
        ucastnici = []
        for a in kandidati:
            for u in self.seznamy[a.nazev].ucastnici:
                if len(tokeny(u.jmeno) & slova) >= 2:
                    ucastnici.append((a, u))
        identity = {u.identita for _, u in ucastnici}
        cizi = [klic_zaka(z) for z in self.registr.zaci
                if len(tokeny(z.jmeno) & slova) >= 2 and klic_zaka(z) not in identity]
        return ucastnici, cizi

    def _z_obedu(self, jmeno):
        """Klíč žáka pro jméno z paměti obědů. Jmenovce nerozliší, tak nic."""
        if not jmeno:
            return None
        if jmeno in self.podle_klice:
            return jmeno
        shodni = [k for k, z in self.podle_klice.items() if z.jmeno == jmeno]
        return shodni[0] if len(shodni) == 1 else None

    def _zak_uctu(self, p):
        """Klíč žáka, jehož rodině účet patří (z dřívější platby s VS)."""
        ucet = p.ucet_klic
        return self.ucty.get(ucet) or self._z_obedu(self.pamet.zak_pro_ucet(ucet)) \
            or self._z_obedu(self.pamet.naucene.get(ucet))

    def _podle_uctu(self, p, kandidati):
        """(akce, účastník), na kterého ukáže účet z dřívější platby s VS."""
        znamy = self._zak_uctu(p)
        if not znamy:
            return None
        trefy = self._ucastnici_zaka(znamy, kandidati)
        if len(trefy) != 1:
            return None
        a, u = trefy[0]
        # Rodič se dvěma dětmi na téže akci: účet nerozliší které.
        sourozenci = self.sourozenci.get(znamy, set())
        if any(x.identita in sourozenci for x in self.seznamy[a.nazev].ucastnici):
            return None
        return a, u

    def _zak(self, p, kandidati, s_uctem: bool = True) -> _Zaver:
        """Za koho platba je: VS, účet, jméno, rodič, vlastní účet dítěte.

        Bez účtu (s_uctem=False) se krok 2 přeskočí: účet pak není důkaz
        a nepředběhne jméno, rodiče ani vlastní účet dítěte.
        """
        text = p.zprava or ""
        tridy_zpravy = parovani.tridy_v_textu(text)
        jmenovani, cizi = self._jmena_ve_zprave(text, kandidati)
        jedina = kandidati[0] if len(kandidati) == 1 else None

        def nejiste(duvod, navrhy=()):
            return _Zaver(akce=jedina, duvod=duvod,
                          navrhy_akce=[a.nazev for a in kandidati],
                          navrhy_zaka=list(navrhy))

        def sedi(a, u, podle):
            # Třída ve zprávě, která nesedí na žáka, je spor.
            if tridy_zpravy and u.trida and u.trida.upper() not in tridy_zpravy:
                return nejiste(f"třída ve zprávě nesedí na {podle}", [u.jmeno])
            # Jméno jiného dítěte ve zprávě je spor, ať rozhodl cokoli.
            jina = {x.identita for _, x in jmenovani} - {u.identita}
            if jina or set(cizi) - {u.identita}:
                return nejiste(f"{podle} a jméno ve zprávě si odporují",
                               [u.jmeno] + sorted(jina) + cizi)
            return _Zaver(akce=a, ucastnici=[(u, p.castka)], podle_zaka=podle)

        # 1. Variabilní symbol. Rodič má VS dítěte.
        symboly = [s for s in parovani._symboly(p.vs)]
        zaci = []
        for s in symboly:
            z = self.podle_vs.get(s) or self.podle_vs.get(s.lstrip("0"))
            if z is not None and z not in zaci:
                zaci.append(z)
        if len(zaci) >= 2:
            return self._sourozenci(p, zaci, kandidati, nejiste)
        if len(zaci) == 1 and len(symboly) > 1:
            # Druhý VS může být sourozenec mimo Bakaláře (VS ze seznamu od
            # garanta). Celou částku prvnímu dítěti nepřipsat.
            klice = {s.lstrip("0") for s in symboly} - {"", zaci[0].vs.lstrip("0")}
            ze_seznamu = [u for a in kandidati for u in self.seznamy[a.nazev].ucastnici
                          if u.zak is None and u.vs.lstrip("0") in klice]
            if ze_seznamu:
                return nejiste("VS víc dětí, jedno z nich je jen na seznamu od garanta",
                               [zaci[0].jmeno] + [u.jmeno for u in ze_seznamu])
        if len(zaci) == 1:
            z = zaci[0]
            trefy = self._ucastnici_zaka(klic_zaka(z), kandidati)
            if len(trefy) == 1:
                return sedi(*trefy[0], PODLE_VS)
            if len(trefy) > 1:
                return (self._rozdel_a_over(p, trefy, PODLE_VS, sedi)
                        or nejiste("žák podle VS je na seznamu víc akcí", [z.jmeno]))
            if jedina is not None and not self.seznamy[jedina.nazev].ma_seznam:
                # Akce ještě nemá seznam od garanta. VS je tvrdý důkaz,
                # takže se žák zapíše rovnou s výchozím předpisem.
                u = self.seznamy[jedina.nazev].pridej_z_registru(z)
                return sedi(jedina, u, PODLE_VS)
            return nejiste("žák podle VS není na seznamu akce", [z.jmeno])
        if not zaci and symboly:
            # Žák, který v Bakalářích není (nový žák na adaptačním kurzu),
            # s VS ze seznamu od garanta.
            klice = {s.lstrip("0") for s in symboly} - {""}
            ze_seznamu = [(a, u) for a in kandidati
                          for u in self.seznamy[a.nazev].ucastnici
                          if u.zak is None and u.vs.lstrip("0") in klice]
            if len(ze_seznamu) == 1:
                return sedi(*ze_seznamu[0], PODLE_VS)
            if len(ze_seznamu) > 1:
                return nejiste("VS ze seznamu má víc účastníků",
                               [u.jmeno for _, u in ze_seznamu])

        # 2. Číslo účtu, ze kterého už dřív přišla platba s VS.
        podle_uctu = self._podle_uctu(p, kandidati) if s_uctem else None
        if podle_uctu is not None:
            return sedi(*podle_uctu, PODLE_UCTU)

        # 3. Celé jméno účastníka ve zprávě. Jmenovce rozliší třída.
        if len(jmenovani) > 1 and tridy_zpravy:
            s_tridou = [(a, u) for a, u in jmenovani if u.trida.upper() in tridy_zpravy]
            if len(s_tridou) == 1:
                jmenovani = s_tridou
                cizi = [k for k in cizi
                        if self.podle_klice[k].trida.upper() not in tridy_zpravy]
        if len(jmenovani) == 1 and not cizi:
            return sedi(*jmenovani[0], PODLE_JMENA)
        # Jedno dítě na víc akcích (čeština i ZSV) není víc jmen.
        if len(jmenovani) > 1 and not cizi \
                and len({u.identita for _, u in jmenovani}) == 1:
            zaver = self._rozdel_a_over(p, jmenovani, PODLE_JMENA, sedi)
            if zaver is not None:
                return zaver
        if len(jmenovani) > 1:
            return nejiste("ve zprávě je víc jmen", [u.jmeno for _, u in jmenovani])

        # 4. Jméno plátce je rodič z Bakalářů s právě jedním dítětem na seznamu.
        #    Tudy projde i rodič, který má jiné příjmení než dítě.
        platce = tokeny(p.jmeno_platce)
        deti = set()
        for rodic, jeho in self.rodice.items():
            slova_rodice = tokeny(rodic)
            if len(slova_rodice) >= 2 and slova_rodice <= platce:
                deti |= jeho
        # Seřazeně: pořadí množiny závisí na hashování a návrh ve frontě by se
        # mezi běhy (i nativním a v prohlížeči) přeházel.
        trefy = [t for d in sorted(deti) for t in self._ucastnici_zaka(d, kandidati)]
        if len(trefy) == 1:
            return sedi(*trefy[0], PODLE_RODICE)
        if len(trefy) > 1 and len(deti) == 1:
            zaver = self._rozdel_a_over(p, trefy, PODLE_RODICE, sedi)
            if zaver is not None:
                return zaver

        # 5. Dítě platí ze svého účtu.
        #    Jmenovec mimo seznam se stejným jménem je spor.
        vlastni, cizi_platce = self._jmena_ve_zprave(p.jmeno_platce, kandidati)
        if len(vlastni) == 1 and not jmenovani and not cizi_platce:
            return sedi(*vlastni[0], PODLE_JMENA)

        # 6. Akce, ke které garant ještě neposlal seznam. Žák z Bakalářů
        #    se zapíše, jen když ho zpráva jmenuje celým jménem jako
        #    jediného, nebo když plátce je rodič jediného dítěte ve škole.
        #    Účet tu nestačí: bez seznamu nejde vyloučit sourozence.
        if jedina is not None and not self.seznamy[jedina.nazev].ma_seznam:
            s = self.seznamy[jedina.nazev]
            if len(cizi) == 1:
                return sedi(jedina, s.pridej_z_registru(self.podle_klice[cizi[0]]),
                            PODLE_JMENA)
            if not cizi and len(deti) == 1:
                return sedi(jedina, s.pridej_z_registru(self.podle_klice[next(iter(deti))]),
                            PODLE_RODICE)

        navrhy = [u.jmeno for _, u in trefy] or self._podobni(p, kandidati)
        duvod = ("chybný variabilní symbol, " if symboly else "") + (
            "nevím, za koho je" if jedina else "nevím, za kterou akci ani za koho")
        return nejiste(duvod, navrhy)

    def _sourozenci(self, p, zaci, kandidati, nejiste) -> _Zaver:
        """Jedna platba s VS víc dětí. Rozdělí se jen přesně podle předpisů."""
        if len(kandidati) != 1:
            return nejiste("VS víc dětí u platby, u které nevím, za kterou akci",
                           [z.jmeno for z in zaci])
        a = kandidati[0]
        dvojice = []
        for z in zaci:
            trefy = self._ucastnici_zaka(klic_zaka(z), [a])
            if len(trefy) != 1:
                return nejiste("VS víc dětí, ale jedno z nich není na seznamu",
                               [z.jmeno for z in zaci])
            dvojice.append(trefy[0][1])
        # Celé předpisy, nebo u akce se zálohou zálohy všech dětí (lyžák:
        # rodina pošle zálohu za dvě děti jednou platbou). Jiný součet
        # (záloha za jedno, celá cena za druhé) rozhodne člověk.
        moznosti = [[(u, a.castka if a.za_kus else u.predpis) for u in dvojice]]
        if a.zaloha and not a.za_kus and all(u.predpis > a.zaloha for u in dvojice):
            moznosti.append([(u, a.zaloha) for u in dvojice])
            # Doplatky všech dětí, které už mají zálohu (leden u lyžáku).
            stavy = [self.vysledek.akce[a.nazev].stav(u) for u in dvojice]
            if all(s.zaloha_zaplacena and s.zbyva >= 0.5 for s in stavy):
                moznosti.append([(s.ucastnik, s.zbyva) for s in stavy])
        for rozdeleni in moznosti:
            soucet = sum(c for _, c in rozdeleni)
            if soucet and abs(soucet - p.castka) < 0.5:
                return _Zaver(akce=a, ucastnici=rozdeleni, podle_zaka=PODLE_VS)
        return nejiste("platba za víc dětí nejde rozdělit podle předpisů",
                       [u.jmeno for u in dvojice])

    def _podobni(self, p, kandidati) -> list:
        """Návrhy do fronty: účastníci, jejichž příjmení je ve zprávě."""
        slova = {t for t in tokeny(f"{p.zprava} {p.jmeno_platce}") if len(t) > 2}
        navrhy = []
        for a in kandidati:
            for u in self.seznamy[a.nazev].ucastnici:
                if tokeny(u.jmeno) & slova and u.jmeno not in navrhy:
                    navrhy.append(u.jmeno)
        return navrhy[:3]

    # ── zápis ───────────────────────────────────────────────────────
    def _zapis(self, zaznam_id, p, zaver: _Zaver, zpusob: str) -> None:
        v = self.vysledek
        if zaver.stravne:
            v.stravne.append(p)
            v.zarazeni[zaznam_id] = (STRAVNE, [])
            return
        if zaver.jine:
            v.jine.append(p)
            v.zarazeni[zaznam_id] = (JINE, [])
            return
        if zaver.ucastnici:
            va = v.akce[zaver.akce.nazev]
            for u, castka in zaver.ucastnici:
                va.stav(u).uhrady.append(Uhrada(
                    id=zaznam_id, datum=den(p.datum), castka=castka, zpusob=zpusob,
                    podle=zaver.podle_zaka, platba=p))
            for a, u, castka in zaver.dalsi:
                v.akce[a.nazev].stav(u).uhrady.append(Uhrada(
                    id=zaznam_id, datum=den(p.datum), castka=castka, zpusob=zpusob,
                    podle=zaver.podle_zaka, platba=p))
            v.podle[f"{zaver.podle_akce} + {zaver.podle_zaka}"] += 1
            v.zarazeni[zaznam_id] = (zaver.akce.nazev,
                                     [u.identita for u, _ in zaver.ucastnici])
            # Účet se učí jen z VS: z jiného důkazu by se omyl množil.
            # Žák mimo Bakaláře ne: bez rodičů z Bakalářů nejde poznat sourozence.
            if zaver.podle_zaka == PODLE_VS and len(zaver.ucastnici) == 1 \
                    and zaver.ucastnici[0][0].zak is not None and p.ucet_klic:
                self.ucty.setdefault(p.ucet_klic, zaver.ucastnici[0][0].identita)
            return
        n = Nezarazena(id=zaznam_id, platba=p, duvod=zaver.duvod,
                       akce=zaver.akce, navrhy_akce=zaver.navrhy_akce,
                       navrhy_zaka=zaver.navrhy_zaka, hotovost=zpusob == HOTOVE)
        if zaver.akce is not None:
            v.akce[zaver.akce.nazev].bez_zaka.append(n)
            v.zarazeni[zaznam_id] = (zaver.akce.nazev, [])
        else:
            v.nezarazene.append(n)
            v.zarazeni[zaznam_id] = (None, [])

    def banka(self, zaznam, rozhodnuti: dict) -> None:
        p = zaznam.platba
        r = rozhodnuti.get(zaznam.id)
        if r is not None:
            self._zapis(zaznam.id, p, self._podle_cloveka(p, r), "převod")
            return
        zaver = self._stredisko(p)
        if zaver.podle_akce == PODLE_SLOVA and all(a.je_ucebnice for a in zaver.akce):
            # Slovo „učebnice“ sedí na víc učebnicových akcí. Sedí-li částka
            # přesně na některou, rozhodne částka, ne jen slovo.
            ucebnice = [a for a in self._ucebnice_podle_castky(round(p.castka, 2))
                        if a in zaver.akce]
            if ucebnice:
                z = _Zaver(akce=ucebnice, podle_akce=PODLE_CASTKY,
                           duvod="částka sedí na učebnice, ne na to, co má žák zaplatit")
                self._zapis(zaznam.id, p, self._podle_castky_ucebnic(p, z, se_slovem=True),
                            "převod")
                return
            elif self._ucebnice_podle_castky(round(p.castka, 2)):
                zaver = _Zaver(duvod="částka patří jiné akci, než říká slovo ve zprávě",
                               navrhy_akce=[a.nazev for a in zaver.akce])
        if zaver.podle_akce == PODLE_CASTKY and not zaver.ucastnici:
            self._zapis(zaznam.id, p, self._podle_castky_ucebnic(p, zaver), "převod")
            return
        if zaver.akce is not None and not zaver.stravne and not zaver.ucastnici:
            kandidati = zaver.akce
            podle_akce = zaver.podle_akce
            vsechny = zaver.navrhy_akce
            zaver = self._zak(p, kandidati)
            zaver.podle_akce = podle_akce
            if zaver.ucastnici and podle_akce == PODLE_SLOVA_CASTKY:
                jine = [n for n in vsechny if n != zaver.akce.nazev
                        and any(s.uhrady and s.ucastnik.identita == u.identita
                                for s in self.vysledek.akce[n].stavy.values()
                                for u, _ in zaver.ucastnici)]
                if jine:
                    # Akce není jistá: do nezařazených, ne mezi „bez žáka“
                    # této akce. Žák, kterého _zak k akci bez seznamu
                    # přidal jen kvůli téhle platbě, ze seznamu zase zmizí.
                    s = self.seznamy[zaver.akce.nazev]
                    stavy = self.vysledek.akce[zaver.akce.nazev].stavy
                    if not s.ma_seznam:
                        pridani = {id(u) for u, _ in zaver.ucastnici
                                   if not (stavy.get(id(u)) and stavy[id(u)].uhrady)}
                        s.ucastnici[:] = [u for u in s.ucastnici if id(u) not in pridani]
                        for k in pridani:
                            stavy.pop(k, None)
                    zaver = _Zaver(akce=None, duvod="žák už platil na jinou akci "
                                   "se stejným slovem, částka sedí na tuhle",
                                   navrhy_akce=vsechny,
                                   navrhy_zaka=[u.jmeno for u, _ in zaver.ucastnici])
            # Bez SS se akce poznala jen ze slova. Přeplatek tam
            # znamená, že platba možná patří jinam (sourozenec, jiná
            # akce), takže nerozhoduje skript.
            # Bez předpisu (částka v akce.xlsx chybí) se přeplatek poznat nedá.
            if zaver.ucastnici and podle_akce in (PODLE_SLOVA, PODLE_SLOVA_CASTKY):
                va = self.vysledek.akce[zaver.akce.nazev]
                if zaver.akce.za_kus:
                    if any(pocet_kusu(castka, zaver.akce.castka) is None
                           for _, castka in zaver.ucastnici):
                        zaver = _Zaver(akce=zaver.akce,
                                       duvod="bez SS a částka není násobek ceny za kus",
                                       navrhy_zaka=[u.jmeno for u, _ in zaver.ucastnici])
                elif any(u.predpis and castka > va.stav(u).zbyva + 0.5
                       for u, castka in zaver.ucastnici):
                    zaver = _Zaver(akce=zaver.akce, duvod="bez SS a částka je víc, "
                                   "než žákovi zbývá zaplatit",
                                   navrhy_zaka=[u.jmeno for u, _ in zaver.ucastnici])
        self._zapis(zaznam.id, p, zaver, "převod")

    def _podle_cloveka(self, p, r: dict) -> _Zaver:
        """Co rozhodl člověk ve frontě. Platí přednostně, ale ověří se."""
        kam, kdo = (r.get("akce") or "").strip(), (r.get("zak") or "").strip()
        if normalizuj(kam) == normalizuj(STRAVNE):
            return _Zaver(stravne=True)
        if normalizuj(kam) == normalizuj(JINE):
            return _Zaver(jine=True)
        a = self.konf.podle_nazvu(kam) if kam else None
        if a is None or a.stravne:
            return _Zaver(duvod=f"rozhodnutí ve frontě: akci {kam!r} neznám")
        if not kdo:
            return _Zaver(akce=a, duvod="rozhodnuto: patří akci, žák zatím neurčen")
        u = self._ucastnik_podle_jmena(a, kdo, "")
        if u is None:
            return _Zaver(akce=a, duvod=f"rozhodnutí ve frontě: {kdo!r} není na "
                                        f"seznamu akce", navrhy_zaka=[kdo])
        if a.je_ucebnice:
            # 827 nebo 628 za učebnice: člověk vybere jednu akci, platba
            # ale sedí na součet s druhými učebnicemi téhož žáka.
            ucebnice = [b for b in self.konf.platebni if b.je_ucebnice]
            trefy = self._ucastnici_zaka(u.identita, ucebnice)
            rozdeleno = self._rozdel_podle_castky(p, trefy) if len(trefy) > 1 else None
            if rozdeleno is not None and rozdeleno.dalsi and a in (
                    rozdeleno.akce, *(b for b, _, _ in rozdeleno.dalsi)):
                rozdeleno.podle_akce = rozdeleno.podle_zaka = PODLE_CLOVEKA
                return rozdeleno
        return _Zaver(akce=a, ucastnici=[(u, p.castka)], podle_akce=PODLE_CLOVEKA,
                      podle_zaka=PODLE_CLOVEKA)

    def _ucastnik_podle_jmena(self, a, jmeno: str, trida: str):
        s = self.seznamy[a.nazev]
        shodni = s.podle_jmena(jmeno, trida)
        if not shodni:
            # Klíč z tabulky může nést třídu: 'Malá Tereza (6.C)'.
            shodni = [u for u in s.ucastnici if normalizuj(s.klic(u)) == normalizuj(jmeno)]
        if len(shodni) == 1:
            return shodni[0]
        if not shodni and not s.ma_seznam:
            z = najdi_v_registru(jmeno, trida, self.registr)
            if z is not None:
                return s.pridej_z_registru(z)
        return None

    def hotove(self, h) -> None:
        a = self.konf.podle_nazvu(h.akce)
        if a is None or a.stravne:
            zaver = _Zaver(duvod=f"hotovost: akci {h.akce!r} v akce.xlsx nenacházím")
        elif h.castka <= 0:
            zaver = _Zaver(akce=a, duvod="hotovost: chybí částka")
        else:
            u = self._ucastnik_podle_jmena(a, h.zak, h.trida)
            if u is None:
                zaver = _Zaver(akce=a, duvod=f"hotovost: žáka {h.zak!r} na seznamu "
                                             f"akce nenacházím", navrhy_zaka=[h.zak])
            else:
                zaver = _Zaver(akce=a, ucastnici=[(u, h.castka)], podle_akce=HOTOVE,
                               podle_zaka=HOTOVE)
        self._zapis(h.id, h, zaver, HOTOVE)


NAPOVEDA_OD = 3
OBECNA_SLOVA = {"kurz", "kurzu", "kurzy", "vylet", "vyletu", "vyjezd", "vyjezdu"}


def _skolni_rok(ss: str) -> bool:
    """2627 nebo 20262027: rodič napsal školní rok místo SS."""
    if len(ss) == 4 and ss.isdigit():
        return int(ss[2:]) == int(ss[:2]) + 1
    if len(ss) == 8 and ss.isdigit():
        return int(ss[4:]) == int(ss[:4]) + 1
    return False


def napoveda_neznamych_ss(v: Vysledek) -> list:
    """Neznámý SS, který se opakuje: nejspíš akce, kterou škola dala rodičům.

    Škola v září 2026 rozdala SS 4 až 7 mimo akce.xlsx a program je posílal
    do fronty jednu po druhé. Tady se sečtou a obsluha uvidí, co doplnit.
    Nic se nezařadí, jen se to řekne. Ve výstupu je číslo SS, nejčastější
    částka a slovo akce ze zprávy, nic, co by prozradilo rodinu. SS musí
    přijít aspoň ze tří různých účtů: vlastní číslo jedné rodiny (třeba
    rodné číslo) se opakuje z jednoho účtu a do výpisu nepatří.
    """
    skupiny = defaultdict(list)
    for n in v.nezarazene:
        ss = normalizuj_ss(n.platba.ss)
        if ss and n.duvod.startswith("specifický symbol nepatří"):
            skupiny[ss].append(n.platba)
    slova_akci = parovani.SLOVA_PROTI | parovani.ZKRATKY_PROTI
    rady = []
    for ss, platby in sorted(skupiny.items(), key=lambda x: (-len(x[1]), x[0])):
        if len(platby) < NAPOVEDA_OD or \
                len({p.ucet_klic for p in platby if p.ucet_klic}) < NAPOVEDA_OD:
            continue
        castka, _ = Counter(round(p.castka, 2) for p in platby).most_common(1)[0]
        slova, tvar = Counter(), {}
        for p in platby:
            # Jen čistá písmena: číslo přilepené ke slovu (23025/lyžák) ven nesmí.
            for w in re.findall(r"[^\W\d_]+", p.zprava or ""):
                n = normalizuj(w)
                if n in slova_akci:
                    slova[n] += 1
                    tvar.setdefault(n, w.lower())
        # Konkrétní slovo (lyžák) má přednost před obecným (kurz).
        presna = Counter({w: n for w, n in slova.items()
                          if w not in OBECNA_SLOVA}) or slova
        slovo = f", ve zprávě „{tvar[presna.most_common(1)[0][0]]}“" if presna else ""
        uvod = f"SS {ss} přišel {len(platby)}×, nejčastěji {castka_textem(castka)} Kč{slovo}."
        jiny_rok = next((n for n in v.nezarazene if normalizuj_ss(n.platba.ss) == ss
                         and "jiný školní rok" in n.duvod and n.navrhy_akce), None)
        if jiny_rok is not None:
            rady.append(f"{uvod} Kód akce má {jiny_rok.navrhy_akce[0]}, ale jiný školní "
                        f"rok. Záloha na příští rok potřebuje vlastní řádek v akce.xlsx, "
                        f"překlep v roce rozhodni ve frontě.")
        elif (ucebnice := next((n for n in v.nezarazene if normalizuj_ss(n.platba.ss) == ss
                                and "učebnice mají SS bez roku" in n.duvod
                                and n.navrhy_akce), None)) is not None:
            rady.append(f"{uvod} Vypadá jako SS {ucebnice.navrhy_akce[0]} ({ss[2:]}) "
                        f"s rokem; učebnice mají SS bez roku. Rozhodni ve frontě.")
        elif _skolni_rok(ss):
            pul = len(ss) // 2
            rady.append(f"{uvod} Vypadá jako školní rok {ss[:pul]}/{ss[pul:]}, ne SS akce "
                        f"(v září 2026 tak rodiče platili učebnice). Rozhodni ve frontě.")
        else:
            rady.append(f"{uvod} Když je to akce, doplň SS do akce.xlsx.")
    return rady


def pocty(v: Vysledek) -> dict:
    """Kolik plateb skončilo kde. Převody a hotovost zvlášť, bez jmen.

    Tohle je měření z docs/payments.md: podíl automaticky zařazených
    a podíl ve frontě, po střediscích.
    """
    vysledek = {"převody": Counter(), "hotovost": Counter(), "akce": Counter()}
    for id_, (kam, kdo) in v.zarazeni.items():
        druh = "hotovost" if id_.startswith("hotovost-") else "převody"
        if kam is None:
            stav = "nezařazené"
        elif kam in (STRAVNE, JINE):
            stav = kam
        else:
            stav = "akce se žákem" if kdo else "akce bez žáka"
            if druh == "převody":
                vysledek["akce"][kam] += 1
        vysledek[druh][stav] += 1
    return vysledek


def zpracuj(zaznamy, hotovost, konf, seznamy, registr, reg_obedy, pamet_obedu,
            rozhodnuti: dict | None = None, reg_obedy_tridy=None) -> Vysledek:
    """Celý rok od první platby. `zaznamy` jsou ze zdroje výpisů.

    `reg_obedy_tridy` je registr kaskády jen tříd evidence obědů; podle
    něj se poznají děti ze Stodůlek (bez něj jako dřív)."""
    rozhodnuti = rozhodnuti or {}
    par = Parovac(konf, seznamy, registr, reg_obedy, pamet_obedu, reg_obedy_tridy)
    v = par.vysledek
    # Převody i hotovost v jednom časovém sledu. Jestli žákovi ještě
    # něco zbývá, záleží na tom, co zaplatil předtím, i v hotovosti.
    sled = [(den(z.platba.datum), 0, i, z) for i, z in enumerate(zaznamy)]
    sled += [(den(h.datum), 1, i, h) for i, h in enumerate(hotovost)]
    sled.sort(key=lambda x: (x[0] is None, str(x[0]), x[1], x[2]))
    videna = set()
    for _, druh, _, x in sled:
        if druh == 1:
            par.hotove(x)
            continue
        p = x.platba
        if not p.je_prichozi:
            v.odchozich += 1
            continue
        if not konf.v_obdobi(den(p.datum)):
            v.mimo_obdobi += 1
            continue
        videna.add(x.id)
        par.banka(x, rozhodnuti)
    v.rozhodnuti_bez_platby = len(set(rozhodnuti) - videna)
    return v
