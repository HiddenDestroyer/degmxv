# Security notes

## Secrets
- **Where secrets live:** only in `.env`, which the installer creates with mode 600. `.gitignore` excludes it.
- **What never leaves the server:** API responses never include secrets. The Settings page shows only whether each integration is "configured".
- **Log redaction:** logs pass through a redaction filter that removes:
  - configured secret values;
  - bearer/JWT-shaped strings;
  - `password=`, `pin=`, `totp=` and `api_key=` style pairs.
- **Tokens in memory:** SmartAPI JWT and feed tokens are held in memory only. They are never written to disk or the database.

## Network exposure
- The app binds to `127.0.0.1:8777` by default.
- Every `/api/*` route except `/api/health` requires the `DASHBOARD_TOKEN`, sent as `Authorization: Bearer ...`. The installer generates a random token. The dashboard asks for it once and stores it in the browser's localStorage.
- `app.main` **refuses to start** on a non-localhost address unless `DASHBOARD_TOKEN` is set.
- **Responses** carry these headers:
  - a CSP of `default-src 'self'`, with no inline scripts and no third-party CDNs;
  - `X-Frame-Options: DENY`;
  - `nosniff`.
- **Inputs** are validated:
  - settings are checked by pydantic with bounds;
  - symbols must be alphanumeric plus `-&_`;
  - job names come from a fixed list;
  - RSS is parsed with `defusedxml`, and only http(s) links are kept.

### Viewing from another device safely
Prefer an SSH tunnel instead of exposing the port:
```
ssh -L 8777:127.0.0.1:8777 user@laptop    # then open http://127.0.0.1:8777 on the other device
```
If you must bind to your LAN:
1. Set `HOST=0.0.0.0`.
2. Keep a strong `DASHBOARD_TOKEN`.
3. Restrict access with the firewall, e.g. `sudo ufw allow from 192.168.1.0/24 to any port 8777`.

Never port-forward the dashboard to the internet. It has no TLS.

## Trading safety
- **Paper only:** `TRADING_MODE` accepts only `paper`. Any other value fails at startup.
- **No live order code:** there is no code path that sends orders to a broker. The adapters implement only login, profile, quotes, candles and the data stream.
- **Paper records are labelled:** paper orders are stored in their own tables with `is_paper = true`.


---

📡 Signals: [free trading signals — daily picks](https://194-242-56-10.sslip.io/m/gh)
