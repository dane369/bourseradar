"""Veille quotidienne des bourses publiées dans docs/bourses.json.

Ce que le robot fait SEUL (règles sûres) :
  - passer une bourse en « clôturée » quand sa date limite est dépassée ;
  - relire la page officielle et, si la date limite enregistrée y figure toujours,
    remettre « Vérifié le » à aujourd'hui ;
  - compter les liens morts et prévenir après 3 jours d'échec.

Ce qu'il ne fait JAMAIS seul : publier une nouvelle date, changer une éligibilité ou
une couverture. Il les met dans engine/review_queue.json (et RAPPORT.md) pour validation.
"""
from __future__ import annotations

import argparse
import hashlib
import time
from concurrent.futures import ThreadPoolExecutor

from common import (FICHIER_A_REVOIR, FICHIER_BOURSES, FICHIER_RAPPORT, FICHIER_SOURCES, Page, aujourdhui,
                    ecrire_json, lire_json, marqueurs, maintenant_iso, mention_frais, parse_iso,
                    prochaine_limite, telecharger, trouver_dates, trouver_limites)

JOURS_AVANT_ALERTE_LIEN = 3
JOURS_VERIFICATION_ANCIENNE = 60


def signaler(file: list, b: dict, raison: str, detail: str, cle: str = "") -> None:
    file.append({"id": b["id"], "nom": b["n"], "raison": raison, "detail": detail, "cle": cle})


def appliquer_regles(b: dict, pages: list, jour, a_revoir: list, journal: list, reseau_suspect: bool) -> None:
    chk = b.setdefault("chk", {})
    dl = parse_iso(b.get("dl"))

    # 1) Règle de date pure : ne dépend d'aucune page.
    if dl and dl < jour and b.get("st") in ("open", "upcoming"):
        b["st"] = "closed"
        journal.append(f"« {b['n']} » passe à « clôturée » (date limite du {dl.isoformat()} dépassée).")

    # 2) La page officielle répond-elle ?
    pages = [p for p in pages if not p.ignoree]
    if not pages:
        return  # rien lu aujourd'hui (budget de temps) : on ne juge pas
    pages_ok = [p for p in pages if p.ok]
    if not pages_ok:
        if reseau_suspect:
            return  # le problème vient probablement du robot, pas des sites : on ne compte rien
        if pages and all(p.bloquee for p in pages):
            chk.update(blocked=True, erreur=pages[0].erreur)
            signaler(a_revoir, b, "bloquee", "Le site bloque le robot : à vérifier à la main de temps en temps.")
            return
        chk["fails"] = chk.get("fails", 0) + 1
        chk["erreur"] = "; ".join(sorted({p.erreur for p in pages if p.erreur}))[:160]
        if chk["fails"] >= JOURS_AVANT_ALERTE_LIEN:
            chk["ok"] = False
            signaler(a_revoir, b, "lien_mort",
                     f"La page officielle ne répond plus depuis {chk['fails']} jours ({chk['erreur']}).")
        return

    lisibles = [p for p in pages_ok if p.lisible]
    texte = "\n".join(p.texte for p in lisibles)
    chk.update(ok=True, fails=0, blocked=False, last=jour.isoformat(), erreur="", lisible=bool(lisibles),
               hash=hashlib.sha1(texte.encode("utf-8")).hexdigest()[:12] if texte else "")

    # 3) Ancienneté de la dernière vérification
    ver = parse_iso(b.get("ver"))
    if not ver:
        signaler(a_revoir, b, "jamais_verifiee", "Cette fiche n'a jamais été vérifiée sur le site officiel.")
    elif (jour - ver).days > JOURS_VERIFICATION_ANCIENNE:
        signaler(a_revoir, b, "verification_ancienne",
                 f"Dernière vérification complète il y a {(jour - ver).days} jours.", cle=str(ver))

    if not lisibles:
        return  # PDF ou page construite par JavaScript : aucun jugement possible

    # 4) Date limite : reconfirmer ou proposer
    dates_page = {d for d, _, _ in trouver_dates(texte)}
    prochaine = prochaine_limite(trouver_limites(texte, jour), jour)
    marq = marqueurs(texte)
    if dl and b.get("st") in ("open", "upcoming"):
        if dl in dates_page:
            b["ver"] = jour.isoformat()
        else:
            detail = f"La date limite enregistrée ({dl.strftime('%d/%m/%Y')}) n'apparaît plus sur la page officielle."
            if prochaine and prochaine["date"] != dl.isoformat():
                detail += f" Date détectée à la place : {prochaine['date']} — « {prochaine['contexte']} »."
            signaler(a_revoir, b, "date_introuvable", detail, cle=dl.isoformat())
    elif prochaine:
        etat = " (la page parle de candidatures ouvertes)" if marq["ouvert"] else ""
        signaler(a_revoir, b, "nouvelle_date",
                 f"Date limite détectée : {prochaine['date']}{etat} — « {prochaine['contexte']} ».",
                 cle=prochaine["date"])

    # 5) Frais de candidature
    frais = mention_frais(texte)
    if frais:
        signaler(a_revoir, b, "frais", f"La page parle de frais de candidature : « {frais} ».")


def fusionner_file(precedente: list, nouvelle: list, jour) -> list:
    """Garde la date « depuis » des alertes déjà connues ; celles qui ont disparu sont réglées."""
    anciens = {(x["id"], x["raison"], x.get("cle", "")): x for x in precedente}
    for x in nouvelle:
        x["depuis"] = anciens.get((x["id"], x["raison"], x.get("cle", "")), {}).get("depuis", jour.isoformat())
    return nouvelle


