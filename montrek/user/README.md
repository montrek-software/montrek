# montrek sign-in

montrek signs users in with Django's built-in authentication by default, or through
any OpenID Connect provider. Everything is configured in `.env`.

## Django built-in (default)

Users sign in with email and password. `ALLOW_SIGNUP` (default `DEBUG`) opens
`/user/signup/`.

## OpenID Connect

`ENABLE_OIDC=true` with `OIDC_ISSUER_URL` signs users in through any OpenID
provider, via `mozilla-django-oidc`. The endpoints come from the provider's
discovery document (`user/modules/oidc_provider.py`).

- `ENABLE_KEYCLOAK=true` also runs a Keycloak with the install and, without an
  issuer URL, uses its realm at `auth-<PROJECT_NAME>.<DEPLOY_HOST>`. Code checks
  `settings.ENABLE_OIDC`, not `ENABLE_KEYCLOAK`.
- **Passwords**: with OIDC, the Django password is not accepted (no `ModelBackend`;
  the password views and `/rest_api/token/` answer 404) unless
  `ALLOW_PASSWORD_LOGIN`. `/admin/login/` goes to the provider. `ALLOW_SIGNUP` is
  never on with OIDC alone.
- **New users**: `OIDC_CREATE_USER` (default on) creates a user at the first
  sign-in through the provider, without a usable Django password. Off, only
  existing users can sign in.
- **Linking**: a user is linked to the provider by email at the first sign-in,
  then matched by issuer + `sub` (`MontrekUser.oidc_issuer`/`oidc_subject`). An
  email of a user linked to another subject of the same issuer is refused; a link
  to another issuer (a provider switch) is replaced. A changed email at the
  provider is taken over unless another user has it.
- **Refused sign-ins** go to `/user/login_failed/`, which needs no login.
- **Roles**: with `OIDC_ROLES_CLAIM` (Entra: `roles`), each browser sign-in puts the
  user in exactly the groups named by the ID token's roles and, with
  `OIDC_STAFF_ROLE`, sets `is_staff`. Superusers and REST API calls leave them
  alone.
- **REST API with a provider token**: with `OIDC_API_AUDIENCE` (needs
  `OIDC_API_SCOPE`), the token is checked locally
  (`rest_api/modules/provider_access_token.py`: JWKS signature, issuer, audience,
  expiry, scope or app role) and its subject must be linked to a user. Without
  it, the token goes to the provider's userinfo endpoint. See also
  `rest_api/README.md`.
