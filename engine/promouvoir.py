"""Publier une nouvelle bourse dans l'application, après contrôle automatique.

Usage :  python engine/promouvoir.py fiche.json [--hors-ligne]

La fiche est un objet JSON au même format qu'une entrée de docs/bourses.json, avec en plus :
  st   : "open" | "upcoming" | "closed" | "unknown"
  dl   : date limite "AAAA-MM-JJ" (obligatoire si st = open ou upcoming)
  cmr  : "yes" (Cameroun explicitement éligible, avec cmr_src), "check" ou "no"
  src  : (optionnel) autres pages officielles utiles, que la veille relira chaque jour
  officiel_confirme : true si le site n'est pas un site de gouvernement/université mais que tu
                      as confirmé à la main qu'il est bien l'organisme officiel
  verifie_a_la_main : true si le robot ne peut pas lire la page (bloquée, PDF, JavaScript)
                      mais que tu l'as lue toi-même
  origine : (optionnel) lien de la piste dans candidates.json, pour la marquer « publiée »

La fiche n'est publiée que si TOUS les contrôles passent.
"""
from __future__ import annotations

import argparse
import json
import re
import sys

from decouverte import similaires
from common import (FICHIER_BOURSES, FICHIER_CANDIDATS, FICHIER_SOURCES, aujourdhui, domaine_officiel,
                    ecrire_json, lire_json, maintenant_iso, mention_frais, mentionne_cameroun, parse_iso,
                    telecharger, trouver_dates)

NIVEAUX = {"bachelor", "master", "phd"}
DOMAINES = {"all", "eng", "sci", "health", "bus", "law", "hum", "edu", "agri", "ict", "media", "arts", "other"}
PAYS = {"CN", "FR", "DE", "GB", "US", "CA", "TR", "KR", "JP", "HU", "SE", "IT", "RU", "MA", "ZA", "NL", "CM", "AF", "EU"}
DOCS = {"passport", "diploma", "transcripts", "recs", "motivation", "cv", "project", "language", "medical",
        "police", "photo", "birth", "work", "inst"}
STATUTS = {"open", "upcoming", "closed", "unknown"}
CHAMPS_TEMPORAIRES = ("officiel_confirme", "verifie_a_la_main", "origine")


def valider_fiche(f: dict, existantes: list, jour) -> list[str]:
    """Contrôles de forme et de cohérence (sans réseau). Retourne la liste des erreurs."""
    e: list[str] = []

    def exige(condition, message):
        if not condition:
            e.append(message)

    exige(re.fullmatch(r"[a-z0-9]{2,12}", str(f.get("id", ""))), "id : 2 à 12 caractères a-z0-9")
    exige(f.get("id") not in {b["id"] for b in existantes}, "id : déjà utilisé par une autre bourse")
    exige(isinstance(f.get("n"), str) and len(f["n"].strip()) >= 5, "n : nom de la bourse manquant")
    exige(f.get("c") in PAYS, f"c : pays « {f.get('c')} » inconnu de l'application "
                              f"(à ajouter d'abord dans index.html : {', '.join(sorted(PAYS))})")
    exige(f.get("dest") and set(f["dest"]) <= PAYS, "dest : liste de pays connus de l'application")
    exige(f.get("lv") and set(f["lv"]) <= NIVEAUX, "lv : niveaux parmi bachelor, master, phd")
    exige(f.get("fl") and set(f["fl"]) <= DOMAINES, "fl : domaines connus (ou [\"all\"])")
    for langue in ("fr", "en"):
        bloc = f.get(langue) or {}
        exige(len(str(bloc.get("cov", "")).strip()) >= 20, f"{langue}.cov : ce que la bourse couvre (≥ 20 caractères)")
        exige(len(str(bloc.get("el", "")).strip()) >= 20, f"{langue}.el : conditions à vérifier (≥ 20 caractères)")
    w = f.get("w") or {}
    exige(w.get("fr") and w.get("en"), "w : période habituelle en français ET en anglais")
    exige(f.get("docs") and set(f["docs"]) <= DOCS, "docs : pièces connues de l'application")
    exige(str(f.get("url", "")).startswith("https://"), "url : adresse https obligatoire")
    exige(f.get("st") in STATUTS, "st : open, upcoming, closed ou unknown")
    dl = parse_iso(f.get("dl"))
    exige(not f.get("dl") or dl is not None, "dl : format AAAA-MM-JJ")
    if f.get("st") in ("open", "upcoming"):
        exige(dl is not None and dl >= jour, "dl : date limite FUTURE obligatoire pour une bourse ouverte ou à venir")
    exige(f.get("cmr") in ("yes", "check"), "cmr : « yes » (avec cmr_src) ou « check » ; une bourse fermée au Cameroun ne se publie pas")
    if f.get("cmr") == "yes":
        exige(str(f.get("cmr_src", "")).startswith("https://"),
              "cmr_src : adresse officielle qui prouve l'éligibilité du Cameroun")
    if str(f.get("url", "")).startswith("https://") and not domaine_officiel(f["url"]):
        exige(f.get("officiel_confirme") is True,
              "domaine non reconnu comme officiel (gouvernement/université) : ajoute officiel_confirme:true "
              "après avoir vérifié à la main qu'il s'agit bien de l'organisme")
    return e


