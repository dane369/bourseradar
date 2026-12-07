"""Outils partagés du moteur BourseRadar.

Bibliothèque standard uniquement : rien à installer, ça tourne tel quel sur GitHub Actions.
"""
from __future__ import annotations

import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

RACINE = Path(__file__).resolve().parent.parent
SITE = RACINE / "docs"
MOTEUR = RACINE / "engine"
FICHIER_BOURSES = SITE / "bourses.json"
FICHIER_SOURCES = MOTEUR / "sources.json"
FICHIER_A_REVOIR = MOTEUR / "review_queue.json"
FICHIER_CANDIDATS = MOTEUR / "candidates.json"
FICHIER_FLUX = MOTEUR / "feeds.json"
FICHIER_RAPPORT = MOTEUR / "RAPPORT.md"

USER_AGENT = "Mozilla/5.0 (compatible; BourseRadarBot/1.0; veille de bourses d'etudes)"
MAX_OCTETS = 2_500_000


# --------------------------------------------------------------------------- temps / fichiers
def aujourdhui() -> date:
    """Date du jour (UTC). BR_AUJOURDHUI=AAAA-MM-JJ permet de la forcer pour un test."""
    forcee = os.environ.get("BR_AUJOURDHUI")
    return date.fromisoformat(forcee) if forcee else datetime.now(timezone.utc).date()


def maintenant_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(valeur) -> date | None:
    try:
        return date.fromisoformat(str(valeur)[:10]) if valeur else None
    except ValueError:
        return None


def lire_json(chemin, defaut=None):
    try:
        return json.loads(Path(chemin).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return defaut


def ecrire_json(chemin, valeur) -> None:
    Path(chemin).write_text(json.dumps(valeur, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def sans_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


# --------------------------------------------------------------------------- HTML -> texte
class _Extracteur(HTMLParser):
    IGNORER = {"script", "style", "noscript", "svg", "template", "head"}
    BLOCS = {"p", "div", "li", "ul", "ol", "br", "tr", "table", "section", "article", "header",
             "main", "aside", "h1", "h2", "h3", "h4", "h5", "h6", "dd", "dt", "blockquote", "form",
             "option", "td", "th", "footer", "nav"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.morceaux: list[str] = []
        self.profondeur = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.IGNORER:
            self.profondeur += 1
        elif tag in self.BLOCS:
            self.morceaux.append("\n")

    def handle_endtag(self, tag):
        if tag in self.IGNORER:
            self.profondeur = max(0, self.profondeur - 1)
        elif tag in self.BLOCS:
            self.morceaux.append("\n")

    def handle_data(self, data):
        if self.profondeur == 0:
            self.morceaux.append(data)


def normaliser(texte: str) -> str:
    texte = texte.replace("\xa0", " ").replace(" ", " ").replace("​", "")
    lignes = (re.sub(r"[ \t\r\f\v]+", " ", ligne).strip() for ligne in texte.split("\n"))
    return "\n".join(ligne for ligne in lignes if ligne)


def html_vers_texte(source: str) -> str:
    try:
        p = _Extracteur()
        p.feed(source)
        p.close()
        return normaliser("".join(p.morceaux))
    except Exception:  # HTML très cassé : on retombe sur un nettoyage grossier
        return normaliser(re.sub(r"<[^>]+>", " ", source))


# --------------------------------------------------------------------------- téléchargement
@dataclass
class Page:
    url: str
    ok: bool = False
    statut: int | None = None
    url_finale: str = ""
    texte: str = ""
    erreur: str = ""
    bloquee: bool = False
    ignoree: bool = False  # non lue (budget de temps dépassé) : ne compte ni comme succès ni comme échec

    @property
    def lisible(self) -> bool:
        """Vrai si la page a donné assez de texte pour qu'on puisse en juger."""
        return self.ok and len(self.texte) >= 300


MARQUEURS_BLOCAGE = ("captcha", "cf-chl", "attention required", "access denied", "are you a robot",
                     "just a moment", "enable javascript and cookies", "request blocked")


def telecharger(url: str, delai: int = 20, essais: int = 1, brut: bool = False) -> Page:
    """Télécharge une page. brut=True renvoie le contenu tel quel (flux RSS/XML)."""
    derniere = ""
    for i in range(essais + 1):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.5",
                "Accept-Language": "en,fr;q=0.8",
            })
            with urllib.request.urlopen(req, timeout=delai) as r:
                donnees = r.read(MAX_OCTETS)
                type_contenu = r.headers.get_content_type() or ""
                jeu = r.headers.get_content_charset() or "utf-8"
                statut, finale = r.status, r.geturl()
            if "pdf" in type_contenu:
                return Page(url, ok=True, statut=statut, url_finale=finale, erreur="PDF non lisible par le robot")
            try:
                source = donnees.decode(jeu, errors="replace")
            except LookupError:
                source = donnees.decode("utf-8", errors="replace")
            if brut:
                return Page(url, ok=True, statut=statut, url_finale=finale, texte=source)
            texte = html_vers_texte(source) if ("html" in type_contenu or "xml" in type_contenu) else normaliser(source)
            if len(texte) < 1500 and any(m in source.lower() for m in MARQUEURS_BLOCAGE):
                return Page(url, statut=statut, url_finale=finale, bloquee=True, erreur="protection anti-robot")
            return Page(url, ok=True, statut=statut, url_finale=finale, texte=texte)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 429):
                return Page(url, statut=e.code, bloquee=True, erreur=f"HTTP {e.code}")
            if e.code in (404, 410):
                return Page(url, statut=e.code, erreur=f"HTTP {e.code} (page introuvable)")
            derniere = f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            derniere = str(getattr(e, "reason", e))[:120]
        time.sleep(2 * (i + 1))
    return Page(url, erreur=derniere or "échec")


# --------------------------------------------------------------------------- dates
MOIS = {
    "january": 1, "jan": 1, "janvier": 1, "janv": 1,
    "february": 2, "feb": 2, "fevrier": 2, "fevr": 2,
    "march": 3, "mar": 3, "mars": 3,
    "april": 4, "apr": 4, "avril": 4, "avr": 4,
    "may": 5, "mai": 5,
    "june": 6, "jun": 6, "juin": 6,
    "july": 7, "jul": 7, "juillet": 7, "juil": 7,
    "august": 8, "aug": 8, "aout": 8,
    "september": 9, "sep": 9, "sept": 9, "septembre": 9,
    "october": 10, "oct": 10, "octobre": 10,
    "november": 11, "nov": 11, "novembre": 11,
    "december": 12, "dec": 12, "decembre": 12,
}
_FORMES = set(MOIS) | {"février", "févr", "août", "décembre", "déc"}
_NOMS = "|".join(sorted((re.escape(m) for m in _FORMES), key=len, reverse=True))
RE_JMA = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th|er)?\s*(?:of\s+|de\s+)?({_NOMS})\.?,?\s+(\d{{4}})\b", re.I)
RE_MJA = re.compile(rf"\b({_NOMS})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I)
RE_ISO = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
RE_NUM = re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](20\d{2})\b")


