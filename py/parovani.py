"""Párování bankovních plateb k žákům.

Kaskáda jde od nejtvrdších identifikátorů po nejměkčí. Platba propadává
dolů, dokud nenajde žáka; co propadne až dolů, jde do fronty.

Cíl není nula ručních zásahů, ale aby jich každý měsíc bylo míň než
minulý, protože naučená mapa účtů roste. Falešně přiřazená platba je
v účetnictví horší než položka ve frontě, takže se nikdy nepřiřazuje
na základě samotné shody příjmení.
"""
# Anotace se nevyhodnocují při načtení modulu, takže smí odkazovat
# na třídu definovanou níž. Bez tohohle spadl balíček na Windows:
# vývoj běží na Pythonu 3.14, kde je to líné samo od sebe, ale
# přibalený Python je 3.13, kde se anotace vyhodnotí hned.
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from normalizace import (normalizuj, shoda, stejne_prijmeni, tokeny,
                         zaklad_prijmeni)

SS_OBEDY = "402015"      # zavedla Fína 2. 9. 2026

# Školní účet přijímá i platby za kurzy a výlety a rodiče u nich uvádějí
# jméno dítěte stejně jako u obědů. Bez těchhle slov se platba za
# adaptační kurz započítá jako stravné, což jde vidět v datech:
# 'adaptacni' se vyskytlo u 11 plateb, které kaskáda spolkla jako obědy.
# 'nedoplatek' a 'doplatek' píší rodiče, když reagují na upomínku;
# v datech jde o 15 plateb s průměrem kolem 1 200 Kč, tedy obědy.
SLOVA_PRO = {"obed", "obedy", "obedu", "stravne", "strava", "stravovani",
             "jidelna", "jidelnu", "jidelne", "klamovka", "klamovce",
             "nedoplatek", "doplatek", "preplatek"}
# Slabá slova: o obědech svědčí, jen když zpráva nemluví o akci.
# „Doplatek za lyžák" je doplatek akce; s VS dítěte by jinak prošel jako
# stravné. Na výpisech 2025/26 se to netýká ani jedné platby.
SLABA_PRO = {"nedoplatek", "doplatek", "preplatek"}
# Seznam plateb na školním účtu pro 2026/27 dodala paní Jindřichová
# na schůzce 7. 9.: adaptační kurz, učebnice, lyžařský kurz I a II,
# vodácký kurz I a II, skialpinismus, cyklisticko-turistický kurz,
# výjezd Marktredwitz a výjezd Córdoba. Do té doby filtr znal jen část,
# takže platba za vodácký kurz nebo výjezd mohla při shodě jména
# připadnout dítěti jako zaplacené stravné.
SLOVA_PROTI = {"kurz", "kurzu", "kurzy", "adaptacni", "cyklisticky",
               "lyzarsky", "vylet", "vyletu", "skolne", "exkurze",
               "divadlo", "ucebnice", "krouzek", "tabor", "ubytovani",
               "vodacky", "vodacke", "vodacka",
               "skialpinismus", "skialpovy", "skialp", "skialpy",
               "harrachov", "turisticky", "turisticke",
               "vyjezd", "vyjezdu", "marktredwitz", "cordoba",
               # Hovorové a zkrácené tvary ze vzoru akcí pro Payments
               # (akce.VZOR). Payments bere za hranici s obědy tenhle pevný
               # seznam, takže slovo, které tu chybí, by u platby bez SS
               # nechalo platbu obědům. Na výpisech 2025/26 se změnila
               # jediná platba z 1 159: 'adaptak', tedy adaptační kurz.
               "adaptak", "adaptacniho", "ucebnic", "lyzak", "lyzarak",
               "lyze", "vodak", "cyklisticko", "cyklokurz", "kordoba",
               # Měřeno 20. 11. 2026 na ostrých výpisech 9/2025 až 8/2026:
               # žádná z 1 159 příchozích plateb tyto tvary nemá,
               # tedy se z obědů nic nepřesune.
               "imatrikulace", "imatrikulaci", "imatrikulacni",
               # Září 2026, porovnání s Fíniným seznamem (9. 10.): program
               # připsal jako obědy učebnice, pracovní sešity, zájezd do
               # Polska, kariérové koučování a Klub mladého diváka. Slova
               # jsou ze zpráv těch plateb. Na výpisech 2025/26 a září
               # změní verdikt u 17 plateb (16 ze září), žádná nemá slovo
               # o obědech ani SS obědů. S VS dítěte jsou sporné, jako
               # každé slovo z tohohle seznamu. 'zaloha' tu chybí schválně: v září s ní přišla
               # i platba za obědy.
               "ucebn", "uceb", "cebnice", "ucebnicecjl", "cvicebnice",
               "sesit", "sesity", "sesitu", "pracovni", "pracovnisesity",
               "prac", "cestina", "cesky", "jazyk", "books", "studijni",
               "pomucky", "polsko", "krakow", "osvetim", "klub", "mladych",
               "divaku", "mladychdivaku", "karierove", "koucovani",
               # Zpětné měření akcí 20. 11. 2026: Terezín (SS 10), Krakov
               # česky u Osvětimi (filtr znal jen polské „krakow“)
               # a Chorvatsko u vodáku II. Na výpisech 9/2025 až 8/2026
               # a září 2026 je nemá žádná platba, z obědů se nepřesune nic.
               "terezin", "krakov", "chorvatsko",
               # Slovo z řádku Učebnice ČJL v akce.xlsx (21. 10. 2026), na
               # které Payments 2. 11. varoval. Na výpisech 2025/26, září
               # a říjnu 2026 je v jediné platbě (září, učebnice), kterou
               # vyřadilo už jiné slovo, takže se nezmění žádný verdikt.
               "cestiny",
               # Říjen 2026: 4 000 Kč bez SS s VS žáka a zprávou
               # „příjmení, skialpi“ se započetlo jako stravné (rodina se
               # ptala, odkud je na účtu dítěte navíc). Na výpisech 9/2025
               # až 10/2026 (2 100 příchozích) má „skialpi“ jen tahle
               # platba a „skialpinismu“ pět plateb, všechny za kurz
               # (tři s SS kurzu, dvě se slovem kurz), žádná za obědy.
               "skialpi", "skialpinismu"}

