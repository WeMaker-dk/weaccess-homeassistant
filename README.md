# WeAccess for Home Assistant

Control your WeAccess smart locks from Home Assistant.

## Sign in

- **WeAccess account (app):** sign in with the e-mail of your WeAccess app account and a one-time code. Shows the locks your account owns. You can remove the connection at any time on weaccess.net/connect.
- **Business / partner:** site ID, partner key and API key from WeAccess.

## What you get per lock

- Lock with separate **Lock** and **Unlock** buttons
- Battery, low battery and gateway connection
- Auto-lock time
- **Activity:** unlocks, locks, failed attempts and, for locks with a door sensor, door opened / closed
- **Door** open/closed sensor for locks with a door sensor (app account)
- Business / partner only: guest accesses, passage schedule and a calendar

An unlock is never sent twice automatically. When the outcome is not known, Home Assistant says so and asks you to check the lock.

## Install

HACS: add this repository as a custom repository (Integration), install WeAccess and restart Home Assistant.
Manual: copy `custom_components/weaccess` into your `config/custom_components` folder and restart.

Then go to Settings > Devices & services > Add integration > WeAccess.

Languages: English, Danish, Swedish.
