# Datenbank-Sicherung

Der Dienst `backup` in `docker-compose.yml` macht beim Start und danach jede Nacht (03:00 UTC) einen `pg_dump` in das
Volume `dbbackups` (14 Tage, `KEEP_DAYS`). Die App liest das Volume nur lesend (`BACKUP_DIR=/backups`) und schickt dem
Betreiber eine E-Mail, wenn die neueste Sicherung älter als 36 Stunden ist oder fehlt.

**Wichtig:** Das Volume liegt auf demselben Server wie die Datenbank. Es schützt vor Fehlern und Datenverlust in der
Datenbank, nicht vor dem Verlust des ganzen Servers. Dafür zusätzlich die VPS-Snapshots bei Hostinger einschalten oder
die Dateien regelmäßig kopieren:

    docker compose cp backup:/backups ./backups-kopie

## Wiederherstellen (Test auf einer leeren Datenbank empfohlen)

    docker compose exec -T backup ls -1t /backups | head
    docker compose exec -T backup sh -c 'gunzip -c /backups/felix-JJJJMMTT-HHMMSS.sql.gz' \
      | docker compose exec -T db psql -U felix -d felix_restore

Für einen Test vorher `docker compose exec db createdb -U felix felix_restore`. Nur nach einem echten Ausfall die
Live-Datenbank ersetzen (App vorher stoppen: `docker compose stop app`).