# Zkratky, které se hledají jen ve zprávě pro příjemce, ne ve jménu
# plátce: "AK" je tam spíš advokátní kancelář než adaptační kurz.
# Obědy to nejsou nikdy, ani s VS žáka (Jiří a Fína 7. 10. 2026).
# Září 2026: šest plateb za adaptační kurz psaných jen AK a jedna za
# Klub mladého diváka (KMD) skončily ve frontě obědů. Na výpisech
# 2025/26 a září 2026 přeřadí 68 plateb: AK vždy 3 000 až 6 000 Kč
# (cena kurzu), KMD do 3 000 Kč, žádná se slovem o obědech ani SS obědů.
# Zkratky učebnic ze září 2026 (ČJ, ČJL a překlep ČLJ, ZSV, PS jako
# pracovní sešit, XPS, UČ) a KDM, překlep KMD. Na výpisech 2025/26
# a září změní verdikt u 104 plateb, všechny ze září, 199 až 827 Kč,
# žádná se slovem o obědech ani SS obědů.
ZKRATKY_UCEBNIC = {"cj", "cjl", "clj", "zsv", "ps", "xps", "uc"}
ZKRATKY_PROTI = {"ak", "kmd", "kdm"} | ZKRATKY_UCEBNIC

# Výsledky filtru. Čtyři stavy, ne tři: mezi „je to oběd" a „není"
# je ještě „signály si odporují". Tam nemá rozhodovat skript, ale
# člověk ve frontě.
OBED = "obed"
NENI_OBED = "neni_obed"
NEJISTE = "nejiste"            # konflikt signálů, k ručnímu posouzení
NEROZHODNUTO = "nerozhodnuto"  # žádné vodítko, rozhodne běžná kaskáda
# Důvod vyloučení, který stojí na signálu v samotné platbě (SS jiné
# akce, slovo o kurzu). Dořešení fronty podle něj pozná, že prázdné
# políčko u takové platby neříká nic o účtu, viz dores.py.
DUVOD_NENI_OBED = "nejsou to obědy (kurz nebo výlet)"
DUVOD_PAYMENTS = "patří do Payments"   # za ním následuje název akce
PRAH_NAVRHU = 0.60       # pod tímhle se ani nenavrhuje
# Žádná z 957 spárovaných plateb za školní rok nepřesáhla 6 000 Kč,
# zatímco nespárované šly až do milionu. Vyšší částka je skoro jistě
# něco jiného než obědy, takže ji měkké signály nesmí přiřadit samy.
STROP_MEKKYCH = 6000.0
TRIDA = re.compile(r"\b(\d\.\s?[A-ZÁČĎÉĚÍŇÓŘŠŤÚŮÝŽ])\b")
DELKA_UNIKATNIHO = 4     # kratší shody bývají zkratky, ne jména


