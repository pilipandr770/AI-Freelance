#!/bin/sh
# Nightly pg_dump of the Felix database. Runs inside the `backup` service (postgres image), see docker-compose.yml.
# Keeps KEEP_DAYS days. A dump is written to a temp name first, so a half-written file is never taken for a backup.
set -u
DIR=/backups
KEEP_DAYS="${KEEP_DAYS:-14}"
HOUR="${BACKUP_HOUR:-3}"   # UTC

dump() {
  name="felix-$(date -u +%Y%m%d-%H%M%S).sql.gz"
  if pg_dump -h db -U felix -d felix --no-owner | gzip > "$DIR/.tmp-$name" && [ -s "$DIR/.tmp-$name" ] \
     && gzip -t "$DIR/.tmp-$name"; then
    mv "$DIR/.tmp-$name" "$DIR/$name"
    echo "backup ok: $name ($(du -h "$DIR/$name" | cut -f1))"
    find "$DIR" -name 'felix-*.sql.gz' -mtime +"$KEEP_DAYS" -delete
  else
    rm -f "$DIR/.tmp-$name"
    echo "backup FAILED" >&2
  fi
}

# one dump right at start (so a new server is protected at once), then every night
sleep 20
dump
while true; do
  now=$(date -u +%s)
  next=$(date -u -d "tomorrow ${HOUR}:00" +%s 2>/dev/null || echo $((now + 86400)))
  sleep $((next - now))
  dump
done
