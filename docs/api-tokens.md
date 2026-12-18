# API tokens

A script, a CI job or a monitoring check can call the unbork API with an
API token instead of a browser session:

```bash
curl -H "Authorization: Bearer unb_..." https://unbork.example.com/api/hosts
```

## What a token is

- A token belongs to the account that made it and **acts as that account**.
  It never has more rights than its owner, and a role change or a narrower
  Enterprise grant applies to the token at once.
- It can be **limited** to some of its owner's permissions, for example only
  `hosts.view` for a dashboard that reads the fleet.
- It can **expire** (30 days, 90 days, a year) or not, and it can be
  **revoked** at any time.
- unbork stores only a SHA-256 hash of the token. The token itself is shown
  once, when it is created. A lost token cannot be recovered: revoke it and
  create a new one.

Every role may create tokens for itself (the `tokens.manage` permission,
held by viewers, operators and admins).

## Create a token

Settings › Access › **API tokens** › **New token…**. Give it a name that
says what uses it, pick an expiry, and optionally tick **limit to some of my
permissions** and choose them. Copy the token from the next dialog; it is not
shown again.

Through the API (with a browser session, see below for why a token cannot):

```bash
POST /api/users/me/tokens
{"name": "ci", "expires_in_days": 90, "permissions": ["hosts.view", "sync.run"]}
```

`permissions` must be ones you hold; leave it out for everything you hold,
now and later. `expires_in_days` null means the token does not expire.

## Use a token

Send it as `Authorization: Bearer <token>`. A request with a token needs no
CSRF header. A request that also carries a browser session cookie is checked
as a browser request, so it still needs one.

A token gets the same answers as its owner would, narrowed to its
permissions: `GET /api/users/me` shows what the token may do. A token of an
account that must change its password gets `403 password_change_required`,
like the account itself.

## Revoke a token

- Your own: Settings › Access › API tokens › **Revoke**, or
  `DELETE /api/users/me/tokens/{id}`.
- Anyone's (admins): the account's **edit** dialog on the Users page, or
  `GET /api/admin/users/{user_id}/tokens` and `DELETE /api/admin/tokens/{id}`.

A revoked or expired token, and any token of a disabled account, is refused
with `401`. Deleting an account deletes its tokens. Changing a password does
not revoke tokens: revoke them explicitly when a password change is about a
leak.

## What a token cannot do

- Create, list or revoke tokens, or change its owner's password, email or
  name (`403 token_cannot_manage_tokens`), whether through
  `/api/users/me` or the owner's own row under `/api/admin/users`. A
  leaked token cannot mint a longer-lived one or hide itself.
- Reset anyone's password (`POST /api/admin/users/{id}/reset-password`,
  same `403`): a password set by a token would be an account its holder
  can sign in to. Password resets need a signed-in session.
- Open the SSH terminal (the websocket accepts only a browser session).
- Sign in: there is no login route for tokens.

Creating and revoking a token write `api_token_created` and
`api_token_revoked` to the audit log, with the name and the first characters
of the token, never the token itself. The list shows when each token was
last used (to the minute).