# Krátká příjmení jako 'Le' nebo 'Vu' jsou běžná, takže stačí jedno
# malé písmeno. Dvě velká slova za sebou jsou dost silný signál samy.
JMENO_VE_ZPRAVE = re.compile(
    r"\b([A-ZÁČĎÉĚÍŇÓŘŠŤÚŮÝŽ][a-zá-žäöüß]+)\s+"
    r"([A-ZÁČĎÉĚÍŇÓŘŠŤÚŮÝŽ][a-zá-žäöüß]+)\b"
)


def jmeno_ze_zpravy(zprava: str):
    """Vytáhne ze zprávy dvojici slov, která vypadá jako jméno.

    Slouží jen jako návrh do fronty, nikdy k automatickému přiřazení.
    Klíčová slova o obědech a kurzech se přeskakují, ať se jako jméno
    nenabídne 'Obedy Klamovka'.
    """
    for a, b in JMENO_VE_ZPRAVE.findall(zprava or ""):
        if {a.lower(), b.lower()} & (SLOVA_PRO | SLOVA_PROTI):
            continue
        if {normalizuj(a), normalizuj(b)} & (SLOVA_PRO | SLOVA_PROTI):
            continue
        return f"{a} {b}"
    return None


def _prijmeni_skoly(registr: Registr):
    """Kolik žáků nese který základ příjmení. Počítá se jednou za registr.

    Příjmení je první slovo zápisu, protože registr z Bakalářů má tvar
    'Příjmení Jméno'. Na rozdíl od `_pocet_zaku_se_slovem` se nedívá
    na křestní jména, takže 'Anh' zůstane křestním jménem, i když ho
    někdo jiný nosí jako příjmení.
    """
    hotovo = getattr(registr, "_zaklady_prijmeni", None)
    if hotovo is None:
        hotovo = Counter(zaklad_prijmeni(normalizuj(z).split()[0])
                         for z in registr.zaci if normalizuj(z).split())
        registr._zaklady_prijmeni = hotovo
    return hotovo


def _je_unikatni_prijmeni(slovo: str, registr: Registr) -> bool:
    """Slovo je příjmením právě jednoho žáka v celé škole."""
    return _prijmeni_skoly(registr).get(zaklad_prijmeni(slovo), 0) == 1


def _pouzitelne_slovo(slovo: str, registr: Registr) -> bool:
    """Smí tohle slovo vůbec vstoupit do párování?

    Krátká slova se zahazují, protože 'za', 'ob' nebo '6a' se ve
    zprávách válí běžně. Výjimkou je slovo, které je příjmením právě
    jednoho žáka: bez ní je dítě s dvouznakovým příjmením pro systém
    neviditelné a jeho platby padají do fronty každý měsíc.
    """
    return len(slovo) > 2 or _je_unikatni_prijmeni(slovo, registr)


def _pocet_zaku_se_slovem(slovo: str, registr: Registr) -> int:
    """Kolik žáků v registru nese tohle příjmení, včetně druhého rodu.

    Počítá se přes základ příjmení, takže 'Novák' a 'Nováková' se
    berou jako jedno příjmení a takové slovo pak není unikátní.
    """
    return sum(
        1 for z in registr.zaci
        if any(stejne_prijmeni(slovo, t) for t in tokeny(z))
    )


