# Logging

| Where | What | Kept |
| --- | --- | --- |
| Postgres, on the VPS | Activity log: sign-ins, sign-outs, submissions and payment proofs, with account, IP and source port | 400 days |
| Loki, on the logging server in Vietnam | All container logs, NGINX requests, and a copy of the activity log | 400 days |
| systemd journal, on the VPS | Recent container logs | Until its size limit |

Postgres has the main record. Loki's copy helps when the VPS is lost, or when someone may
have changed the database. The retention follows Decree 333/2026/NĐ-CP, which asks for at
least 12 months. See the [design](../superpowers/specs/2026-12-30-logging-design.md).

The activity log works on its own, right after an upgrade. The rest of this guide is
optional and can be added later. If the logging server is down, the site is not affected.

Superusers find it in Django Admin under **Access → Activity log**. Nobody can edit it.
A session that simply expires is not listed as a sign-out.

## 1. Logging server

You need Docker and Tailscale. Copy [`observability/server`](../../observability/server) to
the server, then create the data directory on the large disk:

```sh
sudo install -d -o 10001 -g 10001 -m 750 /srv/loki
cp .env.example .env    # then fill it in
docker compose up -d
```

Both services listen only on the server itself. Let Tailscale pass them on. These settings
survive a restart:

```sh
sudo tailscale serve --bg --tcp 3100 tcp://127.0.0.1:3100
sudo tailscale serve --bg --https 443 http://127.0.0.1:3000
```

**Loki has no password.** Anyone who can reach port `3100` can read every log and add false
ones. In the Tailscale access rules, let only the VPS reach port `3100`, and only admins
reach port `443`. The default rules let every device in your network reach everything, so
replace them. Then check from another device that `http://LOGGING-SERVER:3100/ready` does not
answer.

Open Grafana at the address that `tailscale serve status` shows. The dashboard is called
**Registration hub**.

Loki holds personal data: email and IP addresses, and sometimes more inside error messages.
Give access only to people who may see it.

## 2. VPS

