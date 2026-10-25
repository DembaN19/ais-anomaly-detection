# ADR-0005 — Choix de la source AIS

- **Statut** : proposé
- **Date** : 2026-10-25
- **Issue** : #3 — Étudier les sources AIS
- **Lié à** : [ADR-0003](0003-provider-agnostic.md) (provider interchangeable)

## Contexte

L'ingestion ne branche aujourd'hui que l'adaptateur `fixture`, qui génère des données synthétiques
(`services/ingestion/src/ais_ingestion/adapters/fixture.py`). Il faut une source réelle couvrant la
zone opérationnelle `config/geo/horn_of_africa.geojson` (lon 32–58, lat 8–32 : mer Rouge,
Bab-el-Mandeb, golfe d'Aden, Djibouti, Berbera, côte somalienne).

Contraintes propres à la zone :

- **Couverture terrestre faible.** Les réseaux collaboratifs reposent sur des antennes côtières
  bénévoles (portée d'environ 20 à 40 milles nautiques), rares autour de la Corne de l'Afrique.
  Le large du golfe d'Aden et de l'océan Indien n'est vu correctement que par **satellite (S-AIS)**.
- **Cas d'usage** : détecter les anomalies (gaps AIS, loitering, rencontres, cf. `KPI_metier.md`).
  Un gap n'a de sens que si la zone est bien couverte, sinon on détecte des trous de réception et
  pas des coupures volontaires.
- **Architecture** : flux continu → Kafka (`ais.positions.v1`), donc une source en push
  (WebSocket ou stream) s'intègre plus simplement que du polling.

## Critères

| Critère | Poids |
|---|---|
| Couverture Corne de l'Afrique (côtière + large) | élevé |
| Coût | élevé (projet POC) |
| Fréquence / latence | moyen |
| CGU compatibles (usage interne, stockage, éventuel usage commercial) | élevé |
| Facilité d'intégration (push, format, auth) | moyen |
| Historique disponible (entraînement ML) | moyen |

## Comparatif

### Sources temps réel

| Source | Type | Coût | Fréquence / latence | Couverture Corne de l'Afrique | CGU / limites | Intégration |
|---|---|---|---|---|---|---|
| **aisstream.io** | Terrestre collaboratif | Gratuit (inscription via GitHub) | Temps réel, push | Non documentée, probablement côtière seulement (ports Djibouti / Aden / Jeddah au mieux). **À mesurer.** | Aucun SLA, pas de rejeu des événements. 3 connexions par compte, bbox obligatoire, 1 mise à jour d'abonnement/s. Limites de bande passante sur les connexions non compressées depuis sept. 2026. Licence commerciale non précisée. | WebSocket JSON, filtre bbox / MMSI / type de message. Très simple. |
| **AISHub** | Terrestre collaboratif (~900 stations) | Gratuit **en échange d'un flux** : il faut fournir sa propre station AIS (≥ 10 navires, ≥ 90 % de disponibilité, délai ≤ 10 s) | Polling ≥ 60 s | Faible dans la zone (réseau surtout Europe / Amérique du Nord) | Interdit de revendre un flux issu d'une autre source publique. Inaccessible sans antenne. | REST (XML / JSON / CSV), polling |
| **MarineTraffic (Kpler)** | Terrestre (milliers de stations) + satellite en option | Payant, sur devis, crédits facturés par ligne de réponse. Ordre de grandeur annoncé de quelques centaines à quelques milliers d'€/mois (non vérifié). | Polling, cache par service | Correcte près des côtes. Satellite indispensable au large. | Contrat commercial, redistribution restreinte | REST, clé API par service |
| **Spire Maritime → Kpler** | Satellite + terrestre | Payant, entreprise, sur devis (developers.kpler.com) | Quasi temps réel (constellation « Real Time ») | **Bonne, y compris au large** | Contrat commercial. APIs Spire en migration vers Kpler depuis le rachat (2025). | Stream / GraphQL / REST |
| **VesselFinder API** | Terrestre + satellite | Crédits : 1 crédit par position terrestre, 10 par position satellite | Polling | Correcte côtière, satellite payant au large | Commercial | REST |
| ORBCOMM, exactEarth (S-AIS) | Satellite | Entreprise, sur devis | Quasi temps réel | Bonne | Commercial | Flux dédié |

### Sources historiques (entraînement / validation ML)

| Source | Contenu | Coût / CGU | Utilité ici |
|---|---|---|---|
| **Global Fishing Watch API** | Présence AIS horaire (2012 → J-4), événements (AIS off, rencontres, loitering), détections SAR de navires « dark » | Gratuit, **non commercial uniquement** | Bonne pour calibrer les KPI (mêmes définitions que `KPI_metier.md`). Ne fournit pas de trajectoires individuelles continues. Depuis fév. 2026, les AIS-off ne remontent que les gaps « intentionnels ». |
| Danish Maritime Authority | Positions brutes, eaux danoises | Gratuit | Volume pour tester le pipeline et les modèles, pas la zone cible |
| NOAA MarineCadastre | Positions brutes, eaux US | Gratuit | Idem |

## Décision proposée

**Approche en deux temps, rendue possible par l'interface `AISProvider` (ADR-0003) :**

1. **POC / phase 1 : aisstream.io**
   - Seule source réelle gratuite, en push WebSocket, filtrable par bbox. Elle se branche
     directement sur la boucle `provider.stream()` → Kafka existante.
   - Coût nul, intégration en un adaptateur (`adapters/aisstream.py`).
   - **Condition** : mesurer d'abord la couverture réelle. Laisser tourner l'adaptateur 48 à 72 h
     sur la bbox de la zone, puis compter les MMSI distincts et les messages par heure, et faire une
     carte de densité. Si seuls les abords des ports remontent, c'est attendu : cela suffit pour le
     POC (Djibouti, Bab-el-Mandeb), pas pour les gaps au large.
   - **Limites assumées** : pas de SLA, pas de rejeu (la durabilité est assurée par Kafka côté nous),
     CGU commerciales floues. À ne pas utiliser en production client sans clarification écrite.

2. **Production : fournisseur satellite payant, Kpler (ex-Spire) en premier choix**
   - Seule option qui couvre le golfe d'Aden et l'océan Indien au large, indispensable pour que la
     détection de gaps AIS soit fiable.
   - Demander un devis limité à la bbox de la zone. Comparer avec VesselFinder (crédits satellite)
     et ORBCOMM.

3. **En parallèle, pour le ML : Global Fishing Watch** pour l'historique et les événements de
   référence (usage non commercial), DMA / NOAA pour le volume.

**Écartés** : AISHub (exige une antenne physique et couvre mal la zone), MarineTraffic seul (cher
pour une couverture surtout terrestre, mieux vaut un contrat satellite).

## Conséquences

- Nouvel adaptateur `aisstream` derrière `AISProvider`, avec la clé API dans la configuration
  (jamais commitée, cf. `docs/security.md`). Le choix fixture / aisstream se fait par variable
  d'environnement.
- Le champ `source` d'`AISPosition` distingue `fixture` / `aisstream` / futur `kpler`, pour que
  les KPI de couverture puissent être calculés par source.
- Les gaps détectés sur des données aisstream doivent porter un **indicateur de couverture** pour
  ne pas confondre trou de réception et coupure volontaire.
- Un passage au satellite ne demande qu'un nouvel adaptateur, sans impact en aval.

## Points ouverts

- [ ] Mesure de couverture aisstream sur 48 à 72 h (issue #5)
- [ ] Clarifier les CGU aisstream.io pour un usage interne en entreprise
- [ ] Devis Kpler (S-AIS, bbox Corne de l'Afrique)

## Sources

- aisstream.io, documentation : https://aisstream.io/documentation
- AISHub, conditions de contribution : https://aishub.net/join-us
- Global Fishing Watch API : https://api-doc.globalfishingwatch.org/ — release notes :
  https://globalfishingwatch.org/our-apis/documentation/docs/release-notes
- Rachat Spire Maritime par Kpler : https://en.paperjam.lu/article/spire-ready-to-sell-its-maritime-business-to-kpler
- VesselFinder API (tarification en crédits) : https://api.vesselfinder.com/
- MarineTraffic / Kpler (accès sur devis) : https://providers.apievangelist.com/providers/marine-traffic/