def _mois(nom: str) -> int:
    return MOIS[sans_accents(nom.lower())]


def trouver_dates(texte: str) -> list[tuple[date, int, int]]:
    """Toutes les dates complètes (avec année) du texte : [(date, début, fin)].

    Une date numérique ambiguë comme 03/04/2027 est ignorée : mieux vaut rater une date
    que d'en publier une fausse.
    """
    trouvees: list[tuple[date, int, int]] = []

    def ajouter(m, annee, mois, jour):
        try:
            trouvees.append((date(int(annee), int(mois), int(jour)), m.start(), m.end()))
        except ValueError:
            pass

    for m in RE_JMA.finditer(texte):
        ajouter(m, m.group(3), _mois(m.group(2)), m.group(1))
    for m in RE_MJA.finditer(texte):
        ajouter(m, m.group(3), _mois(m.group(1)), m.group(2))
    for m in RE_ISO.finditer(texte):
        ajouter(m, m.group(1), m.group(2), m.group(3))
    for m in RE_NUM.finditer(texte):
        a, b, an = int(m.group(1)), int(m.group(2)), m.group(3)
        if a > 12:
            ajouter(m, an, b, a)
        elif b > 12:
            ajouter(m, an, a, b)
        elif a == b:
            ajouter(m, an, a, b)
    return trouvees


