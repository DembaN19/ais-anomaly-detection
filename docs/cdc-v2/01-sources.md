# Cahier des charges v2.0 — Étape 1 : vérification des sources

- **Date** : 2026-12-03
- **Prérequis** : [00-audit-et-plan.md](00-audit-et-plan.md) (décisions D1–D4, option A).
- **Méthode** : chaque point marqué ✅ a été vérifié par une requête réelle le 2026-12-03 ; les
  points ⚠️ reposent sur la documentation de la source, ou restent à confirmer.

---

## 1. AIS historique — Danish Maritime Authority (DMA)

| Élément | Constat |
|---|---|
| Accès | ✅ Bucket S3 public `aisdata.ais.dk` (eu-central-1), listing anonyme `list-type=2` |
| Fichiers | ✅ `aisdk-YYYY-MM-DD.zip` ; 2025-01-01 → 2025-02-26 sous `2025/`, ensuite à la racine |
| Couverture | ✅ 699 jours, 2025-01-01 → 2026-11-30, sans trou ni doublon |
| Volume | ✅ 455,3 Go compressés ; ~3–4 Go de CSV par jour une fois décompressé |
| Format | ✅ CSV UTF-8, LF, virgule, **point décimal**, en-tête `# Timestamp,…,A,B,C,D`, `dd/mm/yyyy HH:MM:SS` |
| Intégrité | ✅ ETag + `CRC64NVME FULL_OBJECT` publiés par S3 ; sha256 calculé à l'ingestion |
| Fuseau | ✅ **UTC (déduit)**. Aucune documentation DMA ne le précise ; test réalisé sur le jour du passage à l'heure d'été (`aisdk-2025-03-30`, lu en entier en flux) : les 24 heures sont présentes, y compris 02:00–02:59 (659 055 messages), qui n'existe pas en heure locale danoise ; le fichier ne contient que des horodatages du 30/03. Hypothèse retenue : UTC, à revérifier si la DMA publie le fuseau. |
| Débit | ✅ ~15,9 millions de messages le 2025-03-30, de 611 000 à 710 000 par heure |
| Conditions | ⚠️ Données publiques danoises, droit danois (loi PSI n° 596 du 24/06/2005). **Mention obligatoire** : « Contains data from the Danish Maritime Authority that is used in accordance with the conditions for the use of Danish public data. » Données fournies en l'état, sans garantie. |
| Couverture spatiale | ⚠️ Réseau AIS terrestre danois : eaux danoises, Skagerrak, Kattegat, détroits, Baltique occidentale. Hors de portée des stations, un trou de réception ressemble à une coupure AIS (cf. cahier §6.2). |

Lecture en flux validée : le ZIP est lu par HTTP et décompressé à la volée (deflate), sans écriture
du ZIP ni du CSV sur disque (décision D3).

---

## 2. Météo et océan

### 2.1 Comparatif

| Source | Variables | Résolution | Accès | Licence | Statut |
|---|---|---|---|---|---|
| **Open-Meteo Historical** (`archive-api.open-meteo.com/v1/archive`, `models=era5`) | Vent 10 m, rafales, direction, pression MSL, température | ✅ ERA5 0,25°, horaire, UTC (`timezone=GMT`) | ✅ Sans compte ni clé ; plusieurs points par requête | ⚠️ CC BY 4.0, gratuit en **non commercial**, sans garantie de service | **Retenu (prototype)** |
| **Open-Meteo Marine** (`marine-api.open-meteo.com/v1/marine`) | Hauteur, direction et période des vagues, houle, vitesse et direction des courants | ✅ Historique 2025 disponible ; grille observée ~1/24° (~4,6 km), horaire | ✅ Sans compte | ⚠️ Idem ; modèle sous-jacent à identifier pour la provenance | **Retenu (prototype)** |
| ERA5 via Copernicus CDS | Toutes variables atmosphériques et vagues ERA5 | 0,25° (vagues 0,5°), horaire | ⚠️ Compte CDS + clé API + acceptation de la licence du jeu | ⚠️ Licence du jeu à accepter | Référence, si un compte est créé |
| Copernicus Marine — Baltique (`BALTICSEA_MULTIYEAR_PHY_003_011`, `BALTICSEA_MULTIYEAR_WAV_003_015`) | Courants (réanalyse physique), vagues | ⚠️ ~1 mille nautique | ⚠️ Compte Copernicus Marine + Copernicus Marine Toolbox | ⚠️ CC BY 4.0 annoncé, à confirmer | Amélioration possible (résolution bien meilleure dans les détroits) |

### 2.2 Constats vérifiés (point 57,7 N 10,6 E, Skagen, 2025-01-15)

- ✅ ERA5 : vent, rafales, pression et température complets (0 valeur manquante sur 24 h).
- ✅ **Visibilité indisponible en historique** : 24/24 valeurs nulles, avec ERA5 comme avec le modèle
  par défaut. Le cahier dit « visibilité lorsque disponible » : elle est **absente** du prototype.
- ✅ Marine : vagues, houle et courants complets ; un point dans le Grand Belt (55,3 N 11,0 E)
  renvoie aussi des valeurs.
- ✅ Les coordonnées renvoyées sont celles de la **cellule de grille** (ex. 57,75 / 10,5 pour ERA5) :
  elles sont conservées pour calculer la distance de jointure (cahier §5).
- ⚠️ Volume d'appels : le quota gratuit est pondéré (nombre de variables et durée) ; à mesurer au
  prototype avant de couvrir toute la zone sur 2025–2026.

