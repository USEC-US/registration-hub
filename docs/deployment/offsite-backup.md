# Offsite backups with BorgBackup

The `backup` service writes to `BACKUP_DIR` on the same server as the site. This guide
copies that directory to the logging server in Vietnam every day, encrypted, over
Tailscale. It covers losing the VPS and keeps a full copy of the data in Vietnam.

- The logging server stores the copies encrypted and does not keep the passphrase. You type
  it there once a month, so do that only while you trust that server.
- A hacked VPS cannot permanently delete old copies. Its SSH key can only add to the
  repository.
- Each copy stores only what changed.

Use BorgBackup 1.x on both servers, from your distribution's packages. The 2.0 betas use a
different format.

## 1. Logging server

Install `borgbackup`, then create a user and a directory on the large disk:

```sh
sudo useradd --create-home --shell /bin/sh borg
sudo install -d -o borg -g borg -m 700 /srv/borg
sudo install -d -o borg -g borg -m 700 /home/borg/.ssh
```

In the Tailscale access rules, let the VPS reach this server's port `22`. **Keep Tailscale
SSH off on this server** (`sudo tailscale set --ssh=false`). It would answer port `22`
itself and ignore the key restriction below.

## 2. VPS

Install `borgbackup`, then create a key and a passphrase as root:

```sh
sudo ssh-keygen -t ed25519 -N '' -C registration-hub-backup -f /root/.ssh/registration-hub-borg
sudo sh -c 'umask 077; openssl rand -base64 32 > /root/.registration-hub-borg-passphrase'
sudo cat /root/.ssh/registration-hub-borg.pub
```

Put the settings in `/etc/registration-hub-borg.env`, using the logging server's Tailscale
address and the same `BACKUP_DIR` as in the site's `.env`:

```sh
BORG_REPO="ssh://borg@100.101.102.103/srv/borg/registration-hub"
BORG_RSH="ssh -i /root/.ssh/registration-hub-borg -o BatchMode=yes"
BORG_PASSCOMMAND="cat /root/.registration-hub-borg-passphrase"
BACKUP_DIR="/srv/registration-backups"
# Push URL from the uptime monitor. It is a secret.
PING_URL_BORG=""
```

```sh
sudo chmod 600 /etc/registration-hub-borg.env
```

## 3. Allow the key

On the logging server, add one line to `/home/borg/.ssh/authorized_keys`, ending with the
public key printed above:

```text
command="borg serve --append-only --restrict-to-repository /srv/borg/registration-hub",restrict ssh-ed25519 AAAA... registration-hub-backup
```

```sh
sudo chown borg:borg /home/borg/.ssh/authorized_keys
sudo chmod 600 /home/borg/.ssh/authorized_keys
```

## 4. Create the repository

On the VPS, first save the logging server's SSH fingerprint. Compare it with the output of
`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the logging server before you accept
it:

```sh
sudo ssh -i /root/.ssh/registration-hub-borg borg@100.101.102.103
```

Press Ctrl+C after accepting. The key cannot open a shell. Then open a root shell with the
settings loaded, and create the repository:

```sh
sudo -s
set -a; . /etc/registration-hub-borg.env; set +a
borg init --encryption=repokey-blake2
borg key export :: /root/registration-hub-borg-key.txt
```

**Now save the passphrase and `/root/registration-hub-borg-key.txt` in a password manager
or another safe place that is on neither server.** If the VPS is lost and you do not have
the passphrase, nobody can read the backups. Then delete the exported file from the VPS:

```sh
rm /root/registration-hub-borg-key.txt
```

## 5. Run it every day

Create `/usr/local/bin/registration-hub-borg` and make it executable with `chmod 755`:

```sh
#!/bin/sh
set -eu

borg create --lock-wait 600 --compression zstd --stats \
    --exclude "${BACKUP_DIR}/partial.*" \
    "::{now:%Y-%m-%dT%H-%M-%S}" "${BACKUP_DIR}"

