"""Tests du moteur BourseRadar. Lancer :  python -m unittest discover -s engine/tests -v"""
import copy
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import common  # noqa: E402
import decouverte  # noqa: E402
import promouvoir  # noqa: E402
import veille  # noqa: E402
from common import Page  # noqa: E402

JOUR = date(2026, 12, 7)
REMPLISSAGE = "Informations générales sur le programme et sur la vie étudiante. " * 12


def page(texte="", **kw):
    ok = kw.pop("ok", True)
    return Page("https://exemple.org", ok=ok, texte=texte, **kw)


def bourse(id_, **kw):
    b = {"id": id_, "n": f"Bourse {id_}", "url": f"https://{id_}.example.gov", "st": "open", "dl": "2027-01-15", "ver": "2026-12-01"}
    b.update(kw)
    return b


def lancer(bourses, pages_par_url):
    donnees = {"bourses": bourses}
    return veille.executer(donnees, {}, lambda u: pages_par_url[u], JOUR)


class TestDates(unittest.TestCase):
    def dates(self, texte):
        return [d.isoformat() for d, _, _ in common.trouver_dates(texte)]

    def test_formats(self):
        self.assertEqual(self.dates("Deadline: 15 January 2027"), ["2027-01-15"])
        self.assertEqual(self.dates("Date limite : 1er décembre 2026"), ["2026-12-01"])
        self.assertEqual(self.dates("Closing date: January 15, 2027"), ["2027-01-15"])
        self.assertEqual(self.dates("until 2027-02-03"), ["2027-02-03"])
        self.assertEqual(self.dates("avant le 31 août 2027"), ["2027-08-31"])
        self.assertEqual(self.dates("le 31/01/2027"), ["2027-01-31"])

    def test_ambigu_ou_invalide_ignore(self):
        self.assertEqual(self.dates("le 03/04/2027"), [])
        self.assertEqual(self.dates("31 February 2027"), [])
        self.assertEqual(self.dates("15 January"), [])

    def test_limites_fenetre_et_mots(self):
        t = "Application deadline: 15 January 2027. Last year the deadline was 10 January 2025. Event on 20 March 2027."
        res = common.trouver_limites(t, JOUR)
        self.assertEqual([x["date"] for x in res], ["2027-01-15"])
        self.assertEqual(common.prochaine_limite(res, JOUR)["date"], "2027-01-15")

    def test_frais(self):
        self.assertIsNone(common.mention_frais("There is no application fee for this scholarship."))
        self.assertIsNotNone(common.mention_frais("An application fee of 50 USD must be paid."))
        self.assertIsNone(common.mention_frais("Tuition fees are fully covered."))

    def test_cameroun_et_domaines(self):
        self.assertTrue(common.mentionne_cameroun("Eligible countries: Cameroon, Chad"))
        self.assertTrue(common.mentionne_cameroun("Pays éligibles : Cameroun"))
        self.assertFalse(common.mentionne_cameroun("Cameroonian-style cuisine"))
        self.assertTrue(common.domaine_officiel("https://www.campusfrance.gouv.fr/x"))
        self.assertTrue(common.domaine_officiel("https://www.ox.ac.uk/x"))
        self.assertFalse(common.domaine_officiel("https://best-scholarships-2027.com"))


class TestVeille(unittest.TestCase):
    def test_cloture_automatique_sans_page(self):
        a = bourse("a", dl="2026-12-01")
        b = bourse("b")
        _, journal, _ = lancer([a, b], {a["url"]: page(ok=False, erreur="HTTP 404"), b["url"]: page(REMPLISSAGE)})
        self.assertEqual(a["st"], "closed")
        self.assertEqual(len(journal), 1)

    def test_reverification_automatique(self):
        a = bourse("a", ver="2026-10-01")
        texte = "Application deadline: 15 January 2027. " + REMPLISSAGE
        file, _, _ = lancer([a], {a["url"]: page(texte)})
        self.assertEqual(a["ver"], "2026-12-07")
        self.assertEqual([x for x in file if x["raison"] == "date_introuvable"], [])

    def test_date_introuvable_ne_met_pas_a_jour_ver(self):
        a = bourse("a")
        texte = "Application deadline: 20 February 2027. " + REMPLISSAGE
        file, _, _ = lancer([a], {a["url"]: page(texte)})
        self.assertEqual(a["ver"], "2026-12-01")
        alerte = [x for x in file if x["raison"] == "date_introuvable"]
        self.assertEqual(len(alerte), 1)
        self.assertIn("2027-02-20", alerte[0]["detail"])

    def test_nouvelle_date_proposee_pour_bourse_fermee(self):
        a = bourse("a", st="closed", dl=None)
        texte = "Applications close on 20 February 2027. " + REMPLISSAGE
        file, _, _ = lancer([a], {a["url"]: page(texte)})
        self.assertEqual([x["raison"] for x in file if x["raison"] == "nouvelle_date"], ["nouvelle_date"])
        self.assertEqual(a["st"], "closed")  # jamais publié tout seul

    def test_lien_mort_apres_trois_jours(self):
        a, b = bourse("a"), bourse("b")
        pages = {a["url"]: page(ok=False, erreur="HTTP 404"), b["url"]: page(REMPLISSAGE + "deadline 15 January 2027")}
        for jour_n in range(3):
            file, _, _ = lancer([a, b], pages) if jour_n == 0 else veille.executer({"bourses": [a, b]}, {}, lambda u: pages[u], JOUR)
        self.assertEqual(a["chk"]["fails"], 3)
        self.assertFalse(a["chk"]["ok"])
        self.assertTrue(any(x["raison"] == "lien_mort" for x in file))

    def test_site_bloque_nest_pas_un_lien_mort(self):
        a, b = bourse("a"), bourse("b")
        pages = {a["url"]: page(ok=False, bloquee=True, erreur="HTTP 403"), b["url"]: page(REMPLISSAGE)}
        file, _, _ = lancer([a, b], pages)
        self.assertTrue(a["chk"]["blocked"])
        self.assertNotIn("fails", a["chk"])
        self.assertTrue(any(x["raison"] == "bloquee" for x in file))

    def test_reseau_coupe_ne_change_rien(self):
        a, b = bourse("a"), bourse("b")
        pages = {a["url"]: page(ok=False, erreur="timeout"), b["url"]: page(ok=False, erreur="timeout")}
        file, _, stats = lancer([a, b], pages)
        self.assertTrue(stats["reseau_suspect"])
        self.assertNotIn("fails", a.get("chk", {}))
        self.assertEqual(file, [])

    def test_frais_signales(self):
        a = bourse("a")
        texte = "Deadline 15 January 2027. An application fee of 50 USD applies. " + REMPLISSAGE
        file, _, _ = lancer([a], {a["url"]: page(texte)})
        self.assertTrue(any(x["raison"] == "frais" for x in file))


