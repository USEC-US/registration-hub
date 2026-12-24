# Security Rate Limits

## Deployment Boundary

Cloudflare WAF and rate limiting protect the backend only when API traffic
passes through a Cloudflare-proxied hostname or Cloudflare Tunnel. If clients
can reach the VPS origin directly, NGINX and Django remain the only backend
protections for those direct requests.

## Sensitive POST Endpoints

- `POST /admin/login/`
- `POST /api/auth/token/`
- `POST /api/auth/register/`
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

Configure NGINX `limit_req_zone` and `limit_req` for the same endpoint groups.
Trust `CF-Connecting-IP` only from published Cloudflare source ranges. Return
`429` for rate-limited requests and keep payment-proof upload body limits
explicit.

## Application limits and remaining deployment work

Private resume/payment-session reads have a 120/hour per-client-IP Django throttle; private proof uploads have a separate 30/hour throttle. Legacy reference issuance is also throttled at 30/hour. These use the configured Django cache, so deployment must not assume process-local counters provide a shared multi-worker limit. Redis-backed shared counters remain deferred until a production cache is provisioned. Keep the edge/origin limits above; application throttles do not replace them.

One client IP can hold at most five unpaid entries in a paid division at a time ([services.py](../../server/registrations/services.py), `UNPAID_ENTRIES_PER_ADDRESS`). An IPv6 /64 network counts as one IP. An entry stops counting once its payment proof is uploaded or its hold expires. Players on a shared campus network count together, so a blocked player can switch to mobile data. Keep the payment hold short in **Payment settings** so that unpaid entries free their slots soon.

Failed password sign-ins are limited in [backends.py](../../server/accounts/backends.py), for players and Django Admin together. Within 15 minutes, further attempts are refused, even with the right password, after 10 failures for one account from one IP, 50 for one account from any IP, or 100 from one IP. The first limit is the lowest so that one attacker cannot lock the owner out from elsewhere. To lift a block early, restart the `api` container, which clears all counters.

Do not log `X-Registration-Access`, authorization headers, or private session bodies. Preserve `private, no-store` on success and error responses. Forward the dedicated access header to Django without placing it in a URL.
