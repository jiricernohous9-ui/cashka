"""Kontrola dávky konceptů .eml před odesláním (vrstvy A až C a protokol).

Navrženo 28. 11. 2026 (`docs/plany/2026-11-28-kontrola-davky.md`),
Šimon 30. 11. schválil hromadné odeslání pod podmínkou, že program
každý mail automaticky zkontroluje. Kontrola pomáhá i při ručním
odesílání: co projde, má ověřené adresy, symboly i QR.

**Zásada nezávislosti.** Kontrola nesmí opakovat chybu kódu, který
koncept vyrobil. Proto tenhle modul neimportuje `maily`, `eml`,
`mail_akce`, `mail_rodicum`, `stav_uctu`, `hromadny_mail`, `qr_platba`
ani `payments_vystupy` (hlídá to test). Čte jen vstupy (export
z Bakalářů přes `registr`, přehledy výroby) a samotné soubory .eml
jako cizí poštu. Účet školy je tu opsaný ručně z výpisu, QR se čte
z obrázku a SPAYD se rozebírá vlastním kódem.

Vrstvy:
- **A, příjemci a úplnost:** každá adresa patří rodiči dítěte, které
  je v mailu, žádná nechybí ani nepřebývá, dítě není ve dvou mailech,
  počet mailů sedí na přehled výroby.
- **B, platební údaje:** z každého obrázku se přečte QR, účet = účet
  školy, VS = VS dítěte z Bakalářů, SS a částka = údaje v textu téhož
  bloku; každé číslo účtu v textu je účet školy.
- **C, text:** text bez dětských údajů (kostra) musí odpovídat
  šabloně, kterou schválil člověk (`--schvalit`); žádný řádek NÁVRH,
  `[doplnit`, `{`, `}`; jen očekávané přílohy.

Jediná chyba = NEPROŠLO = nic se neodesílá, ani bezvadné maily.
Výsledek jde do `protokol-kontroly.txt` (pro člověka) a `.json` (pro
odesílací skript) v kontrolované složce, tedy jen do dat.

Spuštění: `python kontrola_davky.py SLOZKA` (jen kontrola),
`python kontrola_davky.py SLOZKA --schvalit` (schválení šablony).
"""
import argparse
import hashlib
import html as html_mod
import json
import math
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import registr as registr_mod  # noqa: E402
from prostredi import Chyba, koren_dat  # noqa: E402

# Opsáno ručně z výpisu účtu ČS, ne spočítané kódem, který koncepty
# vyrábí. Test ověřuje, že IBAN prochází mod 97 a sedí na číslo účtu.
UCET_SKOLY = "3268155349/0800"
IBAN_SKOLY = "CZ6008000000003268155349"
SS_OBEDY = "402015"

PROTOKOL_TXT = "protokol-kontroly.txt"
PROTOKOL_JSON = "protokol-kontroly.json"
KE_SCHVALENI = "sablona-ke-schvaleni.txt"
SOUBOR_SCHVALENI = "schvalene-sablony.json"

PROSLO, NEPROSLO = "PROŠLO", "NEPROŠLO"

# Druhy dávek. Každý má svá pravidla počtu dětí, QR a příloh.
UPOMINKA = "upomínka obědů"
STAV = "stav účtu"
RODICUM = "mail rodičům"
AKCE = "mail k akci"
UPOMINKA_AKCE = "upomínka akce"

PREDMETY = [
    ("Nedoplatek ve školní jídelně: ", UPOMINKA),
    ("Stav účtu za obědy za ", STAV),
    ("Platby za obědy ve školní jídelně: připomenutí platebních údajů", RODICUM),
    ("Platba za akci ", UPOMINKA_AKCE),
]
RODINNE = {STAV, RODICUM, AKCE}   # jeden mail na rodinu: adresa jen v jednom

ZAKAZANE = ["NÁVRH TEXTU", "[doplnit", "[podpis]", "{", "}"]

MESICE = ("leden ledna lednu únor února únoru březen března březnu duben dubna "
          "dubnu květen května květnu červenec července červenci červen června "
          "červnu srpen srpna srpnu září říjen října říjnu listopad listopadu "
          "prosinec prosince prosinci").split()

_ADRESA = re.compile(r"^[^@\s;,<>]+@[^@\s;,<>]+\.[A-Za-z]{2,}$")
_UCET = re.compile(r"(?<![\d/-])(?:\d{1,6}-)?\d{2,10}/\d{4}(?!\d)")
_VS = re.compile(r"[Vv]ariabilní symbol:?\s*(\d+)")
_SS = re.compile(r"[Ss]pecifický symbol:?\s*(\d+)")
_KC = re.compile(r"(\d[\d  ]*(?:,\d{1,2})?)\s*Kč")
_ODKAZ = re.compile(r"https?://\S+")
_DATUM = re.compile(r"\d{1,2}\.\s*\d{1,2}\.\s*\d{4}")


# ── čtení mailu ────────────────────────────────────────────────────

@dataclass
class Mail:
    """Mail tak, jak by odešel, ať ze souboru .eml, nebo z Outlooku."""
    soubor: str
    komu: list
    kopie: list = field(default_factory=list)
    skryta: list = field(default_factory=list)
    od: str = ""
    neodeslany: bool = True          # hlavička X-Unsent: 1
    predmet: str = ""
    text: str | None = None          # textová část (Outlook ji nemá)
    html: str | None = None
    obrazky: dict = field(default_factory=dict)   # cid -> PNG
    prilohy: list = field(default_factory=list)   # [(název, bajty)]
    otisk: str = ""                  # SHA-256 souboru .eml
    data: bytes = b""


def _adresy(hodnoty) -> list:
    # Outlook bere i středník jako oddělovač adres (upomínky ho nesou
    # z Bakalářů), getaddresses ne: druhá adresa by se jinak ztratila.
    return [a.strip() for _, a in getaddresses([str(h).replace(";", ",") for h in hodnoty if h])
            if a.strip()]


