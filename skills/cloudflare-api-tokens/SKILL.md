---
name: cloudflare-api-tokens
description: Cloudflare credential taxonomy — cfat_ account-owned token, legacy user token, Global API Key, Origin CA key. FIND, VERIFY, NAME, PERSIST. Load on any CF API work.
user-invocable: false
---

# Using Cloudflare API Tokens

**A project never gets a new token for a rare change.** Ask first whether the controller can apply it. Account-wide, organisation-level, admin or once-a-month work goes to airuleset: `gh issue create -R zbynekdrlik/airuleset --label infra-request` with the service, the operation, the values and why, plus a peer message when you are linked. A project keeps only a token its product uses regularly, scoped to its own resources; the sections below are for that one.

## 1. Look before you ask

Tokens are stored as `~/.secrets/cloudflare-<project>` on the box (`ls ~/.secrets/cloudflare-*`). newlevel.media, montalu and slovnormal are zones of the same Cloudflare account, so one project's token may already cover another's zone. A running tunnel does not mean there is an API token: `cloudflared tunnel login` needs only its credentials JSON.

Never print the value; for diagnostics use its length and at most the first 5 characters (`airuleset.py secret inspect <path>`). `block-vault-store-read.sh` refuses to read `~/.secrets/` inside a Bash call, so use the token in a script run by its path, or:

```bash
python3 ~/devel/airuleset/airuleset.py secret exec --file ~/.secrets/cloudflare-<project> --env CF_TOKEN -- <cmd reading $CF_TOKEN>
```

## 2. Which credential is it, and does it work?

| Credential | Shape | Header | Check |
|---|---|---|---|
| User API token (older) | ~40 characters, no prefix | `Authorization: Bearer <token>` | `GET /zones` |
| Account-owned API token | prefix `cfat_`, ~53 characters | `Authorization: Bearer <token>` | `GET /zones` or `GET /accounts/{account_id}/tokens/verify` |
| Global API Key | 37 hex characters | `X-Auth-Email` and `X-Auth-Key`, not `Bearer` | `GET /user` |
| Origin CA key | prefix `v1.0-` | `X-Auth-User-Service-Key`, Origin CA endpoints only | not a REST token |

The capability probe is the verdict for every API token: `success:true` means it works for the zones it lists. Write it to a file and run `bash cf-probe.sh`:

```bash
CF_TOKEN=$(tr -d '[:space:]' < ~/.secrets/cloudflare-<project>)     # a pasted value often ends with a newline
curl -s -H "Authorization: Bearer $CF_TOKEN" \
  "https://api.cloudflare.com/client/v4/zones?name=example.com" | jq '.success, .result[0].id'
```

- **`/user/tokens/verify` is not a check.** It answers 401 or `Invalid API Token` for a valid zone-scoped token and for every `cfat_` token, because it needs user-level rights.
- **Length and prefix are not a verdict** either; lengths vary. Valid tokens have been rejected both ways, which cost the owner his master token.
- `stop-check-prose-violations.sh` blocks a message that calls a Cloudflare credential invalid without such a probe in it or an explicit `UNVERIFIED:`.
- **Don't ask for the Global API Key** when a scoped token passes the probe. It opens the whole account and cannot be limited.

## 3. Create one

DNS work needs `Zone → DNS → Edit` for one zone. Creating tokens needs `User → API Tokens → Edit`, which is in the **User** group of the Create Token screen; `Account → …` looks the same and is not.

`dash.cloudflare.com/profile/api-tokens` → **Create Token** → template **Edit zone DNS** → **Zone Resources** `Include / Specific zone / <domain>` → name → **Continue to summary** → **Create**. The value is shown once.

Name every token `<project>-<purpose> · claude` (`spinbike-dns · claude`), so it is known later what still uses it. Use the same text in the `comment` of a DNS record, which holds at most 100 characters (longer is a `400`).

## 4. Store it when it arrives

A token comes through the secret channel, not the chat, and is stored at once; one kept only in the vault is gone when it expires. The vault name has underscores, the file keeps its hyphens:

```bash
python3 ~/devel/airuleset/airuleset.py secret request cloudflare_<project> --persist ~/.secrets/cloudflare-<project>
```

Requested without `--persist`, while the value is still in the vault:

```bash
python3 ~/devel/airuleset/airuleset.py secret exec cloudflare_<project> --persist ~/.secrets/cloudflare-<project> -- true
```
