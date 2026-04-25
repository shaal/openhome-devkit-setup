# OpenHome DevKit Setup

A browser-based setup tool for the [OpenHome](https://openhome.com) Raspberry Pi DevKit smart speaker. Pairs the speaker with your Wi-Fi and links it to your OpenHome account — entirely from your browser, over Bluetooth.

**Live tool: https://devkit.shaal.dev**
**Source: this repository.**

## Why this exists

OpenHome ships an iOS/Android app for DevKit setup, and a Python BLE script for users who can't install the app. The script (`scripts/devkit_setup.py`) requires installing Python, a virtualenv, and `bleak`, and doesn't work on WSL because WSL has no Bluetooth. This page replaces it with a single static HTML file you can open in a browser.

## What it does

It speaks the same BLE GATT protocol as OpenHome's Pi firmware:

- Discovers devices advertising `openhome_<mac>`
- Triggers a Wi-Fi scan, lists networks with signal strength
- Sends Wi-Fi credentials and watches the connection state machine
- Sends your OpenHome API key/credential and shows the verification result

## How to use it

1. Power on your DevKit speaker and wait ~1 minute.
2. In **Chrome** or **Edge** on a desktop, or **Chrome on Android**, open https://devkit.shaal.dev.
3. Click **Connect via Bluetooth** and pick the `openhome_…` device.
4. Scan for Wi-Fi → pick your network → enter password.
5. Paste your OpenHome credential and submit.

### Browser support

[Web Bluetooth](https://caniuse.com/web-bluetooth) is required:

| Browser | Supported |
|---|---|
| Chrome (desktop, Android) | ✓ |
| Edge (desktop) | ✓ |
| Opera | ✓ |
| Firefox | ✗ |
| Safari (macOS, iOS) | ✗ |
| iOS Chrome / Edge | ✗ (uses Safari engine) |

This is a browser-platform limitation, not something this tool can work around.

## Trust & verification

You're handing this page your Wi-Fi password and an account credential. Here's how to verify it doesn't do anything sneaky with them:

1. **Read the source.** The whole tool is one file: [`index.html`](./index.html). No build step, no minification, no bundler, no CDN dependencies. What's in the repo is what runs in your browser. View the served page's source (Ctrl+U) and diff it against the file in this repo if you want to be thorough.
2. **Watch the network.** Open DevTools → Network tab before clicking Connect. You will see exactly **zero** outbound HTTP requests after page load. All traffic is Bluetooth GATT, between your browser and the speaker.
3. **Content-Security-Policy enforces this.** [`_headers`](./_headers) sets `connect-src 'none'`, which means the browser will refuse to make any network request from this page. Even if the page were compromised, it could not exfiltrate anything to a remote server.
4. **Deployments are tied to commits.** Cloudflare Pages builds from this GitHub repo. Every deploy maps to a specific commit hash visible in Cloudflare's deployment log. The `main` branch is the source of truth.
5. **No external dependencies.** No fonts, no analytics, no Tailwind, no jQuery. Removing third-party trust removes whole classes of supply-chain risk.

If you find something concerning, please [open an issue](../../issues).

## Protocol reference

Service UUID: `12345678-1234-5678-1234-56789abcdef0`

| Characteristic | UUID | Use |
|---|---|---|
| Wi-Fi Scan | `…abcdef1` | Write `0x01` to trigger; receive networks via notify |
| Wi-Fi Connect | `…abcdef2` | Write `{"ssid","password"}` JSON |
| Wi-Fi Status | `…abcdef3` | Read `{"state","message"}` JSON |
| API Key | `…abcdef4` | Write `{"api_key"}` JSON; verification result via notify |
| Heartbeat | `…abcdef5` | Notify-only; subscribed to keep the link alive |

The notification state machines (scan, status, API key) match OpenHome's Python reference client.

## Repository layout

```
index.html               The setup tool. Self-contained.
_headers                 Cloudflare Pages security headers.
scripts/devkit_setup.py  OpenHome's original Python BLE client (for reference).
```

## Hosting your own copy

1. Fork this repo.
2. In Cloudflare Pages, **Connect to Git** → pick your fork.
3. Build command: *(empty)*. Output directory: `/`.
4. Add your custom domain in the Pages project settings.

Cloudflare Pages will redeploy on every push to `main`.

## License

MIT.

## Acknowledgements

- The OpenHome team for the DevKit and the underlying BLE firmware protocol.
- This page was created by an OpenHome DevKit user as a community contribution and is not officially affiliated with OpenHome.
