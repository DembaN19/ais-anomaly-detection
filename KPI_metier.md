# Définition des KPI permettant de détecter les anomalies sur les flux AIS

> **Issue** : Définir les indicateurs — nombre de navires actifs, vitesse moyenne, navires par zone, destinations, ETA, anomalies et trafic par port.

## Introduction

Avant de définir les KPI, il est nécessaire de déterminer quelles sont les activités illicites que nous souhaitons détecter. Cette étape d'analyse métier est primordiale pour identifier les facteurs qui caractérisent une anomalie.

Les indicateurs sont répartis en deux familles :

- **KPI de situation** : ils décrivent le trafic « normal » (combien de navires, où, à quelle vitesse, vers quelle destination). Ils alimentent le tableau de bord et servent de référence pour repérer ce qui s'en écarte.
- **KPI d'anomalie** : ils mesurent des comportements atypiques pouvant signaler une activité illicite. Ils sont construits par activité (pêche INN, narcotrafic, sanctions) à partir d'un socle de **critères communs** réutilisables.

Le plan suivi est le suivant :

1. Détermination des activités illicites pertinentes à suivre
2. Comment l'analyse d'un flux AIS peut participer à la détection de ces activités ?
3. Détermination des critères concrets (cinématiques / géographiques)
4. Définition des KPI
5. Validation des KPI
6. Limites et précautions d'interprétation

---

## 1. Détermination des activités illicites que nous souhaitons détecter

### 1.1 Pêche illicite, non déclarée et non réglementée (INN)

Chaque État côtier dispose d'une zone économique exclusive (ZEE), qui s'étend jusqu'à 200 milles nautiques (NM) à partir des lignes de base. L'État côtier y exerce des droits souverains sur l'exploration, l'exploitation et la gestion des ressources naturelles, halieutiques comme celles du sous-sol (Convention des Nations unies sur le droit de la mer, art. 56).

Plus concrètement, la pêche dans une ZEE est réglementée et soumise à l'autorisation de l'État qui en dispose.

La surexploitation des ressources ces dernières années a entraîné une augmentation conséquente de la pêche INN. L'algorithme doit donc permettre de détecter une action de pêche illicite dans les ZEE. Dans le cadre de ce projet, nous nous limiterons à la ZEE française (périmètre à préciser : métropole uniquement, ou métropole et outre-mer).

> **Point d'attention métier** : dans les eaux de l'Union européenne, la Politique commune de la pêche (PCP) ouvre l'accès des navires de l'UE au-delà des 12 NM, sous réserve de quotas et de licences. Une activité de pêche dans la ZEE n'est donc pas une anomalie en soi. L'anomalie porte principalement sur :
>
> - les navires de pays tiers sans licence ;
> - la bande des 12 NM (accès limité aux droits historiques) ;
> - les zones fermées ou réglementées (aires marines protégées, cantonnements, fermetures saisonnières) ;
> - les navires de pêche qui coupent leur AIS dans la ZEE.

### 1.2 Trafic de drogue en mer

Environ 80 % du commerce mondial (en volume) transite par la mer, et cette proportion se reflète également dans le trafic illicite. La mer est devenue une autoroute pour les cargaisons de stupéfiants, en particulier la cocaïne, dont la production mondiale a été multipliée par trois ces dernières années. Le narcotrafic constitue aujourd'hui une menace globale dépassant la seule question sanitaire : il alimente la violence, la corruption et fragilise les structures sociales à travers des réseaux criminels qui investissent dans l'armement, la logistique et le blanchiment, et qui coopèrent avec des complices infiltrés dans les chaînes portuaires (dockers, agents logistiques). En France, le chiffre d'affaires généré par ces réseaux est estimé à 4 milliards d'euros en 2024.

Les routes maritimes du narcotrafic s'étendent, se fragmentent et se complexifient. Les vecteurs se multiplient : cargos, navires de pêche ou de plaisance, conteneurs, transbordements en mer. Ce morcellement logistique s'appuie sur des zones de rebond, transformant les itinéraires en réseaux souples et évolutifs, bien éloignés des schémas linéaires traditionnels.

À cette diversité des routes répond une hétérogénéité croissante des acteurs impliqués : pêcheurs précaires engagés ponctuellement, membres de cartels structurés ou navigateurs occidentaux marginalisés, employés contre rémunération ou sous la contrainte. Cette hybridation des profils rend les opérations de contrôle plus difficiles et les stratégies d'interception plus complexes.

Dans le même temps, certaines pratiques anciennes refont surface, comme l'immersion de cargaisons, tandis que se développent des organisations criminelles polyvalentes, mêlant trafic de stupéfiants, blanchiment d'argent, contrebande ou trafic d'espèces protégées, au sein de structures toujours plus agiles.

### 1.3 Contournement d'embargos / sanctions

