# QRMenu Pro native signup API

Base path verified in `config/urls.py`: `/api/business-menu/`.
The configured site defaults to `https://preismenu.de`; the mobile developer must
retain the app's own environment/base-URL configuration. This repository contains
Django/web code, not the React Native app.

## Native registration

`POST /api/business-menu/signup/`, JSON, no Authorization or CSRF token needed.
Set `Accept-Language: en|de|ar|tr` for localized validation messages.

```json
{
  "email": "owner@example.com",
  "phone": "+493012345678",
  "password": "A-long-private-password!",
  "accept_terms": true,
  "b2b_confirmation": true,
  "source": "app",
  "platform": "ios",
  "language": "de"
}
```

`platform` is `ios|android`; `language` is `en|de|ar|tr`. Do not send
`restaurant_name`, `cf-turnstile-response`, `confirm_password` or verification
codes. The legacy website and old website-return clients that send restaurant
name/captcha keep their existing two-step flow. A native request is never
redirected to it. No registration email is automatically sent by native signup.

Email is trimmed and lowercased server-side. Phone is validated and normalized
with the existing phonenumbers E.164 helper; no country is guessed. Password
only needs to be non-empty; sign-up does not run Django password validators or
enforce a length limit. Whitespace is preserved and the password is hashed.
Both consent flags must be accepted.

HTTP 200, `Cache-Control: no-store` (illustrative IDs/timestamps/JWT placeholders):

```json
{
  "success": true,
  "message": "Login successful",
  "access": "<access JWT>",
  "refresh": "<refresh JWT>",
  "user": {
    "id": 42,
    "phone": "+493012345678",
    "email": "owner@example.com",
    "is_active": true,
    "created_at": "2026-10-27T12:00:00+00:00",
    "email_verified": false
  },
  "admin": {"id": 42, "phone": "+493012345678", "name": "owner", "email": "owner@example.com", "is_active": true},
  "restaurant": {"id": 43, "name": "", "phone": "+493012345678", "logo": ""},
  "subscription": {
    "state": "trial", "is_entitled": true,
    "trial_end": "2026-11-10T12:00:00+00:00",
    "providers": [], "purchasable_in_app": false
  }
}
```

`subscription` actually includes the full existing subscription serializer fields;
see `docs/BACKEND_SUBSCRIPTIONS.md` and the authoritative
`BusinessMenuSubscriptionSerializer` / `resolve_subscription_entitlement` code.
The client must retain that object, not the abbreviated example. Empty store
purchases do not invalidate the internal trial. The existing resolver returns
`purchasable_in_app=false` during an entitled trial (the supplied proposal showed
true); this deliberately preserves the shared subscription contract. The server creates the trial
once, for 14 days, atomically with its User, BusinessAdmin, owned Restaurant and
RestaurantSettings. IDs are independent; never assume restaurant ID = user ID.
`user.id` is the BusinessAdmin ID, as in existing login. JWT belongs to its linked
auth User. Native signup uses the same login response builder and token refresh
contract as existing login. Unverified email does not block initial access.

`POST /login/` also includes `user.email_verified`. Public menu and transactional
email display names fall back to `Restaurant` when the stored name is empty;
profile APIs retain the empty value so the app can show localized `Your restaurant`.

## Registration errors and limits

HTTP 400:

```json
{"success": false, "code": "email_taken", "message": "An account with this email already exists. Please sign in.", "errors": {"email": ["An account with this email already exists. Please sign in."]}}
```

Codes: `email_taken`, `email_invalid`, `phone_taken`, `phone_invalid`,
`password_required`, `terms_required`, `b2b_required`, `request_invalid` (invalid or
missing platform/language). Prefer `errors[field]`; an empty or missing password returns `errors.password`. Messages respect Accept-Language independently
of website language routing/cookies. Backend error HTML must never be displayed.

Attempts, including invalid submissions, count against database-backed fixed
windows: 5/hour/IP, 20/day/IP, 3/day/email local-part across domains. Identity keys
are HMAC fingerprints. These counters are shared across workers and serialized
with database row locks, independent of cache/Redis configuration.

HTTP 429, also with `Retry-After` header:

```json
{"success": false, "code": "rate_limited", "message": "Too many requests. Please try again later.", "retry_after": 3540}
```

HTTP 503 `signup_unavailable` is a safe response to internal registration
failures; no exception details are returned.

No automatic retry of signup: a lost response can mean the account was created.
Offer login with the supplied credentials. Duplicate attempts do not restart an
existing trial or create another restaurant. Signup does not send a web
`email_verification_required` response for the native payload above.

## Deferred email verification