def verifier_pages(f: dict, telecharger_fn, jour):
    """Contrôles sur les pages officielles. Retourne (erreurs, avertissements)."""
    erreurs: list[str] = []
    avert: list[str] = []
    urls = [f["url"]] + [u for u in f.get("src", []) if u != f["url"]]
    if f.get("cmr_src") and f["cmr_src"] not in urls:
        urls.append(f["cmr_src"])
    pages = {u: telecharger_fn(u) for u in urls}
    principale = pages[f["url"]]
    main = f.get("verifie_a_la_main") is True
    if not principale.ok:
        if main:
            avert.append(f"page principale illisible pour le robot ({principale.erreur}) : lecture manuelle déclarée")
        else:
            erreurs.append(f"page officielle inaccessible ({principale.erreur}) ; si tu l'as lue toi-même, ajoute verifie_a_la_main:true")
    lisibles = [p for p in pages.values() if p.lisible]
    if not lisibles:
        if main:
            avert.append("aucune page lisible : contrôles de contenu sautés (lecture manuelle déclarée)")
        elif principale.ok:
            erreurs.append("la page ne donne pas de texte au robot (PDF ou JavaScript) ; ajoute verifie_a_la_main:true")
        return erreurs, avert
    texte = "\n".join(p.texte for p in lisibles)
    frais = mention_frais(texte)
    if frais:
        erreurs.append(f"frais de candidature mentionnés : « {frais} »")
    dl = parse_iso(f.get("dl"))
    if dl and dl not in {d for d, _, _ in trouver_dates(texte)}:
        erreurs.append(f"la date limite {dl.isoformat()} ne figure sur aucune des pages officielles lues")
    if f.get("cmr") == "yes" and not mentionne_cameroun(texte):
        erreurs.append("cmr = yes, mais « Cameroun/Cameroon » ne figure sur aucune page lue (mets la page de la liste des pays dans cmr_src)")
    return erreurs, avert


def promouvoir(f: dict, donnees: dict, candidats: list, jour) -> dict:
    fiche = {k: v for k, v in f.items() if k not in CHAMPS_TEMPORAIRES}
    fiche["ver"] = jour.isoformat()
    fiche["chk"] = {"ok": True, "fails": 0, "last": jour.isoformat()}
    donnees["bourses"].append(fiche)
    origine = f.get("origine", "")
    for c in candidats:
        if (origine and c["lien"] == origine) or similaires(c["titre"], f["n"]):
            c["statut"] = "publiee"
    return fiche


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("fiche", help="fichier JSON de la fiche à publier")
    ap.add_argument("--hors-ligne", action="store_true", help="ne contrôler que la forme, sans lire les pages")
    args = ap.parse_args()
    jour = aujourdhui()
    with open(args.fiche, encoding="utf-8") as fh:
        f = json.load(fh)
    donnees = lire_json(FICHIER_BOURSES)
    erreurs = valider_fiche(f, donnees["bourses"], jour)
    avert: list[str] = []
    if not erreurs and not args.hors_ligne:
        erreurs, avert = verifier_pages(f, telecharger, jour)
    elif not erreurs:
        avert.append("mode hors ligne : les pages officielles n'ont PAS été relues")
    for a in avert:
        print("⚠️ ", a)
    if erreurs:
        print("❌ Fiche refusée :")
        for x in erreurs:
            print("  -", x)
        return 1
    cand = lire_json(FICHIER_CANDIDATS, {"candidats": []})
    fiche = promouvoir(f, donnees, cand["candidats"], jour)
    donnees.setdefault("meta", {})["maj"] = maintenant_iso()
    ecrire_json(FICHIER_BOURSES, donnees)
    ecrire_json(FICHIER_CANDIDATS, cand)
    sources = lire_json(FICHIER_SOURCES, {})
    sources[fiche["id"]] = {"urls": [fiche["url"]] + [u for u in f.get("src", []) if u != fiche["url"]]}
    ecrire_json(FICHIER_SOURCES, sources)
    print(f"✅ « {fiche['n']} » publiée (vérifiée le {fiche['ver']}). Elle apparaîtra dans l'application au prochain déploiement.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
