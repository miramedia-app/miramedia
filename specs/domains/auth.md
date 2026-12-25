# Auth

| | |
|---|---|
| Status | Shipped. OpenID Connect, open registration, and emailed password resets are off by default. Each route names the token scope that it needs. |
| Code | `miramedia/auth/`, `web/src/app/(login)/`, `web/src/components/auth/`, `web/src/components/account/`, `web/src/app/(dashboard)/dashboard/system/users/`, `web/src/lib/auth.ts`, `web/src/lib/auth-generation.ts` |
| API prefix | `/api/v1/auth`, `/api/v1/users` |
| Baseline | Version 1.2.0 |

## Purpose

This domain identifies each caller and decides which routes the caller can use. It owns user accounts, passwords, sessions, OpenID Connect login, and personal API tokens. The code is owned by MiraMedia and uses no auth framework. The cookie name, token audiences, error codes, and response shapes still match the framework that the code replaced, so old sessions and clients continue to work.

## Scope and ownership

This domain owns:

- All modules in `miramedia/auth/`.
- The tables `user`, `oauth_account`, `user_api_tokens`, `revoked_session`, and `auth_startup_migration`.
- The config sections `[auth]` and `[auth.openid_connect]`.
- The access dependencies that every other router imports.
- The login pages, the account settings page, and the user administration page.

This domain does not own:

- The rate limiter and the threat model. See [security](../security.md).
- The merge, storage, and reload of runtime settings. See [configuration](../configuration.md).
- SMTP delivery and the `[notifications.smtp_config]` section. See [notifications and events](notifications-and-events.md).
- The API key of the Sonarr and Radarr compatible routes. See [subtitles](subtitles.md).
- The request and approval flow for media. See [requests](requests.md).
- The rules of each other route group. See [API](../api.md).
- Startup order. See [architecture](../architecture.md).

## Concepts

| Term | Meaning |
|---|---|
| User | One row in the `user` table. It has an email, a password hash, and three flags. |
| Superuser | A user with `is_superuser` set. The UI calls this role "Admin" or "Administrator". |
| Regular user | An active, verified user without `is_superuser`. The UI calls this role "User". |
| Active | `is_active` is set. An inactive user cannot sign in and cannot use an API token. |
| Verified | `is_verified` is set. It means that an administrator approved the account, or that the identity provider confirmed the email of a new account. |
| Session token | A signed JWT that identifies a user. The browser sends it in the cookie. A client can send it as a bearer token. |
| Interactive session | A request that a session token authenticates. API tokens do not count. |
| API token | A random secret with the prefix `mm_` that acts as its owner within its scopes. |
| Scope | One permission of an API token. |
| First administrator | The superuser that the setup page or a provider login creates while the `user` table is empty. |
| Provider account | One row in `oauth_account`. It links an OpenID Connect subject to a user. |
| Provider key | The text `oidc:` and the SHA-256 hex digest of the exact issuer. It is the stored provider name. |
| Runtime generation | An immutable snapshot of the OpenID Connect client, frontend URL, cookie policy, and session lifetime. Settings changes replace it as a unit. |
| Authorize snapshot | An encrypted cookie that carries the runtime generation and the login secrets from the authorize step to the callback. |

## Data model

The migrations are in `alembic/versions/`. The base tables come from `alembic/versions/3ae9e0afdc49_initial_schema.py`. See [data model](../data-model.md) for all relations.

### `user`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | User ID. | Primary key. The app generates it. |
| `email` | varchar(320) | Login name. | Not null. Unique index `ix_user_email`, and unique index `uq_user_email_lower` on the lower case. Lookups compare lower case. |
| `hashed_password` | varchar(1024) | Argon2id hash, or an old bcrypt hash. | Not null. OpenID Connect users get the hash of a random password. |
| `is_active` | boolean | Access is allowed. | Not null. Default true. |
| `is_superuser` | boolean | The user is an administrator. | Not null. Default false. |
| `is_verified` | boolean | The account is approved. | Not null. Default false. |
| `last_login_at` | timestamptz | Time of the last successful login. | Nullable. |
| `credentials_changed_at` | timestamptz | Time of the last password change or reset. | Nullable. |

The three flags are independent. No state machine limits their changes.

| State | Meaning | Allowed next states | Who changes it |
|---|---|---|---|
| Active and unverified | The user can sign in, read and edit the own profile, and sign out. | Verified, inactive | A superuser, or a verify token. |
| Active and verified | The user has the access of the role. | Unverified, inactive | A superuser. The user also becomes unverified after a change of the own email. |
| Inactive | Login and API tokens do not work. | Active | A superuser, one by one or in bulk. |
| Superuser flag on or off | The role of the user. | The opposite value | A superuser, an OpenID Connect group sync, or the one-time `admin_emails` promotion. |

### `user_second_factor`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `user_id` | UUID | Owner. | Primary key. References `user.id` with `ON DELETE CASCADE`. |
| `secret` | varchar(64) | Shared secret of the authenticator app, in Base32. | Not null. |
| `created_at` | timestamptz | Time of the last start of the setup. | Not null. |
| `confirmed_at` | timestamptz | Time of the first correct code. | Nullable. Null means that the factor is off. |
| `last_step` | bigint | Time step of the last accepted code. | Nullable. |
| `recovery_codes` | JSON | SHA-256 hashes of the unused recovery codes. | Not null. |

### `user_session`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Session ID for the list. | Primary key. |
| `user_id` | UUID | Owner. | Not null. References `user.id` with `ON DELETE CASCADE`. Indexed. |
| `token_hash` | varchar(64) | SHA-256 hex digest of the session token. | Not null. Unique. |
| `user_agent` | varchar(300) | `User-Agent` header of the login. | Nullable. |
| `created_at`, `last_used_at`, `expires_at` | timestamptz | Login time, last use with a precision of five minutes, and end of validity. | Not null. `expires_at` is indexed. |

### `oauth_account`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Row ID. | Primary key. |
| `user_id` | UUID | Owner. | Not null. References `user.id` with `ON DELETE CASCADE`. Indexed. |
| `oauth_name` | varchar(100) | Provider key. An old row can hold the display name of the provider. | Not null. Indexed. |
| `account_id` | varchar(320) | The `sub` claim of the ID token. | Not null. Indexed. |
| `account_email` | varchar(320) | Email from the provider at the last login. | Not null. |

The app does not store the access token or the refresh token of the provider. The migration `alembic/versions/9e3d71c4ab52_account_security.py` deletes the tokens of earlier versions. It stops before a change when two accounts have the same email in different case, and it names them.

The unique index `uq_oauth_account_oauth_name_account_id` covers `oauth_name` and `account_id`. The migration `alembic/versions/f3a4b5c6d7e8_normalize_oauth_provider_names.py` creates it. That migration stops when one pair belongs to more than one user.

### `user_api_tokens`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Token ID. | Primary key. |
| `user_id` | UUID | Owner. | Not null. References `user.id` with `ON DELETE CASCADE`. Indexed. |
| `name` | varchar(120) | Name that the user selected. | Not null. Names can repeat. |
| `token_hash` | varchar(64) | SHA-256 hex digest of the token. | Not null. Unique index. |
| `preview` | varchar(16) | Last four characters of the token. | Not null. |
| `scopes` | JSONB | List of scope names. | Not null. Default is an empty list. |
| `created_at` | timestamptz | Creation time. | Not null. |
| `last_used_at` | timestamptz | Last use, with a precision of 60 seconds. | Nullable. |
| `expires_at` | timestamptz | End of validity. | Nullable. Null means no expiry. |

The migration `alembic/versions/o3p4q5r6s7t8_add_api_token_scopes.py` gave each older token an empty scope list. Users must create those tokens again.

### `auth_startup_migration`

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `name` | varchar(128) | Name of a one-time auth migration. | Primary key. |
| `completed_at` | timestamptz | Completion time. | Not null. |

The only name in use is `admin_emails_superuser_promotion`.

## Behavior

### Password hashing

`miramedia/auth/passwords.py` hashes and checks passwords.

