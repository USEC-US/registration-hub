# Payment references and transfer content

## Staged manual-payment flow

Team registrations require a Team Name and a separate Team Tag: 2–5 ASCII letters/digits, stored uppercase, with repeats allowed. Solo entrants use their in-game name for payment instructions.

**Transfer content** is the text participants copy into their bank transfer description. It always starts with the unique payment reference, followed by text that staff configure with `Transfer content template` and `Transfer content limit` on the tournament in Django admin. The default template is:

```text
{participant}
```

A team tagged `ABC` therefore copies `USECXXXXXXXXXX ABC`, which also fits in the QR code. Tags and team names can repeat, so only the reference identifies a registration.

`{participant}` becomes the team tag or solo player's in-game name; `{tournament_name}` becomes the tournament name. Staff can write a fixed event name or fixed text instead, for example:

```text
{participant} thanh toan le phi cho giai dau USEC Championship XV
```

Accents, including Vietnamese đ/Đ, are removed and whitespace is collapsed in the displayed/copied text and server snapshot. Original names remain unchanged. Literal braces can be escaped as `{{` and `}}`; unsupported placeholders, format specifications, and conversions are rejected. The character limit defaults to 100 and staff can set it from 1 to 150 for their receiving bank. The limit includes the reference. Django admin refuses a tournament or paid division when the longest allowed tag or in-game name would push the text over the limit. The UI shows the count; both UI and server reject content over the limit instead of truncating it.

**Payment reference** is the tracking identifier at the start of the transfer content: `USEC` plus 10 cryptographically random uppercase letters/digits, excluding confusing `0`, `1`, `I`, and `O`. Database uniqueness and bounded collision retries protect it. It is added automatically, so staff cannot leave it out of a custom template. Participants see it after successful registration submission, on the guest confirmation or signed-in registration detail. A displayed reference does not mean payment has been verified. Staff can search either reference or transfer content in the payment-intent admin.

Both guests and signed-in participants submit first, then open the dedicated payment page. Free entries finish immediately. Drafts are automatically saved for seven days without an edit and hold no place. Submitted access is saved separately on the browser using a random 256-bit credential sent only in `X-Registration-Access`; it is never the internal reference or an intent token.

New paid entries reserve a place for the saved deadline. Submitted image proof remains pending until an organizer approves the registration; approval verifies the proof in the same transaction. See [reservation operations](../deployment/payment-reservations.md) for activation, expiry, and recovery.

## Legacy compatibility endpoints

The existing `POST /api/payment-references/` URL is retained for compatibility, but it now returns only a private `token`, the partially resolved `transfer_content_template`, `transfer_content_limit`, amount, and currency. The template starts with the payment reference; there is no separate reference field. The browser substitutes the participant for its live preview. The server independently renders the final content from the submitted roster/tag and saves it on the intent when registration succeeds.

Issuance checks tournament publication, registration dates, fees, and capacity, but does not reserve a roster or capacity slot. Responses are not cacheable and issuance is throttled. Legacy clients may retain the private UUID claim token for quote/template compatibility. The staged browser no longer issues a pre-submission quote. It detects tokens left by the earlier form in division-scoped session storage. A later tournament edit does not rewrite instructions already issued. The token attaches an intent atomically to one registration. Fee changes block submission and require organizer assistance; rejected content does not consume the intent. Codes are not expired or recycled.

Signed-in owners get saved instructions through `POST /api/registrations/{id}/payment-instructions/`. The older owner-only `/payment-reference/` endpoint still returns the reference for an already submitted registration. Neither endpoint exposes another participant's records.

Existing intents that predate transfer snapshots retain blank content/template fields: the migration does not invent what participants were previously told. The compatibility API continues returning `legacy_payment_session` for those unattached quotes. Existing submitted records with blank content can still upload proof, with organizer guidance if instructions are needed. Historical `PaymentAttempt.reference` values remain private manual transaction notes. Legacy registrations without any intent can receive one through the owner endpoints.