def tridy_v_textu(text: str) -> set:
    return {m.replace(" ", "").upper() for m in TRIDA.findall(text or "")}


@dataclass
class Registr:
    zaci: list = field(default_factory=list)
    vs_na_zaka: dict = field(default_factory=dict)
    tridy: dict = field(default_factory=dict)          # jméno -> [třída, …]
    rodice_na_zaky: dict = field(default_factory=dict)  # rodič -> [žák, …]
    ucet_na_zaka: dict = field(default_factory=dict)    # z externího zdroje
    # Účty, na které kaskáda přišla sama při dřívějším běhu. Nese je
    # Pamet, sem se nalévají před během a po něm se odsud vybírají.
    # Rozhodnutí Fíny jsou jinde a řeší se dřív, viz beh.mesicni_beh.
    naucene: dict = field(default_factory=dict)
    # Slova akcí z konfigurace Payments (akce.xlsx), která nejsou ve
    # SLOVA_PROTI. Akce přidaná příští rok by jinak platbu se svým
    # slovem pustila k obědům a při shodě VS by se započetla jako
    # stravné. Bez konfigurace je prázdné a filtr je stejný jako dřív.
    slova_proti_navic: frozenset = field(default_factory=frozenset)


@dataclass
class Vysledek:
    platba: object
    zak: str | None
    zdroj: str
    jistota: float = 0.0
    trida: str | None = None   # vyplněná, když teprve třída rozliší jmenovce
    navrhy: list = field(default_factory=list)
    rozdeleni: list = field(default_factory=list)   # [(žák, částka), …]
    # Rozhodlo celé jméno ve zprávě proti tomu, kam ukazuje účet. Podle
    # takové platby se účet neučí, patří dál tomu, komu patřil.
    proti_uctu: bool = False

    @property
    def sparovano(self) -> bool:
        return self.zak is not None or bool(self.rozdeleni)


def _symboly(text: str) -> list:
    """VS pole může nést víc symbolů, když rodič platí za sourozence."""
    return [c for c in re.split(r"[^0-9]+", text or "") if c]


def _zak_podle_vs(symbol: str, registr: Registr):
    return registr.vs_na_zaka.get(symbol) or registr.vs_na_zaka.get(symbol.lstrip("0"))


def _kandidati_v_textu(text: str, jmena, registr: Registr) -> list:
    """Najde jména z rejstříku, jejichž slova jsou v textu.

    Zpráva pro příjemce bývá 'obedy Novak Jan 6.A', takže se nedá
    porovnávat celá; hledá se po slovech delších než dva znaky.
    Jedno shodné slovo (typicky příjmení) samo nestačí, ale stačí,
    když k němu sedí i třída.
    """
    slova = {t for t in tokeny(text) if _pouzitelne_slovo(t, registr)}
    if not slova:
        return []
    tridy_zpravy = tridy_v_textu(text)

    trefy = []
    for jmeno in jmena:
        # Krátká slova jsou v `slova` jen tehdy, když prošla sítem výše,
        # takže se tady už filtrovat nemusí.
        spolecne = slova & tokeny(jmeno)
        if not spolecne:
            continue
        sedi_trida = bool(tridy_zpravy & set(registr.tridy.get(jmeno, [])))
        # Jedno slovo stačí, jen když je v celé škole unikátní. Krátké
        # se navíc musí být příjmením, ne náhodnou zkratkou.
        jedno = next(iter(spolecne)) if len(spolecne) == 1 else None
        unikatni = (
            jedno is not None
            and _pocet_zaku_se_slovem(jedno, registr) == 1
            and (len(jedno) >= DELKA_UNIKATNIHO
                 or _je_unikatni_prijmeni(jedno, registr))
        )
        if len(spolecne) >= 2 or sedi_trida or unikatni:
            trefy.append((jmeno, 1.0 if len(spolecne) >= 2 else 0.9, sedi_trida))
    return trefy