First follow [Logs](production.md#logs), so the journal is saved to disk. Then update the
site's Compose file and proxy config, and copy
[`observability/vps`](../../observability/vps) to its own directory:

```sh
cp .env.example .env    # then fill it in
docker compose up -d
```

`LOKI_HOST` is the logging server's Tailscale address. Within a minute, requests appear in
Grafana.

**Do not restart Alloy while the logging server is down.** It would lose the few lines it
is holding in memory. If that happened, make it send everything again as soon as possible,
best before Loki is back. Loki ignores the lines it already has, but refuses lines more
than an hour older than the newest one:

```sh
docker compose down -v
docker compose up -d
```

## 3. Uptime Kuma

Add a push monitor with a heartbeat interval of 15 minutes. Put its URL in
`PING_URL_LOGGING` in the logging server's `.env`, then run `docker compose up -d`. It goes
silent when the disk is 80% full, Loki is down, or no API or NGINX logs arrived for 15
minutes. `docker compose logs watchdog` names the reason.

The monitors for the site itself must be running, because their requests are what keeps
logs coming at quiet times.

## 4. Source ports from Cloudflare

NGINX sees only Cloudflare's port, so Cloudflare sends the visitor's afterwards.

1. Make a token with `openssl rand -hex 32`, put it in the site's `.env` as
   `LOGPUSH_TOKEN`, and run `docker compose up -d`.
2. In the Cloudflare dashboard, open the domain and create a Logpush job:
   - **Destination:** HTTP,
     `https://PUBLIC_HOST/api/activity/source-ports/?header_X-Logpush-Token=TOKEN`
   - **Dataset:** HTTP requests
   - **Fields:** `RayID`, `ClientSrcPort`, `EdgeStartTimestamp`
   - **Maximum batch size:** 5 MB (`max_upload_bytes`: `5000000`). The site refuses batches
     over 10 MB.
   - **Filter:**

     ```json
     {"where":{"and":[
       {"key":"ClientRequestHost","operator":"eq","value":"PUBLIC_HOST"},
       {"or":[
         {"key":"ClientRequestPath","operator":"in","value":[
           "/admin/login/","/admin/logout/","/api/auth/session/logout/",
           "/api/auth/oidc/authentik/login/callback/","/api/auth/oidc/authentik/logout/",
           "/api/registrations/submit/"]},
         {"key":"ClientRequestPath","operator":"endsWith","value":"/payment-proof/"},
         {"key":"ClientRequestPath","operator":"endsWith","value":"/payment-attempts/"}]}]}}
     ```

3. Sign in to the site. Within a few minutes, the sign-in in the activity log shows a
   source port.

If Cloudflare says it cannot validate the destination, check the domain's security events:
a firewall rule may be blocking its own request. Cloudflare sends each batch only once or a
few times, so ports missed during an outage stay empty. When you add an endpoint that
writes to the activity log, add its path to the filter.

## Answering an official request

The law gives 24 hours, or 3 hours when national security or someone's life is in danger.

1. Write down when the request arrived, who sent it and what they ask for.
2. **Check that it is genuine.** Call the agency on a number you found yourself, not one
   from the message. Do not send anything before that.
3. In the activity log, search for the whole email, IP or registration number and set the
   dates. The search finds exact matches only.
4. For more detail, search Loki in Grafana's **Explore**. For one address:

   ```text
   {project="registration-hub-production", service="nginx"} | json | ip="203.0.113.9"
   ```

   `ray` is the same number as **Ray id** in the activity log, followed by the data center.
5. Save what you found at once. Records are deleted after 400 days, even during a request.
   To save the activity log for one email as a file, run this on the VPS. For an address,
   use `ip = '203.0.113.9'` instead:

   ```sh
   docker compose exec -T db psql -U registration -d registration -c "COPY (
       SELECT * FROM activity_activityevent
       WHERE lower(email) = lower('player@example.com') ORDER BY at
   ) TO STDOUT WITH (FORMAT csv, HEADER)" > request.csv
   ```
6. Send only what was asked for, in a protected file, and note what you sent, to whom and
   when.

If you are unsure whether you must hand something over, ask a lawyer before the deadline.

## Keeping the activity log through a restore

Restoring a backup also takes the activity log back to that time. Save it **before the
database is replaced**, while `db` still runs:

```sh
sudo install -d -m 0700 /srv/activity-log
docker compose exec -T db psql -U registration -d registration \
    -c "COPY activity_activityevent TO STDOUT WITH (FORMAT csv, HEADER)" |
    sudo tee "/srv/activity-log/$(date +%Y%m%d-%H%M%S).csv" >/dev/null
sudo ls -l /srv/activity-log
```

**Continue only if the new file is not empty.** Afterwards, put the missing rows back. It is
safe to run this twice, because rows that are already there are skipped:

```sh
FILE=/srv/activity-log/20261230-030000.csv   # the file saved above
sudo cat "$FILE" | docker compose exec -T db psql -U registration -d registration \
    -v ON_ERROR_STOP=1 --single-transaction \
    -c "CREATE TEMP TABLE saved (LIKE activity_activityevent)" \
    -c "COPY saved FROM STDIN WITH (FORMAT csv, HEADER MATCH)" \
    -c "INSERT INTO activity_activityevent (at, kind, user_id, email, registration_id, ip, source_port, ray_id)
        SELECT at, kind, user_id, email, registration_id, ip, source_port, ray_id FROM saved s
        WHERE NOT EXISTS (SELECT 1 FROM activity_activityevent a WHERE a.at = s.at AND a.kind = s.kind)
        ORDER BY at"
```

After a rollback to a release without the activity log, the table does not exist. Keep the
file, and run this after the next upgrade. Delete the file once the rows are back. If they
cannot be put back, keep it for 400 days.

If the database is damaged and cannot start, Loki has the only copy of the newest rows. In
Grafana's **Explore**, search for the time since the backup and save the result:

```text
{project="registration-hub-production", service="api"} |= `"activity": `
```
