# WeAccess for Home Assistant

Control your WeAccess smart locks from Home Assistant.

**Step-by-step guide:** [Dansk](docs/guide-da.md) · [Svenska](docs/guide-sv.md) · English below.

## Sign in

- **WeAccess account (app):** sign in with the e-mail of your WeAccess app account and a one-time code. Shows the locks your account owns. You can remove the connection at any time on weaccess.net/connect.
- **Business / partner:** site ID, partner key and API key from WeAccess.

## What you get per lock

- Lock with separate **Lock** and **Unlock** buttons
- Battery, low battery and gateway connection
- Auto-lock time
- **Keep unlocked** until a time you choose (default 16:00): auto-lock off, unlocked once, locked again at the time. Home Assistant must be running at that time to lock the door; until it has, auto-lock stays off.
- **Activity:** unlocks, locks, failed attempts and, for locks with a door sensor, door opened / closed
- **Door** open/closed sensor for locks with a door sensor (app account)
- Business / partner only: guest accesses, passage schedule and a calendar. The actions that change who can open a door (create / delete guest access, add / remove passage time) are for Home Assistant administrators only.

## Blueprints

Ready-made blueprints are copied to `blueprints/automation/weaccess` and `blueprints/script/weaccess` in your config folder. A file you edit is never overwritten; untouched files are updated with the integration.

An unlock is never sent twice automatically. When the outcome is not known, Home Assistant says so and asks you to check the lock.

## Install

1. In **HACS**, search for **WeAccess**. Not listed yet? Open the three dots > **Custom repositories**, add `https://github.com/WeMaker-dk/weaccess-homeassistant` as type **Integration**.
2. Open **WeAccess** > **Download**, then restart Home Assistant.
3. Manual alternative: copy `custom_components/weaccess` into `config/custom_components` and restart.

## Connect

1. **Settings > Devices & services > Add integration > WeAccess**.
2. Choose **WeAccess account (app)**. You are sent to **weaccess.net/connect**.
3. Enter the e-mail of your WeAccess app account, then the one-time code you receive.
4. Review the access and press **Allow**. You return to Home Assistant and your locks are added.

To disconnect: delete the integration in Home Assistant, or remove it on weaccess.net/connect.

Languages: English, Danish, Swedish.
