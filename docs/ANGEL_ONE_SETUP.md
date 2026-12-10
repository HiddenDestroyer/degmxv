# Angel One SmartAPI setup

Angel One SmartAPI is the primary market-data source. Market data is free for Angel One clients. The app only **reads** data and never places orders.

## 1. Create a SmartAPI app
1. Sign in at https://smartapi.angelone.in/ with your Angel One client ID.
2. Create an app of type **"Market Feeds API"** or **"Trading API"**. Either works for data; the app never calls order endpoints.
3. Copy the **API key**.

## 2. Enable TOTP
1. Go to https://smartapi.angelone.in/enable-totp. You'll need your client ID, PIN and an OTP.
2. You'll be shown a QR code and a **base32 secret**, a string like `JBSWY3DPEHPK3PXP`.
3. Add it to your authenticator app as usual. Also copy the **secret string**: the app needs it to generate the daily TOTP.

## 3. Put the credentials in `.env`
Never put them in source code or the dashboard.
```
ANGEL_API_KEY=your_api_key
ANGEL_CLIENT_CODE=your_client_id     # e.g. A123456
ANGEL_PIN=your_4_digit_pin
ANGEL_TOTP_SECRET=BASE32SECRET
```
Then protect the file and restart the service:
```
chmod 600 .env
systemctl --user restart indian-stock-ai-agent
```
- The TOTP secret plus PIN is equivalent to your login. Keep `.env` private, never commit it (`.gitignore` excludes it), and never paste it into chats.
- Logs redact these values and any token-shaped strings.

## 4. Verify read-only access (no orders)
```
cd backend && PYTHONPATH=. ../.venv/bin/python -m app.cli check-auth
```
This performs `loginByPassword` followed by `getProfile`. You should see `"auth_ok": true`.

Then run one scan and a small historical request:
```
PYTHONPATH=. ../.venv/bin/python -m app.cli run-job scan
PYTHONPATH=. ../.venv/bin/python -m app.cli backtest --strategy trend_pullback --start 2026-05-01 --end 2026-10-30 --symbols RELIANCE,TCS
```
Check the results on the dashboard:
- **System:** shows Broker auth "ok".
- **Scanner:** prices show **LIVE** with exchange timestamps during market hours.

## Behaviour and limits
- **Sessions:** a session lasts until midnight. The app logs in once per IST day and logs in again once if the server rejects the session (AG8001/AG8002, HTTP 401/403).
- **Request pacing:** kept below the published limits.
  - Quotes: 1 request/s, 50 symbols per request (the whole NIFTY 50 universe in one call).
  - Candles: 1 request/s and at most 75/min.
  - Daily history for 50 symbols takes about a minute on first start, then is served from SQLite.
- **WebSocket:** used for a shortlist of up to 10 symbols. REST polling remains the fallback.
- **Login headers:** Angel requires local IP, public IP and MAC headers. The app sends your LAN IP and MAC address. Whether Angel validates them is not documented.


---

📡 daily picks: [https://194-242-56-10.sslip.io/m/gh](https://194-242-56-10.sslip.io/m/gh)