def urls_de(b: dict, sources: dict) -> list:
    return (sources.get(b["id"]) or {}).get("urls") or [b["url"]]


def executer(donnees: dict, sources: dict, telecharger_fn, jour, budget_s: float = 720, threads: int = 6):
    bourses = donnees["bourses"]
    # Chaque adresse n'est lue qu'une fois (plusieurs bourses partagent le même site), en parallèle,
    # avec un budget de temps : au-delà, les pages restantes sont simplement ignorées pour aujourd'hui.
    fin = time.monotonic() + budget_s

    def lire(u):
        if time.monotonic() > fin:
            return Page(u, erreur="non lue (budget de temps)", ignoree=True)
        return telecharger_fn(u)

    uniques = sorted({u for b in bourses for u in urls_de(b, sources)})
    with ThreadPoolExecutor(max_workers=threads) as ex:
        futures = {u: ex.submit(lire, u) for u in uniques}
        lues = {u: f.result() for u, f in futures.items()}
    pages_par_id = {b["id"]: [lues[u] for u in urls_de(b, sources)] for b in bourses}
    toutes = [p for p in lues.values() if not p.ignoree]
    ok = sum(p.ok for p in toutes)
    echecs = sum((not p.ok) and (not p.bloquee) for p in toutes)
    reseau_suspect = bool(toutes) and (ok == 0 or echecs / len(toutes) >= 0.7)

    a_revoir: list = []
    journal: list = []
    for b in bourses:
        appliquer_regles(b, pages_par_id[b["id"]], jour, a_revoir, journal, reseau_suspect)
    stats = {"bourses": len(bourses), "pages": len(toutes), "pages_ok": ok,
             "pages_bloquees": sum(p.bloquee for p in toutes), "pages_en_echec": echecs,
             "reseau_suspect": reseau_suspect,
             "reverifiees": sum(1 for b in bourses if (b.get("chk") or {}).get("last") == jour.isoformat()
                                and b.get("ver") == jour.isoformat())}
    return a_revoir, journal, stats


TITRES_RAISONS = {
    "date_introuvable": "Date limite à contrôler", "nouvelle_date": "Nouvelle date détectée",
    "frais": "Frais mentionnés", "lien_mort": "Lien officiel mort",
    "verification_ancienne": "Vérification ancienne", "jamais_verifiee": "Jamais vérifiée",
}


def ecrire_rapport(jour, a_revoir: list, journal: list, stats: dict) -> None:
    lignes = [
        "# Rapport de veille BourseRadar", "",
        f"Dernière exécution : {maintenant_iso()}", "",
        f"- Bourses suivies : {stats['bourses']}",
        f"- Pages officielles lues : {stats['pages_ok']} sur {stats['pages']} "
        f"({stats['pages_bloquees']} bloquées, {stats['pages_en_echec']} en échec)",
        f"- Revérifiées automatiquement aujourd'hui : {stats['reverifiees']}",
    ]
    if stats["reseau_suspect"]:
        lignes += ["", "> ⚠️ Presque toutes les pages ont échoué : problème de réseau probable côté robot. "
                       "Aucun lien n'a été compté comme mort aujourd'hui."]
    utiles = [x for x in a_revoir if x["raison"] != "bloquee"]
    bloquees = [x for x in a_revoir if x["raison"] == "bloquee"]
    lignes += ["", f"## À revoir ({len(utiles)})", ""]
    if utiles:
        lignes += ["| Bourse | Raison | Détail | Depuis |", "|---|---|---|---|"]
        for x in utiles:
            detail = x["detail"].replace("|", "/")
            lignes.append(f"| {x['nom']} | {TITRES_RAISONS.get(x['raison'], x['raison'])} | {detail} | {x['depuis']} |")
    else:
        lignes.append("Rien à revoir aujourd'hui.")
    lignes += ["", "## Changements automatiques du jour", ""]
    lignes += [f"- {j}" for j in journal] or ["Aucun."]
    if bloquees:
        lignes += ["", "## Sites qui bloquent le robot (à ouvrir à la main de temps en temps)", ""]
        lignes += [f"- {x['nom']}" for x in bloquees]
    FICHIER_RAPPORT.write_text("\n".join(lignes) + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--budget", type=float, default=12, help="minutes maximum consacrées à la lecture des pages")
    ap.add_argument("--threads", type=int, default=6, help="pages lues en même temps")
    args = ap.parse_args()
    jour = aujourdhui()
    donnees = lire_json(FICHIER_BOURSES)
    sources = lire_json(FICHIER_SOURCES, {})
    precedente = lire_json(FICHIER_A_REVOIR, [])
    a_revoir, journal, stats = executer(donnees, sources, telecharger, jour, args.budget * 60, args.threads)
    a_revoir = fusionner_file(precedente, a_revoir, jour)
    donnees.setdefault("meta", {})["maj"] = maintenant_iso()
    ecrire_json(FICHIER_BOURSES, donnees)
    ecrire_json(FICHIER_A_REVOIR, a_revoir)
    ecrire_rapport(jour, a_revoir, journal, stats)
    print(f"Veille terminée : {stats}")
    print(f"{len(a_revoir)} point(s) à revoir, {len(journal)} changement(s) automatique(s).")


if __name__ == "__main__":
    main()
