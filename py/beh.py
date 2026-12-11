"""Jeden měsíční běh: z platebního výpisu a výkazu jídelny udělá
zapsaný měsíc, frontu k dořešení a seznam dlužníků.

Tohle je místo, kde se moduly potkávají. Drží dvě pravidla:

1. **Do evidence se zapíše jen to, co je jisté.** Nespárovaná ani
   sporná platba nikomu nepřibude, dokud ji Fína nerozhodne. Radši
   ať zůstane žák chvíli v mínusu, než aby dostal cizí peníze.
2. **Paměť má přednost před kaskádou.** Co Fína jednou rozhodla,
   se znovu nehádá.
3. **Peníze nesmí zmizet.** Přiřazení na žáka, kterého evidence nezná,
   se nezapisuje, protože `Evidence.zapis_mesic` prochází jen žáky,
   které má, a cizí jméno by tiše zahodila i s částkou. Taková platba
   jde do vlastního listu ve frontě.
4. **Signál v platbě má přednost před pamětí.** Paměť ví, čí je účet,
   ne za co rodič platí. Když platba nese SS jiné akce nebo slovo
   o kurzu, rozhoduje filtr, ne paměť. Dřív šla paměť první a platba
   za lyžák od účtu, který Fína jednou potvrdila, by se započetla jako
   stravné. S Payments platí rodiče z týchž účtů obědy i akce, takže
   by to nebyla výjimka, ale pravidlo. Totéž platí pro jméno: když
   zpráva celým jménem jmenuje jiného žáka, než komu patří účet
   (sourozenci platí z jednoho), rozhodne jméno a účet se nepřeučí.
5. **Ceník má přednost před pamětí i před VS.** Částka z ceníku bez SS
   obědů a bez slova o obědech není stravné, ani když přišla s VS
   dítěte nebo z účtu, který obědy platí. V září 2026 tak prošly jako
   obědy učebnice za 537 Kč a sešity za 338 Kč.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import parovani
from akce import castka_textem
from evidence import Evidence, HRANICE_UPOMINKY
from fronta import Fronta, Pamet


@dataclass
class Vysledek:
    mesic: str
    fronta: Fronta = field(default_factory=Fronta)
    dluznici: list = field(default_factory=list)
    neznami_z_jidelny: list = field(default_factory=list)
    zapsano_plateb: int = 0
    do_fronty: int = 0
    # Kolik se komu přiřadilo. Bilance to porovnává s tím, co evidence
    # opravdu zapsala, aby se na ztracené peníze přišlo hned.
    hrazeno: dict = field(default_factory=dict)
    # Částka z ceníku -> kolikrát přišla se SS obědů. Buď rodič spletl
    # symbol (v září 2026 tři učebnice), nebo ji rodiče platí i za obědy
    # a v ceníku být nemá. Rozhoduje člověk, proto jen hlášení.
    cenik_u_obedu: dict = field(default_factory=dict)
    # Která platba šla komu (žák, datum, částka, VS, zpráva). Rozpis pro
    # detail žáka na stránce; součty za žáka jsou totéž co `hrazeno`.
    prirazene: list = field(default_factory=list)


def mesicni_beh(mesic: str, platby, odbery: dict, registr: parovani.Registr,
                evidence: Evidence, pamet: Pamet,
                hranice_upominky: float = HRANICE_UPOMINKY,
                ceny_akci=frozenset(), slova_akci=frozenset(),
                cenik=None) -> Vysledek:
    """Zpracuje jeden měsíc. `odbery` je mapa jméno žáka -> počet obědů.

    `ceny_akci` jsou předpisy akcí z konfigurace Payments. Platba, kterou
    by kaskáda přiřadila jen podle jména a která má přesně částku
    některé akce, jde mezi sporné: na ostrých výpisech 2025/26 takhle
    prošlo jako stravné osm plateb po 4 800 Kč v době, kdy se platil
    adaptační kurz za 4 800 Kč. Bez konfigurace je množina prázdná
    a běh je stejný jako dřív.

    `slova_akci` jsou slova, podle kterých Payments pozná konkrétní akci.
    Platba s VS dítěte a takovým slovem je pro obědy sporná, ale Payments
    ji zařadí, takže místo mezi sporné jde mezi vyloučené s důvodem, kam
    patří. U učebnic, které letos běží bez SS, by jinak sporné zaplavily
    frontu obědů.

    `cenik` je mapa částka -> popis z listu Ceník v akce.xlsx (pravidlo 5).
    """
    cenik = cenik or {}
    v = Vysledek(mesic=mesic)
    cenik_u_obedu = Counter()
    hrazeno = defaultdict(float)
    zname = set(evidence.zaci)

    def pripis(p, zak, castka) -> None:
        hrazeno[zak] += castka
        v.prirazene.append({
            "zak": zak, "datum": p.datum.isoformat()[:10] if getattr(p, "datum", None) else "",
            "castka": round(float(castka), 2), "vs": str(getattr(p, "vs", "") or ""),
            "zprava": str(getattr(p, "zprava", "") or "")})

    def mimo_evidenci(p, kdo) -> None:
        """Platba za obědy pro někoho, kdo na škole není."""
        jmena = ", ".join(kdo)
        v.fronta.pridej(p, duvod=f"žák už není v evidenci ({jmena})",
                        navrhy=[(j, 0.0) for j in kdo], mimo_evidenci=True)
        v.do_fronty += 1

    for p in platby:
        if not getattr(p, "je_prichozi", False):
            continue
        ucet = p.ucet_klic

        # 0. Výslovný signál v platbě (SS jiné akce, slovo o kurzu)
        #    rozhoduje dřív než paměť. Takovou platbu vyřadí kaskáda
        #    níž, stejně jako u neznámého účtu.
        verdikt = parovani.je_za_obedy(p, registr)
        vyslovne = verdikt in (parovani.NENI_OBED, parovani.NEJISTE)

        # 0a. Ceník (pravidlo 5). Výslovně vyřazenou platbu nechá filtru,
        #     ať si nese svůj důvod.
        castka = round(p.castka, 2)
        if castka in cenik:
            if p.ss == parovani.SS_OBEDY:
                if verdikt == parovani.OBED:
                    cenik_u_obedu[castka] += 1
            elif verdikt != parovani.NENI_OBED and not (
                    parovani.tokeny(f"{p.zprava} {p.jmeno_platce}")
                    & (parovani.SLOVA_PRO - parovani.SLABA_PRO)):
                kc = castka_textem(castka)
                popis = f", {cenik[castka]}" if cenik[castka] else ""
                v.fronta.pridej(p, duvod=f"{parovani.DUVOD_PAYMENTS} (částka "
                                f"{kc} Kč z ceníku{popis})", vyloucena=True)
                v.do_fronty += 1
                continue

        # 1. Paměť. Co Fína rozhodla, se znovu neposuzuje.
        #    Označení „ne-obědy" platí jen pro platbu, která sama nic
        #    neříká. Rodič, který jednou zaplatil kurz, dál platí obědy
        #    se symbolem nebo se jménem a ty se vyřadit nesmí.
        if verdikt == parovani.NEROZHODNUTO and pamet.je_znamy_neobed(ucet):
            v.fronta.pridej(p, duvod="dřív označeno jako ne-obědy", vyloucena=True)
            continue
        znamy = None if vyslovne else pamet.zak_pro_ucet(ucet)
        # Ani potvrzený účet nepřebije celé jméno jiného žáka ve zprávě,
        # ze stejného důvodu jako pravidlo 4: sourozenci platí z jednoho
        # účtu. Takovou platbu posoudí kaskáda a účet zůstane, jak je.
        proti_pameti = bool(znamy) and parovani.jmeno_proti_uctu(
            p, registr, znamy)[0] is not None
        if proti_pameti:
            znamy = None
        if znamy:
            # I potvrzený účet se prověří: žák mohl mezitím odejít.
            if znamy not in zname:
                mimo_evidenci(p, [znamy])
                continue
            pripis(p, znamy, p.castka)
            v.zapsano_plateb += 1
            continue

        # SS obědů se slovem akce je spor pro člověka, ne vyloučení.
        if verdikt == parovani.NEJISTE and slova_akci and p.ss != parovani.SS_OBEDY:
            slova = parovani.slova_platby(p)
            akce = slova & slova_akci
            if akce and not slova & (parovani.SLOVA_PRO - parovani.SLABA_PRO):
                v.fronta.pridej(p, duvod=f"{parovani.DUVOD_PAYMENTS} "
                                f"({', '.join(sorted(akce))})", vyloucena=True)
                v.do_fronty += 1
                continue

        # 2. Kaskáda.
        vysl = parovani.paruj(p, registr)
        if vysl.rozdeleni:
            # Když chybí jeden ze sourozenců, nedělí se nic. Půlka
            # částky u jednoho a půlka nikde je horší než položka
            # ve frontě.
            chybi = [z for z, _ in vysl.rozdeleni if z not in zname]
            if chybi:
                mimo_evidenci(p, chybi)
                continue
            for zak, castka in vysl.rozdeleni:
                pripis(p, zak, castka)
            v.zapsano_plateb += 1
            continue
        if vysl.zak and vysl.jistota < 0.95 and round(p.castka, 2) in ceny_akci:
            # Jen podle jména a s přesnou částkou akce. Tady nemá
            # rozhodnout skript, obědy to být můžou, ale nemusí.
            v.fronta.pridej(p, duvod=f"částka {p.castka:,.0f} Kč odpovídá akci, "
                            f"jen podle jména nerozhoduji; nejdřív se podívej "
                            f"do Payments".replace(",", " "),
                            sporna=True, navrhy=[(vysl.zak, vysl.jistota)])
            v.do_fronty += 1
            continue
        if vysl.zak:
            if vysl.zak not in zname:
                mimo_evidenci(p, [vysl.zak])
                continue
            pripis(p, vysl.zak, p.castka)
            v.zapsano_plateb += 1
            if (ucet and vysl.jistota >= 0.9
                    and not vysl.proti_uctu and not proti_pameti):
                registr.naucene.setdefault(ucet, vysl.zak)
            continue

        # 3. Co nezná, jde k Fíně. Do evidence se nezapíše nic.
        if "nejsou to obědy" in vysl.zdroj:
            v.fronta.pridej(p, duvod=vysl.zdroj, vyloucena=True)
        elif "sporné" in vysl.zdroj:
            v.fronta.pridej(p, duvod=vysl.zdroj, sporna=True, navrhy=vysl.navrhy)
        else:
            v.fronta.pridej(p, duvod=vysl.zdroj, navrhy=vysl.navrhy)
        v.do_fronty += 1

    v.hrazeno = dict(hrazeno)
    v.cenik_u_obedu = dict(cenik_u_obedu)
    v.neznami_z_jidelny = evidence.zapis_mesic(mesic, odbery=odbery, platby=hrazeno)
    v.dluznici = evidence.dluznici(hranice=hranice_upominky)
    return v