MOTS_LIMITE = (
    "deadline", "closing date", "close on", "closes on", "closes", "applications close",
    "application closes", "apply by", "last date", "no later than", "submit by", "submission by",
    "must be submitted by", "due by", "due date", "date limite", "date de clôture", "clôture",
    "cloture", "avant le", "jusqu'au", "jusqu’au", "limite de dépôt", "dépôt des candidatures",
    "au plus tard", "dernier délai",
)
MOTS_OUVERTURE = (
    "applications open", "application opens", "open for applications", "now open",
    "applications are open", "candidatures ouvertes", "ouverture des candidatures", "apply now",
    "call for applications", "appel à candidatures", "appel a candidatures",
)
MOTS_FERMETURE = (
    "applications are closed", "applications closed", "application closed", "applications have closed",
    "no longer accepting applications", "is now closed", "are now closed", "has closed",
    "candidatures sont closes", "candidatures clôturées", "candidatures closes",
    "appel à candidatures est clos",
)


def trouver_limites(texte: str, jour: date, passe: int = 30, horizon: int = 550) -> list[dict]:
    """Dates proches d'un mot du type « deadline » / « date limite », triées par date."""
    bas, haut = jour.toordinal() - passe, jour.toordinal() + horizon
    res: dict[str, dict] = {}
    # Le mot « deadline » doit se trouver ENTRE la date précédente et celle-ci (ou juste après),
    # sinon « Deadline : 15 janvier 2027. Événement le 20 mars 2027 » ferait passer le 20 mars
    # pour une date limite.
    datees = sorted(trouver_dates(texte), key=lambda x: x[1])
    precedente_fin = 0
    for i, (d, a, b) in enumerate(datees):
        suivante_debut = datees[i + 1][1] if i + 1 < len(datees) else len(texte)
        debut_fenetre = max(precedente_fin, a - 90)
        fin_fenetre = min(b + 40, suivante_debut)
        precedente_fin = b
        if not bas <= d.toordinal() <= haut:
            continue
        fenetre = texte[debut_fenetre:fin_fenetre].lower()
        mots = [m for m in MOTS_LIMITE if m in fenetre]
        if not mots:
            continue
        contexte = re.sub(r"\s+", " ", texte[max(0, a - 70): b + 30]).strip()
        res.setdefault(d.isoformat(), {"date": d.isoformat(), "contexte": contexte, "mots": mots})
    return sorted(res.values(), key=lambda x: x["date"])


def prochaine_limite(limites: list[dict], jour: date) -> dict | None:
    futures = [x for x in limites if x["date"] >= jour.isoformat()]
    return futures[0] if futures else None


def marqueurs(texte: str) -> dict:
    bas = texte.lower()
    return {"ouvert": any(m in bas for m in MOTS_OUVERTURE), "ferme": any(m in bas for m in MOTS_FERMETURE)}


# --------------------------------------------------------------------------- signaux de confiance
RE_FRAIS = re.compile(
    r"(?:application|registration|processing|administration|admission|apply(?:ing)?)\s+fees?\b"
    r"|frais\s+de\s+(?:dossier|candidature|traitement)"
    r"|pay\s+(?:a|an|the)\s+[\w\s-]{0,25}fee\b",
    re.I,
)
NEGATIONS = ("no ", "without ", "free of", "not charge", "not require", "never ", "sans ", "aucun",
             "pas de ", "gratuit", "waive", "exempt", "free")


def mention_frais(texte: str) -> str | None:
    """Extrait d'une phrase qui parle de frais de candidature (sauf s'ils sont niés), sinon None."""
    for m in RE_FRAIS.finditer(texte):
        avant = texte[max(0, m.start() - 40): m.start()].lower()
        apres = texte[m.end(): m.end() + 25].lower()
        if any(n in avant for n in NEGATIONS) or any(n in apres for n in ("waive", "exempt", "free")):
            continue
        return re.sub(r"\s+", " ", texte[max(0, m.start() - 50): m.end() + 60]).strip()
    return None


def mentionne_cameroun(texte: str) -> bool:
    return bool(re.search(r"\bcamer(?:o+n|oun)s?\b", texte, re.I))


MOTIFS_OFFICIELS = (".gov", ".gouv.", ".gob.", ".go.", ".gc.ca", ".edu", ".ac.", ".europa.eu",
                    ".admin.ch", ".bund.de", ".esteri.it", ".daad.de")


def domaine_officiel(url: str) -> bool:
    """Heuristique : le site ressemble-t-il à celui d'un gouvernement ou d'une université ?"""
    hote = (urlparse(url).hostname or "").lower()
    return any(motif in hote or hote.endswith(motif.rstrip(".")) for motif in MOTIFS_OFFICIELS)
