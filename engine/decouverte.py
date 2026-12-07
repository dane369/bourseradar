"""Découverte de nouvelles pistes de bourses.

Le robot lit des flux RSS (engine/feeds.json), garde les annonces qui ressemblent à une bourse
accessible à des étudiants africains, écarte celles qui sentent l'arnaque ou qui sont déjà
publiées, et range le reste dans engine/candidates.json.

Une piste n'apparaît JAMAIS dans l'application telle quelle : elle doit passer par
engine/promouvoir.py, qui exige une fiche vérifiée sur la page officielle.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import timedelta
from email.utils import parsedate_to_datetime

from common import (FICHIER_BOURSES, FICHIER_CANDIDATS, FICHIER_FLUX, FICHIER_RAPPORT, aujourdhui,
                    ecrire_json, html_vers_texte, lire_json, maintenant_iso, parse_iso,
                    sans_accents, telecharger, trouver_limites)

POSITIFS = {
    "scholarship": 2, "bourse": 2, "fellowship": 1, "fully funded": 3, "fully-funded": 3,
    "africa": 2, "african": 2, "cameroon": 4, "cameroun": 4, "developing countr": 2,
    "international students": 1, "master": 1, "phd": 1, "bachelor": 1, "undergraduate": 1,
    "postgraduate": 1, "doctoral": 1, "government": 1, "2027": 1, "2028": 1,
}
NEGATIFS = {
    "webinar": 3, "internship": 2, "vacancy": 3, "job opening": 3, "loan": 4, "visa lottery": 4,
    "pay to apply": 5, "registration fee": 5, "application fee": 4, "whatsapp": 3, "telegram": 3,
    "grant writing": 3, "call for papers": 3, "conference": 2, "competition": 1, "prize": 1,
}
MOTS_BOURSE = ("scholarship", "bourse", "fellowship")
SCORE_MINIMUM = 4
DUREE_VIE_JOURS = 75
MAX_CANDIDATS = 150
MOTS_VIDES = {"scholarship", "scholarships", "bourse", "bourses", "fully", "funded", "program", "programme",
              "for", "the", "and", "apply", "now", "application", "applications", "open", "international",
              "students", "student", "study", "studies", "year", "2026", "2027", "2028", "with", "from",
              "africa", "african", "africans", "in", "of", "to", "at", "a", "an"}


def jetons(titre: str) -> set:
    mots = re.findall(r"[a-z0-9]+", sans_accents(titre.lower()))
    return {m for m in mots if len(m) > 2 and m not in MOTS_VIDES}


def similaires(a: str, b: str, seuil: float = 0.6) -> bool:
    ja, jb = jetons(a), jetons(b)
    if not ja or not jb:
        return False
    return len(ja & jb) / len(ja | jb) >= seuil


def _texte(el, *noms: str) -> str:
    for c in el:
        if c.tag.split("}")[-1] in noms:
            return (c.text or "").strip()
    return ""


def lire_flux(xml_source: str) -> list[dict]:
    """Annonces d'un flux RSS 2.0 ou Atom : [{titre, lien, publie, resume}]."""
    racine = ET.fromstring(xml_source)
    annonces = []
    for it in racine.iter():
        if it.tag.split("}")[-1] not in ("item", "entry"):
            continue
        lien = _texte(it, "link")
        if not lien:
            for c in it:
                if c.tag.split("}")[-1] == "link" and c.get("href"):
                    lien = c.get("href")
                    break
        brut = _texte(it, "description", "summary", "encoded", "content")
        publie = _texte(it, "pubDate", "published", "updated")
        try:
            publie = parsedate_to_datetime(publie).date().isoformat() if publie and "T" not in publie else publie[:10]
        except (TypeError, ValueError):
            publie = ""
        annonces.append({"titre": html_vers_texte(_texte(it, "title")), "lien": lien,
                         "publie": publie, "resume": html_vers_texte(brut)[:400]})
    return annonces


def noter(titre: str, resume: str):
    """(score, mots) ou None si l'annonce est à écarter."""
    texte = f"{titre} {resume}".lower()
    if not any(m in texte for m in MOTS_BOURSE):
        return None
    if any(m in texte for m in NEGATIFS if NEGATIFS[m] >= 4):
        return None
    score = sum(p for m, p in POSITIFS.items() if m in texte) - sum(p for m, p in NEGATIFS.items() if m in texte)
    mots = [m for m in POSITIFS if m in texte]
    return (score, mots) if score >= SCORE_MINIMUM else None


def traiter(annonces: list[dict], source: str, existants: list[dict], candidats: list[dict], jour) -> int:
    """Ajoute à `candidats` les annonces utiles et neuves. Retourne le nombre ajouté."""
    ajoutes = 0
    for a in annonces:
        if not a["titre"] or not a["lien"].startswith("http"):
            continue
        r = noter(a["titre"], a["resume"])
        if not r:
            continue
        limites = trouver_limites(f"{a['titre']}\n{a['resume']}", jour, passe=3650)
        if limites and all(x["date"] < jour.isoformat() for x in limites):
            continue  # annonce dont la date limite est déjà passée
        if any(c["lien"] == a["lien"] or similaires(c["titre"], a["titre"]) for c in candidats):
            continue
        if any(similaires(b["n"], a["titre"]) for b in existants):
            continue
        prochaine = next((x["date"] for x in limites if x["date"] >= jour.isoformat()), "")
        candidats.append({"titre": a["titre"], "lien": a["lien"], "source": source, "publie": a["publie"],
                          "resume": a["resume"][:240], "score": r[0], "mots": r[1], "limite": prochaine,
                          "statut": "nouveau", "vu": jour.isoformat()})
        ajoutes += 1
    return ajoutes


def purger(candidats: list[dict], jour) -> list[dict]:
    limite = jour - timedelta(days=DUREE_VIE_JOURS)
    gardes = [c for c in candidats if c.get("statut") != "nouveau" or (parse_iso(c.get("vu")) or jour) >= limite]
    gardes.sort(key=lambda c: (-c["score"], c["titre"]))
    return gardes[:MAX_CANDIDATS]


def main() -> None:
    jour = aujourdhui()
    flux = (lire_json(FICHIER_FLUX, {}) or {}).get("flux", [])
    existants = (lire_json(FICHIER_BOURSES, {}) or {}).get("bourses", [])
    candidats = (lire_json(FICHIER_CANDIDATS, {}) or {}).get("candidats", [])
    nouveaux, lus, en_echec = 0, 0, []
    for f in flux:
        page = telecharger(f["url"], brut=True)
        if not page.ok:
            en_echec.append(f["nom"])
            continue
        try:
            nouveaux += traiter(lire_flux(page.texte), f["nom"], existants, candidats, jour)
            lus += 1
        except ET.ParseError:
            en_echec.append(f["nom"])
    candidats = purger(candidats, jour)
    ecrire_json(FICHIER_CANDIDATS, {"maj": maintenant_iso(), "candidats": candidats})
    section = ["", "## Nouvelles pistes", "",
               f"- Flux lus : {lus} sur {len(flux)}" + (f" (en échec : {', '.join(en_echec)})" if en_echec else ""),
               f"- Nouvelles pistes aujourd'hui : {nouveaux} ; en attente de validation : "
               f"{sum(c['statut'] == 'nouveau' for c in candidats)}"]
    with open(FICHIER_RAPPORT, "a", encoding="utf-8") as fh:
        fh.write("\n".join(section) + "\n")
    print(f"Découverte terminée : {nouveaux} nouvelle(s) piste(s), {len(candidats)} en réserve.")


if __name__ == "__main__":
    main()