Le cas le plus parlant est la flotte fantôme (_shadow fleet_ ou _ghost fleet_) russe. Elle désigne un ensemble de pétroliers utilisés par la Russie pour exporter ses hydrocarbures malgré les sanctions internationales adoptées depuis l'invasion à grande échelle de l'Ukraine en février 2022.

Ces navires, généralement anciens et mal assurés, sont principalement enregistrés sous des pavillons de complaisance.

« La pratique a longtemps été tolérée pour faciliter la mondialisation au prix d'un certain laxisme réglementaire général », selon Jean-François Querat, préfet maritime de l'Atlantique [1]. La Russie l'a considérablement développée pour contourner les restrictions imposées par les sanctions économiques et continuer à financer sa guerre en Ukraine. Environ 70 % du pétrole russe exporté par voie maritime l'est à bord de ces navires.

### 1.4 Synthèse : comportements observables par activité

| Activité                   | Vecteurs typiques                                                           | Comportements recherchés dans le flux AIS                                                                                               |
| -------------------------- | --------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| Pêche INN                  | Navires de pêche (chalutiers, palangriers, senneurs), navires frigorifiques | Pêche apparente dans une zone non autorisée, coupures AIS dans la ZEE, transbordement avec un frigorifique                              |
| Narcotrafic                | Cargos, porte-conteneurs, pêche, plaisance                                  | Rendez-vous en mer, loitering, approches côtières hors port, coupures AIS, trajectoire incohérente avec la destination                  |
| Contournement de sanctions | Pétroliers anciens, pavillons de complaisance                               | Transferts de navire à navire (STS), coupures AIS, reprises incohérentes, variation de tirant d'eau sans escale, changements d'identité |

---

## 2. Comment l'analyse d'un flux AIS peut participer à la détection de ces activités ?

### 2.1 Rappel sur l'AIS

L'AIS (_Automatic Identification System_) est un système d'échange automatique de messages VHF entre navires et stations côtières, normalisé par la recommandation UIT-R M.1371. Son emport est obligatoire (convention SOLAS, chapitre V, règle 19) pour les navires de 300 UMS et plus effectuant des voyages internationaux, les navires de charge de 500 UMS et plus, et tous les navires à passagers. Dans l'UE, il est également obligatoire pour les navires de pêche de plus de 15 m.

On distingue :

- **Classe A** : navires soumis à l'obligation ; émission fréquente (de 2 s à 10 s en route, 3 min au mouillage ou à quai).
- **Classe B** : petits navires et plaisance, emport volontaire ; émission moins fréquente (30 s en route, 3 min sous 2 nœuds).

### 2.2 Données exploitables

Le flux AIS fournit, pour chaque navire, une séquence de messages contenant :

| Catégorie   | Champs                                                                                           | Messages AIS                          | Valeurs « non disponible » à filtrer          |
| ----------- | ------------------------------------------------------------------------------------------------ | ------------------------------------- | --------------------------------------------- |
| Identité    | MMSI, n° IMO, indicatif d'appel, nom, type de navire, dimensions                                 | 5 (classe A), 24 (classe B)           | IMO = 0                                       |
| Position    | Latitude, longitude, horodatage de réception                                                     | 1, 2, 3 (classe A), 18, 19 (classe B) | Lat = 91, Lon = 181                           |
| Cinématique | Vitesse sur le fond (SOG), route sur le fond (COG), cap vrai (heading), taux de giration (ROT)   | 1, 2, 3, 18, 19                       | SOG = 102.3, COG = 360, cap = 511, ROT = -128 |
| Statut      | Statut de navigation (0 en route, 1 au mouillage, 5 amarré, 7 en pêche…)                         | 1, 2, 3                               | 15 = non défini                               |
| Voyage      | Destination (texte libre, 20 caractères), ETA (mois/jour/heure/minute, sans année), tirant d'eau | 5                                     | ETA : 0 ou 24:60, tirant d'eau = 0            |

Codes de type de navire utiles : 30 (pêche), 36 (voilier), 37 (plaisance), 60–69 (passagers), 70–79 (cargo), 80–89 (pétrolier / tanker).

À partir de ces messages, il est possible de reconstruire une trajectoire et d'en extraire des indicateurs comportementaux. **Une anomalie n'est pas, en soi, une preuve d'activité illicite** : elle constitue un signal d'intérêt qui doit être croisé avec le contexte opérationnel (type de navire, zone, pavillon, historique, autres sources de renseignement).

### 2.3 Familles de signaux exploitables

#### Signaux cinématiques

- Vitesse anormalement faible ou nulle en pleine mer.
- Variations brutales de vitesse ou de cap.
- Trajectoire incohérente avec la destination déclarée ou avec les routes habituelles.
- Immobilisation ou dérive prolongée hors zone portuaire.
- Comportement compatible avec une activité de pêche (alternance de vitesses, virages répétés, allers-retours parallèles).

