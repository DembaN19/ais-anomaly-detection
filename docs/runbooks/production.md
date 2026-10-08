# Runbook production

Avant mise en production :

1. TLS partout ;
2. authentification API ;
3. secret manager ;
4. Kafka multi-broker ;
5. Postgres HA/PITR ;
6. stockage objet/HDFS répliqué ;
7. alertes sur freshness, lag, erreurs, DLQ ;
8. procédures de rollback ;
9. tests de restauration ;
10. SLO validés avec les utilisateurs.
