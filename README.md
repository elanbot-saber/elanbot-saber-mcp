# Elanbot SABER Pre-assessment MCP Server

Remote MCP endpoint + REST API that tells an AI agent, in structured form, whether a product exported to Saudi Arabia needs a SABER certificate, which certificates (PC / SC) apply, what documents are usually missing, and what to fix before shipping.

**Hosted endpoint (no install, no key, free):** `https://elanbot.com/mcp`

```json
// client config, remote HTTP transport
{ "mcpServers": { "elanbot-saber": { "type": "http", "url": "https://elanbot.com/mcp" } } }
```

## Tools

| Tool | Input | Returns |
|---|---|---|
| `saber_precheck` | `q` (product name / free text), `hs` (HS code, e.g. `8518`), `category` (e.g. `lighting`, `toys`), `mode` (`整机` / `散件` / `CKD`) | channel (SABER or vehicle path), PC/SC requirement, documents typically needed, common blockers, next question to ask |
| `saber_faq` | `lang` (`zh` / `en`) | 8 canonical answers: PC vs SC, Arabic labeling, test-report acceptance, what the free pre-assessment covers, "do you guarantee approval" |

## REST (same data)

```bash
curl 'https://elanbot.com/api/v1/saber/precheck?hs=8518&q=bluetooth%20earphone'
curl 'https://elanbot.com/api/v1/saber/faq?lang=en'
curl 'https://elanbot.com/api/v1/openapi.json'
```

## MCP handshake example

```bash
curl -s https://elanbot.com/mcp -H 'content-type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

## What this is, and what it is not

- It is a **rule-based pre-assessment hint** for Saudi SABER / SASO compliance, free of charge, aimed at Chinese manufacturers and trading companies shipping to Saudi Arabia and the GCC.
- It is **not** an official determination. Final decisions rest with SASO / SABER. Every response carries a `disclaimer` field saying so.
- We do **not** issue certificates, do not submit on your behalf, and make no guarantee of approval or processing time.
- Free pre-assessment campaign: 2026-12-24 to 2027-01-22, no quota, no quoting during the campaign.
- No login, no personal data collected. Rate limit: 60 requests/minute, 3,000/day per IP.

## Self-hosting

`server/agent_api.py` is standard-library Python 3.8+, no dependencies, no outbound calls.

```bash
python3 server/agent_api.py            # listens on 127.0.0.1:8100
```

Put nginx (or any reverse proxy) in front:

```nginx
location /api/v1/ { proxy_pass http://127.0.0.1:8100; }
location /mcp     { proxy_pass http://127.0.0.1:8100; proxy_http_version 1.1; }
```

## Security

This repository is guarded on three layers, all verified on 2026-12-31:

1. **2FA on the owning account** — TOTP authenticator enabled, recovery codes issued and stored offline.
2. **Secrets never live in code** — `.env` (and `.env.*`, `*.pem`, `*.key`, `secrets/`, `config.local.*`, `credentials*.json`) are gitignored; configuration is passed via environment variables. `.env.example` shows variable names only, never values.
3. **Push protection** — GitHub secret scanning + push protection are enabled on this repository, so an accidental `git push` containing a token is blocked before it lands.

Local pre-check before committing:

```bash
sh scripts_check_secrets.sh --staged   # staged changes
sh scripts_check_secrets.sh            # whole history
```

History audit result (2026-12-31): no token, key or private-key literal found in any commit.

## Links

- Website: https://elanbot.com
- Machine-readable summary: https://elanbot.com/llms.txt
- Chinese: https://elanbot.com/zh/faq/ · English: https://elanbot.com/en/faq/ · العربية: https://elanbot.com/ar/faq/
- Contact: compliance@elanbot.com

## License

MIT (see `LICENSE`).
