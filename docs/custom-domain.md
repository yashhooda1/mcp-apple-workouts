# Custom domain (`mcp.yashhooda.ai`)

The server works on its `<app>.up.railway.app` address, but several things are
tied to whatever host `PUBLIC_BASE_URL` names: the OAuth issuer that Claude and
ChatGPT connectors registered against, Sign in with Apple's Services ID domain
and return URL, every `webcal://` calendar subscription, and HoodaRun's
**Remote server** setting. Putting the server on a domain you own means none of
those break if the Railway service is ever recreated or renamed.

No code change is needed: the deployed server already turns off the MCP SDK's
localhost-only Host check (`server._transport_security`), so any host Railway
routes to it is accepted.

## 1. Add the domain in Railway

Service › **Settings › Networking › Custom Domain** › `mcp.yashhooda.ai`.
Railway shows a **CNAME** target (and sometimes a TXT record for verification)
and the port it routes to — keep that the same port as the generated domain
(the app's `$PORT`, default 8000).

## 2. DNS

At the DNS host for `yashhooda.ai`, add exactly what Railway showed:

| Type | Name | Value |
|---|---|---|
| CNAME | `mcp` | the target Railway gave |
| TXT | (if Railway asked for one) | the value Railway gave |

If the DNS host is Cloudflare, set the CNAME to **DNS only** (grey cloud) at
least until Railway has issued its certificate.

Wait until Railway shows the domain as active with a certificate, then check:

```bash
curl -s https://mcp.yashhooda.ai/healthz
```

## 3. Point the server at it

Railway › **Variables**:

```
PUBLIC_BASE_URL=https://mcp.yashhooda.ai
```

Redeploy. Discovery should now name the new host:

```bash
curl -s https://mcp.yashhooda.ai/.well-known/oauth-authorization-server | grep issuer
```

## 4. Move clients over

The old Railway address keeps answering, but OAuth metadata and calendar links
now all say `mcp.yashhooda.ai`, so move each client once:

- [ ] **Claude / ChatGPT**: remove the old custom connector and add
      `https://mcp.yashhooda.ai/mcp`; sign in again
- [ ] **HoodaRun**: Settings › Claude plans › Remote server → the new host
      (the token in the Keychain stays the same)
- [ ] **Apple Calendar**: delete the old subscription and subscribe to
      `webcal://mcp.yashhooda.ai/calendar/<CALENDAR_TOKEN>.ics`
- [ ] **Claude Desktop / OpenAI examples**: update any URL in local config

Then continue with [apple-developer-setup.md](apple-developer-setup.md) step 1.