#### Signaux géographiques

- Entrée, présence ou sortie d'une zone d'intérêt : ZEE, réserve marine, zone militaire, zone sous embargo, corridor réglementé, zone de pêche interdite.
- Distance à la côte, notamment pour détecter des approches hors ports.
- Franchissement d'une ligne de reporting ou d'une frontière maritime.
- Présence dans une zone à faible couverture AIS, pouvant favoriser une disparition volontaire.

#### Signaux liés à la qualité du reporting AIS

- Gap AIS : interruption de transmission au-delà d'une durée attendue.
- Reprise AIS à une position incompatible avec la dernière position connue (distance ou vitesse apparente irréaliste).
- Positions aberrantes : sauts de position, vitesses impossibles, positions à terre, incohérences cap/vitesse.
- MMSI dupliqués, changements d'identité ou incohérences entre données statiques et dynamiques.

#### Signaux multi-navires

- Rencontre prolongée en mer entre deux navires.
- Co-localisation à faible vitesse sur une durée significative.
- Transbordement apparent (_ship-to-ship_, STS).
- Regroupement anormal de navires dans une zone peu fréquentée.

#### Signaux statiques et de profil

- Pavillon de complaisance ou pavillon mal classé par le MoU de Paris.
- Âge du navire (pétroliers anciens).
- Présence sur une liste de sanctions.
- Variation du tirant d'eau déclaré sans escale (indice de chargement ou déchargement en mer).

### 2.4 Données complémentaires nécessaires

| Donnée                                               | Usage                                               | Source possible                                             |
| ---------------------------------------------------- | --------------------------------------------------- | ----------------------------------------------------------- |
| Limites maritimes (ZEE, mer territoriale, 12 NM)     | Affectation des positions à une zone                | SHOM (limitesmaritimes.gouv.fr), Marine Regions             |
| Trait de côte                                        | Distance à la côte                                  | SHOM, Natural Earth, OpenStreetMap                          |
| Aires marines protégées, zones de pêche réglementées | KPI pêche                                           | Office français de la biodiversité, CIEM                    |
| Polygones des ports et zones de mouillage            | Détection des escales, exclusion des faux positifs  | World Port Index, UN/LOCODE, tracé manuel                   |
| Base d'autorisations de pêche                        | KPI-P3                                              | Registre de la flotte de pêche de l'UE, licences pays tiers |
| Listes de navires sanctionnés                        | KPI-E2, KPI-E8                                      | UE (règlement (UE) n° 833/2014), OFAC                       |
| Pavillons de complaisance, listes du MoU de Paris    | Profil à risque                                     | ITF, Paris MoU                                              |
| Zones de rebond / zones à risque narcotrafic         | KPI-D3, KPI-D7                                      | À définir avec les experts métier                           |
| Carte de couverture AIS                              | Distinguer coupure volontaire et perte de réception | Calculée à partir de l'historique du flux                   |

---

## 3. Détermination des critères concrets (cinématiques / géographiques)

### 3.1 Prétraitement commun

Avant tout calcul, le flux est nettoyé :

1. **Filtrage des MMSI** : conserver les MMSI à 9 chiffres dont le MID (3 premiers chiffres) est compris entre 201 et 775. Exclure les stations de base (`00xxxxxxx`), aéronefs SAR (`111xxxxxx`), aides à la navigation (`99xxxxxxx`), balises SART / MOB / EPIRB (`970`, `972`, `974`) et les valeurs factices (`000000000`, `123456789`…).
2. **Filtrage des valeurs « non disponible »** (cf. tableau 2.2).
3. **Dédoublonnage** des messages (même MMSI, même horodatage, même position).
4. **Reconstruction des trajectoires** : tri par MMSI puis par horodatage.
5. **Jointure** du dernier message statique (5 ou 24) connu sur chaque position.
6. **Enrichissement géographique** de chaque position : zone(s) d'appartenance (_point-in-polygon_), distance à la côte, distance au port le plus proche, maille H3 pour les cartes de densité.

### 3.2 Critères communs

Les seuils ci-dessous constituent une première proposition opérationnelle. Ils devront être calibrés par type de navire, par zone maritime et selon la qualité de couverture AIS disponible. Chaque critère est un **détecteur d'événement** réutilisé par les KPI de la partie 4.

