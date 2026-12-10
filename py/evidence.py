"""Měsíční evidence stravného.

Evidence je **kumulativní**: každý běh přičte k předchozímu stavu platby
a odběry za právě uzavřený měsíc. Počáteční stav k 31. 8. sestaví Fína
ručně (vypořádání června a prázdnin), od září se navazuje strojově.

Proto musí umět svůj vlastní stav uložit a zase načíst — bez toho by
příští měsíc nebylo na co navázat a stav by se zadával ručně, což je
přesně ta bolest, kterou řešení odstraňuje.

Výpočet odpovídá kartičkám, které Fína posílá rodičům, ověřeno na dvou
reálných případech do koruny:
    Kč      = odebráno ks × sazba
    rozdíl  = hrazeno − Kč        (měsíční, ne kumulativní)
    celkem  = počáteční zůstatek + součet měsíčních rozdílů
"""
import json
import re
from pathlib import Path

from normalizace import normalizuj, tokeny
from dataclasses import asdict, dataclass, field

MESICE = ["září", "říjen", "listopad", "prosinec", "leden",
          "únor", "březen", "duben", "květen", "červen"]
SAZBA_KC = 52          # potvrzeno z kartiček i z výkazů jídelny
# Pod tuhle částku se upomínka neposílá. Do 2. 11. 2026 to bylo 100 Kč,
# Jiří ji zvedl na 400 Kč, aby se nepřipomínalo pár obědů.
HRANICE_UPOMINKY = 400
# Stav evidence obědů ve složce vystupy (spust.STAV a ostatní moduly).
SOUBOR_STAVU = "stav-2026-27.json"


@dataclass
class MesicniZaznam:
    odebrano: int = 0
    kc: int = 0
    hrazeno: float = 0.0
    rozdil: float = 0.0


@dataclass
class StavZaka:
    jmeno: str
    trida: str = ""
    pocatecni_zustatek: float = 0.0
    mesice: dict = field(default_factory=dict)

    @property
    def celkem(self) -> float:
        return self.pocatecni_zustatek + sum(m.rozdil for m in self.mesice.values())

    @property
    def dluh(self) -> float:
        """Kolik dluží, kladné číslo. Nula, když je na nule nebo v plusu."""
        return max(0.0, -self.celkem)