class TestDecouverte(unittest.TestCase):
    def test_flux_filtre_et_dedoublonne(self):
        xml = (Path(__file__).parent / "fixtures" / "flux_exemple.xml").read_text(encoding="utf-8")
        annonces = decouverte.lire_flux(xml)
        self.assertEqual(len(annonces), 5)
        existants = [{"n": "Chevening Scholarships"}]
        candidats: list = []
        ajoutes = decouverte.traiter(annonces, "Flux d'exemple", existants, candidats, JOUR)
        self.assertEqual(ajoutes, 1)
        self.assertIn("Africa Scholarship 2027", candidats[0]["titre"])
        self.assertEqual(candidats[0]["limite"], "2027-03-15")
        # relancé : plus rien de neuf
        self.assertEqual(decouverte.traiter(annonces, "Flux d'exemple", existants, candidats, JOUR), 0)


FICHE = {
    "id": "tst", "n": "Bourse de test du gouvernement", "c": "FR", "dest": ["FR"], "lv": ["master"], "fl": ["all"],
    "fr": {"cov": "Frais d'études et allocation mensuelle couverts.", "el": "Dossier académique solide, moins de 30 ans."},
    "en": {"cov": "Tuition and monthly allowance are covered.", "el": "Solid academic record, under 30 years old."},
    "w": {"fr": "Souvent de novembre à janvier", "en": "Usually November to January"},
    "docs": ["passport", "diploma"], "url": "https://www.exemple.gouv.fr/bourse",
    "st": "open", "dl": "2027-03-01", "cmr": "yes", "cmr_src": "https://www.exemple.gouv.fr/pays",
}


class TestPromouvoir(unittest.TestCase):
    def erreurs(self, **modif):
        f = copy.deepcopy(FICHE)
        f.update(modif)
        return promouvoir.valider_fiche(f, [{"id": "csc"}], JOUR)

    def test_fiche_valide(self):
        self.assertEqual(self.erreurs(), [])

    def test_refus(self):
        self.assertTrue(self.erreurs(lv=["licence"]))
        self.assertTrue(self.erreurs(id="csc"))
        self.assertTrue(self.erreurs(dl="2026-11-01"))           # date passée pour une bourse ouverte
        self.assertTrue(self.erreurs(cmr="no"))
        self.assertTrue(self.erreurs(cmr_src=""))                # cmr yes sans preuve
        self.assertTrue(self.erreurs(c="AU"))                    # pays inconnu de l'appli
        self.assertTrue(self.erreurs(url="http://exemple.gouv.fr"))
        self.assertTrue(self.erreurs(url="https://meilleures-bourses.com"))  # pas officiel sans confirmation
        self.assertEqual(self.erreurs(url="https://meilleures-bourses.com", officiel_confirme=True), [])

    def test_pages(self):
        bon = "Deadline: 1 March 2027. Eligible countries include Cameroon. " + REMPLISSAGE
        erreurs, _ = promouvoir.verifier_pages(FICHE, lambda u: page(bon), JOUR)
        self.assertEqual(erreurs, [])
        mauvais = "Deadline: 1 April 2027. Application fee required: 40 EUR. " + REMPLISSAGE
        erreurs, _ = promouvoir.verifier_pages(FICHE, lambda u: page(mauvais), JOUR)
        self.assertEqual(len(erreurs), 3)  # frais + date introuvable + Cameroun absent

    def test_promotion_ajoute_ver_et_marque_la_piste(self):
        donnees = {"bourses": []}
        candidats = [{"titre": "Bourse de test du gouvernement 2027", "lien": "https://x.org/a", "statut": "nouveau"}]
        fiche = promouvoir.promouvoir(dict(FICHE, origine="https://x.org/a"), donnees, candidats, JOUR)
        self.assertEqual(fiche["ver"], "2026-12-07")
        self.assertEqual(len(donnees["bourses"]), 1)
        self.assertEqual(candidats[0]["statut"], "publiee")
        self.assertNotIn("origine", donnees["bourses"][0])


if __name__ == "__main__":
    unittest.main()