| ID  | Critère                               | Définition                                                                                      | Valeur initiale proposée                                                                                                                         |
| --- | ------------------------------------- | ----------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| C01 | Immobilisation                        | SOG inférieur ou égal à un seuil pendant une durée minimale, hors port et zone de mouillage     | SOG ≤ 0,5 nd pendant ≥ 30 min                                                                                                                    |
| C02 | Dérive                                | SOG très faible, moteur non utilisé, hors port et hors zone de mouillage                        | SOG ≤ 1 nd pendant ≥ 2 h                                                                                                                         |
| C03 | Loitering                             | Navigation lente prolongée en mer, loin de la côte                                              | SOG moyen < 2 nd pendant ≥ 2 h, distance à la côte > 20 NM                                                                                       |
| C04 | Changement brutal de cap              | Écart angulaire important sur un intervalle court                                               | \|ΔCOG\| ≥ 30° en moins de 1 min, calculé uniquement si SOG > 2 nd                                                                               |
| C05 | Changement brutal de vitesse          | Variation de vitesse incompatible avec les capacités du navire                                  | \|ΔSOG\| ≥ 5 nd en moins de 1 min                                                                                                                |
| C06 | Gap AIS                               | Absence de message au-delà d'une durée attendue                                                 | ≥ 6 h en zone de bonne couverture terrestre ; ≥ 12 h en zone de couverture satellite                                                             |
| C07 | Position incohérente                  | Position incompatible avec le temps écoulé, la vitesse maximale plausible ou la géographie      | Vitesse apparente > 30 nd (à adapter par type), saut > 50 NM inexpliqué, position à terre                                                        |
| C08 | Rencontre en mer                      | Deux navires proches, à faible vitesse, pendant une durée minimale, loin d'un port ou mouillage | Distance < 500 m, SOG < 2 nd, durée ≥ 30 min, à plus de 10 km d'un port                                                                          |
| C09 | Transbordement suspect                | Rencontre prolongée avec immobilisation ou quasi-immobilisation                                 | Distance < 500 m, SOG < 1 nd, durée ≥ 2 h, à plus de 10 km d'un port                                                                             |
| C10 | Pêche apparente                       | Vitesses et virages compatibles avec une action de pêche                                        | SOG dans la plage de l'engin (ex. 2 à 5 nd pour un chalutier), forte variabilité du COG, et/ou statut 7, sur ≥ 5 positions successives en 20 min |
| C11 | Approche côtière hors port            | Approche lente d'une côte hors zone portuaire                                                   | Distance à la côte < 5 NM, SOG < 5 nd, hors polygone portuaire ou de mouillage                                                                   |
| C12 | Écart de route                        | Trajectoire réelle éloignée de la route attendue vers la destination déclarée                   | Écart latéral > 20 NM pendant ≥ 2 h, ou angle entre COG et direction de la destination > 90° de façon persistante                                |
| C13 | Incohérence d'identité                | Changement ou incohérence des données d'identification                                          | Cf. règles détaillées du KPI-E6                                                                                                                  |
| C14 | Variation de tirant d'eau sans escale | Tirant d'eau modifié entre deux escales sans passage au port                                    | Variation > 1 m ou > 10 % sans escale détectée                                                                                                   |
| C15 | Escale                                | Arrêt dans un port                                                                              | Position dans le polygone du port et SOG < 0,5 nd pendant ≥ 30 min (ou statut 5 « amarré »)                                                      |

**Précisions de calcul :**

- **Vitesse apparente** entre deux positions : `v_app = distance_haversine(p(i), p(i+1)) / (t(i+1) − t(i))`.
- **C04 / C05** : les variations sont rapportées au temps écoulé, car les intervalles d'émission varient de 2 s à 3 min. Le COG est peu fiable à très faible vitesse, d'où la condition SOG > 2 nd. Le ROT peut compléter ce critère pour les navires de classe A.
- **C06** : les intervalles d'émission attendus (cf. 2.1) servent de référence. La carte de couverture AIS (cf. 2.4) permet de choisir le seuil applicable.
- **C08 / C09** : l'appariement des navires utilise un index spatial (maillage H3 ou arbre R) pour éviter de comparer toutes les paires.
- **C10** : la sinuosité peut être mesurée par le rapport `distance parcourue / distance en ligne droite` sur une fenêtre glissante.

Les définitions de loitering et de gap AIS s'inspirent de critères publiés par Global Fishing Watch, qui considère par exemple un loitering lorsqu'un navire maintient une vitesse moyenne inférieure à 2 nœuds à plus de 20 milles nautiques de la côte, et qualifie certains gaps de significatifs lorsqu'ils atteignent au moins 12 heures en zone de bonne couverture satellite [2]. Pour les rencontres, Global Fishing Watch utilise une distance inférieure à 500 m ; la durée minimale est ici abaissée à 30 min (C08) pour capter les rendez-vous rapides, et conservée à 2 h pour les transbordements (C09).

---

## 4. Définition des KPI

### 4.1 KPI de situation

Ces KPI répondent directement à l'issue (navires actifs, vitesse moyenne, navires par zone, destinations, ETA, trafic par port). Ils servent aussi de référence pour calibrer les seuils d'anomalie.