@dataclass
class Evidence:
    sazba: int = SAZBA_KC
    zaci: dict = field(default_factory=dict)
    zapsane_mesice: list = field(default_factory=list)

    def pridej_zaka(self, zak: StavZaka) -> str:
        """Vloží žáka a vrátí klíč, pod kterým je v evidenci vedený.

        Jmenovci dostanou klíč se třídou. Bez toho by dva žáci téhož
        jména sdíleli jeden zůstatek a nikdo by si toho nevšiml, což
        je horší než hlášená chyba. V registru je jeden takový pár.
        """
        klic = zak.jmeno
        stavajici = self.zaci.get(klic)
        if stavajici is not None and stavajici.trida != zak.trida:
            # Přejmenovat i toho, kdo tu byl dřív, ať jsou oba stejně.
            self.zaci.pop(klic)
            self.zaci[f"{stavajici.jmeno} ({stavajici.trida})"] = stavajici
            klic = f"{zak.jmeno} ({zak.trida})"
        self.zaci[klic] = zak
        return klic

    def stav(self, jmeno: str) -> StavZaka:
        return self.zaci[jmeno]

    def zapis_mesic(self, mesic: str, odbery: dict, platby: dict) -> list:
        """Zapíše jeden měsíc a vrátí jména z odběrů, která nezná.

        Neznámé jméno se nesmí tiše zahodit: znamenalo by to oběd, který
        nikomu nepřipadne, a rozdíl proti fakturaci od jídelny.
        """
        if mesic not in MESICE:
            raise ValueError(f"Neznámý měsíc: {mesic}")
        if mesic in self.zapsane_mesice:
            raise ValueError(f"Měsíc {mesic} už je zapsaný, dvojí zápis by "
                             f"započetl platby dvakrát")

        # Zápis prochází jen žáky, které evidence zná, takže platba na
        # cizí jméno by se i s částkou tiše zahodila. Běh to hlídá sám
        # (jde do frontu jako 'mimo evidenci'), tohle je pojistka pro
        # případ, že by ho někdo obešel.
        cizi = sorted(set(platby) - set(self.zaci))
        if cizi:
            raise ValueError(
                f"Platby pro žáky, které evidence nezná: {', '.join(cizi)}. "
                f"Zapsat je nejde a zahodit se nesmí."
            )

        for jmeno, zak in self.zaci.items():
            odebrano = int(odbery.get(jmeno, 0))
            hrazeno = float(platby.get(jmeno, 0))
            kc = odebrano * self.sazba
            zak.mesice[mesic] = MesicniZaznam(
                odebrano=odebrano, kc=kc, hrazeno=hrazeno, rozdil=hrazeno - kc
            )

        self.zapsane_mesice.append(mesic)
        return [j for j in odbery if j not in self.zaci]

    def najdi_zaka(self, jmeno: str):
        """Klíč žáka v evidenci podle jména z výkazu jídelny.

        Jídelna vede některé žáky s prostředním jménem („Brožová Anna
        Adéla"), zatímco Bakaláři je mají kratší. Přesná shoda takové
        žáky mine a jejich obědy skončí v `nesedici-jmena`: škola je
        jídelně zaplatí, ale nikomu je nenaúčtuje.

        Volnější párování je ale nebezpečné, špatně přiřazený oběd se
        naúčtuje cizímu dítěti. Povolují se proto jen podmnožiny: jméno
        z evidence je částí jména z výkazu (červen: 6 ze 14 nesedících),
        nebo naopak jídelna vynechala slovo z Bakalářů (září: 3 z 10).
        Kandidát musí být v obou směrech dohromady právě jeden.
        """
        slova = tokeny(jmeno)
        if not slova:
            return None
        for klic, zak in self.zaci.items():
            if normalizuj(zak.jmeno) == normalizuj(jmeno):
                return klic
        # Slovo navíc smí mít jedna strana: jídelna (prostřední jméno),
        # nebo Bakaláři (druhé jméno či příjmení, které jídelna vynechá;
        # v září 2026 tři z deseti nesedících). Ve výkazu ale musí zůstat
        # aspoň dvě slova a kandidát v obou směrech dohromady jediný.
        stejna = [k for k, z in self.zaci.items() if tokeny(z.jmeno) == slova]
        if len(stejna) == 1:
            return stejna[0]   # stejná slova, jen jiné pořadí
        kandidati = [k for k, z in self.zaci.items()
                     if tokeny(z.jmeno) and (tokeny(z.jmeno) <= slova
                                             or (len(slova) >= 2 and slova <= tokeny(z.jmeno)))]
        return kandidati[0] if len(kandidati) == 1 else None

    def doplni_nove(self, zaci_z_registru) -> list:
        """Přidá žáky, kteří jsou v registru, ale evidence je nezná.

        Nastoupí-li někdo během roku, nemá počáteční zůstatek a začíná
        na nule. Bez tohohle by mu kaskáda platbu přiřadila, evidence
        ho neznala a platba by spadla do listu „Žák tu už není", což
        je pravý opak toho, co se stalo.

        **Přejmenovaný žák se nepřidává.** Když někdo z evidence zmizel
        z registru a zároveň se v registru objevil někdo s podobným
        jménem, je to skoro jistě přejmenování (vdala se, opravil se
        překlep), ne nový žák. Přidat ho by znamenalo dva záznamy
        s rozděleným zůstatkem, přesně jak se to stalo při zakládání
        školního roku, kdy tak vzniklo šest duplicit.

        `zaci_z_registru` je seznam dvojic (jméno, třída). Vrací
        (přibyli, nejistí): druhý seznam jsou dvojice k rozhodnutí
        člověkem, které se **nepřidaly**.
        """
        v_registru = {normalizuj(j) for j, _ in zaci_z_registru}
        # Porovnává se jméno žáka, ne klíč evidence. Jmenovci mají
        # v klíči navíc třídu ('Malá Tereza (6.C)'), zatímco registr
        # je vede oba prostě jako 'Malá Tereza'.
        zname = {normalizuj(z.jmeno) for z in self.zaci.values()}
        # Žáci, kteří z registru vypadli. Přejmenování se pozná tím,
        # že se současně s příchodem někoho nového někdo jiný ztratil.
        zmizeli = [z.jmeno for z in self.zaci.values()
                   if normalizuj(z.jmeno) not in v_registru]

        pribyli, nejisti = [], []
        for jmeno, trida in zaci_z_registru:
            if normalizuj(jmeno) in zname:
                continue
            slova = tokeny(jmeno)
            podobny = next((j for j in zmizeli if tokeny(j) & slova), None)
            if podobny:
                nejisti.append(f"{jmeno} (v evidenci je {podobny}, "
                               f"z registru zmizel)")
                continue
            self.pridej_zaka(StavZaka(jmeno=jmeno, trida=trida,
                                      pocatecni_zustatek=0.0))
            zname.add(normalizuj(jmeno))
            pribyli.append(jmeno)
        return pribyli, nejisti

    def pripis_platby(self, mesic: str, platby: dict) -> None:
        """Přičte platby do už zapsaného měsíce.

        Tudy se do evidence dostane to, co Fína rozhodne ve frontě.
        Běh měsíce proběhl dřív a zapsat ho podruhé nejde, protože by
        se všechno započetlo dvakrát; tady se jen přidají peníze
        k tomu, co už u žáka je.

        Odběry se nemění, ty přišly z výkazu od jídelny a rozhodnutí
        o platbě s nimi nemá co dělat.
        """
        if mesic not in self.zapsane_mesice:
            raise ValueError(
                f"Měsíc {mesic} ještě není zapsaný, není k čemu přičítat.")
        cizi = sorted(set(platby) - set(self.zaci))
        if cizi:
            raise ValueError(
                f"Platby pro žáky, které evidence nezná: {', '.join(cizi)}. "
                f"Zapsat je nejde a zahodit se nesmí."
            )
        for jmeno, castka in platby.items():
            zaznam = self.zaci[jmeno].mesice.setdefault(mesic, MesicniZaznam())
            zaznam.hrazeno += float(castka)
            zaznam.rozdil = zaznam.hrazeno - zaznam.kc

    def pripis_obedy(self, mesic: str, odbery: dict) -> None:
        """Přičte obědy do už zapsaného měsíce.

        Tudy přijdou obědy žáků, které jídelna napsala jinak a obsluha
        je v sešitu nesedících jmen přiřadila. Platby se nemění.
        """
        if mesic not in self.zapsane_mesice:
            raise ValueError(
                f"Měsíc {mesic} ještě není zapsaný, není k čemu přičítat.")
        cizi = sorted(set(odbery) - set(self.zaci))
        if cizi:
            raise ValueError(
                f"Obědy pro žáky, které evidence nezná: {', '.join(cizi)}.")
        for jmeno, pocet in odbery.items():
            zaznam = self.zaci[jmeno].mesice.setdefault(mesic, MesicniZaznam())
            zaznam.odebrano += int(pocet)
            zaznam.kc = zaznam.odebrano * self.sazba
            zaznam.rozdil = zaznam.hrazeno - zaznam.kc

    def dluznici(self, hranice: float = HRANICE_UPOMINKY) -> list:
        """Žáci s nedoplatkem od hranice výš, seřazení od největšího."""
        return sorted(
            (z for z in self.zaci.values() if z.dluh >= hranice),
            key=lambda z: -z.dluh,
        )

    def preplatky(self, hranice: float = 0.01) -> list:
        """Žáci v plusu. Řeší se jednou ročně na konci školního roku."""
        return sorted(
            (z for z in self.zaci.values() if z.celkem >= hranice),
            key=lambda z: -z.celkem,
        )

    # ── uložení a načtení stavu ──────────────────────────────────────
    def do_json(self) -> str:
        return json.dumps(
            {
                "sazba": self.sazba,
                "zapsane_mesice": self.zapsane_mesice,
                "zaci": [asdict(z) for z in self.zaci.values()],
            },
            ensure_ascii=False, indent=2,
        )

    @classmethod
    def z_json(cls, text: str) -> "Evidence":
        data = json.loads(text)
        e = cls(sazba=data.get("sazba", SAZBA_KC),
                zapsane_mesice=list(data.get("zapsane_mesice", [])))
        for zd in data.get("zaci", []):
            mesice = {m: MesicniZaznam(**z) for m, z in zd.get("mesice", {}).items()}
            e.pridej_zaka(StavZaka(
                jmeno=zd["jmeno"], trida=zd.get("trida", ""),
                pocatecni_zustatek=zd.get("pocatecni_zustatek", 0.0),
                mesice=mesice,
            ))
        return e