def _vyber_jednoho(trefy, registr: Registr, text: str):
    """Vybere jednoho kandidáta, jen když je volba jednoznačná.

    Vrací (jméno, třída). Třída je vyplněná jen tam, kde teprve ona
    rozhodla mezi jmenovci; jinak je None. V registru je jeden pár
    žáků se shodným celým jménem a 32 žáků sdílí příjmení, takže
    tenhle případ není teoretický.
    """
    if not trefy:
        return None, None

    # Celé jméno má přednost před jedním slovem, i když k tomu slovu
    # sedí třída. Rodiče nechávají v trvalém příkazu loňskou třídu
    # a v ní teď může sedět jiné dítě se stejným křestním jménem. Na
    # výpisech 2025/26 se takhle naučilo 9 účtů na cizí dítě. U 7 z nich
    # je plátce v Bakalářích zákonným zástupcem dítěte, které vybere
    # celé jméno, a u žádného toho, na které se účet naučil.
    cela = [t for t in trefy if t[1] == 1.0]
    if cela:
        trefy = cela

    tridy_zpravy = tridy_v_textu(text)
    if len(trefy) == 1:
        jmeno = trefy[0][0]
        mozne = registr.tridy.get(jmeno, [])
        if len(mozne) <= 1:
            return jmeno, None
        # Jmenovci: rozhodnout smí jedině třída ze zprávy.
        sedici = tridy_zpravy & set(mozne)
        return (jmeno, sedici.pop()) if len(sedici) == 1 else (None, None)

    s_tridou = [t for t in trefy if t[2]]
    if len(s_tridou) == 1:
        jmeno = s_tridou[0][0]
        sedici = tridy_zpravy & set(registr.tridy.get(jmeno, []))
        return jmeno, (sedici.pop() if len(sedici) == 1 else None)
    return None, None


def jmeno_proti_uctu(platba, registr: Registr, zak_uctu: str):
    """Žák, kterého zpráva celým jménem jmenuje místo dítěte účtu.

    Vrací (jméno, třída), nebo (None, None), když zpráva nikoho celým
    jménem nejmenuje, jmenuje víc žáků, nebo jmenuje právě dítě účtu.
    Celé jméno jsou aspoň dvě slova zápisu z registru; jmenovce musí
    rozlišit třída, stejně jako u párování podle jména. Samotné
    příjmení nestačí, sourozenci ho mají stejné.
    """
    trefy = [t for t in _kandidati_v_textu(platba.zprava, registr.zaci, registr)
             if t[1] == 1.0]
    zak, trida = _vyber_jednoho(trefy, registr, platba.zprava)
    if zak is None or zak == zak_uctu:
        return None, None
    return zak, trida


def slova_platby(platba) -> frozenset:
    """Slova zprávy a jména plátce, zkratky (AK, ČJ) jen ze zprávy.

    Ve jménu plátce je AK spíš advokátní kancelář než adaptační kurz.
    Platí i pro slova akcí z akce.xlsx: AK zapsané u adaptačního kurzu
    se hledá jen ve zprávě, stejně jako pevný seznam zkratek.
    """
    return tokeny(platba.zprava) | (tokeny(platba.jmeno_platce) - ZKRATKY_PROTI)


