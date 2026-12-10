"""Fronta k ručnímu dořešení a paměť rozhodnutí.

Fronta je jediné místo, kde systém mluví s Fínou. Platí dvě pravidla:

1. **Nic se tiše neztratí.** Platba, kterou systém neumí zařadit, jde
   na jeden ze tří listů, ne do koše. I vyloučené platby (kurzy, výlety)
   zůstávají viditelné a dají se vrátit zpátky.
2. **Co Fína jednou rozhodne, se příště ví samo.** Potvrzené přiřazení
   se ukládá k číslu účtu, takže druhý měsíc je fronta kratší než první.

Tři listy podle toho, co se po Fíně chce:
    k dořešení  platba za obědy, kterou neumíme přiřadit ke konkrétnímu žákovi
    sporné      signály si odporují (VS sedí, ale zpráva mluví o kurzu)
    vyloučené   nejsou to obědy; ke kontrole a případnému vrácení
"""
import json
from dataclasses import dataclass, field


@dataclass
class Polozka:
    platba: object
    duvod: str
    navrhy: list = field(default_factory=list)   # [(jméno, jistota), …]
    rozhodnuti: str = ""                          # vyplní Fína
    poznamka: str = ""                            # proč, když je to zvláštní případ

    @property
    def ucet(self) -> str:
        return getattr(self.platba, "ucet_klic", "") or ""


@dataclass
class Pamet:
    """Co už Fína jednou rozhodla.

    Ukládá se ke **číslu účtu**, ne ke jménu, protože účet se nemění
    ani když rodič příště nenapíše do zprávy nic.

    Dvě různé věci, schválně oddělené:

    - `ucet_na_zaka` je to, co rozhodla Fína. Má vyšší autoritu a běh
      se podle něj rozhodne dřív, než se vůbec spustí kaskáda.
    - `naucene` je to, na co přišla kaskáda sama při dřívějším běhu.
      Vrací se zpátky do kaskády jako jeden z jejích stupňů, takže
      pořád projde filtrem na kurzy a výlety.

    Kdyby splynuly, stal by se z automatického odhadu s jistotou 0,9
    lidský verdikt, a platba za lyžák od známého účtu by se započetla
    jako oběd.
    """
    ucet_na_zaka: dict = field(default_factory=dict)
    ucty_mimo_obedy: set = field(default_factory=set)
    naucene: dict = field(default_factory=dict)

    def potvrd_zaka(self, ucet: str, zak: str) -> None:
        if not ucet or not zak:
            return
        self.ucet_na_zaka[ucet] = zak
        # Přiřazení žáka znamená, že to obědy jsou; ruší dřívější vyloučení.
        self.ucty_mimo_obedy.discard(ucet)

    def potvrd_neni_obed(self, ucet: str) -> None:
        if not ucet:
            return
        self.ucty_mimo_obedy.add(ucet)
        self.ucet_na_zaka.pop(ucet, None)
        # I naučený odhad musí pryč, jinak by v paměti zůstal účet
        # označený zároveň jako obědy i jako ne-obědy.
        self.naucene.pop(ucet, None)

    def zapamatuj_naucene(self, mapa: dict) -> int:
        """Uloží, co se kaskáda naučila během běhu.

        Bez tohohle kroku znalost s koncem běhu zmizela a každý měsíc
        začínal nastudeno. První přiřazení vyhrává, stejně jako uvnitř
        běhu. Vrací počet nově přibylých účtů.
        """
        pred = len(self.naucene)
        for ucet, zak in mapa.items():
            if ucet and zak and not self.je_znamy_neobed(ucet):
                self.naucene.setdefault(ucet, zak)
        return len(self.naucene) - pred

    def uklid(self, aktualni_zaci) -> list:
        """Zahodí přiřazení na žáky, kteří už ve škole nejsou.

        Volá se při přechodu školního roku. Maturanti odejdou a jejich
        rodiče často platí dál za mladšího sourozence — bez úklidu by
        se jeho platba přiřadila tomu, kdo už odmaturoval.

        Vrací jména, která vypadla, ať je vidět, co se stalo.
        """
        from normalizace import normalizuj

        zname = {normalizuj(z) for z in aktualni_zaci}
        vypadlo = []
        for mapa in (self.ucet_na_zaka, self.naucene):
            for ucet, zak in list(mapa.items()):
                if normalizuj(zak) not in zname:
                    vypadlo.append(zak)
                    del mapa[ucet]
        return vypadlo

    def zak_pro_ucet(self, ucet: str):
        return self.ucet_na_zaka.get(ucet)

    def je_znamy_neobed(self, ucet: str) -> bool:
        return ucet in self.ucty_mimo_obedy

    def do_json(self) -> str:
        return json.dumps(
            {"ucet_na_zaka": self.ucet_na_zaka,
             "ucty_mimo_obedy": sorted(self.ucty_mimo_obedy),
             "naucene": self.naucene},
            ensure_ascii=False, indent=2,
        )

    @classmethod
    def z_json(cls, text: str) -> "Pamet":
        d = json.loads(text)
        return cls(ucet_na_zaka=dict(d.get("ucet_na_zaka", {})),
                   ucty_mimo_obedy=set(d.get("ucty_mimo_obedy", [])),
                   naucene=dict(d.get("naucene", {})))