### 2.3 Choix

Prototype sur **Open-Meteo (ERA5 + Marine)**, sans compte. La source météo est déclarée dans la
config de zone (`weather_source`) : passer à CDS ou Copernicus Marine ne changera que le connecteur.
Chaque valeur garde sa source, son modèle, la cellule de grille et l'heure de validité. La jointure
n'utilise que des données **valides à t ou avant** (pas de fuite du futur).

---

## 3. Sanctions, navires et affiliations

### 3.1 Sources officielles

| Autorité | Point d'accès | Navires | IMO | Dates | Statut |
|---|---|---|---|---|---|
| **Royaume-Uni (FCDO)** | ✅ `sanctionslist.fcdo.gov.uk/docs/UK-Sanctions-List.csv` (rapport du 02/12/2026) | ✅ Colonnes dédiées navires | ✅ `IMO number` | ✅ `Date Designated`, `Last Updated` | **Retenu** — fournit aussi le propriétaire/opérateur actuel et précédent, le pavillon actuel et les précédents |
| **États-Unis (OFAC SDN)** | ✅ `sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN.CSV` | ✅ 841 entrées `vessel` (dont 240 sous un programme `RUSSIA`) | ✅ 832/841 dans les remarques (`Vessel Registration Identification IMO …`), parfois le MMSI | ⚠️ Pas de date de désignation dans le CSV | **Retenu** — date de snapshot seulement ; `Linked To` documente un lien d'entité |
| **Union européenne** | ⚠️ Le fichier consolidé FSF ne contient **pas** les navires (gel d'avoirs uniquement). Les navires de l'annexe XLII du règlement (UE) n° 833/2014 sont publiés au **Journal officiel** (EUR-Lex), sans export structuré officiel trouvé. | — | ✅ IMO dans les tableaux du JO | ✅ Date d'application par acte | Via OpenSanctions (`eu_journal_sanctions`, 750 navires), avec lien vers l'acte EUR-Lex |
| **ONU** | ✅ `scsanctions.un.org/resources/xml/en/consolidated.xml` | ❌ Aucun IMO de navire structuré dans la liste consolidée | — | — | Non retenu pour les navires ; navires du comité 1718 via OpenSanctions (`un_1718_vessels`, 59) |

### 3.2 Agrégateur : OpenSanctions `maritime`

- ✅ `data.opensanctions.org/datasets/latest/maritime/maritime.csv` (5,2 Mo), version
  `20261203150307-dtf`, mise à jour quotidienne.
- ✅ 23 999 lignes : 21 140 navires (20 297 avec IMO) et 2 859 organisations.
  Colonnes : `type, caption, imo, risk, countries, flag, mmsi, id, url, datasets, aliases`.
- ⚠️ Licence : gratuit en **non commercial** (D4), licence payante pour un usage commercial.
- ⚠️ **Le jeu mélange des natures différentes**, à ne jamais confondre :

| Étiquette `risk` | Nombre | Nature | Traitement |
|---|---|---|---|
| `sanction` | 6 262 | Désignation par une autorité | `sanctions_match_status`, seulement si l'autorité d'origine est identifiée |
| `mare.shadow` | 896 | Classement « flotte fantôme » **fait par OpenSanctions** à partir de sources diverses | Signalement tiers, **pas une sanction** |
| `mare.detained` | 7 659 | Immobilisation par un contrôle de l'État du port (MoU de Tokyo, de la mer Noire, d'Abuja) | Contexte, pas une sanction |
| `poi`, `reg.warn` | 3 012 / 786 | Personnes d'intérêt, avertissements réglementaires | Contexte |

### 3.3 Choix

1. Snapshots **officiels** UK et OFAC (source primaire), plus OpenSanctions pour l'UE (annexe XLII)
   et l'ONU (1718), chacun gardant son `datasets` d'origine.
2. Chaque snapshot est stocké avec l'organisme, l'URL, la date de récupération, la version ou date du
   rapport et le sha256 du fichier. Ces fichiers sont petits (quelques Mo) et sont donc conservés,
   contrairement aux archives AIS : c'est ce qui rend un matching reproductible (cahier §3.3).
3. Matching par **IMO** (identifiant stable) ; MMSI et nom en secondaire, avec un score de
   confiance plus bas ; ambiguïté → revue humaine obligatoire.
4. Trois notions toujours séparées (cahier §2) :
   - **pavillon** déclaré : déduit du MID du MMSI (seed `mid_flags`), historisé ;
   - **affiliation russe** : uniquement si une source documente un lien (propriétaire ou opérateur
     dans la liste UK, `Linked To` dans l'OFAC…), avec la source et la date ;
   - **sanction** : désignation par une autorité, avec cette autorité et la date d'effet.

### 3.4 Limites

- **Pas de registre public et gratuit des bénéficiaires effectifs** pour les navires. Les
  affiliations se limitent donc à ce que publient les listes officielles. Aucune extraction
  automatique de sources non autorisées (cahier §3.3).
- L'historique des changements d'identité vient de l'AIS lui-même (nom, indicatif, MMSI, IMO dans
  les messages statiques), complété par les pavillons précédents de la liste UK.
- L'OFAC ne date pas ses désignations dans le CSV : la date retenue est celle du snapshot.

---

## 4. Prochaine étape

Étape 2 — prototype sur quelques jours AIS en eaux danoises : lecture en flux, manifeste, Silver
Parquet, météo Open-Meteo, jointure spatio-temporelle, features, contrôles qualité, et mesure du
volume conservé (option A).