def je_za_obedy(platba, registr: Registr, ss_dostupny: bool = True):
    """Je tahle transakce platba za obědy?

    Pořadí jistoty: specifický symbol, variabilní symbol, poznámka.
    Kde si dva signály odporují, vrací NEJISTE — takovou platbu má
    posoudit člověk, ne skript. Platba za kurz, u které rodič uvedl
    jméno dítěte, se jinak započítá jako zaplacené obědy; za školní
    rok šlo o 46 plateb v objemu 233 700 Kč.
    """
    if not platba.je_prichozi:
        return NENI_OBED

    slova = slova_platby(platba)
    navic = getattr(registr, "slova_proti_navic", frozenset())
    zkratka = bool(tokeny(platba.zprava) & ZKRATKY_PROTI)
    proti = bool(slova & (SLOVA_PROTI | navic)) or zkratka
    pro = bool(slova & (SLOVA_PRO - SLABA_PRO)) or (bool(slova & SLABA_PRO) and not proti)

    # 1. Specifický symbol. Nejvyšší jistota. Cizí SS rozhodne vždy.
    #    SS obědů a slovo nebo zkratka akce si odporují (Jiří 9. 10.
    #    2026): v září tak přišly 4 platby za učebnice a SS je připsal
    #    jako obědy. Slovo o obědech spor rozhodne zpátky pro obědy.
    if ss_dostupny and platba.ss:
        if platba.ss != SS_OBEDY:
            return NENI_OBED
        return NEJISTE if proti and not pro else OBED

    # 2. Variabilní symbol. Druhá jistota, ale explicitní zmínka
    #    o kurzu je stejně věrohodná, takže je to konflikt.
    #    Zkratky KMD a AK obědy nikdy nejsou, VS je nepřebije.
    if platba.vs and _zak_podle_vs(platba.vs, registr):
        if zkratka:
            return NEJISTE if pro else NENI_OBED
        return NEJISTE if proti and not pro else OBED

    # 3. Poznámka. Když nese obojí, nerozhoduje skript.
    if pro and proti:
        return NEJISTE
    if proti:
        return NENI_OBED
    if pro:
        return OBED

    # 4. Známý účet.
    ucet = platba.ucet_klic
    if ucet and (ucet in registr.ucet_na_zaka or ucet in registr.naucene):
        return OBED

    return NEROZHODNUTO


def paruj(platba, registr: Registr) -> Vysledek:
    ucet = platba.ucet_klic

    # Platba za kurz nebo výlet se nesmí započítat jako stravné ani
    # tehdy, když jméno dítěte ve zprávě sedí. Sporné případy jdou
    # k ručnímu posouzení, ne k automatickému přiřazení.
    verdikt = je_za_obedy(platba, registr)
    if verdikt == NENI_OBED:
        return Vysledek(platba, None, DUVOD_NENI_OBED, 0.0)
    if verdikt == NEJISTE:
        return Vysledek(platba, None, "sporné, k ručnímu posouzení", 0.0)

    # 1. Variabilní symbol. Tvrdý identifikátor, strop částky ho nepřebíjí.
    symboly = _symboly(platba.vs)
    zasazene = [(s, _zak_podle_vs(s, registr)) for s in symboly]
    zasazene = [(s, z) for s, z in zasazene if z]
    if len(zasazene) >= 2:
        podil = round(platba.castka / len(zasazene), 2)
        return Vysledek(platba, None, "dva variabilní symboly", 1.0,
                        rozdeleni=[(z, podil) for _, z in zasazene])
    if len(zasazene) == 1:
        return Vysledek(platba, zasazene[0][1], "variabilní symbol", 1.0)

    # 2. Číslo účtu. Taky tvrdý důkaz, proto před jménem. Jenže účet
    #    říká, čí je účet, ne za koho rodič platí: sourozenci platí
    #    z jednoho. Když zpráva celým jménem jmenuje jiného žáka,
    #    rozhodne jméno se stejnými mezemi jako níž a účet se podle
    #    toho nepřeučí. Na výpisech 2025/26 to bylo 30 plateb.
    podle_uctu = None
    if ucet and ucet in registr.ucet_na_zaka:
        podle_uctu = Vysledek(platba, registr.ucet_na_zaka[ucet], "účet z registru", 1.0)
    elif ucet and ucet in registr.naucene:
        podle_uctu = Vysledek(platba, registr.naucene[ucet], "naučená mapa", 0.95)
    if podle_uctu:
        jmenovany, trida = jmeno_proti_uctu(platba, registr, podle_uctu.zak)
        if jmenovany is None:
            return podle_uctu
        if platba.castka > STROP_MEKKYCH:
            return Vysledek(platba, None, f"částka mimo obvyklý rozsah ({jmenovany})", 0.0,
                            navrhy=[(jmenovany, 0.9), (podle_uctu.zak, podle_uctu.jistota)])
        return Vysledek(platba, jmenovany, "zpráva pro příjemce, účet vede jiné dítě",
                        0.9, trida=trida, proti_uctu=True)

    # 3. Měkké signály: jméno ve zprávě, pak jméno plátce.
    trefy_zprava = _kandidati_v_textu(platba.zprava, registr.zaci, registr)
    zak, trida = _vyber_jednoho(trefy_zprava, registr, platba.zprava)
    zdroj = "zpráva pro příjemce"

    if zak is None:
        trefy_rodic = _kandidati_v_textu(platba.jmeno_platce, registr.rodice_na_zaky, registr)
        rodic, _ = _vyber_jednoho(trefy_rodic, registr, platba.jmeno_platce)
        if rodic:
            deti = registr.rodice_na_zaky[rodic]
            if len(deti) == 1:
                zak, zdroj = deti[0], "jméno rodiče"
        if zak is None:
            trefy_platce = _kandidati_v_textu(platba.jmeno_platce, registr.zaci, registr)
            zak, trida = _vyber_jednoho(trefy_platce, registr, platba.jmeno_platce)
            zdroj = "jméno plátce"
            trefy_zprava = trefy_zprava or trefy_platce

    if zak is not None and platba.castka > STROP_MEKKYCH:
        return Vysledek(platba, None, f"částka mimo obvyklý rozsah ({zak})", 0.0,
                        navrhy=[(zak, 0.9)])

    if zak is not None:
        return Vysledek(platba, zak, zdroj, 0.9, trida=trida)

    navrhy = sorted(
        ((j, shoda(platba.zprava or platba.jmeno_platce, j)) for j in registr.zaci),
        key=lambda d: -d[1],
    )
    navrhy = [n for n in navrhy if n[1] >= PRAH_NAVRHU][:3]

    # Když v registru nikdo nesedí, ale ve zprávě je něco, co vypadá
    # jako jméno, nabídne se to. Žák nemusí být v exportu z Bakalářů
    # (nový, přestup, jiný školní rok) a bez tohohle by Fína ve frontě
    # viděla prázdno a musela dohledávat od nuly.
    if not navrhy:
        mozne = jmeno_ze_zpravy(platba.zprava)
        if mozne:
            return Vysledek(platba, None, "jméno ve zprávě není v registru", 0.0,
                            navrhy=[(mozne, 0.0)])

    return Vysledek(platba, None, "nespárováno", 0.0, navrhy=navrhy)


