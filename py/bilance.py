"""Účetní rovnice běhu.

Každá příchozí platba musí někde skončit: zapsaná u žáka, ve frontě
k dořešení, mezi spornými, vyloučená, nebo v listu žáků, kteří na
škole už nejsou. Když se počty nebo částky
nesejdou, něco se cestou ztratilo.

Tahle kontrola nemá odhalit chybu v párování (že platba patří jinému
žákovi), ale chybu v mechanice (že platba zmizela úplně). Ta druhá je
zákeřnější, protože se na ni nepřijde pohledem na výsledek.
"""
from dataclasses import dataclass, field


def chibi_kc(pocet_obedu: int, sazba: int = 52) -> int:
    return abs(pocet_obedu) * sazba


@dataclass
class Bilance:
    mesic: str
    prichozich: int = 0
    castka_prichozi: float = 0.0
    zapsano: int = 0
    ve_fronte: int = 0
    obedu_z_vykazu: int = 0
    obedu_v_evidenci: int = 0
    castka_prirazena: float = 0.0
    castka_v_evidenci: float = 0.0
    problemy: list = field(default_factory=list)

    @property
    def sedi(self) -> bool:
        return not self.problemy

    def shrnuti(self) -> str:
        radky = [f"Kontrola za {self.mesic}:"]
        radky.append(f"  příchozích plateb: {self.prichozich} "
                     f"({self.castka_prichozi:,.0f} Kč)".replace(",", " "))
        radky.append(f"  z toho zapsáno: {self.zapsano}, ve frontě: {self.ve_fronte}")
        if self.obedu_z_vykazu:
            radky.append(f"  obědů z výkazu: {self.obedu_z_vykazu}, "
                         f"v evidenci: {self.obedu_v_evidenci}")
        radky.append("  ✅ všechno sedí" if self.sedi else "  ⚠ NESEDÍ:")
        radky += [f"     {p}" for p in self.problemy]
        return "\n".join(radky)


def zkontroluj(platby, vysledek, evidence, mesic: str,
               odbery: dict | None = None,
               obedu_ve_vykazu: int | None = None) -> Bilance:
    """Ověří, že se v běhu nic neztratilo.

    `odbery` je to, co se zapisovalo, `obedu_ve_vykazu` celkový počet
    z výkazu **před** filtrováním. Bez toho druhého kontrola nevidí
    obědy žáků, kteří v registru nejsou: porovnávala by filtrovaný
    vstup proti sobě samému a vždycky by seděla.
    """
    prichozi = [p for p in platby if getattr(p, "je_prichozi", False)]
    fronta = vysledek.fronta
    # Všechny listy fronty, i „Žák tu už není“. Ten přibyl později
    # a bez něj kontrola falešně hlásila nesoulad.
    ve_fronte = len(fronta.vse)

    b = Bilance(
        mesic=mesic,
        prichozich=len(prichozi),
        castka_prichozi=round(sum(p.castka for p in prichozi), 2),
        zapsano=vysledek.zapsano_plateb,
        ve_fronte=ve_fronte,
    )

    # Peníze, ne jen počty. Platba přiřazená ke jménu mimo evidenci se
    # počítá jako zapsaná, ale její koruny nikde neskončí; na počtech
    # se to nepozná.
    prirazene = getattr(vysledek, "hrazeno", None)
    if prirazene:
        b.castka_prirazena = round(sum(prirazene.values()), 2)
        b.castka_v_evidenci = round(sum(
            z.mesice[mesic].hrazeno for z in evidence.zaci.values()
            if mesic in z.mesice
        ), 2)
        if abs(b.castka_prirazena - b.castka_v_evidenci) >= 0.01:
            chybi = b.castka_prirazena - b.castka_v_evidenci
            b.problemy.append(
                f"peníze se neshodují: běh přiřadil "
                f"{b.castka_prirazena:,.0f} Kč, evidence nese "
                f"{b.castka_v_evidenci:,.0f} Kč (rozdíl {chybi:,.0f} Kč). "
                f"Ty platby nikomu nepřipadly.".replace(",", " ")
            )

    if b.zapsano + b.ve_fronte != b.prichozich:
        b.problemy.append(
            f"platby se neshodují: {b.prichozich} příchozích, ale "
            f"{b.zapsano} zapsaných + {b.ve_fronte} ve frontě "
            f"= {b.zapsano + b.ve_fronte}"
        )

    if odbery is not None:
        b.obedu_z_vykazu = (obedu_ve_vykazu if obedu_ve_vykazu is not None
                            else sum(odbery.values()))
        b.obedu_v_evidenci = sum(
            z.mesice[mesic].odebrano for z in evidence.zaci.values()
            if mesic in z.mesice
        )
        if b.obedu_z_vykazu != b.obedu_v_evidenci:
            chybi = b.obedu_z_vykazu - b.obedu_v_evidenci
            b.problemy.append(
                f"obědy se neshodují: výkaz {b.obedu_z_vykazu}, evidence "
                f"{b.obedu_v_evidenci} (rozdíl {chybi}). Ty obědy nikomu "
                f"nepřipadly, takže je za ně o {chibi_kc(chybi)} Kč "
                f"nižší předpis než fakturace od jídelny."
            )
    return b
