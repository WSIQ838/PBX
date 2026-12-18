# Optional centralized sign-in (single OIDC issuer)

This optional private HTTPS integration uses an operator-approved OpenID Connect
confidential web client with authorization code flow, PKCE S256, state bound to
the browser, and nonce validation. It complements rather than replaces local
named accounts. It never accepts an access token as a PBX session, provisions
users automatically, or interprets provider groups, emails or roles as PBX
permissions. Every linked account must already be enabled, have local PBX
TOTP enrolled, and be explicitly mapped to the exact immutable provider
`sub` by the local recovery administrator. Every OIDC login still requires
a fresh non-replayed local PBX authenticator code. Existing password and
recovery login remain available; this does not enforce IdP-only access.

## Prepare an isolated private HTTPS lab

Use the existing secure or WebRTC HTTPS overlay, an approved hostname and
trusted certificate, and a private origin reachable by the authorized browser.
Register an OIDC confidential web client with exactly
`https://<your-pbx-origin>/oidc/callback` (including the non-default HTTPS
port, if used). Configure an authorization code response using query mode,
PKCE S256, RS256 ID tokens and token endpoint client-secret basic auth.
The PBX requests only the `openid` scope. Require approved user assignment
and provider-side MFA at the IdP as appropriate. No external provider has
been validated; do not expose the private PBX on the Internet to make a
redirect work.

Obtain the issuer, authorization endpoint, token endpoint and JWKS URI
from the real provider's trusted metadata or administrator. The implementation
allows one issuer, with explicit HTTPS endpoints on the same issuer origin.
It does not perform discovery from user-supplied URLs or follow redirects.
Providers requiring different endpoint origins, other signing algorithms,
multiple audiences, alternate client authentication, or form POST callbacks
are not supported by this initial connector.

Create a protected local JSON file (example values are placeholders):

```json
{
  "issuer": "https://idp.example.test/tenant",
  "authorization_endpoint": "https://idp.example.test/tenant/authorize",
  "token_endpoint": "https://idp.example.test/tenant/token",
  "jwks_uri": "https://idp.example.test/tenant/keys",
  "client_id": "approved-pbx-client",
  "origin": "https://pbx.example.test:8445"
}
```

The origin must exactly match the browser URL, without a trailing slash,
path, query or fragment; the provider issuer must exactly match its ID-token
issuer. Put the confidential client secret in a separate protected text file
(single line, 16–1024 printable non-space ASCII characters). It is read by the
admin container only; neither provider setting nor secret is a SIP config
field. Grant only administrators and the intended container UID read access.
Do not commit credential files.

In the protected private lab env file, add:

```dotenv
PBX_OIDC_CONFIG_FILE=C:/PBX-private/oidc.json
PBX_OIDC_SECRET_FILE=C:/PBX-private/oidc-secret.txt
```

Append the overlay to the reviewed existing private HTTPS project, for example:

```powershell
docker compose --env-file .env.secure -p pbx-secure -f compose.yaml -f compose.secure.yaml -f compose.oidc.yaml up -d --build --wait admin
```

Do not start/recreate other services or alter firewall/public exposure just to
test identity. The overlay fails on invalid settings or a plaintext base
deployment. Settings and secret changes take effect after an explicitly
approved admin recreation. Server-side requests use normal verified TLS with
the runtime CA trust; no verification bypass or provider-specific credentials
are bundled.

## Bind a named account

1. Create the account with a local password and correct PBX role/extension;
   have the user enroll their local authenticator.
2. In the provider's administrator tools, identify the exact immutable OIDC
   subject issued to this client. Pairwise subjects may differ between clients.
3. Sign in to the PBX using its local recovery token, open **User accounts**,
   and select **Organization sign-in mappings**. Choose the enrolled account and
   enter its immutable subject. Review it carefully. Mapping is one-to-one for
   the configured provider; never infer the subject from an email.
4. Sign out (binding invalidates that account's sessions). Choose
   **Sign in with organization account** and complete the approved provider
   flow, then enter the existing PBX authenticator code.

PBX roles/extension assignments remain in local state. Provider token
signature, issuer, audience/authorized party, timestamps and transaction nonce
are verified before requesting local TOTP. No provider access, refresh or ID
token is written to PBX storage or returned to the browser by the PBX backend.
The browser receives only the normal short-lived PBX session from the
completion request. The pending flow and proof are one-use, memory-only and
bounded to five and two minutes respectively, on the single admin process.
A wrong code requires a new sign-in. Public clients, multiple replicas, and
cross-process transactions are not supported.

## Revocation and recovery

Revoke a mapping in the recovery console to prevent another centralized login
and revoke existing PBX sessions for that account. Disabling an account,
changing its role/extension, or recovery-resetting local MFA also removes its
mapping. Provider-side revocation does not automatically terminate already
issued PBX sessions: revoke the mapping or disable the local account as well.
No back-channel logout/token refresh or provider group synchronization is
provided. Password/TOTP policy applies through existing PBX controls.

Changing the provider/client/origin changes the bound provider fingerprint and
requires new mappings. Bindings are intentionally excluded from portable
configuration backups and discarded on portable **and** full-volume restore:
review and recreate them under the intended provider after recovery.
No backup includes the host-mounted client secret by default. Remove the
overlay and recreate the administrator to disable centralized sign-in; retain
local recovery access. Review mappings before re-enabling it.

## Acceptance scope and references

The synthetic tests generate a disposable RSA key and simulate a single
provider. They verify PKCE, signed RS256 tokens, state/browser binding, nonce,
issuer/audience, replay, mandatory local TOTP, exact local role/extension,
revocation, default disabled behavior and refusal of forged/wrong identity
tokens. No real identity provider, federation, live account assignment,
multi-tenant boundary or production security review is established. Actual
provider compatibility, IdP-side MFA/access policies, certificate/DNS
configuration and administrator acceptance are still required.

- [OpenID Connect Core](https://openid.net/specs/openid-connect-core-1_0.html)
- [OAuth security best current practice (RFC 9700)](https://www.rfc-editor.org/rfc/rfc9700.html)
- [RFC 7515 JWS](https://www.rfc-editor.org/rfc/rfc7515.html)
- [RFC 7518 JWA](https://www.rfc-editor.org/rfc/rfc7518.html)
- [cryptography RSA verification](https://cryptography.io/en/latest/hazmat/primitives/asymmetric/rsa/)

**Verifier scope:** only compact JWS with RS256, a unique configured-provider RSA key of 2048–4096 bits and exponent 65537; only protected header fields alg, kid and optional typ=JWT. Strict canonical base64url and duplicate-free JSON are required. Signature operations are delegated to the existing audited cryptography dependency, not an independent RSA implementation. This narrower verifier replaced PyJWT after the dependency/image audits failed; any real IdP compatibility and independent security review remain open.