| ID  | KPI                      | Définition / calcul                                                                                                                             | Granularité                                                              |
| --- | ------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------ |
| S01 | Nombre de navires actifs | `COUNT(DISTINCT mmsi)` des MMSI valides ayant émis au moins une position sur la fenêtre Δt (ex. 30 min en temps réel, 24 h en suivi journalier) | Global, par type, par pavillon ; en mouvement (SOG > 0,5 nd) / à l'arrêt |
| S02 | Vitesse moyenne          | Moyenne des SOG des navires en mouvement (SOG > 0,5 nd), calculée par navire puis entre navires ; compléter par la médiane et le 95e percentile | Par type, par zone                                                       |
| S03 | Navires par zone         | Nombre de navires distincts et temps de présence cumulé par zone d'intérêt                                                                      | Par zone (ZEE, 12 NM, AMP, DST, ports), par maille H3                    |
| S04 | Destinations             | Répartition des navires par destination normalisée en UN/LOCODE (ex. « LE HAVRE », « FR LEH » → `FRLEH`)                                        | Par port de destination ; taux de destinations vides ou non reconnues    |
| S05 | ETA                      | Écart entre ETA déclarée et ETA calculée (`distance restante / vitesse moyenne récente`) ; taux d'ETA expirées ou non renseignées               | Par navire, par port, par type                                           |
| S06 | Trafic par port          | Escales détectées (C15) : arrivées, départs, navires à quai et au mouillage, durée moyenne d'escale                                             | Par port, par jour, par type, par provenance                             |
| S07 | Qualité du flux          | Messages par minute, taux de messages rejetés, taux de navires sans message statique, délai de réception                                        | Global, par source de réception                                          |

**Notes :**

- **S01** : un navire hors couverture disparaît du comptage sans avoir cessé d'être actif. Une chute brutale de S01 doit d'abord être rapprochée de S07 (incident de collecte).
- **S02** : le calcul par navire puis entre navires évite de surpondérer les navires qui émettent le plus souvent. Un navire dont la vitesse s'écarte fortement de la distribution de son type dans une zone donnée peut être signalé.
- **S04 / S05** : champs déclaratifs, souvent mal renseignés. Le champ ETA ne contient pas l'année, qui doit être reconstituée. Ces KPI alimentent le KPI-D6.
- **S06** : ports suivis à définir, par exemple Le Havre, Marseille-Fos, Dunkerque, Nantes-Saint-Nazaire, Rouen, Bordeaux, La Rochelle.

### 4.2 KPI liés à la pêche INN

**Objectif** : identifier des comportements compatibles avec une activité de pêche non autorisée, non déclarée ou non réglementée dans la ZEE française.

| KPI                                               | Définition                                                                                                  | Règle de détection                                                                | Seuil initial                        |
| ------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------- | ------------------------------------ |
| KPI-P1 : Activité de pêche apparente en ZEE       | Position classée comme pêche apparente à l'intérieur de la ZEE française                                    | C10 dans le polygone ZEE                                                          | ≥ 5 positions successives sur 20 min |
| KPI-P2 : Pêche dans une zone réglementée          | Pêche apparente dans une zone interdite, une réserve, la bande des 12 NM ou une zone soumise à autorisation | Intersection entre un événement C10 et un polygone réglementé                     | 1 événement                          |
| KPI-P3 : Pêche sans autorisation connue           | Pêche apparente d'un navire absent de la base d'autorisations valides                                       | Événement C10 sans correspondance (MMSI / IMO / CFR) dans la base d'autorisations | 1 événement                          |
| KPI-P4 : Durée cumulée de pêche suspecte          | Temps cumulé en pêche suspecte (P2 ou P3) sur une période                                                   | Somme des durées des événements P2 et P3                                          | ≥ 1 h sur 24 h                       |
| KPI-P5 : Transbordement de captures suspect       | Rencontre prolongée entre un navire de pêche et un autre navire (notamment frigorifique)                    | C09 avec au moins un navire de type 30                                            | 1 événement                          |
| KPI-P6 : Perte de visibilité AIS en zone de pêche | Gap AIS débuté ou se poursuivant dans la ZEE ou une zone de pêche réglementée                               | C06 avec dernière position connue dans la zone                                    | 1 événement                          |
| KPI-P7 : Score de risque pêche INN                | Agrégation pondérée des KPI-P2 à P6                                                                         | Cf. 4.6                                                                           | Score ≥ seuil opérationnel           |

**Notes :**

