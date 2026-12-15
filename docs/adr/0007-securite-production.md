# ADR-0007 — Sécurité de la plateforme pour la production

- **Statut** : adopté
- **Date** : 2026-12-13
- **Lié à** : [docs/security.md](../security.md) (modèle de menace, déploiement, rotation)

## Contexte

L'audit du 2026-12-13 relevait, sur une stack pensée pour le poste local :

- tous les ports (Postgres, Redis, Kafka, MinIO, Airflow, MLflow, Prometheus, Grafana, API)
  publiés sur toutes les interfaces ;
- des mots de passe par défaut (`ais/ais`, `airflow/airflow`, `admin/admin`, MinIO
  `minio-password-change-me`, secrets Airflow fixes) ;
- Redis, Kafka et MLflow sans authentification ;
- une API sans authentification, connectée avec le rôle propriétaire de la base ;
- des modèles chargés par `joblib` (pickle) sans contrôle d'intégrité ;
- des archives DMA en HTTP ;
- aucun contrôle de sécurité en CI.

L'application doit être déployée en production.

## Décision

1. **Un seul point d'entrée** : le proxy nginx du conteneur `web` (non privilégié, port 8080).
   Il authentifie (htpasswd), filtre (GET seul vers l'API, limites de débit et de connexions),
   pose les en-têtes de sécurité (CSP, HSTS, `nosniff`, `DENY`), et relaie `/api` et `/ws` en
   ajoutant un jeton interne. Le frontend appelle l'API sur sa propre origine. TLS est terminé
   devant (répartiteur ou proxy de l'hôte).
2. **Défense en profondeur dans l'API** : jeton interne exigé, origine du WebSocket vérifiée,
   plafond de connexions, contrôles de configuration au démarrage en production, `/docs` masqué.
3. **Réseaux séparés** : `edge`, `backend` (interne, sans Internet), `egress`, `admin`. Les
   interfaces d'admin ne sont publiées que sur 127.0.0.1, par `compose.dev.yml`, en dev.
4. **Aucun secret par défaut** : `${VAR:?}` partout ; `.env.example` et un générateur.
5. **Moindre privilège** : rôle Postgres `ais_api` en lecture seule ; un compte MinIO par
   écrivain ; authentification Redis, Kafka (SASL/PLAIN) et MLflow (basic-auth).
6. **Intégrité de la chaîne ML** : SHA-256 de chaque modèle enregistré, épinglé et vérifié avant
   désérialisation ; DMA en HTTPS seulement ; garde-fou contre les bombes de décompression.
7. **CI** : gitleaks, bandit, pip-audit, npm audit, politique Compose, Trivy.

## Alternatives écartées

- **Authentification dans l'API (JWT/OIDC)** : plus de code applicatif à maintenir pour un
  site en lecture seule. Le proxy protège aussi les fichiers statiques et le WebSocket. Un
  OIDC (oauth2-proxy) pourra se placer devant le proxy sans toucher à l'API.
- **Chiffrement TLS interne (Kafka SASL_SSL, Postgres TLS)** : utile en multi-hôtes ; sur un
  hôte unique, le réseau interne Docker isole déjà ce trafic. Le client Kafka accepte
  `SASL_SSL` sans changement de code.
- **Remplacer joblib par un format sans pickle (skops, ONNX)** : changerait le format des
  modèles déjà épinglés ; la vérification d'empreinte avant chargement ferme la même porte
  d'entrée (un fichier remplacé dans le stockage).

## Conséquences

- Un `.env` complet est requis, même en local (le générateur le remplit).
- Les volumes existants gardent leurs anciens mots de passe pour Airflow, Grafana et MLflow :
  voir la procédure de rotation dans `docs/security.md`.
- `pip` est retiré des images de service (inutile à l'exécution, et il embarque un
  `pkg_resources` ancien signalé par Trivy).
- `orjson`, déclaré mais jamais importé, est retiré. Il portait des failles sans correctif.
  pyarrow passe en 23.0.1 (CVE corrigée) et vitest en 5 (failles critiques de tinypool).