@dataclass
class Fronta:
    k_doreseni: list = field(default_factory=list)
    sporne: list = field(default_factory=list)
    vyloucene: list = field(default_factory=list)
    # Platba za obědy pro žáka, který na škole není. Typicky rodič
    # maturanta zapomněl zrušit trvalý příkaz. Není to „nejsou to
    # obědy", obědy to jsou; jen je nemá kdo sníst a peníze se nejspíš
    # budou vracet.
    mimo_evidenci: list = field(default_factory=list)

    def pridej(self, platba, duvod: str, navrhy=None,
               sporna: bool = False, vyloucena: bool = False,
               mimo_evidenci: bool = False) -> Polozka:
        p = Polozka(platba=platba, duvod=duvod, navrhy=list(navrhy or []))
        if vyloucena:
            self.vyloucene.append(p)
        elif mimo_evidenci:
            self.mimo_evidenci.append(p)
        elif sporna:
            self.sporne.append(p)
        else:
            self.k_doreseni.append(p)
        return p

    @property
    def vse(self) -> list:
        return (self.k_doreseni + self.sporne + self.vyloucene
                + self.mimo_evidenci)

    def zapis_do_pameti(self, pamet: Pamet) -> int:
        """Vezme, co Fína vyplnila, a uloží to pro příští běh.

        U vyloučených platí obojí směr: když nechá prázdno, potvrzuje
        vyloučení; když napíše žáka, říká že to obědy jsou a vrací je
        zpátky do evidence.
        """
        zapsano = 0
        for p in self.k_doreseni + self.sporne:
            if p.rozhodnuti.strip():
                pamet.potvrd_zaka(p.ucet, p.rozhodnuti.strip())
                zapsano += 1
        for p in self.vyloucene:
            if p.rozhodnuti.strip():
                pamet.potvrd_zaka(p.ucet, p.rozhodnuti.strip())
            else:
                pamet.potvrd_neni_obed(p.ucet)
            zapsano += 1
        # U plateb mimo evidenci se prázdno nezapisuje. Vyloučit je
        # nelze (obědy to jsou) a přiřadit taky ne (žák tu není), takže
        # se příště objeví znovu. To je záměr: peníze, které tu nemají
        # co dělat, zůstanou na očích, dokud je někdo nevrátí.
        for p in self.mimo_evidenci:
            if p.rozhodnuti.strip():
                pamet.potvrd_zaka(p.ucet, p.rozhodnuti.strip())
                zapsano += 1
        return zapsano