1. A new hash uses argon2id with the defaults of argon2-cffi.
2. A check accepts argon2 and bcrypt hashes. An unknown format never verifies.
3. A bcrypt check uses only the first 72 bytes of the password.
4. After a correct login with a bcrypt hash or old argon2 parameters, `UserManager.authenticate` stores a new argon2id hash.
5. Hash work runs in a worker thread. Each event loop runs at most two hash jobs at a time.
6. The hash job runs in an owned task. When the caller is cancelled, the job keeps its slot until the thread returns.

| ID | Requirement |
|---|---|
| REQ-AUTH-001 | The service must store new passwords as argon2id hashes with memory cost 65536, time cost 3, and parallelism 4. |
| REQ-AUTH-002 | The service must verify `$2a$`, `$2b$`, `$2x$`, and `$2y$` bcrypt hashes, and it must reject every unknown hash format. |
| REQ-AUTH-003 | A successful password check at login must replace a bcrypt hash, or an argon2 hash with old parameters, with a new argon2id hash. |
| REQ-AUTH-004 | Password hash and verify work must run outside the event loop, with at most two jobs at a time per event loop. |
| REQ-AUTH-005 | Cancellation of a caller must not release its hash slot before the worker thread returns. |
| REQ-AUTH-006 | A login with an unknown email must do one password hash before it fails. |
| REQ-AUTH-007 | A new password must have at least 8 characters. |
| REQ-AUTH-008 | A new password must not equal the email of the account. The comparison ignores case. When one update changes the email and the password, the service must compare the password with the new email. |

### Password login and session tokens

The browser uses `/api/v1/auth/cookie/login`. API clients can use `/api/v1/auth/jwt/login`. Both routes take the form fields `username`, `password`, and `code`. The email goes in `username`. `code` is necessary only for a user with a second factor.