def nacti_eml(cesta: Path, koren: Path) -> Mail:
    data = Path(cesta).read_bytes()
    zprava = BytesParser(policy=policy.default).parsebytes(data)
    # Adresy ze surové hlavičky: moderní parser zahodí vše za středníkem.
    surova = BytesParser(policy=policy.compat32).parsebytes(data, headersonly=True)
    m = Mail(
        soubor=Path(cesta).relative_to(koren).as_posix(),
        komu=_adresy(surova.get_all("To", [])),
        kopie=_adresy(surova.get_all("Cc", [])),
        skryta=_adresy(surova.get_all("Bcc", [])),
        od=str(zprava.get("From", "") or ""),
        neodeslany=str(zprava.get("X-Unsent", "")).strip() == "1",
        predmet=str(zprava.get("Subject", "") or ""),
        otisk=hashlib.sha256(data).hexdigest(),
        data=data,
    )
    for cast in zprava.walk():
        if cast.is_multipart():
            continue
        typ = cast.get_content_type()
        dispozice = cast.get_content_disposition()
        cid = str(cast.get("Content-ID", "") or "").strip().strip("<>")
        if typ.startswith("image/") and cid:
            if cid in m.obrazky:
                raise ValueError(f"obrázek {cid} je v mailu dvakrát")
            m.obrazky[cid] = cast.get_payload(decode=True) or b""
        elif dispozice == "attachment" or typ not in ("text/plain", "text/html"):
            m.prilohy.append((cast.get_filename() or "", cast.get_payload(decode=True) or b""))
        elif typ == "text/plain":
            if m.text is not None:
                raise ValueError("mail má víc textových částí")
            m.text = cast.get_content()
        elif typ == "text/html":
            if m.html is not None:
                raise ValueError("mail má víc HTML částí")
            m.html = cast.get_content()
    return m


