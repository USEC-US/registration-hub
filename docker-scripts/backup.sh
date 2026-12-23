#!/bin/sh
set -eu
umask 077

backup_dir="${BACKUP_TARGET_DIR:-/backups}"
media_dir="${BACKUP_MEDIA_DIR:-/media}"

# One run at a time: the daily loop and an on-demand run share the partial files.
exec 9<"${backup_dir}"
flock 9
trap 'rm -f "${backup_dir}/partial.dump" "${backup_dir}/partial.tar"' EXIT
name=$(date +%Y%m%d-%H%M%S)

# Database first: a proof uploaded meanwhile is then an extra file, not a missing one.
pg_dump --format=custom --file="${backup_dir}/partial.dump"
# Exit status 1 only means a file changed while being read.
tar -C "${media_dir}" -cf "${backup_dir}/partial.tar" . || [ "$?" -eq 1 ]

mv "${backup_dir}/partial.dump" "${backup_dir}/registration-${name}.dump"
mv "${backup_dir}/partial.tar" "${backup_dir}/registration-${name}.media.tar"

# Reached only after a good backup, so failures never use up the old ones.
find "${backup_dir}" -maxdepth 1 -type f -name 'registration-*' -mtime +14 -delete
echo "Backup written: registration-${name}"
