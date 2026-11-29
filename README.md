# Wolt order

Private MCP for a personal assistant. It is not affiliated with Wolt.

Search does not need a login. Ordering does.

Login is a refresh token copied from a browser that is already signed in. Do not collect a Google password. Wolt has no device-code link the bot can hand over.

On a logged-in wolt.com tab, paste this in the DevTools console and send the printed value to the assistant. It is a session, so send it in the private solo chat:

```js
(() => {
  const raw = document.cookie.split('; ').find(row => row.startsWith('__wrtoken='))?.split('=').slice(1).join('=');
  if (!raw) return 'no __wrtoken';
  const text = decodeURIComponent(raw);
  try {
    const data = JSON.parse(text);
    return data.refreshToken || data.refresh_token || text;
  } catch { return text.replace(/^"|"$/g, ''); }
})()
```

If the console says `no __wrtoken`, copy the `__wrtoken` cookie from Application, Cookies, wolt.com.

The card number is never stored. Checkout uses the card already saved on the Wolt account. `wolt_place_order` clicks "לביצוע ההזמנה" only when the total on the checkout page matches `confirm_total_ils`.

## Secrets

Not in git. `WOLT_SESSION_PATH` is the refresh token, written by `wolt_set_session`. `WOLT_LAT` / `WOLT_LON` are the search point.

## Tools

- `wolt_basket` search and compare
- `wolt_set_session` store a pasted refresh token, after Wolt accepts it
- `wolt_status` session still refreshes
- `wolt_place_order` pay, only after an explicit yes to that total