class _Html(HTMLParser):
    """HTML jako sled textu a obrázků, odstavce oddělené prázdným řádkem."""
    BLOKY = {"p", "div", "table", "tr", "li", "h1", "h2", "h3", "body"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sled = []      # ("t", text) / ("img", cid)
        self.skryto = 0

    SKRYTE = {"style", "script", "head", "title"}

    def handle_starttag(self, tag, attrs):
        if tag in self.SKRYTE:
            self.skryto += 1
            return
        if tag in self.BLOKY:
            self.sled.append(("t", "\n\n"))
        elif tag == "br":
            self.sled.append(("t", "\n"))
        elif tag == "img":
            src = dict(attrs).get("src") or ""
            if src.lower().startswith("cid:"):
                self.sled.append(("img", src[4:]))

    def handle_endtag(self, tag):
        if tag in self.SKRYTE:
            self.skryto = max(0, self.skryto - 1)
            return
        if tag in self.BLOKY:
            self.sled.append(("t", "\n\n"))

    def handle_data(self, data):
        if not self.skryto:
            self.sled.append(("t", data))


def html_sled(html: str) -> list:
    p = _Html()
    p.feed(html or "")
    return p.sled


def html_text(html: str) -> str:
    return "".join(t for druh, t in html_sled(html) if druh == "t")


def _mezery(text: str) -> str:
    return re.sub(r"[ \t ]+", " ", text or "")


def odstavce(text: str) -> list:
    """Neprázdné odstavce, řádky bez okrajových mezer."""
    vysl = []
    for o in re.split(r"\n\s*\n", _mezery(text).replace("\r", "")):
        radky = [r.strip() for r in o.split("\n") if r.strip()]
        if radky:
            vysl.append("\n".join(radky))
    return vysl


def slug(text: str) -> str:
    rozlozeno = unicodedata.normalize("NFD", str(text or ""))
    bez = "".join(z for z in rozlozeno if unicodedata.category(z) != "Mn").lower()
    return re.sub(r"[^a-z0-9]+", "-", bez).strip("-")


# ── QR a SPAYD ─────────────────────────────────────────────────────

class CteckaQrChybi(Exception):
    """Čtečka QR tu není. Kontrola pak obrázek nepřečte a dávku nepustí."""


# Náhradní čtečka QR (v prohlížeči zxing-wasm přes stránku), None = zxing-cpp.
_ctecka_qr = None


def nastav_ctecku_qr(ctecka) -> None:
    """Čtečka QR pro celý proces: funkce png bytes -> seznam textů.

    None vrátí výchozí zxing-cpp. Kolečko zxing-cpp je jen pro Windows
    a Mac, v prohlížeči čte QR stránka (zxing-wasm) a předá výsledky.
    """
    global _ctecka_qr
    _ctecka_qr = ctecka


def ctecka_z_predcteni(predcteno: dict):
    """Čtečka nad QR přečtenými předem: {sha256 PNG: [texty]}.

    Stránka přečte obrázky asynchronně (zxing-wasm) dřív, než kontrola
    poběží, protože Python v prohlížeči nemůže na čtečku čekat. Obrázek,
    který stránka nepřečetla, vyhodí `CteckaQrChybi`, a kontrola ho tak
    počítá jako nečitelný, nikdy jako přečtený.
    """
    predcteno = {k: list(v) for k, v in predcteno.items()}

    def ctecka(png: bytes) -> list:
        klic = hashlib.sha256(png).hexdigest()
        if klic not in predcteno:
            raise CteckaQrChybi("obrázek stránka předem nepřečetla")
        return list(predcteno[klic])
    return ctecka


def precti_qr(png: bytes) -> list:
    """Texty všech QR kódů v obrázku (zxing-cpp nebo nastavená čtečka).

    Bez čtečky vyhodí `CteckaQrChybi`; kontrola dávky pak obrázek hlásí
    jako nečitelný a dávku nepustí.
    """
    if _ctecka_qr is not None:
        return list(_ctecka_qr(png))
    try:
        import zxingcpp
    except ImportError:
        raise CteckaQrChybi("čtečka QR (zxing-cpp) tu není nainstalovaná") from None
    from PIL import Image

    obraz = Image.open(BytesIO(png))
    obraz.load()
    return [v.text for v in zxingcpp.read_barcodes(obraz)]


def rozeber_spayd(text: str) -> dict:
    """SPAYD na slovník polí. Chybný tvar vyhodí ValueError."""
    casti = text.split("*")
    if len(casti) < 3 or casti[0] != "SPD":
        raise ValueError("QR není platba SPAYD")
    pole = {}
    for c in casti[2:]:
        if ":" not in c:
            raise ValueError(f"neznámé pole QR {c!r}")
        k, v = c.split(":", 1)
        if k in pole:
            raise ValueError(f"pole {k} je v QR dvakrát")
        if k == "ALT-ACC":
            raise ValueError("QR nese náhradní účet ALT-ACC")
        pole[k] = v
    return pole


def iban_plati(iban: str) -> bool:
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", iban or ""):
        return False
    presunuto = iban[4:] + iban[:4]
    return int("".join(str(int(z, 36)) for z in presunuto)) % 97 == 1


def _castka(text: str) -> float:
    return float(re.sub(r"[\s ]", "", text).replace(",", "."))


def _am(pole) -> float | None:
    """Částka z QR, None když chybí. Neplatná (i NaN) vyhodí ValueError."""
    if "AM" not in pole:
        return None
    hodnota = float(pole["AM"])
    if not math.isfinite(hodnota) or hodnota <= 0:
        raise ValueError(pole["AM"])
    return hodnota


# ── registr ────────────────────────────────────────────────────────

@dataclass
class Rejstrik:
    """Žáci z Bakalářů, jak je kontrola potřebuje."""
    zaci: list

    def __post_init__(self):
        self.podle_vs = {}
        for z in self.zaci:
            if str(z.vs or "").strip():
                self.podle_vs.setdefault(str(z.vs).strip(), []).append(z)

    @staticmethod
    def adresy(z) -> set:
        """Platné adresy rodičů; jedno pole Bakalářů smí mít víc adres."""
        vysl = set()
        for _, pole in z.zastupci:
            for a in re.split(r"[,;]", pole or ""):
                a = a.strip().lower()
                if a and _ADRESA.match(a):
                    vysl.add(a)
        return vysl


def nacti_rejstrik(data: Path) -> Rejstrik:
    import nedorucene
    import novi_zaci

    export = registr_mod.exporty(data / "vstupy" / "registr")
    reg = registr_mod.nacti(export, nedorucene=data / "vstupy" / nedorucene.SOUBOR,
                            novi=data / "vstupy" / novi_zaci.SOUBOR)
    return Rejstrik(reg.zaci)


# ── schválené šablony ──────────────────────────────────────────────

def maska(text: str, deti) -> str:
    """Text bez údajů, které se mail od mailu liší (kostra šablony)."""
    t = _ODKAZ.sub("{odkaz}", text)
    for z in sorted(deti, key=lambda z: -len(z.jmeno)):
        t = t.replace(z.jmeno, "{jméno}")
    for z in deti:
        if z.trida:
            t = re.sub(rf"(?<![\w.]){re.escape(z.trida)}(?![\w])", "{třída}", t)
    t = _DATUM.sub("{datum}", t)
    t = _KC.sub("{částka} Kč", t)
    # VS jen za slovy variabilní symbol, ať nepřepíše rok nebo kód banky.
    vs_deti = {str(z.vs).strip() for z in deti if str(z.vs or "").strip()}
    t = _VS.sub(lambda u: u.group(0).replace(u.group(1), "{VS}")
                if u.group(1) in vs_deti else u.group(0), t)
    t = re.sub(rf"\b({'|'.join(MESICE)})\b", "{měsíc}", t)
    # Účet školy a SS zůstávají doslova: schvaluje se i to, kam platba jde.
    chranene = [UCET_SKOLY] + sorted(set(re.findall(r"[Ss]pecifický symbol:? \d+", t)),
                                     key=len, reverse=True)
    for i, c in enumerate(chranene):
        t = t.replace(c, f"\x00{chr(65 + i)}\x00")
    t = re.sub(r"\d+", "{č}", t)
    for i, c in enumerate(chranene):
        t = t.replace(f"\x00{chr(65 + i)}\x00", c)
    return t


def kostra(text: str, deti) -> list:
    """Odstavce masky, opakovaný blok sourozence se počítá jednou."""
    vysl = []
    for o in odstavce(maska(text, deti)):
        if not vysl or vysl[-1] != o:
            vysl.append(o)
    return vysl


def otisk_sablony(druh: str, s: dict) -> str:
    obsah = json.dumps({"druh": druh, "schvalil": s.get("schvalil"), "kdy": s.get("kdy"),
                        **{k: sorted(s[k]) for k in
                           ("text", "html", "povinne_text", "povinne_html")}},
                       ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(obsah.encode("utf-8")).hexdigest()


def cesta_schvaleni(data: Path) -> Path:
    return data / "vstupy" / "sablony-mailu" / SOUBOR_SCHVALENI


def nacti_schvaleni(cesta: Path) -> dict:
    """{druh: šablona}. Ručně upravený záznam (jiný otisk) je chyba."""
    if not cesta.is_file():
        return {}
    try:
        obsah = json.loads(cesta.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Chyba(f"Soubor schválených šablon {cesta} nejde přečíst: {e}") from None
    sablony = obsah.get("sablony", {})
    for druh, s in sablony.items():
        if s.get("otisk") != otisk_sablony(druh, s):
            raise Chyba(f"Schválená šablona „{druh}“ byla po schválení změněna "
                        f"mimo program. Schval ji znovu.")
    return sablony


# ── kontrola ───────────────────────────────────────────────────────

@dataclass
class Vysledek:
    slozka: Path
    maily: list = field(default_factory=list)       # Mail
    chyby: list = field(default_factory=list)       # (soubor, vrstva, důvod)
    bez_adresy: list = field(default_factory=list)  # soubory bez příjemce
    druh: str = ""                                  # typ|kostra předmětu
    typ: str = ""
    info: dict = field(default_factory=dict)        # soubor -> rozbor
    sablona: dict | None = None
    ke_schvaleni: dict = field(default_factory=dict)

    @property
    def proslo(self) -> bool:
        return not self.chyby and bool(self.k_odeslani)

    @property
    def k_odeslani(self) -> list:
        return [m for m in self.maily if m.komu]


def urci_typ(m: Mail) -> str:
    for zacatek, typ in PREDMETY:
        if m.predmet.startswith(zacatek):
            return typ
    if "Žák: " in (m.text or html_text(m.html or "")):
        return AKCE
    return ""


def najdi_deti(m: Mail, rej: Rejstrik, texty: str) -> list:
    """Děti, jejichž jméno se třídou je v předmětu nebo textu mailu."""
    vysl = []
    for z in rej.zaci:
        if not z.jmeno:
            continue
        vzory = [f"{z.jmeno} ({z.trida})", f"{z.jmeno}, třída {z.trida}"]
        if any(v in texty for v in vzory):
            vysl.append(z)
    return vysl


def _rozbor_qr(m: Mail, chyba) -> list:
    """[(cid, pole SPAYD)] v pořadí obrázků v HTML."""
    sled = html_sled(m.html or "")
    odkazy = [cid for druh, cid in sled if druh == "img"]
    for cid in odkazy:
        if cid not in m.obrazky:
            chyba("B", f"HTML odkazuje na obrázek {cid}, který v mailu není")
    for cid in m.obrazky:
        if cid not in odkazy:
            chyba("B", f"obrázek {cid} není v textu mailu vidět")
    vysl = []
    for cid in odkazy:
        if cid not in m.obrazky:
            continue
        try:
            texty = precti_qr(m.obrazky[cid])
        except Exception as e:
            chyba("B", f"obrázek {cid} nejde přečíst: {type(e).__name__}")
            continue
        if len(texty) != 1:
            chyba("B", f"v obrázku {cid} je {len(texty)} QR kódů místo jednoho")
            continue
        try:
            vysl.append((cid, rozeber_spayd(texty[0]), texty[0]))
        except ValueError as e:
            chyba("B", f"QR {cid}: {e}")
    return vysl


_UDAJ = re.compile(r"[Vv]ariabilní symbol:?\s*(?P<vs>\d+)|[Ss]pecifický symbol:?\s*(?P<ss>\d+)"
                   r"|(?P<kc>\d[\d ]*(?:,\d{1,2})?)\s*Kč")


def _segmenty(html: str) -> list:
    """[("t", souvislý text) / ("img", cid)]: text mezi obrázky vcelku,
    ať údaj rozdělený značkou (<b>1001</b>) zůstane celý."""
    vysl = []
    for druh, obsah in html_sled(html):
        if druh == "t" and vysl and vysl[-1][0] == "t":
            vysl[-1] = ("t", vysl[-1][1] + obsah)
        else:
            vysl.append((druh, obsah))
    return vysl


def _sled_bloku(m: Mail, qr: dict, chyba) -> None:
    """Každý QR proti údajům v textu, které mu v HTML předcházejí."""
    vs = ss = None
    castka = None
    for druh, obsah in _segmenty(m.html or ""):
        if druh == "t":
            for u in _UDAJ.finditer(_mezery(obsah)):
                if u.group("vs"):
                    vs, castka = u.group("vs"), None
                elif u.group("ss"):
                    ss = u.group("ss")
                else:
                    castka = _castka(u.group("kc"))
            continue
        pole = qr.get(obsah)
        if pole is None:
            continue
        if pole.get("X-VS") != vs:
            chyba("B", f"QR {obsah}: VS {pole.get('X-VS')} nesedí na VS v textu {vs}")
        if pole.get("X-SS") != ss:
            chyba("B", f"QR {obsah}: SS {pole.get('X-SS')} nesedí na SS v textu {ss}")
        try:
            am = _am(pole)
        except ValueError:
            castka = None
            continue            # neplatnou částku hlásí zkontroluj_mail
        if castka is None and am is not None:
            chyba("B", f"QR {obsah}: částka {am} v QR, v textu žádná")
        elif castka is not None and (am is None or abs(am - castka) > 0.005):
            chyba("B", f"QR {obsah}: částka {am} nesedí na částku v textu {castka:.2f}")
        castka = None


def _vs_u_jmena(text: str, deti, chyba) -> None:
    """U víc dětí v mailu: každý VS patří dítěti jmenovanému těsně před ním."""
    vzory = []
    for z in deti:
        for v in (f"{z.jmeno} ({z.trida})", f"{z.jmeno}, třída {z.trida}"):
            vzory += [(i.start(), z) for i in re.finditer(re.escape(v), text)]
    vzory.sort(key=lambda x: x[0])
    for u in _VS.finditer(text):
        pred = [z for kde, z in vzory if kde < u.start()]
        if not pred:
            chyba("A", f"VS {u.group(1)} stojí v textu před jménem dítěte")
        elif str(pred[-1].vs).strip() != u.group(1):
            chyba("A", f"VS {u.group(1)} není VS dítěte ({pred[-1].trida}) jmenovaného "
                  "před ním")


def _jedna_rodina(deti) -> bool:
    """Děti v jednom mailu musí spojovat společná adresa rodiče."""
    if len(deti) < 2:
        return True
    skupiny = [Rejstrik.adresy(z) for z in deti]
    spojene, zbyva = set(skupiny[0]), skupiny[1:]
    zmena = True
    while zbyva and zmena:
        zmena = False
        for g in list(zbyva):
            if g & spojene:
                spojene |= g
                zbyva.remove(g)
                zmena = True
    return not zbyva


def zkontroluj_mail(m: Mail, rej: Rejstrik, sablony: dict | None,
                    z_outlooku: bool = False) -> tuple[list, dict]:
    """(chyby [(vrstva, důvod)], rozbor) jednoho mailu.

    `z_outlooku`: položka přečtená z Outlooku nemá textovou část ani
    hlavičku X-Unsent, kontroluje se jen HTML.
    """
    chyby = []

    def chyba(vrstva, duvod):
        chyby.append((vrstva, duvod))

    typ = urci_typ(m)
    text_html = html_text(m.html) if m.html else ""
    texty = "\n".join([m.predmet, m.text or "", text_html])
    deti = najdi_deti(m, rej, texty)
    rozbor = {"typ": typ, "deti": [(z.jmeno, z.trida, str(z.vs or "").strip()) for z in deti],
              "qr": [], "castka": 0.0, "kostra_predmetu": maska(m.predmet, deti)}
    if not typ:
        chyba("A", "neznámý druh mailu (předmět), takový program neumí zkontrolovat")
        return chyby, rozbor

    # ── A: hlavičky a příjemci ──
    if not z_outlooku and not m.neodeslany:
        chyba("A", "chybí hlavička X-Unsent: 1")
    if m.od and not z_outlooku:
        chyba("A", f"vyplněný odesílatel {m.od}")
    if m.kopie or m.skryta:
        chyba("A", "mail má kopii nebo skrytou kopii")
    for v in sorted({str(z.vs).strip() for z in deti if str(z.vs or "").strip()}):
        if len(rej.podle_vs.get(v, [])) > 1:
            chyba("A", f"VS {v} má v Bakalářích víc dětí, platba by se nepřiřadila")
    if not m.komu:
        # Bez adresy neodejde. Smí to být jen dítě, které adresu opravdu nemá.
        if any(Rejstrik.adresy(z) for z in deti):
            chyba("A", "mail nemá adresu, ač rodič dítěte v Bakalářích adresu má")
        return chyby, rozbor
    komu = [a.lower() for a in m.komu]
    for a in komu:
        if not _ADRESA.match(a):
            chyba("A", f"neplatná adresa {a}")
    if len(set(komu)) != len(komu):
        chyba("A", "adresa je v poli Komu dvakrát")
    if not deti:
        chyba("A", "v mailu není žádné dítě z Bakalářů (jméno a třída)")
    cekane = set().union(*(Rejstrik.adresy(z) for z in deti)) if deti else set()
    for a in sorted(set(komu) - cekane):
        chyba("A", f"adresa {a} nepatří rodiči žádného dítěte v mailu")
    for a in sorted(cekane - set(komu)):
        chyba("A", f"chybí adresa rodiče {a}")
    if not _jedna_rodina(deti):
        chyba("A", "děti v mailu nemají společnou adresu rodiče, nejsou jedna rodina")
    if len(deti) > 1:
        for zdroj in (m.text or "", text_html):
            _vs_u_jmena(_mezery(zdroj), deti, chyba)
    if typ in (UPOMINKA, UPOMINKA_AKCE) and len(deti) > 1:
        chyba("A", f"upomínka má být za jedno dítě, v mailu jsou {len(deti)}")

    # VS v textu patří dětem v mailu, děti s VS ho v textu mají.
    vs_textu = set(_VS.findall(m.text or "")) | set(_VS.findall(text_html))
    vs_deti = {str(z.vs).strip() for z in deti if str(z.vs or "").strip()}
    for v in sorted(vs_textu - vs_deti):
        jinde = rej.podle_vs.get(v, [])
        kdo = f" (patří {jinde[0].trida})" if jinde else " (není v Bakalářích)"
        chyba("A", f"VS {v} v textu nepatří žádnému dítěti v mailu{kdo}")
    if typ in (UPOMINKA, RODICUM, AKCE):
        for v in sorted(vs_deti - vs_textu):
            chyba("A", f"VS dítěte {v} v textu chybí")

    # Textová a HTML část nesou stejné údaje (rodič vidí jednu z nich).
    if m.text is not None and m.html:
        def udaje(t):
            t = _mezery(t)
            return (sorted(_VS.findall(t)), sorted(_SS.findall(t)),
                    sorted(round(_castka(c), 2) for c in _KC.findall(t)),
                    sorted(_UCET.findall(t)))
        if udaje(m.text) != udaje(text_html):
            chyba("B", "textová a HTML část mailu se liší ve VS, SS, částkách nebo účtu")
    if typ == UPOMINKA:
        castky = {round(_castka(c), 2) for c in _KC.findall(_mezery(texty))}
        if len(castky) > 1:
            chyba("B", "upomínka uvádí různé částky: "
                  + ", ".join(f"{c:.2f}" for c in sorted(castky)))
        rozbor["castky_textu"] = sorted(castky)

    # ── B: platební údaje ──
    for zdroj in (m.text or "", text_html, m.predmet):
        for ucet in _UCET.findall(zdroj):
            if ucet != UCET_SKOLY:
                chyba("B", f"číslo účtu {ucet} není účet školy")
    ss_textu = set(_SS.findall(m.text or "")) | set(_SS.findall(text_html))
    if typ in (UPOMINKA, RODICUM, STAV) and ss_textu - {SS_OBEDY}:
        chyba("B", f"SS {', '.join(sorted(ss_textu - {SS_OBEDY}))} není SS obědů")
    if typ == AKCE and SS_OBEDY in ss_textu:
        chyba("B", "mail k akci má SS obědů")
    qr = _rozbor_qr(m, chyba)
    for cid, pole, surovy in qr:
        if pole.get("ACC", "").split("+")[0] != IBAN_SKOLY:
            chyba("B", f"QR {cid}: účet {pole.get('ACC')} není účet školy")
        if not iban_plati(pole.get("ACC", "").split("+")[0]):
            chyba("B", f"QR {cid}: IBAN neprošel kontrolou mod 97")
        if pole.get("CC") != "CZK":
            chyba("B", f"QR {cid}: měna není CZK")
        if not pole.get("X-VS"):
            chyba("B", f"QR {cid}: chybí VS")
        elif pole.get("X-VS") not in vs_deti:
            chyba("B", f"QR {cid}: VS {pole.get('X-VS')} nepatří dítěti v mailu")
        try:
            rozbor["castka"] += _am(pole) or 0.0
        except ValueError:
            chyba("B", f"QR {cid}: neplatná částka {pole.get('AM')}")
        rozbor["qr"].append(surovy)
    _sled_bloku(m, {cid: pole for cid, pole, _ in qr}, chyba)
    if typ == UPOMINKA:
        for _, p, _ in qr:
            try:
                am = _am(p)
            except ValueError:
                continue
            if am is not None and any(abs(am - c) > 0.005 for c in rozbor.get("castky_textu", [])):
                chyba("B", f"částka v QR {am:.2f} nesedí na částku v textu upomínky")
    pocet_qr = len(m.obrazky)
    if typ == UPOMINKA:
        if pocet_qr != 1:
            chyba("B", f"upomínka má mít jeden QR, má {pocet_qr}")
        if any("AM" not in p or p.get("X-SS") != SS_OBEDY for _, p, _ in qr):
            chyba("B", "QR upomínky musí mít částku a SS obědů")
    elif typ == RODICUM:
        for z in deti:
            kolik = sum(1 for _, p, _ in qr if p.get("X-VS") == str(z.vs).strip())
            if kolik != 1:
                chyba("B", f"dítě s VS {z.vs} má {kolik} QR, čekám jeden")
        if pocet_qr != len(deti):
            chyba("B", f"mail rodičům má mít QR za každé dítě ({len(deti)}), má {pocet_qr}")
        if any(p.get("X-SS") != SS_OBEDY for _, p, _ in qr):
            chyba("B", "QR v mailu rodičům musí mít SS obědů")
        if any("AM" in p for _, p, _ in qr):
            chyba("B", "QR v mailu rodičům nemá mít částku")
    elif typ == AKCE:
        for z in deti:
            kolik = sum(1 for _, p, _ in qr if p.get("X-VS") == str(z.vs).strip())
            if kolik not in (1, 2, 4):
                chyba("B", f"dítě s VS {z.vs} má {kolik} QR, čekám 1, 2 nebo 4")
        if any("AM" not in p for _, p, _ in qr):
            chyba("B", "QR bez částky (předpis chybí), ručně doplněná částka do dávky nejde")
        if any(not p.get("X-SS") or p.get("X-SS") == SS_OBEDY for _, p, _ in qr):
            chyba("B", "QR k akci musí mít SS akce")
    elif pocet_qr:
        chyba("B", f"{typ} nemá mít QR v textu, má {pocet_qr}")

    # ── C: text a přílohy ──
    for zdroj, popis in ((m.text or "", "textu"), (text_html, "HTML"), (m.predmet, "předmětu")):
        for z in ZAKAZANE:
            if z in zdroj:
                chyba("C", f"v {popis} je {z!r}, text není hotový")
    if not m.html or not html_text(m.html).strip():
        if typ != UPOMINKA_AKCE or z_outlooku:
            chyba("C", "mail nemá HTML podobu")
    pdf = [(n, b) for n, b in m.prilohy if n.lower().endswith(".pdf")]
    if len(pdf) != len(m.prilohy):
        chyba("C", "mail má jinou přílohu než PDF: "
              + ", ".join(n for n, _ in m.prilohy if not n.lower().endswith(".pdf")))
    if typ in (UPOMINKA, UPOMINKA_AKCE):
        if len(pdf) != 1:
            chyba("C", f"upomínka má mít jedno PDF, má {len(pdf)}")
    elif typ == STAV:
        if len(pdf) != len(deti):
            chyba("C", f"stav účtu má mít PDF za každé dítě ({len(deti)}), má {len(pdf)}")
    elif pdf:
        chyba("C", f"{typ} nemá mít přílohu PDF, má {len(pdf)}")
    for z in deti:
        if typ in (UPOMINKA, UPOMINKA_AKCE, STAV) and not any(
                slug(z.jmeno) in slug(n) for n, _ in pdf):
            chyba("C", f"chybí PDF dítěte {z.trida} (název přílohy nesedí na jméno)")
    for n, b in pdf:
        if not b.startswith(b"%PDF"):
            chyba("C", f"příloha {n} není PDF")

    rozbor["kostra_text"] = kostra(m.text, deti) if m.text is not None else None
    rozbor["kostra_html"] = kostra(text_html, deti) if m.html else []
    druh = f"{typ} | {rozbor['kostra_predmetu']}"
    rozbor["druh"] = druh
    if sablony is not None:
        s = sablony.get(druh)
        if s is None:
            chyba("C", f"šablona „{druh}“ není schválená")
        else:
            for klic, kostra_mailu in (("text", rozbor["kostra_text"]),
                                       ("html", rozbor["kostra_html"])):
                if kostra_mailu is None:
                    continue
                for o in kostra_mailu:
                    if o not in s[klic]:
                        chyba("C", f"odstavec mimo schválenou šablonu ({klic}): "
                              f"{o[:80]!r}")
                for o in s["povinne_" + klic]:
                    if o not in kostra_mailu:
                        chyba("C", f"chybí odstavec schválené šablony ({klic}): {o[:80]!r}")
    return chyby, rozbor


def _prehledy(slozka: Path, chyba) -> dict:
    """{složka s .eml: ("názvy", [...]) nebo ("počet", n)}.

    Každý prehled.xlsx v dávce se kontroluje, i když z jeho složky
    zmizely všechny maily (mail je ve složce přehledu nebo v `maily`).
    """
    from openpyxl import load_workbook

    def sloupec(cesta, nazev):
        wb = load_workbook(cesta, read_only=True)
        try:
            radky = list(wb.active.iter_rows(values_only=True))
        finally:
            wb.close()
        if not radky:
            return []
        hlavicka = [str(h or "").strip().lower() for h in radky[0]]
        if nazev is None:
            return [r for r in radky[1:] if any(v not in (None, "") for v in r)]
        if nazev not in hlavicka:
            raise ValueError(f"v {cesta.name} chybí sloupec {nazev}")
        i = hlavicka.index(nazev)
        return [str(r[i]).strip() for r in radky[1:] if i < len(r) and r[i]]

    def misto(adresar):
        return adresar.relative_to(slozka).as_posix() or "."

    vysl = {}
    for prehled in sorted(slozka.rglob("prehled.xlsx")):
        adresar = prehled.parent / "maily" if (prehled.parent / "maily").is_dir() \
            else prehled.parent
        try:
            vysl[adresar] = ("názvy", sloupec(prehled, "mail"))
        except Exception as e:
            chyba(misto(prehled.parent), "A", f"přehled výroby nejde přečíst: {e}")
            vysl[adresar] = None
    for adresar in sorted({p.parent for p in slozka.rglob("*.eml")}):
        if adresar in vysl:
            continue
        try:
            if (adresar.parent / "prehled.xlsx").is_file():
                vysl[adresar] = ("názvy", sloupec(adresar.parent / "prehled.xlsx", "mail"))
                continue
            koncepty = sorted(adresar.glob("koncepty*.xlsx")) + sorted(
                adresar.parent.glob("koncepty*.xlsx"))
            if koncepty:
                vysl[adresar] = ("počet", len(sloupec(koncepty[0], None)))
                continue
        except Exception as e:
            chyba(misto(adresar), "A", f"přehled výroby nejde přečíst: {e}")
            continue
        chyba(misto(adresar), "A", "chybí přehled výroby (prehled.xlsx nebo koncepty), "
              "nevím, kolik mailů má být")
    return {k: v for k, v in vysl.items() if v is not None}


def zkontroluj(slozka, rej: Rejstrik, sablony: dict | None) -> Vysledek:
    """Celá dávka: každý mail zvlášť a pak dávka jako celek."""
    slozka = Path(slozka)
    v = Vysledek(slozka=slozka)

    def chyba(soubor, vrstva, duvod):
        v.chyby.append((str(soubor), vrstva, duvod))

    cesty = sorted(slozka.rglob("*.eml"))
    if not cesty:
        chyba(slozka.name, "A", "ve složce nejsou žádné koncepty .eml")
        return v
    for cesta in cesty:
        try:
            v.maily.append(nacti_eml(cesta, slozka))
        except Exception as e:
            chyba(cesta.relative_to(slozka).as_posix(), "A",
                  f"soubor nejde přečíst jako mail: {e}")

    for m in v.maily:
        chyby, rozbor = zkontroluj_mail(m, rej, sablony)
        v.info[m.soubor] = rozbor
        for vrstva, duvod in chyby:
            chyba(m.soubor, vrstva, duvod)
        if not m.komu:
            v.bez_adresy.append(m.soubor)

    # ── dávka jako celek ──
    typy = {v.info[m.soubor]["typ"] for m in v.maily}
    druhy = {v.info[m.soubor].get("druh") for m in v.k_odeslani} - {None}
    if len(typy) > 1:
        chyba(slozka.name, "A", "v dávce jsou různé druhy mailů ("
              + ", ".join(sorted(t or "neznámý" for t in typy)) + "), vyber podsložku")
    elif len(druhy) > 1:
        chyba(slozka.name, "C", f"v dávce jsou různé předměty ({len(druhy)} druhy)")
    v.typ = next(iter(typy)) if len(typy) == 1 else ""
    v.druh = next(iter(druhy)) if len(druhy) == 1 else ""

    kde_dite, kde_adresa = {}, {}
    for m in v.k_odeslani:
        for d in v.info[m.soubor]["deti"]:
            kde_dite.setdefault(d[:2], []).append(m.soubor)
        for a in {a.lower() for a in m.komu}:
            kde_adresa.setdefault(a, []).append(m.soubor)
    for (_, trida), soubory in sorted(kde_dite.items()):
        if len(soubory) > 1:
            chyba(soubory[1], "A", f"dítě ({trida}) je i v mailu {soubory[0]}")
    if v.typ in RODINNE:
        for a, soubory in sorted(kde_adresa.items()):
            if len(soubory) > 1:
                chyba(soubory[1], "A", f"adresa {a} je i v mailu {soubory[0]}")

    for adresar, (druh, obsah) in _prehledy(slozka, chyba).items():
        nazvy = sorted(p.name for p in adresar.glob("*.eml")) if adresar.is_dir() else []
        misto = adresar.relative_to(slozka).as_posix() or "."
        if druh == "názvy":
            for n in sorted(set(nazvy) - set(obsah)):
                chyba(f"{misto}/{n}", "A", "mail navíc, v přehledu výroby není")
            for n in sorted(set(obsah) - set(nazvy)):
                chyba(f"{misto}/{n}", "A", "mail z přehledu výroby ve složce chybí")
        elif obsah != len(nazvy):
            chyba(misto, "A", f"ve složce je {len(nazvy)} mailů, přehled výroby "
                  f"jich má {obsah}")

    if sablony is not None and v.druh:
        if v.druh in sablony:
            v.sablona = sablony[v.druh]
        # Neschválená, nebo změněná šablona (jiný podpis, nový odstavec):
        # návrh k (pře)schválení, dávka do schválení neprojde.
        if v.druh not in sablony or any(_je_sablona(c) for c in v.chyby):
            v.ke_schvaleni = navrh_sablony(v)
    return v


def navrh_sablony(v: Vysledek) -> dict:
    """Kostra z mailů dávky k přečtení a schválení člověkem."""
    maily = [m for m in v.k_odeslani if v.info[m.soubor].get("druh") == v.druh]
    navrh = {}
    for klic in ("text", "html"):
        kostry = [v.info[m.soubor].get("kostra_" + klic) for m in maily]
        kostry = [k for k in kostry if k is not None]
        vsechny = []
        for k in kostry:
            for o in k:
                if o not in vsechny:
                    vsechny.append(o)
        navrh[klic] = vsechny
        navrh["povinne_" + klic] = [o for o in vsechny if all(o in k for k in kostry)]
        navrh["cetnost_" + klic] = {o: sum(o in k for k in kostry) for o in vsechny}
    navrh["mailu"] = len(maily)
    return navrh


# ── protokol ───────────────────────────────────────────────────────

def zapis_protokol(v: Vysledek, kdy: datetime | None = None) -> dict:
    kdy = kdy or datetime.now()
    pocty = {
        "mailu": len(v.maily),
        "k_odeslani": len(v.k_odeslani),
        "bez_adresy": len(v.bez_adresy),
        "adres": sum(len(m.komu) for m in v.k_odeslani),
        "deti": sum(len(v.info.get(m.soubor, {}).get("deti", [])) for m in v.k_odeslani),
        "qr": sum(len(v.info.get(m.soubor, {}).get("qr", [])) for m in v.k_odeslani),
        "castka": round(sum(v.info.get(m.soubor, {}).get("castka", 0.0)
                            for m in v.k_odeslani), 2),
    }
    data = {
        "verze": 1,
        "kdy": kdy.isoformat(timespec="seconds"),
        "slozka": str(v.slozka),
        "typ": v.typ,
        "druh": v.druh,
        "vysledek": PROSLO if v.proslo else NEPROSLO,
        "sablona": ({k: v.sablona[k] for k in ("otisk", "schvalil", "kdy")}
                    if v.sablona else None),
        "pocty": pocty,
        "vadne": [{"soubor": s, "vrstva": vr, "duvod": d} for s, vr, d in v.chyby],
        "bez_adresy": v.bez_adresy,
        "maily": [{"soubor": m.soubor, "otisk": m.otisk, "komu": m.komu,
                   "predmet": m.predmet,
                   "deti": v.info.get(m.soubor, {}).get("deti", []),
                   "qr": v.info.get(m.soubor, {}).get("qr", []),
                   "castka": v.info.get(m.soubor, {}).get("castka", 0.0)}
                  for m in v.maily],
    }
    (v.slozka / PROTOKOL_JSON).write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    r = [f"Kontrola dávky konceptů, {kdy:%d. %m. %Y %H:%M}",
         f"Složka: {v.slozka}",
         f"Druh: {v.druh or v.typ or 'nerozpoznán'}",
         "",
         f"VÝSLEDEK: {data['vysledek']}",
         ""]
    if v.sablona:
        r.append(f"Šablona schválena: {v.sablona['schvalil']}, {v.sablona['kdy']}, "
                 f"otisk {v.sablona['otisk'][:12]}")
    elif v.ke_schvaleni:
        r.append(f"Šablona NENÍ schválená. Přečti {KE_SCHVALENI} a schval ji "
                 f"(Schvalit sablonu.bat).")
    r += ["",
          f"Mailů celkem: {pocty['mailu']}, k odeslání {pocty['k_odeslani']}, "
          f"bez adresy {pocty['bez_adresy']}",
          f"Adres: {pocty['adres']}, dětí: {pocty['deti']}, QR: {pocty['qr']}, "
          f"součet částek v QR: {pocty['castka']:,.2f} Kč".replace(",", " "),
          ""]
    if v.chyby:
        r.append(f"Vadné ({len(v.chyby)}), dokud tu něco je, nic se neodešle:")
        r += [f"  {s}  [{vr}]  {d}" for s, vr, d in v.chyby]
        r += ["", "Oprav zdroj (Bakaláři, akce.xlsx, šablonu), vyrob maily znovu "
              "a spusť kontrolu znovu. Ruční úpravy konceptů kontrola nepustí.", ""]
    if v.bez_adresy:
        r.append("Bez adresy (neodejdou, rodiče kontaktujte jinak):")
        r += [f"  {s}" for s in v.bez_adresy]
        r.append("")
    r.append("Maily k odeslání (soubor, počet adres, částka v QR):")
    r += [f"  {m.soubor}  {len(m.komu)}  {v.info.get(m.soubor, {}).get('castka', 0):.2f}"
          for m in v.k_odeslani]
    (v.slozka / PROTOKOL_TXT).write_text("\n".join(r) + "\n", encoding="utf-8")

    cesta_navrhu = v.slozka / KE_SCHVALENI
    if v.ke_schvaleni:
        cesta_navrhu.write_text(text_navrhu(v.druh, v.ke_schvaleni), encoding="utf-8")
    elif cesta_navrhu.exists():
        cesta_navrhu.unlink()
    return data


def text_navrhu(druh: str, n: dict) -> str:
    r = [f"Šablona ke schválení: {druh}",
         "",
         "Takhle zní maily dávky bez údajů dětí. {jméno}, {třída}, {VS},",
         "{částka}, {měsíc}, {datum}, {odkaz} a {č} dosadí program za každé dítě.",
         "Odstavec označený * je ve všech mailech, ostatní jen v některých.",
         f"Mailů v dávce: {n['mailu']}.",
         ""]
    klic = "html" if n["html"] else "text"
    r += [f"── text, jak ho uvidí rodič ({'HTML' if klic == 'html' else 'prostý text'}) ──", ""]
    for o in n[klic]:
        znak = "*" if o in n["povinne_" + klic] else f"({n['cetnost_' + klic][o]}x)"
        r.append(f"{znak} " + o.replace("\n", "\n   "))
        r.append("")
    return "\n".join(r)


def _je_sablona(c) -> bool:
    return c[1] == "C" and any(x in c[2] for x in (
        "není schválená", "mimo schválenou šablonu", "chybí odstavec schválené"))


def jine_nez_sablona(v: Vysledek) -> list:
    """Chyby, které schválením šablony nezmizí (vrstvy A, B a vadný text)."""
    return [c for c in v.chyby if not _je_sablona(c)]


def schval(v: Vysledek, kdo: str, cesta: Path, kdy: datetime | None = None) -> dict:
    if not v.ke_schvaleni:
        raise Chyba("Není co schvalovat: šablona dávky je už schválená, nebo "
                    "kontrola nenašla jednotný druh mailů.")
    if jine_nez_sablona(v):
        raise Chyba("Dávka má jiné chyby než neschválenou šablonu. Nejdřív je oprav, "
                    f"seznam je v {v.slozka / PROTOKOL_TXT}.")
    kdo = (kdo or "").strip()
    if not kdo:
        raise Chyba("Bez jména schvalujícího se šablona neschválí.")
    obsah = {"sablony": {}}
    if cesta.is_file():
        obsah = json.loads(cesta.read_text(encoding="utf-8"))
    s = {k: v.ke_schvaleni[k] for k in ("text", "html", "povinne_text", "povinne_html")}
    s["schvalil"] = kdo
    s["kdy"] = (kdy or datetime.now()).isoformat(timespec="seconds")
    s["otisk"] = otisk_sablony(v.druh, s)
    obsah.setdefault("sablony", {})[v.druh] = s
    cesta.parent.mkdir(parents=True, exist_ok=True)
    cesta.write_text(json.dumps(obsah, ensure_ascii=False, indent=1), encoding="utf-8")
    return s


def vypis(v: Vysledek, tisk=print) -> None:
    tisk(f"Kontrola dávky: {v.druh or v.typ or 'druh nerozpoznán'}")
    tisk(f"Mailů k odeslání: {len(v.k_odeslani)}, bez adresy: {len(v.bez_adresy)}")
    if v.chyby:
        tisk(f"NEPROŠLO, vadných nálezů {len(v.chyby)}. Prvních deset:")
        for s, vr, d in v.chyby[:10]:
            tisk(f"  {s}  [{vr}]  {d}")
        tisk(f"Celý seznam je v {v.slozka / PROTOKOL_TXT}.")
    elif not v.k_odeslani:
        tisk("NEPROŠLO, ve složce není žádný mail k odeslání.")
    else:
        tisk("PROŠLO.")


def cesta_ze_vstupu(text: str) -> Path:
    """Cesta přetažená do okna konzole bývá v uvozovkách."""
    return Path(text.strip().strip('"').strip("'").strip())


def main(argv=None, data=None, vstup=input, tisk=print) -> int:
    ap = argparse.ArgumentParser(description="Kontrola dávky konceptů .eml")
    ap.add_argument("slozka", nargs="?")
    ap.add_argument("--schvalit", action="store_true",
                    help="schválit šablonu dávky (po přečtení)")
    a = ap.parse_args(argv)
    data = Path(data) if data is not None else koren_dat()
    try:
        slozka = cesta_ze_vstupu(a.slozka or vstup(
            "Přetáhni sem složku s maily a stiskni Enter: "))
        if not slozka.is_dir():
            raise Chyba(f"Složka {slozka} neexistuje.")
        rej = nacti_rejstrik(data)
        cesta = cesta_schvaleni(data)
        v = zkontroluj(slozka, rej, nacti_schvaleni(cesta))
        zapis_protokol(v)
        if a.schvalit:
            if not v.ke_schvaleni:
                raise Chyba("Není co schvalovat: šablona dávky je už schválená, "
                            "nebo kontrola nenašla jednotný druh mailů.")
            if v.sablona:
                tisk(f"POZOR: text se liší od šablony, kterou schválil(a) "
                     f"{v.sablona['schvalil']} ({v.sablona['kdy']}). Schválením ji nahradíš.")
            if jine_nez_sablona(v):
                raise Chyba("Dávka má jiné chyby než neschválenou šablonu. Nejdřív je "
                            f"oprav, seznam je v {slozka / PROTOKOL_TXT}.")
            tisk(text_navrhu(v.druh, v.ke_schvaleni))
            kdo = vstup("Kdo text schvaluje (jména): ")
            if vstup("Schvaluješ text výše? Napiš SCHVALUJI: ").strip() != "SCHVALUJI":
                tisk("Neschváleno, nic se nezapsalo.")
                return 1
            s = schval(v, kdo, cesta)
            tisk(f"Schváleno: {s['schvalil']}, otisk {s['otisk'][:12]}. "
                 "Spusť kontrolu znovu.")
            return 0
        vypis(v, tisk)
        if v.ke_schvaleni:
            tisk(f"Šablona není schválená: přečti {slozka / KE_SCHVALENI} "
                 "a spusť Schvalit sablonu.bat.")
        return 0 if v.proslo else 1
    except Chyba as e:
        tisk(f"CHYBA: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
