# Telegram notifications (optional, free)

This feature is disabled by default. Until it is configured, every alert is still recorded locally with status `SKIPPED`, and you can see them under Dashboard → System → Notifications.

1. In Telegram, open **@BotFather** and send `/newbot`. Choose a name. Copy the **bot token**, which looks like `123456:ABC-...`.
2. Open a chat with your new bot and send it any message, for example `hi`.
3. Get your chat ID:
   ```
   curl -s "https://api.telegram.org/bot<TOKEN>/getUpdates"
   ```
   Look for `"chat":{"id":123456789`. That number is the chat ID.
4. Add the values to `.env`:
   ```
   TELEGRAM_ENABLED=true
   TELEGRAM_BOT_TOKEN=123456:ABC-...
   TELEGRAM_CHAT_ID=123456789
   ```
5. Restart the service and test:
   ```
   systemctl --user restart indian-stock-ai-agent
   ```
   Then click Dashboard → System → **Send test notification**.

## Alert types
Each type can be switched on or off in Settings → Telegram alerts:
- Daily report.
- BUY CANDIDATE.
- Stop-loss hit, target hit.
- Paper entry, paper exit.
- Daily loss limit reached.
- Market data disconnected.
- Authentication failed or expired.
- Job or application failure.
- Recovery after restart.

## Security
- The bot token is never logged. Failed sends record only the error type.
- Messages contain only symbols, prices and P&L. No credentials or configuration are ever sent.
