# Authentication

Email + password accounts. Login returns two JWTs:

| Token | Lifetime | Used for | Stored server-side? |
|---|---|---|---|
| **Access** | 15 minutes | `Authorization: Bearer <token>` on API calls | No (stateless) |
| **Refresh** | 7 days | `POST /v1/auth/refresh` to get a new pair | Yes (`refresh_tokens`), so it can be revoked |

Every token has a `typ` claim (`access` or `refresh`) that is checked on use, so one kind can
never stand in for the other. Tokens are HS256-signed with `SNIPVAULT_JWT_SECRET` (at least 32
characters); any other algorithm is refused, whatever the token's header says.

## Flow

```
POST /v1/auth/register  {email, password}          -> 201 user
POST /v1/auth/login     {email, password}          -> 200 {access_token, refresh_token, ...}
GET  /v1/users/me       Authorization: Bearer ...  -> 200 user
POST /v1/auth/refresh   {refresh_token}            -> 200 new pair (old refresh token revoked)
POST /v1/auth/logout    {refresh_token}            -> 204 (refresh token revoked)
```

## Refresh-token rotation and reuse detection

Each refresh **revokes the token used** and issues a new pair. A refresh token is therefore
good for exactly one use.

If a revoked refresh token is ever presented again, it has been copied: either an attacker
stole it and the real client already used it, or the other way round. The server can't tell
which party is which, so it **revokes every refresh token of that user**. Both parties are
logged out; only the one who knows the password can get back in. The event is logged as a
warning and counted in `snipvault_auth_events_total{event="refresh_reuse_detected"}`.

Revocation is a single conditional `UPDATE ... WHERE revoked_at IS NULL RETURNING user_id`, so
two simultaneous refreshes with the same token can't both succeed: one wins, the other is
treated as reuse.

**Logout** revokes the refresh token. The access token is not revoked (it's stateless) and
stays valid for at most 15 minutes. That's the trade-off for not hitting the database to
check every request's token.

## Passwords

- **argon2id** (`argon2-cffi`), at RFC 9106's recommended cost (64 MiB, 3 iterations, 4
  lanes). Hashing runs in a worker thread so it doesn't block the event loop.
- **12 to 128 characters**, with no composition rules ("must contain a symbol"), following
  NIST SP 800-63B: length is what makes passwords strong. The upper bound stops multi-megabyte
  "passwords" from being used to burn server CPU.
- **Automatic upgrade**: if the cost parameters are raised, each user's hash is re-computed
  with the new cost the next time they log in.
- Passwords are `SecretStr` in request models: they appear as `**********` in reprs and
  tracebacks, and validation errors never echo them.

## Not revealing which emails have accounts

- Wrong password and unknown email return the **same** `401` with the same message.
- They also take the **same time**: for an unknown email, the server verifies the password
  against a throwaway hash built at startup, so both paths do one argon2 verification.
  Measured locally: about 0.06 s either way.
- Failed logins are logged without the email address.

Registration does return `409` for an email that's taken, which reveals that an account
exists. Avoiding that would need email verification (send a link instead of answering
directly), which is out of scope.

## Rate limits

All four auth endpoints are rate-limited per client IP; login is the strictest at 5 per
minute. See [rate-limiting.md](rate-limiting.md).

## In code

- `app/core/security.py`: `PasswordHasher` and `Tokens` (built once per app in `create_app`).
- `app/services/auth.py`: registration, login, rotation, logout.
- `app/api/deps.py`: `get_current_user`, the **only** place that reads the caller's identity.
  It also adds `user_id` to the logging context, so every log line of an authenticated request
  carries it.