# Reached only after a good copy, so silence raises the alarm.
if [ -n "${PING_URL_BORG:-}" ]; then
    curl -fsS --max-time 10 --retry 5 --output /dev/null "${PING_URL_BORG}" ||
        echo "Monitor ping failed." >&2
fi
```

Create `/etc/systemd/system/registration-hub-borg.service`:

```ini
[Unit]
Description=Copy registration hub backups to the logging server
Wants=network-online.target
After=network-online.target tailscaled.service

[Service]
Type=oneshot
Environment=HOME=/root
EnvironmentFile=/etc/registration-hub-borg.env
ExecStart=/usr/local/bin/registration-hub-borg
```

Create `/etc/systemd/system/registration-hub-borg.timer`:

```ini
[Unit]
Description=Daily offsite backup

[Timer]
OnCalendar=*-*-* 04:00
RandomizedDelaySec=15m
Persistent=true

[Install]
WantedBy=timers.target
```

Start it, run it once now, and check the result:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now registration-hub-borg.timer
sudo systemctl start registration-hub-borg.service
sudo journalctl -u registration-hub-borg -n 30
```

In Uptime Kuma, add a push monitor with a heartbeat interval of 26 hours and put its URL in
`PING_URL_BORG`.

## Once a month: remove old copies

Nothing is deleted automatically, because a VPS that can delete old copies could also be
made to delete all of them. Do it by hand on the logging server. Borg asks for the
passphrase:

```sh
sudo -u borg borg list /srv/borg/registration-hub
```

**Check that there is one copy for each day since last time. If any are missing, stop.**
Someone may have deleted them from the VPS, and the next commands make that permanent. See
[Copies are missing](#copies-are-missing).

A fake copy can have any name and date, so also look inside. Check that the newest copy and
one from last month hold about two weeks of files, with the sizes you expect:

```sh
sudo -u borg borg list /srv/borg/registration-hub::2026-12-30T04-00-12
```

```sh
sudo -u borg borg check --verify-data /srv/borg/registration-hub &&
    sudo -u borg borg prune --list --keep-daily 14 --keep-weekly 8 --keep-monthly 12 \
        /srv/borg/registration-hub &&
    sudo -u borg borg compact /srv/borg/registration-hub
```

This keeps personal data for up to a year in the monthly copies. Lower `--keep-monthly` to
keep it for less time.

## Restore

On the VPS, or on a new server after steps 2 and 3 with the **saved** passphrase, open a
root shell with the settings loaded as in step 4. List the copies and pick one:

```sh
borg list
```

Extract one backup from it into the current directory:

```sh
borg extract --list "::2026-12-30T04-00-12" "sh:**/registration-20261230-030000.*"
```

The files appear under the original path without the first `/`, such as
`srv/registration-backups/`. Move both into `BACKUP_DIR` and follow
[Restore](production.md#restore). Try this once after setting it up, and again after any
change.

## Copies are missing

With this key, deleting a copy only marks it as deleted. **Do not run `borg prune`,
`borg compact` or any command that writes to the repository on the logging server.** Remove
the VPS's line from `authorized_keys`, then work on a copy of the repository:

```sh
sudo -u borg cp -a /srv/borg/registration-hub /srv/borg/recovery
sudo -u borg cat /srv/borg/recovery/transactions
```

Each line is a change with its time in UTC. Find the last one from before the deletion and
put its number in `N`. This takes the copy back to that point:

```sh
sudo -u borg sh -c '
    N=9
    cd /srv/borg/recovery || exit 1
    for file in data/*/*; do
        [ "${file##*/}" -le "$N" ] || rm "$file"
    done
    rm index.* hints.* integrity.*
'
sudo -u borg borg list /srv/borg/recovery
sudo -u borg borg check --verify-data /srv/borg/recovery
```

Borg asks whether to use the repository at its new place; answer `y`. If the list is complete
and the check finds no problems, restore from this copy.