1. The rate limit runs first.
2. The route answers 403 when password login is disabled.
3. The service finds the user by email and checks the password.
4. A missing user, a wrong password, and an inactive user all give 400 with `LOGIN_BAD_CREDENTIALS`.
5. When the user has a second factor, the service checks the form field `code`. See [Second factor](#second-factor).
6. The service signs a JWT with HS256 and `[auth] token_secret`.
7. It adds the session to `user_session`. See [Active sessions](#active-sessions).
8. The cookie route sets the session cookie and returns 204. The JWT route returns 200 with `access_token` and `token_type`.
9. The service writes `last_login_at`. It logs a failure of this write, or of the write in step 7, and continues.

An unverified user can log in. The verified check happens on the other routes.

The session token has the claims `sub` (user ID), `aud` (`fastapi-users:auth`), `iat`, `jti`, and `exp`. There is no refresh token and no session extension. After the token expires, the user logs in again.

| Cookie | Attributes | Lifetime |
|---|---|---|
| `fastapiusersauth` | `HttpOnly`, `SameSite=Lax`, `Path=/`, no `Domain`, `Secure` by policy | `[auth] session_lifetime` |

`Secure` follows `[auth] cookie_secure` when that key is set. When it is not set, `Secure` is on only if `[misc] frontend_url` starts with `https://`.

| ID | Requirement |
|---|---|
| REQ-AUTH-010 | Session tokens must use HS256, the audience `fastapi-users:auth`, and a lifetime of `[auth] session_lifetime` seconds. |
| REQ-AUTH-011 | The session cookie must be `HttpOnly` with `SameSite=Lax` and `Path=/`. |
| REQ-AUTH-012 | The login response must be the same for an unknown email, a wrong password, and an inactive user. |
| REQ-AUTH-013 | A change of `[auth] session_lifetime` through the settings API must apply to new logins without a restart. A change in the file or the environment needs a restart. A provider login that started before the change keeps the old value. |
| REQ-AUTH-014 | A login must record `last_login_at`, and a failure of that write must not fail the login. |
| REQ-AUTH-015 | Email lookup must ignore case. |

### Second factor

A user can turn on time-based codes (RFC 6238) for the own password login. `miramedia/auth/second_factor.py` has the rules, and `miramedia/auth/login_security.py` has the routes. A code has six digits, uses HMAC-SHA1, and changes each 30 seconds.

1. The user enters the current password. The service makes a secret of 160 bits and returns it with an `otpauth` address. The page shows the address as a QR code, which the browser draws.
2. The user enters the first code. The service turns the factor on and returns eight recovery codes one time. Before this step, the login does not ask for a code.
3. At each later login, the service accepts the code of the current step, of the step before, or of the step after. It also accepts a recovery code. It ignores case, spaces, and hyphens.
4. New recovery codes, and the end of the factor, need the current password and a code. An administrator can remove the factor of a user.

An OpenID Connect login does not ask for a code, because the provider has its own second factor. API tokens and calendar links do not need a code. A password change or reset keeps the factor. The database holds the secret as it is, because the server must calculate the codes.

| ID | Requirement |
|---|---|
| REQ-AUTH-223 | Both password login routes must refuse a user with a second factor and no valid code. The answer must be 400 with `LOGIN_SECOND_FACTOR_REQUIRED` when `code` is empty, and 400 with `LOGIN_SECOND_FACTOR_INVALID` when it is wrong. The service must give these answers only after a correct password. |
| REQ-AUTH-224 | A code of the app and a recovery code must each work one time, also when two logins run in parallel. |
| REQ-AUTH-225 | The service must permit at most 10 checks of a code, or of the password for a change of the factor, in 600 seconds for each user. A check over the limit must return 429. |
| REQ-AUTH-226 | The start of the setup must need the current password. The end of the factor and new recovery codes must need the current password and a code. |
| REQ-AUTH-227 | The service must store recovery codes only as SHA-256 hashes, and must return the secret and the recovery codes only in the answer that creates them. |
| REQ-AUTH-228 | Only a superuser must be able to read or remove the factor of another user. |
| REQ-AUTH-229 | API tokens must not reach the routes of the second factor and of the sessions. |

### Active sessions

`user_session` has one row for each session. The login adds the row with the `User-Agent` header, up to 300 characters. The service does not store an address. A session check that does not use the cache writes `last_used_at` when the old value is more than five minutes old. It also adds a missing row, so a session from an earlier version shows after its next use, without a device name.

The list shows only sessions that can still be used. To end a session, the service writes its token hash to `revoked_session`, deletes the row, and clears the cache of the user. A logout does the same. A password change or reset deletes all rows of the user. The end of a session also deletes the rows of sessions that expired.

| ID | Requirement |
|---|---|
| REQ-AUTH-230 | A user must see and end only the own sessions. The ID of another session must return 404. |
| REQ-AUTH-231 | A session that the user ended must fail at its next request in each process that the event bridge connects. |
| REQ-AUTH-232 | `POST /api/v1/users/me/sessions/end-others` must end each listed session of the user, except the session of the request. |
| REQ-AUTH-233 | The list must mark the session of the request, and must not contain a token or its hash. |

### Session validation and the user cache

`CachedJWTStrategy` in `miramedia/auth/users.py` validates session tokens. It keeps a cache of users in memory.

1. The cache key is the SHA-256 digest of the full token.
2. A cache hit skips the token check and the database read. The strategy still checks the stored expiry and the credential change time.
3. A cache miss verifies the signature, the audience, and the expiry. Then it reads the user from the database.
4. The cache stores a detached copy of the user. It does not store a failed lookup.
5. An update, a password reset, or a delete calls `invalidate_auth_cache` for that user. The verify route and the end of a session do this too.
6. `invalidate_auth_cache` also sends the internal event `auth.cache` through the event bridge, and each other process then clears its entries of the user. A process clears its complete cache when its bridge connects, because it can have missed events.

The default cache time is 30 seconds and the default size is 2048 entries. A value of 0 for the time disables the cache.

The delete flow clears the cache only after the database commit. When the delete fails, the cached session stays usable.

| ID | Requirement |
|---|---|
| REQ-AUTH-020 | A cached session must fail when the `exp` time of its token has passed. |
| REQ-AUTH-021 | A role, active, verified, email, or password change through `UserManager.update`, `UserManager.verify`, or `UserManager.reset_password` must call `invalidate_auth_cache` for the user. |
| REQ-AUTH-022 | A user delete must call `invalidate_auth_cache` for the user after the commit. |
| REQ-AUTH-023 | A bulk active change must call `invalidate_auth_cache` for every changed user. |
| REQ-AUTH-024 | A cached entry must expire after at most `MIRAMEDIA_AUTH_CACHE_TTL_SECONDS`, also when the event bridge is off. |
| REQ-AUTH-025 | A session token must fail when the user lookup finds no user or an inactive user. |
| REQ-AUTH-222 | `invalidate_auth_cache` must also clear the entries of the user in the other processes that the event bridge connects. The event must not reach a browser. |

### Logout

The logout routes require a valid session and accept unverified users. The cookie route clears the cookie with the same attributes. The JWT route returns 204. Each route also writes the hash of the token to `revoked_session`, so a copy of the token stops working. The row goes away after the token expires. Logout works when password login is disabled.

| ID | Requirement |
|---|---|
| REQ-AUTH-030 | Cookie logout with a valid session must return 204 and set the session cookie to an empty value with `Max-Age=0`. Without a valid session, the route returns 401 and does not clear the cookie. |
| REQ-AUTH-031 | Logout must work for unverified users and while password login is disabled. |
| REQ-AUTH-032 | Logout must end the session on the server. The session check must refuse a token whose SHA-256 hash is in `revoked_session`. The other sessions of the user must continue. |

### Session revocation on a password change

A password change by the user, a password change by an administrator, and a password reset follow the same steps in `UserManager`.

1. The service writes the new password hash and the current time in `credentials_changed_at` with one statement.
2. It copies the token hashes of `user_session` to `revoked_session`, because the comparison of the times below does not refuse a session from the same second. Then it deletes every API token, calendar link, and row of `user_session` of the user.
3. It calls `invalidate_auth_cache` for the user.

The session check then compares the `iat` claim of a session token with `credentials_changed_at` in the user record. It refuses a token that was issued before the second of the change. It also refuses a token without `iat`.

| ID | Requirement |
|---|---|
| REQ-AUTH-040 | A password change or reset must store the new password hash and `credentials_changed_at` in one statement. The session check must refuse a session token when its `iat` is before the second of `credentials_changed_at` in the user record that it reads. |
| REQ-AUTH-041 | A password change or reset must delete all API tokens and calendar links of the user. An update with `password` set to null must not revoke sessions, API tokens, or calendar links. |
| REQ-AUTH-042 | When the user record has a value in `credentials_changed_at`, the session check must refuse a session token without `iat`. |

### First administrator and `admin_emails`

A new install has no account and no default login. Startup creates no account. The first administrator comes from one of two paths:

- **Setup page.** A visitor opens `/login/setup` and enters an email and a password. `POST /api/v1/auth/setup` creates the administrator. The visitor then logs in.
- **Provider login.** A member of `[auth.openid_connect] admin_groups` logs in through the provider. That person becomes the administrator.

`UserManager.create_first_admin` does the setup in this order:

1. If an account exists, it stops, and the route answers 409.
2. It checks the password rules.
3. It releases the database session and hashes the password.
4. `UserDatabase.create_first` takes a PostgreSQL advisory transaction lock and reads the table again. It creates the user only when the table is still empty.

The provider login uses the same steps 3 and 4. When another request created the first account in the meantime, it continues as a normal provider login.

Each person who can open a new install can do the setup, and the setup opens again after the last account is deleted. The public guide `web/content/docs/configuration/authentication.mdx` tells the operator to do the setup directly after the first start. When `disable_password_login` is on, the setup route answers 403, also while the provider does not load. The operator then uses `admin_groups`, or `MIRAMEDIA_FORCE_PASSWORD_LOGIN` for the setup.

At startup, `migrate_admin_emails_to_superuser_flag` handles the deprecated `[auth] admin_emails` key. An exception is logged and does not stop startup.

1. It takes a PostgreSQL advisory transaction lock.
2. If the marker `admin_emails_superuser_promotion` exists, it only logs a warning when the list is not empty.
3. If the list is empty, it does nothing.
4. Otherwise it sets `is_superuser` on verified users whose email is in the list. The comparison ignores case.
5. It writes the marker, also when no user matched.

| ID | Requirement |
|---|---|
| REQ-AUTH-050 | While the `user` table is empty and password accounts are enabled (REQ-AUTH-203), `POST /api/v1/auth/setup` must create one active, verified superuser from an email and a password. It must return 201 with the user, and it must not start a session. |
| REQ-AUTH-052 | Startup must not create an account. |
| REQ-AUTH-053 | The startup promotion from `admin_emails` must write its marker at the first start with a nonempty list, also when no user matches. It must not run again after the marker exists, and a demotion after that time must survive a restart. |
| REQ-AUTH-054 | When an account exists, `POST /api/v1/auth/setup` must return 409 with `SETUP_ALREADY_COMPLETE` and must not change an account. |
| REQ-AUTH-055 | Parallel setup requests and provider logins must create at most one first administrator. `UserDatabase.create_first` holds the transaction lock 4871260045 until the commit. Not verified on PostgreSQL: `tests/integration/test_admin_setup.py` covers this rule, and it has no recorded run. |
| REQ-AUTH-213 | A sign-up must not create an account while no account exists, also when it runs in parallel with the deletion of the last account. The sign-up and the deletion hold the lock of the setup. |
| REQ-AUTH-056 | `POST /api/v1/auth/setup` must return 403 when password accounts are disabled (REQ-AUTH-203). |
| REQ-AUTH-057 | The setup must apply REQ-AUTH-007 and REQ-AUTH-008 to the password and must answer 400 with `SETUP_INVALID_PASSWORD` when a rule fails. It must ignore all body fields other than `email` and `password`. |
| REQ-AUTH-058 | `GET /api/v1/auth/setup` must return only `setup_required`. The value must be true only when no account exists and a person can do the setup now. That is the case when password accounts are enabled or a provider is active. |
| REQ-AUTH-059 | The startup promotion must change only verified users, and its log messages must contain counts and no email address. |

### Sign-up

`/api/v1/auth/register` creates a user from an email and a password. The route answers 403 when password accounts are disabled, when `[auth] allow_registration` is false, or while no account exists. The service ignores `is_active`, `is_superuser`, and `is_verified` in the body. The new user is active and unverified.

An OpenID Connect login with a new identity also creates an account. `allow_registration` does not control that path. While no account exists, REQ-AUTH-131 applies.

After either kind of self sign-up, the service asks the administrators to approve an unverified user. See the next section.

| ID | Requirement |
|---|---|
| REQ-AUTH-060 | Registration must return 403 unless `[auth] allow_registration` is true and password accounts are enabled (REQ-AUTH-203). |
| REQ-AUTH-061 | Registration must ignore the privileged fields of the request body and create an active, unverified regular user. `[auth] admin_emails` must give no role and no verified state to a new account. |
| REQ-AUTH-062 | Registration with an existing email must not change the existing account. |
| REQ-AUTH-063 | While no account exists, registration must return 403. The detail is `SETUP_REQUIRED` when registration is on and password accounts are enabled. |

### Approval and verification

A user becomes verified in one of these ways:

- A superuser turns on **Verified** in the user editor.
- A superuser creates or invites the user. Both flows set `is_verified` by default.
- The identity provider sends `email_verified` with the value true for a new account.
- A client sends a valid verify token to `/api/v1/auth/verify`.

MiraMedia never sends a verify token to anybody. `UserManager.request_verify` creates a token and then drops it. The route `/api/v1/auth/verify` stays for compatibility.

The approval email goes to every active superuser. The service sends it after an unverified self sign-up and after a call to `/api/v1/auth/request-verify-token`. It needs an SMTP host. The service records the rounds of the last hour and skips a pending user that has a record. A failure for one address does not stop the other addresses.

An email change clears `is_verified`. A superuser can set the flag in the same update.

| ID | Requirement |
|---|---|
| REQ-AUTH-070 | The approval email must go to active superusers only, and it must not contain a verify token. |
| REQ-AUTH-071 | The service must not start an approval round for a pending user that has a record of a round in the last 3600 seconds. |
| REQ-AUTH-072 | `/api/v1/auth/request-verify-token` must return 202 for an unknown, inactive, or already verified user. |
| REQ-AUTH-073 | A user who changes the own email must become unverified. Exception: a superuser who sends `is_verified` as true in the same `PATCH /api/v1/users/{id}` request stays verified. |
| REQ-AUTH-074 | A verify token must work only for one hour and only while its email is the current email of the user. |

### Forgot and reset password

1. The user sends an email address to `/api/v1/auth/forgot-password`.
2. The service answers 202 with the same body for each email. The answer does not wait for the next steps.
3. For an active user, the service then signs a reset token with a lifetime of 3600 seconds. The token holds a hash of the current password hash, so a new password makes it invalid.
4. If `[auth] email_password_resets` is false, the service logs a warning and sends nothing.
5. Otherwise it sends an email with a link to the reset page. It logs a delivery failure with the user ID.
6. The user sends the token and a new password to `/api/v1/auth/reset-password`.
7. The service checks the token, the password rules, and the active flag. Then it stores the password only when the old password hash is still in the database, and it revokes all credentials.

Both routes answer 403 when password login is disabled.

| ID | Requirement |
|---|---|
| REQ-AUTH-080 | `/api/v1/auth/forgot-password` must return 202 with the same body for an active, an inactive, and an unknown user, also when the email delivery fails. Exception: when password login is disabled, it returns 403 for every email. |
| REQ-AUTH-081 | A reset token must expire after 3600 seconds and must set a password at most one time, also when two requests use it at the same time. |
| REQ-AUTH-082 | The service must send no reset email while `[auth] email_password_resets` is false. |
| REQ-AUTH-083 | A bad token, an unknown user, and an inactive user must all give 400 with `RESET_PASSWORD_BAD_TOKEN`. |
| REQ-AUTH-084 | The auth code must not write a reset or verify token in its log messages. The log filter removes the query string of the reset link from the access log. See REQ-SYS-116 in [system](system.md). |
| REQ-AUTH-085 | `/api/v1/auth/forgot-password` must send its answer before the password hash work and the email. The service must release its database session before that work. |
| REQ-AUTH-086 | The reset email must escape the email address and the link in HTML. The link must be correct for a `[misc] frontend_url` with a path, with or without a slash at the end. |
| REQ-AUTH-087 | The reset email flow must identify the user in its log messages by the user ID, not by the email address. |

### Administration of users

Superusers manage accounts from the dashboard. The `[auth] admin_emails` key no longer controls the role after the one-time promotion.

- **Create.** `/api/v1/users/create` takes an email, a password, and the three flags. `is_active` and `is_verified` default to true.
- **Invite.** `/api/v1/users/invite` creates an active, verified user with a random password. Then it runs the forgot-password flow. The response field `invite_email_sent` is true only when the SMTP send succeeded. The user stays in the database when the email is off or fails.
- **Edit.** `PATCH /api/v1/users/{id}` can change the email, the password, the flags, and the library limit.
- **Delete.** `DELETE /api/v1/users/{id}` removes the user. Foreign keys remove or clear the related rows. See "Known gaps" for users with a provider account.
- **Send a reset.** `/api/v1/users/{user_id}/password-reset` runs the forgot-password flow and waits for the result. It returns 204 when the email was sent, and 503 when it was not sent.
- **Bulk active change.** `/api/v1/users/bulk` sets `is_active` on many users. It skips the user who sends the request.

A superuser can delete, deactivate, or demote the own account through the single-user routes while another active superuser exists. The UI hides the row actions for the own account.

| ID | Requirement |
|---|---|
| REQ-AUTH-090 | Admin creation must apply the `is_active`, `is_verified`, and `is_superuser` values of the request. |
| REQ-AUTH-091 | An invitation must report `invite_email_sent` as false when emailed resets are off or the send fails, and it must keep the new user. |
| REQ-AUTH-092 | A bulk update must skip the acting superuser and return the number of matched user rows. The count includes a user who already had the value. |
| REQ-AUTH-093 | A bulk update without `is_active` must change nothing and return `updated` as 0. |
| REQ-AUTH-094 | Administrator updates must accept a password change and revoke the credentials of the target. |
| REQ-AUTH-095 | `/api/v1/users/{user_id}/password-reset` must return 503 when the reset email was not sent, also when emailed resets are off. |

### Library limit of a user

The library is shared: by default, each user sees and plays each title. A superuser can limit a user to some movie libraries and some show libraries (`movie_libraries` and `show_libraries` of `PATCH /api/v1/users/{id}`). `null` means each library, and an empty list means none.

`miramedia/library_access.py` puts the limit on the database session of the request. SQLAlchemy then adds it to each ORM read of a movie, a show, a season, an episode, a file, a download, and an item of a watchlist. The limit thus covers the lists, the counts, the access by ID, streams, HLS, subtitles, downloads of files, Continue Watching, Watch Next, Upcoming, and the calendar feed.

| ID | Requirement |
|---|---|
| REQ-AUTH-214 | An account must have no limit until a superuser sets one. A superuser must have no limit. |
| REQ-AUTH-215 | For a title outside the limit, a route must give the same answer as for a title that does not exist. A list or a count must leave the title out. |
| REQ-AUTH-216 | A download without a file record of a visible title must stay hidden from a user with a limit. |
| REQ-AUTH-217 | SQL text is outside the automatic rule. A query in SQL text that starts from the library must use `limited_show_libraries`, or must get the IDs from an ORM read. |
| REQ-AUTH-218 | A cached answer for all users must not contain a limited result, and a limited user must not get the cached answer. |
| REQ-AUTH-219 | A user with a limit must not add a title directly, because a new title goes into the default library. With requests on, the user can send a request. |
| REQ-AUTH-220 | `PATCH /api/v1/users/me` must not change the limit. |
| REQ-AUTH-221 | The limit must work in the next request, also with an open session. In another process it can take up to the lifetime of the session cache. |

A title keeps the name of its library after a rename in the settings. Then the limit must have the old name too, and the page shows both. A playlist or segment that a browser already has stays there.

The rule does not cover these parts:

- Poster images. Their address contains the random ID of the title and needs no login.
- The Sonarr and Radarr compatible routes, because they use an API key and not a user.
- Messages in the inbox, and the title in an own request.

### Account settings by the user

`PATCH /api/v1/users/me` changes the own email or password. The service drops the privileged fields. It loads the stored row and does not write through the cached copy. An unverified user can use this route.

| ID | Requirement |
|---|---|
| REQ-AUTH-100 | `PATCH /api/v1/users/me` must not change `is_active`, `is_superuser`, or `is_verified` to a value that the caller sends. |
| REQ-AUTH-103 | A delete, deactivation, demotion, or bulk deactivation that would leave no active superuser must return 409 with `LAST_SUPERUSER` and change nothing. The group sync must keep the last superuser and log a warning. |
| REQ-AUTH-104 | `PATCH /api/v1/users/me` must refuse a new email or password without the correct `current_password`. It must return 400 with `UPDATE_USER_INVALID_CURRENT_PASSWORD`. |
| REQ-AUTH-101 | An update must not give a user the email of another user. A change of the letter case of the own email must pass and keep the verified flag. An update with an invalid password must return 400 with `UPDATE_USER_INVALID_PASSWORD`. |
| REQ-AUTH-210 | A superuser must be able to delete a user who has a provider account. The delete must also remove the provider accounts. The rule is in the model and has a unit test. No test ran it on PostgreSQL. |

### OpenID Connect provider activation

One generic provider is supported. `miramedia/auth/oidc_client.py` uses `httpx2` for requests and `joserfc` for ID tokens. Authlib is not in `pyproject.toml` or in the lock file.

1. At startup and at each settings change, the service builds a new runtime generation.
2. It fetches the discovery document in a worker thread with a timeout of 10 seconds.
3. The document must have `issuer`, `authorization_endpoint`, `token_endpoint`, and `jwks_uri`.
4. The provider must support `client_secret_basic` or `client_secret_post`. The first supported entry in the document wins.
5. The issuer must use `https`, or `http` with a loopback host. It must have no credentials, query, or fragment.
6. The service swaps the new generation in as one step.

The service checks the provider only while `enabled` is true. A changed provider that does not load makes the settings request fail with 400, and the old settings stay active. An unchanged provider that does not load does not stop a save of other settings. At startup, a provider that does not load is not active, and the process starts without it. The settings reconcile step tries it again each 30 seconds. See [configuration](../configuration.md) for the revision and rollback rules.

| ID | Requirement |
|---|---|
| REQ-AUTH-110 | A settings change that enables or changes a provider must return 400 when that provider does not load, and it must not change the stored or the active settings. |
| REQ-AUTH-111 | Provider settings must apply without a restart, and one authorize request must use the runtime generation that was active when the request started. |
| REQ-AUTH-204 | The API and the scheduler must start when an enabled provider does not load. They must log one error line without a secret for each stored revision, apply all other stored settings, and show no provider button. |
| REQ-AUTH-205 | A process must try a stored provider that did not load again every 30 seconds in its own task. When the provider loads, the process must activate it without a restart. |
| REQ-AUTH-206 | An administrator must be able to turn off, correct, or reset a provider that does not load, and to save other settings while it does not load. |
| REQ-AUTH-207 | The read of the discovery document must stop after 10 seconds in total. |
| REQ-AUTH-208 | When the discovery URL uses `https`, the service must refuse a provider whose authorization, token, user information, or key endpoint does not use `https`. The connection test must apply the same rule. |
| REQ-AUTH-112 | The service must reject an issuer that is not `https`, except `http` on a loopback host. |

### OpenID Connect login

```mermaid
sequenceDiagram
    participant B as Browser
    participant M as MiraMedia
    participant P as Provider
    B->>M: GET authorize
    M-->>B: authorization_url, CSRF cookie, snapshot cookie
    B->>P: Open authorization_url
    P-->>B: Redirect with code and state
    B->>M: GET callback
    M->>P: Exchange code with PKCE verifier
    M->>P: Read keys and userinfo
    M-->>B: Session cookie and redirect
```

The authorize step returns `authorization_url` as JSON. It does not redirect. It creates a CSRF token, a PKCE pair with S256, and a nonce. It sets two cookies:

| Cookie | Content | Attributes |
|---|---|---|
| `fastapiusersoauthcsrf` | The CSRF token. The signed `state` value holds the same token. | `HttpOnly`, `SameSite=Lax`, `Path=/`, 3600 seconds, `Secure` by policy |
| `miramediaoauthsnapshot` | The authorize snapshot: client ID and secret, endpoints, issuer, provider key, frontend URL, cookie policy, session lifetime, PKCE verifier, and nonce. | Same attributes. Encrypted with Fernet. The key comes from `token_secret` through HKDF-SHA256. |

The callback does these steps:

1. It checks the `state` signature and expiry.
2. It decrypts the snapshot and fetches the discovery document again. The issuer must equal the issuer in the snapshot.
3. It compares the CSRF cookie with the token in `state`.
4. It exchanges the code for tokens and sends the PKCE verifier.
5. It validates the ID token.
6. It reads userinfo when the provider has that endpoint. The `sub` value must match the ID token.
7. It requires an email claim.
8. It renames an old `oauth_account` row that uses the display name to the provider key, when the match is provable.
9. It finds, creates, or rejects the user.
10. It rejects an inactive user with `LOGIN_BAD_CREDENTIALS`.
11. It applies the group rules of the active settings.
12. It sets the session cookie and redirects to the dashboard address.

ID token checks:

| Check | Rule |
|---|---|
| Signature | Asymmetric algorithms only: RS256, RS384, RS512, PS256, PS384, PS512, ES256, ES384, ES512, EdDSA. The provider metadata can narrow the list. |
| `iss` | Must equal the discovery issuer. |
| `aud` | Must contain the client ID. With more than one audience, `azp` must equal the client ID. |
| `exp`, `iat`, `sub` | Must be present. The clock leeway is 60 seconds. |
| `nonce` | Must equal the nonce of this login. |

The service caches the signing keys for 3600 seconds in each client object. After a failed signature it fetches the keys again at most once per 60 seconds. The callback builds a new client from the snapshot, so its key cache lasts for that login only.

Account rules:

| Case | Result |
|---|---|
| The provider key and `sub` match an `oauth_account` row. | The linked user signs in. The service updates the stored provider email. |
| No link, and the email belongs to a user. | 400 with `OAUTH_USER_ALREADY_EXISTS`. The service does not link by email. |
| No link, and the email is new. | The service creates an active user. `is_verified` follows the `email_verified` claim. |
| No account exists. | A member of `admin_groups` becomes the first administrator, active and verified. Each other login gets 403 with `SETUP_REQUIRED`. |

No route or page links a provider account to an existing user.

| ID | Requirement |
|---|---|
| REQ-AUTH-120 | The login must use the authorization code flow with PKCE S256, a nonce, and a signed `state` that expires after 3600 seconds. |
| REQ-AUTH-121 | The service must reject unsigned ID tokens and ID tokens with an HMAC signature. |
| REQ-AUTH-122 | The callback must use the authorize snapshot, also when an administrator changes or turns off the provider during the login. Exception: `groups_claim` and `admin_groups` come from the active settings. |
| REQ-AUTH-123 | The callback must fail when the snapshot is missing, changed, or older than 3600 seconds. |
| REQ-AUTH-124 | The callback must fail when the CSRF cookie and the `state` token differ. |
| REQ-AUTH-125 | An email match must not link a provider identity to an existing user. |
| REQ-AUTH-126 | A new provider account must be verified only when `email_verified` is the boolean true. Exception: the first administrator of REQ-AUTH-131 is always verified. |
| REQ-AUTH-127 | The callback must fail when the userinfo subject differs from the ID token subject. |
| REQ-AUTH-128 | A provider display name change must not change the identity of an account that is linked with the provider key. An old row with the display name matches only while the name is unchanged. |
| REQ-AUTH-129 | The callback must clear the snapshot cookie on success and on each handled error. |
| REQ-AUTH-130 | The service must reject the login when an old row with the current provider display name and the row with the provider key belong to different users. |
| REQ-AUTH-131 | While no account exists, a provider login must create an account only for a member of `admin_groups`, as a verified superuser. Each other provider login must get 403 with `SETUP_REQUIRED`. |
| REQ-AUTH-132 | The web app must send no `scopes` parameter to the authorize route, so that the server requests its configured scopes with `extra_scopes`. |
| REQ-AUTH-209 | The service must build the redirect address of the provider from `[misc] frontend_url` and the callback path. It must not use the host of the request. |

### OpenID Connect groups

When `admin_groups` is not empty, each OpenID Connect login sets the role. The `groups_claim` value can be a list, one name, or an object whose keys are the names. A member of any admin group becomes a superuser. Each other OpenID Connect user loses the flag. When the claim is missing, the role does not change and the service logs a warning. A password login never changes the role.

| ID | Requirement |
|---|---|
| REQ-AUTH-140 | An OpenID Connect login must set `is_superuser` from group membership when `admin_groups` is not empty and the claim is present. |
| REQ-AUTH-141 | A missing groups claim must not change the role. |
| REQ-AUTH-142 | An empty `admin_groups` list must never change the role. |

### OpenID Connect only mode

`disable_password_login` refuses the setup form, registration, and password resets with 403. It also refuses password login while a provider is active. When no provider is active, for example because the provider does not load, only a login with an existing password comes back. The environment variable `MIRAMEDIA_FORCE_PASSWORD_LOGIN` with the value `1` cancels the key for all password routes. Sessions, API tokens, and logout continue to work.

| ID | Requirement |
|---|---|
| REQ-AUTH-150 | Password login with an existing password must stay available when no OpenID Connect provider is active, also when the enabled provider does not load and `disable_password_login` is on. |
| REQ-AUTH-151 | `MIRAMEDIA_FORCE_PASSWORD_LOGIN=1` must override `disable_password_login`. |
| REQ-AUTH-203 | Password accounts are enabled when `disable_password_login` is false or `MIRAMEDIA_FORCE_PASSWORD_LOGIN` is `1` (`password_accounts_enabled` in `miramedia/auth/runtime.py`). The setup form, registration, and password resets must follow this rule. A provider that does not load must not enable them. |
| REQ-AUTH-211 | The login page must show "Forgot your password?" only when password accounts are enabled and `[auth] email_password_resets` is on. |
| REQ-AUTH-212 | Each request to the provider must pass the address check of integrations and must end after 10 seconds in total. |
| REQ-AUTH-152 | `/api/v1/auth/metadata` must report the active provider name, the effective registration state (REQ-AUTH-060), and the effective password login state. |

### API tokens

Creation:

1. The user sends a name, a scope list, and an optional expiry from an interactive session.
2. The service trims the name. It must have 1 to 120 characters after the trim.
3. Each scope must be in the vocabulary. An empty list is valid.
4. The expiry must have a UTC offset and must be in the future.
5. The service creates `mm_` and 24 random bytes in base64url.
6. It stores the SHA-256 hash and the last four characters. The response contains the plain token once.

Use:

1. The client sends the token as `Authorization: Bearer`.
2. The service finds the hash and requires an active owner.
3. It rejects an expired token.
4. It updates `last_used_at` when the stored value is at least 60 seconds old.
5. It reads the scope mark of the route and compares it with the token.
6. The normal role check runs for the owner. A scope never gives a right that the owner does not have.

A route without a mark, or with the `session` mark, returns 403 with "This route does not accept API tokens". The two routes with `current_interactive_user` never read an API token, so they return 401. A missing scope returns 403 with "Missing required scope". Unknown scope names in the database give no access.

| ID | Requirement |
|---|---|
| REQ-AUTH-160 | The service must store only the SHA-256 hash and the last four characters of an API token. |
| REQ-AUTH-161 | The plain token must appear only in the creation response. |
| REQ-AUTH-162 | Creation must reject an unknown scope, a naive expiry time, and a name outside 1 to 120 characters with 422. |
| REQ-AUTH-163 | Creation must reject an expiry that is not in the future with 400. |
| REQ-AUTH-164 | A route with a user dependency and without a `token_scope` mark must reject a valid API token with 403, or with 401 when it uses `current_interactive_user`. An invalid or expired token gives 401. A valid session cookie in the same request wins over the token. |
| REQ-AUTH-165 | An API token must fail when it is expired, revoked, or owned by an inactive user. |
| REQ-AUTH-166 | API tokens must not create, list, or revoke API tokens. |
| REQ-AUTH-167 | A user must be able to revoke only the own tokens. Another token ID must return 404. |
| REQ-AUTH-168 | The service must write `last_used_at` at most once per 60 seconds for each token, unless requests run at the same time. |

### API token scopes

Each handler with a user dependency has a `@token_scope(...)` mark. This table shows the routes of each scope.

| Scope | Routes that accept it |
|---|---|
| `library:read` | Each GET route of shows, seasons, episodes, movies, subtitles, torrents (without the search), imports, requests, watchlists, notifications, and playback, `GET /api/v1/dashboard/summary`, and `POST /api/v1/seasons/files/batch`. The Sonarr and Radarr compatible routes accept it in the header `X-Api-Key` when the owner is a superuser. |
| `library:write` | Each other route of shows, seasons, episodes, movies, subtitles, requests, watchlists, and notifications, the two integrity actions, the check and the repairs of storage health, and the actions of encode, prune, and viewing sync. |
| `downloads:write` | The indexer search, each other change route of torrents, and each change route of imports. |
| `playback:write` | Each change route of playback. |
| `ops:read` | Health details, ops summary, diagnostics, logs, version, updates, metrics, and the GET routes of encode, prune, and viewing sync. |
| `settings:write` | Each route of settings and indexers, also the GET routes. |

These routes have the mark `session` and refuse each API token: users, API tokens, the event stream, the media streams, the acquisition explanation, the deletion of the logs, and the manual update check. `GET /openapi.json` has the mark `public`, so each valid token can read it.

| ID | Requirement |
|---|---|
| REQ-AUTH-170 | The scope vocabulary must contain exactly `library:read`, `library:write`, `downloads:write`, `playback:write`, `ops:read`, and `settings:write`. |
| REQ-AUTH-171 | A scope must not replace the user or superuser check of a route. |
| REQ-AUTH-172 | Each handler in a `router.py` file must have a scope mark, except the handlers that need no user. `tests/test_api_token_scopes.py` has the list of the exceptions. |
| REQ-AUTH-173 | The docs and the token dialog must say that `settings:write` gives full control of the server, because a setting can change the login provider and the mail server. |

### Access dependencies

The dependencies are in `miramedia/auth/users.py`. They try a JWT bearer token, then the session cookie, then an API token. The first match wins.

| Dependency | Short form | Accepts | Used for |
|---|---|---|---|
| `current_active_user` | `CurrentUserDep` | Active, verified user. API tokens pass if the route has a matching scope. | Normal routes |
| `current_superuser` | `SuperuserDep` | Active, verified superuser. API tokens pass if the route has a matching scope. | Administration routes |
| `current_interactive_user` | `CurrentInteractiveUserDep` | Active, verified user with a session token. | API token creation and revoke |
| `current_user_allow_unverified` | `AccountUserDep` in `miramedia/auth/account_routes.py` | Active user, verified or not. | Own profile and logout |
| `current_superuser_allow_unverified` | None | Active superuser, verified or not. | Single-user administration routes |
| `require_can_add_media` | `CanAddMediaDep` | While requests are enabled, a regular user gets 403 from the direct add routes. | `POST /api/v1/movies` and `POST /api/v1/shows` |

| ID | Requirement |
|---|---|
| REQ-AUTH-180 | An access dependency must answer 401 for a missing or invalid credential, and when the user record from that credential is inactive. |
| REQ-AUTH-181 | A route that needs a verified user must answer 403 when the user record from the credential is active and is not verified. |
| REQ-AUTH-182 | A superuser route must answer 403 when the user record from the credential is active and is not a superuser. |
| REQ-AUTH-183 | `require_can_add_media` must reject regular users with 403 while `[requests] enabled` is true. |

### Rate limits

`miramedia/main.py` attaches the limits to the auth routers. The limit of the second factor is in `miramedia/auth/second_factor.py`. The mechanism is in `miramedia/rate_limit.py`. See [security](../security.md).

| Routes | Limit | Keys |
|---|---|---|
| Both login routes together | 10 in 60 seconds | Client address, and the lower-case email |
| `POST /api/v1/auth/setup` | 10 in 60 seconds | Client address |
| `/api/v1/auth/forgot-password` | 5 in 300 seconds | Client address and path, and the email and path |
| `/api/v1/auth/reset-password` | 5 in 300 seconds | Client address and path |
| `/api/v1/auth/register` | 5 in 3600 seconds | Client address and path, and the email and path |
| `/api/v1/auth/request-verify-token` | 5 in 900 seconds | Client address and path, and the email and path |
| `/api/v1/auth/verify` | 5 in 900 seconds | Client address and path |
| `PATCH /api/v1/users/me` | 10 in 60 seconds | Client address |
| The OpenID Connect routes below `/api/v1/auth/oauth` together | 60 in 60 seconds | Client address |
| Codes and password checks of the second factor, also at login | 10 in 600 seconds | User ID |

The service divides each limit by `MIRAMEDIA_WEB_WORKERS`, with a minimum of 1. The limits count successful attempts too.

| ID | Requirement |
|---|---|
| REQ-AUTH-190 | A request over a limit must return 429 with a `Retry-After` header. |
| REQ-AUTH-191 | The cookie and JWT login routes must share one login limit. |

## API

"User, unverified allowed" means `current_user_allow_unverified`. "Superuser, unverified allowed" means `current_superuser_allow_unverified`. No route in this table accepts API tokens for authenticated access.

| Method | Path | Access | Purpose |
|---|---|---|---|
| POST | `/api/v1/auth/cookie/login` | Public | Log in and set the session cookie. Returns 204. |
| POST | `/api/v1/auth/cookie/logout` | User, unverified allowed | End the session and clear the session cookie. Returns 204. |
| POST | `/api/v1/auth/jwt/login` | Public | Log in and return a session token. |
| POST | `/api/v1/auth/jwt/logout` | User, unverified allowed | End the session. Returns 204. |
| POST | `/api/v1/auth/register` | Public, when registration is on | Create an unverified user. Returns 201. |
| GET | `/api/v1/auth/setup` | Public | Return `setup_required`. |
| POST | `/api/v1/auth/setup` | Public, while no account exists | Create the first administrator. Returns 201, or 409 when an account exists. |
| POST | `/api/v1/auth/forgot-password` | Public | Request a reset email. Returns 202. |
| POST | `/api/v1/auth/reset-password` | Public, with a reset token | Set a new password. |
| POST | `/api/v1/auth/request-verify-token` | Public | Ask administrators for approval. Returns 202. |
| POST | `/api/v1/auth/verify` | Public, with a verify token | Mark a user verified. |
| GET | `/api/v1/auth/metadata` | Public | Return `oauth_providers`, `allow_registration`, `password_login`, and `password_reset`. |
| GET | `/api/v1/auth/oauth/authorize` | Public | Start a provider login. The optional `scopes` parameter replaces the configured scopes. Returns 503 when no provider is active. |
| GET | `/api/v1/auth/oauth/callback` | Public | Finish a provider login. Takes `code`, `state`, and `error`. Redirects with 302. |
| GET | `/api/v1/users` | Superuser | List all users without pagination. |
| POST | `/api/v1/users/bulk` | Superuser | Set `is_active` for `user_ids`. |
| POST | `/api/v1/users/create` | Superuser | Create a user with flags. Returns 201. |
| POST | `/api/v1/users/invite` | Superuser | Create a user and try to send a reset email. Returns 201. |
| GET | `/api/v1/users/me` | User, unverified allowed | Return the own profile. |
| PATCH | `/api/v1/users/me` | User, unverified allowed | Change the own email or password. |
| GET | `/api/v1/users/me/tokens` | User, session only | List the own API tokens, newest first. |
| POST | `/api/v1/users/me/tokens` | `current_interactive_user` | Create an API token. Returns 201. |
| DELETE | `/api/v1/users/me/tokens/{token_id}` | `current_interactive_user` | Revoke an own API token. Returns 204. |
| GET | `/api/v1/users/me/second-factor` | `current_interactive_user` | Return if the factor is on, since when, and the number of recovery codes. |
| POST | `/api/v1/users/me/second-factor` | `current_interactive_user` | Start the setup. Returns the secret and the `otpauth` address, or 409 when the factor is on. |
| POST | `/api/v1/users/me/second-factor/confirm` | `current_interactive_user` | Turn the factor on. Returns the recovery codes. |
| POST | `/api/v1/users/me/second-factor/recovery-codes` | `current_interactive_user` | Replace the recovery codes. |
| POST | `/api/v1/users/me/second-factor/disable` | `current_interactive_user` | Turn the factor off. Returns 204. |
| GET | `/api/v1/users/me/sessions` | `current_interactive_user` | List the own sessions, the last used first. |
| DELETE | `/api/v1/users/me/sessions/{session_id}` | `current_interactive_user` | End an own session. Returns 204. |
| POST | `/api/v1/users/me/sessions/end-others` | `current_interactive_user` | End all other own sessions. Returns `ended`. |
| GET | `/api/v1/users/{user_id}/second-factor` | Superuser | Return if the factor of a user is on. |
| DELETE | `/api/v1/users/{user_id}/second-factor` | Superuser | Remove the factor of a user. Returns 204. |
| GET | `/api/v1/users/{id}` | Superuser, unverified allowed | Return one user. |
| PATCH | `/api/v1/users/{id}` | Superuser, unverified allowed | Change one user. |
| DELETE | `/api/v1/users/{id}` | Superuser, unverified allowed | Delete one user. Returns 204. |
| POST | `/api/v1/users/{user_id}/password-reset` | Superuser | Run the reset email flow for one user. Returns 204, or 503 when the email was not sent. |

`UserRead` contains `id`, `email`, `is_active`, `is_superuser`, `is_verified`, and `last_login_at`. It never contains the password hash.

The error codes are in `miramedia/auth/errors.py`. Clients compare `detail` with these codes. A password rule error has a `detail` object with `code` and `reason`.

## Background tasks

None.

The forgot-password route sends its email after the answer, in the API process. A restart at that moment loses the email. No email of this domain uses a durable queue.

## Configuration

### `[auth]`

| Key | Default | Effect |
|---|---|---|
| `[auth] token_secret` | Random value per process | Signs session, reset, verify, and `state` tokens, and protects the snapshot cookie. A value under 32 characters, or the example placeholder, stops startup. It changes only with a restart. |
| `[auth] session_lifetime` | `86400` | Session length in seconds. Valid values are 1 to 31622400 (366 days). |
| `[auth] admin_emails` | `[]` | Deprecated. One-time promotion of existing verified users. The settings API does not expose it. |
| `[auth] email_password_resets` | `false` | Allows reset and invitation emails. SMTP must also work. |
| `[auth] allow_registration` | `false` | Allows sign-up with a password. |
| `[auth] cookie_secure` | Not set | Forces the `Secure` flag on or off. When not set, the scheme of `[misc] frontend_url` decides. |

With no secret, sessions end at each restart, and processes do not share sessions. `scripts/startup.sh` replaces the placeholder in the config file with a random secret when the container starts.

### `[auth.openid_connect]`

| Key | Default | Effect |
|---|---|---|
| `[auth.openid_connect] enabled` | `false` | Turns the provider on. |
| `[auth.openid_connect] client_id` | Empty | Client ID. |
| `[auth.openid_connect] client_secret` | Empty | Client secret. The settings API masks it. |
| `[auth.openid_connect] configuration_endpoint` | Empty | Address of the discovery document. |
| `[auth.openid_connect] name` | `OAuth2` | Label on the login button. |
| `[auth.openid_connect] extra_scopes` | `[]` | Scopes added to `openid email profile`. An entry must not contain a space. |
| `[auth.openid_connect] groups_claim` | `groups` | Claim that holds groups or roles. An empty value becomes `groups`. |
| `[auth.openid_connect] admin_groups` | `[]` | Groups that give the superuser role. On a new install, a member can become the first administrator. |
| `[auth.openid_connect] disable_password_login` | `false` | Refuses the setup form, registration, and password resets. Refuses password login while the provider is active. |

### Environment variables

| Variable | Default | In `.env.example` | Effect |
|---|---|---|---|
| `MIRAMEDIA_AUTH_CACHE_TTL_SECONDS` | `30` | Yes | Lifetime of a cached session user. |
| `MIRAMEDIA_AUTH_CACHE_MAXSIZE` | `2048` | Yes | Maximum number of cached session users. |
| `MIRAMEDIA_WEB_WORKERS` | `1` | Yes | Divides the rate limits. |
| `MIRAMEDIA_FORCE_PASSWORD_LOGIN` | Not set | No | The value `1` keeps password login available. |
| `MIRAMEDIA_ALLOW_INSECURE_TOKEN_SECRET` | Not set | No | The value `1` replaces a bad secret with a random secret. `docker-compose.dev.yaml` sets it. |

The nested form also sets config keys, for example `MIRAMEDIA_AUTH__SESSION_LIFETIME`. See [configuration](../configuration.md).

## User interface

| Route | Main files | What the user can do |
|---|---|---|
| `/login` | `web/src/app/(login)/login/page.tsx`, `web/src/components/auth/login-card.tsx` | Log in with a password or a provider. The page asks for the code of the second factor only when the account needs it. The page hides the password form and the sign-up link when the metadata says so. |
| `/login/setup` | `web/src/app/(login)/login/setup/page.tsx`, `web/src/components/auth/setup-card.tsx`, `web/src/hooks/use-setup-gate.ts` | Create the first administrator while no account exists. When password login is off, the page shows only the provider buttons. |
| `/login/signup` | `web/src/app/(login)/login/signup/page.tsx`, `web/src/components/auth/signup-card.tsx` | Create an account. When registration is off, the page says to ask for an invitation. |
| `/login/verify` | `web/src/app/(login)/login/verify/page.tsx` | Read "Account Pending Activation" and log out. |
| `/login/forgot-password` | `web/src/app/(login)/login/forgot-password/page.tsx` | Request a reset email. The message does not say if the account exists. |
| `/login/reset-password` | `web/src/app/(login)/login/reset-password/page.tsx` | Set a new password with the `token` query value. Without a token, the page returns to `/login`. |
| `/dashboard/account/settings` | `web/src/components/account/user-settings.tsx`, `web/src/components/account/two-factor.tsx`, `web/src/components/account/sessions.tsx`, `web/src/components/account/api-tokens.tsx` | Change the email or password, clear viewing activity, set up the second factor, see and end sessions, and create or revoke API tokens. |
| `/dashboard/system/users` | `web/src/app/(dashboard)/dashboard/system/users/page.tsx` | List, search, filter, group, create, invite, edit, reset, activate, deactivate, and delete users. |

Notes on the screens:

- The account page asks for the new password twice.
- While no account exists, `/login` and `/login/signup` send the visitor to `/login/setup`. After the setup, `/login/setup` sends the visitor to `/login`. When the status request fails, the pages act as if an account exists.
- The token dialog shows six scopes and an optional expiry. It shows the plain token in a second dialog once.
- A failed token list keeps the last loaded tokens and shows **Retry**. A create or revoke request that does not finish tells the user to check the list first.
- The user list groups by role by default. The own row has no actions and cannot be selected.
- The card of the second factor is hidden when password login is off and the factor is off.
- The user editor shows the button to remove a second factor only when the factor is on.
- The user editor always sends the three flags. It locks the draft while a save runs.
- A non-superuser sees "Admin access required" and a button to the dashboard on every System page (`web/src/app/(dashboard)/dashboard/system/layout.tsx`).
- **System**, **Settings** has the provider fields, the session lifetime, and the email reset switch. It has no switch for `allow_registration` or `cookie_secure`.

Session handling in the browser:

1. `AuthGate` in `web/src/app/(dashboard)/layout.tsx` sends an anonymous visitor to `/login` and an unverified user to `/login/verify`.
2. At login, logout, provider login, and session expiry, the SPA hides the old user first. Then it cancels requests and clears the query cache. A provider login requests the authorize address before these steps.
3. `web/src/lib/auth-generation.ts` allows one exit at a time. A late 401 from an old session cannot log out a new session.
4. The SPA leaves an old session with a full document load. If all navigation methods fail, the page stays blank.

| ID | Requirement |
|---|---|
| REQ-AUTH-200 | The SPA must hide the old user and clear cached data before it sends a password login or a logout request, and before it opens the provider page. The authorize request of a provider login runs before this step. |
| REQ-AUTH-201 | A 401 for an older auth generation must not end the current session. |
| REQ-AUTH-202 | The UI must send an unverified user who opens a dashboard page to `/login/verify`. |

## Failure handling and invariants

- At most one user can have one provider key and subject pair.
- The auth cache never holds a failed lookup. A short database failure does not lock a user out for the cache time.
- A provider failure in a settings change leaves the old settings in place.
- When no provider is active, a login with an existing password works, also when `disable_password_login` is on.
- An enabled provider that does not load at startup is not active. The process starts, and it tries the provider again (REQ-AUTH-204 and REQ-AUTH-205).
- When the sign-in options do not load, the login page and the setup page show "Couldn't load sign-in options" with a Retry button.
- A refused code exchange gives 500 with `OAUTH_INVALID_STATE`. A bad ID token or userinfo response gives 400 with the same code.
- A failed SMTP send in an invitation gives `invite_email_sent` false. In the admin reset route it gives 503. In the forgot-password route it changes nothing in the answer.
- A failed approval email does not fail the sign-up.
- A failure of the `admin_emails` promotion is logged, and startup continues.
- The callback turns each `HTTPException` into JSON and clears the snapshot cookie. Other exceptions do not get this treatment.
- Each `UserDatabase` write commits at once. A flow with more than one write is not one transaction.
- Provider requests have a timeout of 10 seconds. SMTP connections have a timeout of 60 seconds.
- An old provider row that cannot be matched safely stays unchanged, and the log asks for manual work.

## Security

- The settings API removes `token_secret` and masks `client_secret`.
- Password hashes never leave the backend. API tokens are stored as hashes.
- Every signed token type has its own audience, so a session token cannot act as a reset token.
- Self-service updates use an allow list by exclusion: `current_password`, `id`, `is_superuser`, `is_active`, `is_verified`, and `oauth_accounts` are removed.
- The login route gives the same answer for a missing user, a wrong password, and an inactive user. The forgot-password route gives the same answer for each email.
- The approval email and the reset email escape the user email in HTML.
- The snapshot cookie contains the client secret. Encryption and authentication protect it.
- The client address in the rate limits depends on `[misc] trusted_proxy_hosts`. See [security](../security.md).

## Tests

| Topic | Files |
|---|---|
| HTTP and token contract | `tests/test_auth_contract.py`, `tests/fixtures/auth_openapi_contract.json`, `tests/test_auth_router.py` |
| Password hashing and policy | `tests/test_auth_passwords.py`, `tests/test_auth_password_work.py`, `tests/test_auth_password_policy.py` |
| Second factor and sessions | `tests/test_second_factor.py`, `tests/integration/test_login_security.py`, `web/src/components/account/login-security.test.tsx`, `web/src/components/auth/login-card.test.tsx`, `web/src/lib/device-name.test.ts`, `web/e2e/authentication.spec.ts` |
| Cache, delete, and revocation | `tests/test_auth_cache_expiry.py`, `tests/test_auth_reset_revocation.py` |
| Cookie and secret policy | `tests/test_auth_cookie_secure.py`, `tests/test_auth_token_secret.py`, `tests/test_settings_token_secret_api.py` |
| First administrator, invitation, approval | `tests/test_auth_bootstrap.py`, `tests/integration/test_admin_setup.py`, `tests/test_admin_email_migration.py`, `tests/test_admin_invite.py`, `tests/test_auth_approval_request.py` |
| Email ownership, reset email, and logging | `tests/test_auth_email_ownership.py`, `tests/test_auth_logging.py` |
| API tokens and scopes | `tests/test_api_tokens.py`, `tests/test_api_token_scopes.py` |
| OpenID Connect client and state | `tests/test_oidc_client.py`, `tests/test_oauth_state.py`, `tests/test_oauth_identity.py` |
| Provider accounts | `tests/test_oauth_provider.py`, `tests/test_oauth_provider_migration.py`, `tests/test_oauth_email_verified.py`, `tests/test_auth_db_metadata.py` |
| Groups and password login switch | `tests/test_oidc_roles_and_password_login.py` |
| Runtime reload | `tests/test_auth_settings_hot_reload.py`, `tests/test_auth_oauth_generation.py` |
| Rate limits | `tests/test_rate_limit.py` |
| Frontend | `web/src/lib/auth.test.ts`, `web/src/lib/auth-generation.test.ts`, `web/src/components/account/api-tokens.test.tsx`, `web/src/components/account/user-settings.test.tsx`, `web/src/app/(dashboard)/dashboard/system/users/user-edit-session.test.tsx`, `web/src/app/(login)/login/forgot-password/page.test.tsx`, `web/src/app/(login)/login/reset-password/submit.test.ts`, `web/e2e/authentication.spec.ts` |

Gaps in the tests:

- No test deletes a user who has a provider account from a PostgreSQL session.
- No test for `/api/v1/users/bulk` and `/api/v1/users/create` was found by a text search in `tests/`. The contract fixture covers their OpenAPI shape only.
- No test opens the reset link, the approval link, or the provider redirect address in the exported frontend.
- `tests/integration/test_admin_setup.py` needs PostgreSQL. It has no recorded run.

## Known gaps

### Limits

- When the event bridge is off, `invalidate_auth_cache` works only in the current process. That is sufficient, because one API process is the only supported number (see [architecture](../architecture.md)).
- An `http` discovery address permits `http` endpoints. The operator selects that address, for example for a provider in the same private network.
- An invited email cannot use a new provider login, because the email already belongs to a user.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-AUTH-07 | Remove the `admin_emails` startup code after a deprecation period. | Candidate | Recorded technical debt |

Open questions:

- Does the project need a scope for media streams? It needs a security review first.
- Must indexer search have its own scope, separate from `downloads:write`?
- Must an account page let a user link a provider identity to an existing account?