def rozpoznej_mesic(text) -> str | None:
    """Měsíc napsaný rukou, s háčky i bez nich: 'rijen' je 'říjen'.

    Doresit frontu.bat radí psát bez háčků, protože konzole Windows je
    z klávesnice často rozsype. Vrací jen měsíce školního roku.
    """
    hledany = normalizuj(str(text or ""))
    return next((m for m in MESICE if normalizuj(m) == hledany), None) if hledany else None


def mesic_z_textu(text) -> str | None:
    """Vytáhne školní měsíc z textu, typicky z období na výkazu jídelny.

    Slouží k tomu, aby měsíc nikdo nemusel psát s háčky. Vrací jen
    měsíce školního roku: 'červenec 2026' není 'červen', ačkoli ho má
    jako předponu, a prázdniny jsou navíc už v počátečním stavu.
    """
    if not text:
        return None
    slova = re.findall(r"[^\W\d_]+", str(text).lower(), flags=re.UNICODE)
    return next((m for m in MESICE if m in slova), None)


def tridy_ze_stavu(data):
    """Třídy, které vedou obědy (Klamovka), podle stavu evidence ve `data/vystupy`.

    Payments podle nich pozná děti ze Stodůlek, kde obědy vede jídelna
    (otázky 15 a 16 v docs/payments.md). Bez stavu nebo bez jediné
    třídy vrací None a Payments se chovají jako dřív.
    """
    cesta = Path(data) / "vystupy" / SOUBOR_STAVU
    if not cesta.exists():
        return None
    ev = Evidence.z_json(cesta.read_text(encoding="utf-8"))
    tridy = {z.trida for z in ev.zaci.values() if z.trida and str(z.trida).strip()}
    return tridy or None