Both endpoints require `Authorization: Bearer <access JWT>`. Account selection
comes exclusively from the authenticated User → BusinessAdmin relationship;
client-supplied IDs are ignored. No subscription or email-verification gate.

`POST /api/business-menu/admin/email/send-code/`, body `{}`:

```json
{"success": true, "retry_after": 60}
```

Code lifetime 10 minutes; resend cooldown 60 seconds; maximum 3 sends per
10-minute window per owner (including email changes and failed delivery attempts).
Resend replaces the previous code. Codes are generated with `secrets`, stored
only as Django password hashes, and never included in responses/logs. Console
and file email backends are refused to prevent code disclosure. A configured
mail backend is required; the existing global outbound-email safety limit also
applies.

`POST /api/business-menu/admin/email/verify/`, body `{"code":"000123"}`:

```json
{"success": true, "email_verified": true}
```

Code must be a six-digit ASCII string, preserving leading zeroes. Five incorrect
attempts exhaust the code; even the correct value is then rejected until a new
code is issued. Verification and attempts are serialized under the owner lock.

Errors: HTTP 400 `already_verified`, `code_invalid`, `code_expired`,
`code_too_many_attempts`; HTTP 429 `resend_cooldown` or `rate_limited` with
`retry_after` and Retry-After header; HTTP 503 `email_unavailable`. Authentication
fails with standard HTTP 401/403; an authenticated user without an active
BusinessAdmin gets HTTP 404 `account_not_found`.

## Profile/email changes

`GET /api/business-menu/update-profile/` returns
`{"success":true,"admin":{...,"email_verified":false}}`.

`PATCH /api/business-menu/update-profile/`, body `{"email":"new@example.com"}`.
On an actual normalized email change, verification resets, the previous code is
invalidated, the linked auth User is synchronized, and the server attempts one
send to the new address. Case/whitespace-only changes do not send again.

```json
{
  "success": true,
  "message": "Profile updated successfully",
  "email_verified": false,
  "admin": {"id":42,"email":"new@example.com","email_verified":false},
  "email_verification": {"success":true,"retry_after":60}
}
```

The admin object includes all existing fields, abbreviated above. An email send
failure does not undo a successfully saved profile: inspect the nested
`email_verification` result (`email_unavailable` or `rate_limited`) and offer an
explicit resend. The app must not automatically issue a second send. A later
GET/profile or login is authoritative for shared client state.

Existing accounts default to `email_verified=false`; no historical verification
is inferred or backfilled. Newly completed website verifications set it true.
No account purge, public-menu gate, ordering restriction or new email gate is
introduced. The website retains its current registration behavior and 12-day
trial; this change scopes the 14-day trial to native `source=app`.

## Stripe setup

`GET /api/business-menu/stripe-connect/{restaurant_id}/` is read-only status:

```json
{"success": true, "connected": false, "business_profile": null}
```

A valid trial receives this even without a Stripe account/configured key.
No Stripe account or onboarding link is created by a status read. For an existing
Stripe account, the status is fetched from Stripe. `business_profile` is null
until details are submitted, then contains `name`, `phone`, `email`, `address`,
`address2`, `city`, `postal_code`, `country`, `website` (missing fields become empty
strings). A suggestion is never saved automatically. After explicit user approval,
use existing `PATCH /api/business-menu/restaurant-profile/{restaurant_id}/` with
only fields accepted by `RestaurantProfileSerializer` (including email and website; `address2` is not supported and must not be sent). Foreign ownership is 403; unknown
restaurant 404; inactive owner 403; invalid entitlement 402 `subscription_required`.
Provider failures use the existing safe Stripe error responses.

**Compatibility change:** GET previously returned/created an onboarding URL.
App versions using that behavior must use the already-existing explicit
`POST /api/business-menu/stripe-connect/{restaurant_id}/onboarding-link/` with `{}`
for onboarding; it still returns `{"success":true,"url":"https://..."}`.
Existing browser routes, signed callbacks, POST onboarding and subscription
ownership checks are retained. Stripe-hosted branding requires Stripe Dashboard
changes and is not changed here.

## Release and verification

Migration: `business_menu.0040_native_signup_verification` (additive fields and
rate-limit table; no account deletion or existing trial changes). Take and verify
a fresh production database backup, apply this additive migration before starting
new application code, then deploy main and check deployed version and health.

This backend change does not implement or validate the mobile registration form,
secure token storage, cache isolation, keyboard/navigation, RTL or store billing
behavior on Android/iOS. Those remain the app developer's responsibility. Local
API tests exercise real Django requests and a disposable test database; SMTP and
Stripe provider calls use test delivery/mocks. No real customer account or real
payment is needed for deployment smoke tests.