The actual staged registration route checks `sessionStorage['usec-payment-intent:<division>']` before displaying a fresh form. Any saved earlier quote triggers organizer guidance for participants who already transferred and an explicit **I haven’t paid — start a new registration** choice. It does not fetch today's destination into the old quote. The choice belongs only to this mounted division: reloading, leaving, or changing divisions requires a new choice. Ordinary new submissions still contain neither initial proof nor an intent token.

The old browser token remains on validation failures and uncertain responses. It is removed only after the explicitly chosen fresh attempt succeeds (including confirmed same-instance lost-response recovery), and only if its value still matches. The old database quote remains untouched. Saved entries can be recovered without declaring unpaid: read-only resume is allowed, but a missing submission cannot be replayed until the participant explicitly chooses an unpaid start. Reload loses the in-memory association between an earlier quote and a fresh attempt, so a successful read-only resume conservatively retains the old token; it never clears a quote merely because another saved registration exists. An explicitly chosen replay that directly succeeds can clear its matching token. If that replay itself loses its response, later read-only recovery likewise conservatively retains the old quote. Participants who already transferred should recover their saved submitted entry if available or contact organizers with their proof.

Apply the additive migrations and run `bootstrap_organizers` before using the updated UI, including the view-only payment-settings permission for organizers. Legacy multipart initial proof intake remains supported where valid; omitting the new credential does not create an untimed paid reservation.

## Current private sessions and local QR

`POST /api/registrations/resume/` locates a committed submission using its saved credential. `POST /api/registrations/{id}/payment-session/` and `/payment-proof/` accept that entry's credential or its submitting account's session. Private responses, including failures, use `Cache-Control: private, no-store`; identity and contact snapshots are confined to the private session. A supplied wrong credential never falls through to another authority.

The backend generates QR images locally using VietQR `QRIBFTTA`, provider `A000000727`, country `VN`, and currency `704`. Amounts must be positive whole-dong values, without rounding. The QR transfer-content field supports at most 25 characters. Longer valid transfer text uses a bank-and-amount QR with explicit copy/paste instructions; downloaded images include the full text and warning. The tournament transfer-content limit remains independently configurable; no text is truncated.

Site-wide bank settings and the duration are snapshotted at submission. Pending, verified, expired, and terminal rejected entries receive no actionable QR. Historical rejected proofs retain their earlier attempt and replacement window. Historical intents retain blank unknown destination fields and direct participants to organizers.

Staff select the receiving bank from the local searchable catalogue in Django admin.
See [bank catalogue operations](bank-catalogue.md) for setup and refresh commands.
Catalogue refreshes do not change receiving settings or saved payment instructions.

## Future SePay integration

Direct bank transfers with webhooks remain the first intended integration. Personal receiving accounts depend on the organizer connected to SePay; no receiving bank is fixed here. A hosted gateway can follow later.

SePay's `content` is the bank transfer text. Its nullable `code` is extracted from that text using the merchant's configured payment-code pattern; `referenceCode` is the bank's transaction reference and `id` is the SePay transaction identifier. Store those separately from this application's internal reference. Transfer descriptions now start with the `USEC` reference, so the payment-code pattern can extract it.

Staff text and repeatable team tags are not unique payment identifiers; the reference is. Participants can still edit or drop it, and instructions issued before this change do not contain it. A webhook must not automatically approve a registration just because its text matches. Before automated verification, define account/destination snapshots and unambiguous reconciliation (or an account-specific payment identifier), verify incoming amount/currency/destination, authenticate delivery, and deduplicate by provider connection/environment plus transaction ID. Ambiguous, unmatched, duplicate, underpaid, and overpaid transfers require explicit handling. Bank-specific VA or description requirements belong to the configured bank connection, not to the payment reference.

Official documentation (webhook contract rechecked 2026-09-14):

- [Webhook fields, extracted codes, and duplicate deliveries](https://developer.sepay.vn/vi/sepay-webhooks/tich-hop-webhook)
- [Payment-code structure](https://developer.sepay.vn/vi/sepay-webhooks/cau-hinh-ma-thanh-toan)
- [VietQR parameters and bank-specific rules](https://developer.sepay.vn/vi/tien-ich-khac/tao-qr-code)