def zpracuj(platby, registr: Registr, ss_dostupny: bool):
    """Projede platby a průběžně učí mapu účet -> žák.

    Historii se proto vyplatí zpracovat od nejstaršího měsíce: každý
    spárovaný účet zlevňuje ty následující.
    """
    vysledky = []
    for platba in platby:
        if je_za_obedy(platba, registr, ss_dostupny) == NENI_OBED:
            continue
        v = paruj(platba, registr)
        if v.zak and v.jistota >= 0.95 and platba.ucet_klic:
            registr.naucene.setdefault(platba.ucet_klic, v.zak)
        vysledky.append(v)
    return vysledky


def kandidati_na_slova(platby, registr: Registr, nejmene: int = 2) -> list:
    """Navrhne slova, která by stálo za to doplnit do filtru.

    Fína nemusí typy plateb vyjmenovat dopředu. Když se na účtu objeví
    nová agenda (třeba 'plavani' nebo 'fotky'), tahle funkce ji najde
    sama: hledá slova, která se opakují u plateb, jež systém neumí
    zařadit, a nejsou to jména žáků ani rodičů.

    Vrací [(slovo, počet výskytů)] od nejčastějšího.
    """
    from collections import Counter

    znama = set(SLOVA_PRO) | set(SLOVA_PROTI)
    jmena = set()
    for j in list(registr.zaci) + list(registr.rodice_na_zaky):
        jmena |= tokeny(j)

    cetnost = Counter()
    for p in platby:
        if not getattr(p, "je_prichozi", False):
            continue
        if paruj(p, registr).sparovano:
            continue
        for t in tokeny(f"{p.zprava} {p.jmeno_platce}"):
            if len(t) > 3 and t not in znama and t not in jmena:
                cetnost[t] += 1
    return [(s, n) for s, n in cetnost.most_common() if n >= nejmene]
