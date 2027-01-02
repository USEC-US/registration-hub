# Security Rate Limits

## Deployment Boundary

Cloudflare WAF and rate limiting protect the backend only when API traffic
passes through a Cloudflare-proxied hostname or Cloudflare Tunnel. If clients
can reach the VPS origin directly, NGINX and Django remain the only backend
protections for those direct requests.

## Sensitive POST Endpoints

- `POST /admin/login/`
- `POST /api/registrations/submit/`
- `POST /api/registrations/*/payment-attempts/` (legacy)
- `POST /api/registrations/resume/`
- `POST /api/registrations/*/payment-session/`
- `POST /api/registrations/*/payment-proof/`
- `POST /api/payment-references/` (legacy issuance)

## Cloudflare Plan

Create WAF Rate Limiting Rules for the sensitive POST endpoints after final
frontend and API hostnames are selected. Start with conservative thresholds
during beta, monitor false positives, and tighten after real traffic is known.
Use managed WAF rules for generic exploit protection.

## Origin Plan

[`swag.subdomain.conf`](../../swag.subdomain.conf) limits these endpoints with NGINX.
All of them share one counter for each client IP: 100 requests at once, then five per
second. More than that gets a `429`. When you add an endpoint to the list above, add it
to the `map` in that file too.

Behind Cloudflare, NGINX would see Cloudflare's addresses instead of the visitors', and
many visitors would share one limit. SWAG's Cloudflare Real IP mod restores the visitor's
address, for IPv4 and IPv6. The [activity log](logging.md) depends on it too, so keep it on.

## Application limits and remaining deployment work

Guest resume/payment-session reads have a 1200/hour per-client-IP Django throttle; guest proof uploads have a 300/hour throttle (signed-in users get their own per-user counters instead of sharing the IP counter). Guest registration submissions are throttled at 600/hour per IP (signed-in submissions stay 30/hour per user), legacy reference issuance at 300/hour per IP, and institution search at 600/minute per IP. These use the configured Django cache, so deployment must not assume process-local counters provide a shared multi-worker limit. Redis-backed shared counters remain deferred until a production cache is provisioned. Keep the edge/origin limits above; application throttles do not replace them.

One client IP can hold at most 25 unpaid entries in a paid division at a time ([services.py](../../server/registrations/services.py), `UNPAID_ENTRIES_PER_ADDRESS`). An IPv6 /64 network counts as one IP. An entry stops counting once its payment proof is uploaded or its hold expires. Players on a shared campus network count together, so a blocked player can switch to mobile data. Keep the payment hold short in **Payment settings** so that unpaid entries free their slots soon.

Failed password sign-ins are limited in [backends.py](../../server/accounts/backends.py). Only Django Admin offers password sign-in. Within 15 minutes, further attempts are refused, even with the right password, after 10 failures for one account from one IP, 50 for one account from any IP, or 100 from one IP. The first limit is the lowest so that one attacker cannot lock the owner out from elsewhere. To lift a block early, restart the `api` container, which clears all counters.

Do not log `X-Registration-Access`, authorization headers, or private session bodies. Preserve `private, no-store` on success and error responses. Forward the dedicated access header to Django without placing it in a URL.
