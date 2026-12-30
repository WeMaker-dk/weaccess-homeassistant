# Changelog

## 0.7.4 (2026-12-30)

- Business / partner: the masked guest PIN is no longer put in the guest accesses sensor or in the calendar event description. (Older history in the recorder can still hold it until it is purged.)
- "Kode til i dag" only sends the code to the chosen phone, never to a notification every user can read. Without a phone it creates no code and says so.
- Long digit runs are removed from WeAccess error texts before they are shown or logged, and `credential` only ever holds a known kind (pin, card, fingerprint, wristband, face, palm).

## 0.7.3 (2026-12-18)

- No part of a PIN code is exposed any more: the masked code fragment on activity events and the `weaccess_event` bus event is removed. `user_name` and `credential` (the kind) stay.

## 0.7.2 (2026-12-14)

- Changes from the Home Assistant community review:
  - Creating / deleting guest access and adding / removing passage times are now for administrators only.
  - `create_guest_access` no longer returns the PIN code. Pass your own in `code`; the "Kode til i dag" blueprint now makes the code itself.
  - Partner key and API key are masked while typed.
  - Blueprints are never overwritten once you edit them; untouched ones are still updated.
  - Door time zones are looked up without blocking Home Assistant.
  - Diagnostics also hide the site ID and site name.

## 0.7.1 (2026-12-09)

- App account: Activity now says who or what was used. `user_name` is the name of the code, key fob, fingerprint or app key as named in the WeAccess app. New attribute `credential` (pin, card, fingerprint, ...). Also on the `weaccess_event` bus event.

## 0.7.0 (2026-12-09)

- **Keep unlocked until** (every sign-in, also app accounts): a **Keep unlocked** button and a **Keep unlocked until** time per lock (default 16:00), and the service `weaccess.keep_unlocked_until`. Auto-lock is turned off, the door is unlocked once, and at the time it is locked and auto-lock is set back. Pressing Lock ends it early. Saved across restarts; only locking is ever tried again, and a notification says so if the door could not be locked.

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
