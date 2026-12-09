# Changelog

## 0.6.1 (2026-12-09)

- Published on GitHub under the MIT license, with HACS and hassfest validation. No functional changes.

## 0.6.0 (2026-12-09)

- Sign in with a WeAccess app account (e-mail and one-time code), next to business / partner keys.
- Separate Lock and Unlock buttons; "Unlocking..." while WeAccess talks to the lock.
- After an unlock the state shows Unlocked until the lock has had time to relock, then it is read again.
- A busy gateway is waited for and asked once more; an unknown outcome is never sent again.
- Door sensor: Door open/closed and Door opened / Door closed in Activity (app account).
- Lock names follow renames in the WeAccess app.
- Diagnostics hide sign-in tokens and personal data; no reload on every token renewal.
- Clearer Danish, Swedish and English texts and blueprints.

## 0.5.0 (2026-12-08)

- Translated errors, reauthentication, diagnostics, Swedish.
- Only a confirmed "locked" is shown as locked; status read at most every 15 minutes.