- **KPI-P1** est un indicateur de **contexte** (il mesure l'effort de pêche dans la ZEE) et non une anomalie en soi, compte tenu de l'accès des navires de l'UE (cf. 1.1). Il n'entre pas dans le score P7.
- La détection de la pêche apparente peut s'appuyer sur les variations de vitesse, de direction et de taux de virage ; Global Fishing Watch utilise notamment ces caractéristiques pour classer les positions AIS comme activité de pêche apparente [2]. Une approche par apprentissage automatique pourra remplacer la règle C10 dans un second temps.
- Seuls les navires de pêche de plus de 15 m ont l'obligation d'emport de l'AIS : la petite pêche échappe en grande partie au détecteur.

### 4.3 KPI liés au trafic de drogue en mer

**Objectif** : identifier des comportements compatibles avec un rendez-vous en mer, un transbordement, une attente de transfert ou une approche côtière non justifiée.

| KPI                                      | Définition                                                                          | Règle de détection                                                                                 | Seuil initial              |
| ---------------------------------------- | ----------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------- | -------------------------- |
| KPI-D1 : Rendez-vous en mer              | Rencontre prolongée entre deux navires à faible vitesse, hors route portuaire       | C08                                                                                                | 1 événement                |
| KPI-D2 : Transbordement suspect          | Immobilisation conjointe prolongée de deux navires                                  | C09                                                                                                | 1 événement                |
| KPI-D3 : Loitering en zone de rebond     | Attente prolongée dans une zone identifiée comme zone de rebond ou de transfert     | C03 dans un polygone « zone de rebond »                                                            | 1 événement                |
| KPI-D4 : Approche côtière hors port      | Approche d'une côte hors zone portuaire, à faible vitesse                           | C11                                                                                                | 1 événement                |
| KPI-D5 : Gap AIS autour d'un rendez-vous | Perte AIS avant, pendant ou après une rencontre en mer                              | C06 dans une fenêtre de ± 12 h autour d'un événement D1 ou D2                                      | 1 événement                |
| KPI-D6 : Trajectoire incohérente         | Écart entre la trajectoire réelle et la destination déclarée ou la route habituelle | C12, ou changement de destination en mer, ou écart d'ETA (S05) très supérieur à la normale du type | 1 événement                |
| KPI-D7 : Provenance à risque             | Escale récente dans un port ou passage dans une zone identifiée comme à risque      | C15 ou présence dans un polygone « zone à risque » au cours des N derniers jours (ex. 30 j)        | 1 événement                |
| KPI-D8 : Score de risque narcotrafic     | Agrégation pondérée des KPI-D1 à D7                                                 | Cf. 4.6                                                                                            | Score ≥ seuil opérationnel |

**Notes :**

- **KPI-D4** génère naturellement des faux positifs (pêche côtière, plaisance, pilotage). Il est à restreindre aux navires non locaux (provenance lointaine, type cargo ou plaisance hauturière) ou à pondérer par D7.
- **KPI-D3 et D7** dépendent de la définition des zones de rebond et zones à risque, à établir avec les experts métier.
- Une partie des vecteurs (embarcations rapides, plaisance non équipée) n'émet pas d'AIS : D1 à D5 ne voient alors qu'un seul des deux navires, ce qui se traduit par un C01 ou un C03 isolé.

### 4.4 KPI liés au contournement d'embargos / sanctions

**Objectif** : identifier des comportements compatibles avec un transfert de cargaison en mer, une dissimulation de trajectoire ou une escale non déclarée dans une zone soumise à sanctions.

| KPI                                                          | Définition                                                                                    | Règle de détection                                                     | Seuil initial                                    |
| ------------------------------------------------------------ | --------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------- | ------------------------------------------------ |
| KPI-E1 : Transbordement en mer                               | Rencontre prolongée entre deux navires, notamment pétroliers, à faible vitesse                | C09                                                                    | 1 événement                                      |
| KPI-E2 : Co-localisation avec navire sous sanctions          | Présence simultanée prolongée d'un navire et d'un navire listé ou suspecté                    | Distance < 1 NM, durée ≥ 1 h, l'un des deux sur une liste de sanctions | 1 événement                                      |
| KPI-E3 : Gap AIS prolongé                                    | Interruption AIS incompatible avec la couverture attendue                                     | C06 (≥ 12 h en zone de bonne couverture satellite)                     | 1 événement                                      |
| KPI-E4 : Reprise AIS incohérente / falsification de position | Reprise à une position incompatible avec la dernière position connue, ou positions aberrantes | C07                                                                    | 1 événement (≥ 2 points incohérents consécutifs) |
| KPI-E5 : Escale dans un port sous sanctions                  | Séjour prolongé dans un port ou une zone portuaire listée                                     | Séjour ≥ 4 h dans un rayon de 4 km d'un point d'amarrage listé         | 1 événement                                      |
| KPI-E6 : Changement d'identité suspect                       | Modification ou incohérence de MMSI, IMO, nom ou pavillon                                     | Cf. règles ci-dessous                                                  | 1 événement                                      |
| KPI-E7 : Variation de tirant d'eau sans escale               | Indice de chargement ou de déchargement en mer                                                | C14, renforcé si associé à E1 dans les 48 h                            | 1 événement                                      |
| KPI-E8 : Profil à risque                                     | Caractéristiques statiques du navire                                                          | Cf. critères ci-dessous                                                | Score statique ≥ seuil                           |
| KPI-E9 : Score de risque d'évasion de sanctions              | Agrégation pondérée des KPI-E1 à E8                                                           | Cf. 4.6                                                                | Score ≥ seuil opérationnel                       |

**Règles détaillées du KPI-E6 (critère C13) :**

- MID du MMSI incohérent avec le pavillon déclaré.
- Numéro IMO invalide : les 6 premiers chiffres, multipliés respectivement par 7, 6, 5, 4, 3 et 2 puis additionnés, donnent une somme dont le chiffre des unités doit être égal au 7e chiffre.
- **MMSI cloné** : un même MMSI observé simultanément à deux positions incompatibles (C07 entre deux sources).
- Changements de nom, de pavillon ou de MMSI pour un même IMO en cours de voyage, ou répétés sur une période glissante (ex. 12 mois).
- Type de navire déclaré incohérent avec les dimensions ou le comportement observé.

**Critères du KPI-E8 :**

- Navire présent sur une liste de sanctions (UE, OFAC), avec correspondance sur le numéro IMO.
- Pavillon de complaisance ou pavillon sur liste noire / grise du MoU de Paris.
- Pétrolier de 15 ans ou plus.
- Changements récents de propriétaire, de nom ou de pavillon.

Le KPI-E8 ne déclenche pas d'alerte seul : il pondère les anomalies comportementales.

Les gaps AIS prolongés et les rencontres en mer sont des indicateurs fréquemment utilisés pour identifier des comportements de type _dark fleet_ ou des transferts non déclarés. La corrélation entre proximité (E1), loitering (C03) et évolution du tirant d'eau (E7) permet notamment de renforcer l'hypothèse d'un transfert de cargaison [3].

### 4.5 Matrice critères communs × activités

| Critère                        | Pêche INN | Narcotrafic | Sanctions |
| ------------------------------ | :-------: | :---------: | :-------: |
| C01 Immobilisation             |     ○     |      ●      |     ○     |
| C02 Dérive                     |     ○     |      ●      |     ○     |
| C03 Loitering                  |     ○     |      ●      |     ●     |
| C04 / C05 Changements brutaux  |     ●     |      ○      |     ○     |
| C06 Gap AIS                    |     ●     |      ●      |     ●     |
| C07 Position incohérente       |     ○     |      ○      |     ●     |
| C08 Rencontre en mer           |     ○     |      ●      |     ●     |
| C09 Transbordement             |     ●     |      ●      |     ●     |
| C10 Pêche apparente            |     ●     |             |           |
| C11 Approche côtière hors port |           |      ●      |           |
| C12 Écart de route             |           |      ●      |     ●     |
| C13 Incohérence d'identité     |     ○     |      ○      |     ●     |
| C14 Tirant d'eau sans escale   |           |             |     ●     |
| C15 Escale                     |     ○     |      ●      |     ●     |

● critère principal — ○ critère secondaire

### 4.6 Score de risque

Chaque activité dispose de son score (P7, D8, E9), calculé selon la même formule :

```
score(navire, activité) = coef_zone × coef_profil × Σ ( w_i × s_i )
```

- `s_i` : valeur du KPI i normalisée entre 0 et 1 (ou 1 si l'événement est détecté, 0 sinon), éventuellement décroissante avec l'ancienneté de l'événement ;
- `w_i` : poids du KPI, fixé d'abord à dire d'expert puis ajusté lors de la validation ;
- `coef_zone` : multiplicateur contextuel (ex. 1,5 dans la ZEE française ou une zone sensible) ;
- `coef_profil` : multiplicateur issu du profil statique (KPI-E8), ex. 1 à 2.

Le score est traduit en niveaux d'alerte (vert / orange / rouge) dont les seuils sont fixés en fonction du nombre d'alertes qu'un opérateur peut traiter par jour. Chaque alerte doit être **explicable** : elle liste les KPI et événements qui ont contribué au score.

---

## 5. Validation des KPI

La validation des KPI doit permettre de vérifier que le détecteur produit des alertes pertinentes, exploitables et suffisamment discriminantes.

### 5.1 Méthode de validation

1. **Constitution d'un jeu de données de référence**
   - Sélection d'un périmètre géographique et d'une période de test.
   - Données AIS historiques ouvertes : Danish Maritime Authority, NOAA MarineCadastre (eaux américaines), jeux publics de Global Fishing Watch.
   - Association des flux AIS à des événements connus : interceptions, contrôles, sanctions, autorisations de pêche, incidents, opérations de sauvetage.
   - **Trajectoires synthétiques** : injection volontaire d'anomalies (coupures, sauts de position, rencontres) dans des trajectoires réelles, pour vérifier que chaque critère C01 à C15 les détecte (tests unitaires).

2. **Définition de la vérité terrain**
   - Pour chaque événement connu, qualification du comportement : licite, suspect, illicite confirmé ou non déterminé.
   - Documentation des limites de couverture AIS afin de ne pas imputer à une anomalie une simple perte de réception.

3. **Calcul des indicateurs de performance**
   - Vrais positifs (TP) : alertes correspondant à un événement illicite ou suspect confirmé.
   - Faux positifs (FP) : alertes correspondant à un comportement licite expliqué.
   - Faux négatifs (FN) : événements illicites connus non détectés.
   - Précision = TP / (TP + FP).
   - Rappel = TP / (TP + FN).
   - F1-score = 2 × (Précision × Rappel) / (Précision + Rappel).
   - Volume d'alertes orange et rouge par jour, à comparer à la capacité de traitement des opérateurs.

4. **Calibration des seuils**
   - Calcul de la distribution de chaque critère sur une période de trafic considérée comme normale, à l'aide des KPI de situation (S02, S03, S06).
   - Ajustement des seuils de vitesse, distance, durée et gap AIS.
   - Analyse par type de navire : cargo, tanker, navire de pêche, navire de plaisance.
   - Analyse par zone : Manche, Atlantique, Méditerranée, outre-mer, ZEE française.

5. **Validation opérationnelle**
   - Revue des alertes par des analystes ou opérateurs maritimes.
   - Mesure du taux d'alertes réellement exploitables.
   - Ajustement des pondérations des scores de risque.

### 5.2 Critères de réussite

Un KPI sera considéré comme validé si :

- il détecte un comportement réellement observable dans les données AIS ;
- il est calculable à partir de l'AIS seul ou de données d'enrichissement accessibles, avec un coût compatible avec le temps réel ;
- il est suffisamment spécifique pour limiter les faux positifs ;
- il est suffisamment sensible pour ne pas manquer les cas prioritaires ;
- il est robuste au bruit du flux (messages corrompus, trous de couverture) ;
- il est interprétable par un opérateur : chaque alerte doit pouvoir être justifiée par les indicateurs qui l'ont déclenchée ;
- il est calibrable selon le type de navire et la zone maritime ;
- il peut être croisé avec d'autres sources : imagerie satellite, radar, VMS, renseignement, bases d'autorisations et listes de sanctions.

### 5.3 Critères d'acceptation de l'issue

- [ ] Les activités illicites ciblées et leurs comportements observables sont décrits.
- [ ] Les critères communs C01 à C15 ont une définition et un seuil initial.
- [ ] Chaque KPI de situation (S01 à S07) a une définition, un calcul et une granularité.
- [ ] Chaque KPI d'anomalie (P, D, E) a une règle de détection et un seuil initial.
- [ ] Les données d'enrichissement nécessaires sont identifiées avec leur source.
- [ ] La méthode de validation et les métriques sont définies.
- [ ] Les seuils et pondérations à calibrer sont listés pour l'issue suivante.

---

## 6. Limites et précautions d'interprétation

- **Données déclaratives** : destination, ETA, statut de navigation, tirant d'eau et type de navire sont saisis manuellement et souvent erronés ou non mis à jour.
- **Navires « dark »** : l'AIS ne couvre pas les navires ayant coupé leur émetteur. Un tel navire ne peut être détecté que par l'absence de signal, puis par recoupement avec d'autres sources.
- **Couverture** : la portée des stations terrestres est d'environ 20 à 40 NM ; au-delà, la réception dépend du satellite. Une perte de couverture peut être confondue avec une coupure volontaire.
- **Falsification** : positions et identités peuvent être falsifiées (_spoofing_, MMSI cloné).
- **Navires non soumis** : petite pêche (moins de 15 m), plaisance non équipée et embarcations rapides n'émettent pas.
- **Diversité des comportements normaux** : les seuils doivent être adaptés au type de navire ; un chalutier, un porte-conteneurs et une vedette n'ont pas les mêmes comportements normaux.
- **Une alerte ne constitue pas une preuve** : elle doit déclencher une analyse humaine et, si nécessaire, un recoupement avec d'autres capteurs ou sources de renseignement.

---

## Références

- [1] _Source de la citation de Jean-François Querat — à compléter._
- [2] Global Fishing Watch — documentation des événements (pêche apparente, loitering, rencontres, désactivation AIS). _Lien à compléter (références [43], [44], [46], [48] de la proposition Perplexity)._
- [3] Études sur la _dark fleet_ et les transferts STS. _Liens à compléter (références [51], [52], [54] de la proposition Perplexity)._
- Convention des Nations unies sur le droit de la mer (CNUDM), 1982, art. 55 à 75 (ZEE).
- Convention SOLAS, chapitre V, règle 19 (emport de l'AIS).
- UIT-R M.1371 — Caractéristiques techniques du système d'identification automatique.
- Règlement (UE) n° 833/2014 et paquets de sanctions successifs (navires listés).
- Paris MoU — listes blanche, grise et noire des pavillons.
