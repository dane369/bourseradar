# BourseRadar v2 — mise en ligne et veille automatique

## Ce qui change par rapport à la version 1

- Les bourses ne sont plus écrites dans `index.html` : elles sont dans `docs/bourses.json`.
- Un robot gratuit (GitHub) relit chaque jour les pages officielles, puis republie le site tout seul.
- Chaque fiche peut maintenant afficher : date limite exacte, « Clôturée pour l'instant », badge « Cameroun éligible », « Vérifié le … ».

## Ce que le robot fait seul, et ce qu'il ne fait jamais seul

| Il le fait seul | Il ne le fait jamais seul |
|---|---|
| Passer une bourse en « Clôturée » quand sa date limite est dépassée | Publier une nouvelle date limite |
| Remettre « Vérifié le » à aujourd'hui si la date enregistrée est toujours sur la page officielle | Changer l'éligibilité du Cameroun ou ce que la bourse couvre |
| Repérer un lien officiel mort (alerte après 3 jours) | Ajouter une bourse à l'application |
| Repérer de nouvelles pistes de bourses (fichier `engine/candidates.json`) | |

Tout ce qui est incertain va dans `engine/RAPPORT.md` (liste « À revoir »). Tu me l'envoies, je vérifie sur les sites officiels, et je te rends un `bourses.json` à jour. Une bourse n'entre dans l'application qu'après un contrôle strict (`engine/promouvoir.py`) : page officielle lue, date limite retrouvée sur la page, aucun frais de candidature, Cameroun prouvé si on affiche le badge.

## Étape 1 — Remplir tes informations (avant d'envoyer quoi que ce soit)

Ouvre `docs/index.html` avec le Bloc-notes. En haut du script, dans le bloc `CONFIG`, remplace `WHATSAPP`, `OM_NUMBER`, `OM_NAME` et `SECRET` (voir l'ancien guide). Fais le même `SECRET` dans ton `admin.html`.

## Étape 2 — Mettre en ligne avec GitHub (gratuit, environ 20 minutes)

1. Crée un compte sur github.com (gratuit).
2. Crée un dépôt (bouton **New**) nommé `bourseradar`, en **Public**. Ne coche rien d'autre.
3. Sur la page du dépôt vide, clique **uploading an existing file**. Glisse DEDANS le contenu du dossier : `docs`, `engine`, `.github` et `.gitignore`. Clique **Commit changes**.
   - Si `.github` ne passe pas dans le glisser-déposer : clique **Add file → Create new file**, tape comme nom `.github/workflows/veille.yml`, colle le contenu du fichier `veille.yml`, puis valide.
   - **Ne mets JAMAIS `admin.html` dans ce dépôt.** Il contient ton SECRET. Le dépôt est public : tout ce qui y est, tout le monde peut le lire.
4. Va dans **Settings → Pages**. Sous « Build and deployment », choisis **Source : GitHub Actions**.
5. Va dans l'onglet **Actions**. Si GitHub demande d'activer les workflows, accepte. Ouvre « Veille et publication BourseRadar » → **Run workflow**.
6. Attends 2 à 5 minutes. Si tout est vert, l'adresse de ton site s'affiche dans **Settings → Pages** (de la forme `https://TON-NOM.github.io/bourseradar/`). Ouvre-la sur ton téléphone et teste.
7. Si c'est rouge : ouvre l'étape en échec, copie le texte de l'erreur, envoie-le moi.

Ensuite, le robot tourne tout seul chaque jour vers 06 h 17 (heure du Cameroun). Tu peux le relancer à la main avec **Run workflow**. Pour le premier lancement, regarde `engine/RAPPORT.md` : il doit indiquer combien de pages officielles ont été lues.

## Étape 3 — Ta routine (10 minutes par semaine)

1. Ouvre `engine/RAPPORT.md` sur GitHub.
2. Envoie-moi, dans une nouvelle conversation de ce projet : `RAPPORT.md`, `review_queue.json`, `candidates.json` et `docs/bourses.json`.
3. Je vérifie les points sur les sites officiels et je te rends un `bourses.json` mis à jour (et `sources.json` si besoin).
4. Sur GitHub : ouvre `docs`, **Add file → Upload files**, dépose le nouveau fichier (il remplace l'ancien), **Commit**. Le site se met à jour tout seul.

## Limites à connaître

- **22 bourses sur 24 sont encore « À confirmer ».** Seules Chevening et Commonwealth Master's sont confirmées (clôturées pour le cycle 2027/28, lu sur leurs sites officiels le 7 décembre 2026). L'application affiche cette incertitude : une date exacte n'apparaît en gras que si la fiche est vérifiée. Avant de vendre des forfaits, il faut vérifier les autres, en commençant par celles dont la date limite approche.
- **Le robot n'a pas encore tourné pour de vrai.** Je l'ai testé avec des pages simulées (18 tests) et l'application dans un navigateur. Mon environnement ne peut pas ouvrir les sites officiels. Le premier lancement sur GitHub est le vrai test. Certains sites bloqueront peut-être le robot : ils apparaîtront alors dans la section « Sites qui bloquent le robot ».
- **Les nouvelles pistes viennent d'agrégateurs** (Scholars4Dev, Opportunity Desk, Opportunities For Africans), pas de sources officielles, et je n'ai pas encore confirmé que leurs flux répondent. Ce ne sont que des pistes : rien n'est publié sans contrôle.
- **L'essai de 24 h, les codes et le paiement** n'ont pas changé. C'est le chantier 2 (paiement automatique).
- La lecture des dates est prudente : une date ambiguë (par exemple 03/04/2027) est ignorée plutôt que devinée.
