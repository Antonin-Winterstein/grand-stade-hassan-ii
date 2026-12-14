# grand-stade-hassan-ii

> **fix: Aymane n'avait pas encore son stade**
>
> 115 000 places en 20 × 15 cm, livrées avant le vrai.
>
> La puce au dos du cadre fait un `git pull` sur le chantier : approche ton téléphone quand tu veux, jusqu'au coup d'envoi.
>
> Closes #1<br>
> Reviewed-by: les Lions de l'Atlas<br>
> Signed-off-by: Antonin
>
> ديرو النية

La page qui s'ouvre quand on approche un téléphone du cadre : les dernières actus du Grand Stade Hassan II en français et en arabe, le compte à rebours jusqu'au Mondial 2030 et l'avancement du chantier.

## Comment ça marche

| Fichier | Rôle |
| --- | --- |
| `index.html` | Toute la page, sans rien à installer. |
| `news.json` | Les actus. Le fichier est réécrit par le script, jamais à la main. |
| `chantier.json` | Les étapes de la frise du chantier, tenues à la main. |
| `manifest.webmanifest` | Le nom, les couleurs et les icônes de la page quand on l'ajoute à l'écran d'accueil. |
| `scripts/fetch_news.py` | Lit Google Actualités dans les deux langues, écarte le hors-sujet et regroupe les articles qui racontent la même nouvelle. |
| `.github/workflows/actus.yml` | Toutes les 6 heures, lance le script, enregistre `news.json` s'il a changé et republie le site. |

Si Google Actualités ne répond pas, la page garde les actus précédentes.

## Mettre à jour à la main

- **Ajouter une étape du chantier** : une ligne dans `chantier.json`. Le point « tu es ici » se place tout seul à la date du jour.
- **Changer le message** : le bloc `<template id="message">` en haut de `index.html`.
- **Forcer une mise à jour des actus** : onglet **Actions**, puis **Actus du stade**, puis **Run workflow**.

Chaque modification envoyée sur la branche `main` republie le site.

## En local

Mettre à jour les actus :

```bash
python3 scripts/fetch_news.py
```

Lancer les tests du script :

```bash
python3 scripts/test_fetch_news.py
```

Voir la page sur http://localhost:8000 :

```bash
python3 -m http.server 8000
```
