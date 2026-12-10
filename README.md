# Corsica Ferry best price

Comparateur personnel de devis ferry Continent ↔ Bastia (été 2027) : Corsica Ferries (Savone, via Ferryhopper) et Corsica Linea (Marseille).

**👉 Tableau de bord (tendance, graphiques, analyse) : https://raw.githack.com/hugostrazzeri-ops/Corsica-Ferry-best-price/main/docs/index.html**

(Adresse GitHub Pages, une fois Pages activé sur `main` / `docs` : https://hugostrazzeri-ops.github.io/Corsica-Ferry-best-price/)

Résumé texte : [historique/README.md](historique/README.md). Une issue « alerte-prix » est ouverte automatiquement (et notifiée par e-mail) quand le meilleur aller + retour atteint un nouveau plus bas ou baisse d'au moins 3 %.

- `corsica-app/` : l'application (serveur local `python3 server.py`, voir son README) et la base `tarifs.sqlite3`.
- `.github/workflows/releve-quotidien.yml` : relevé automatique chaque matin sur GitHub Actions, puis mise à jour de la base et de `historique/` (graphique, tableaux, CSV). Lancement manuel possible depuis l'onglet *Actions* → *Relevé quotidien des prix* → *Run workflow*.
- `archives/` : anciennes versions .zip.

Pour couper le suivi Corsica Linea seul (qui ouvre des dossiers provisoires sur le site à chaque relevé) : ajouter `CORSICA_LINEA_AUTO: '0'` dans le bloc `env` du workflow.
