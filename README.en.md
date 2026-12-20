# YouTube Watch Kit

[English](README.en.md) | [한국어](README.md)

[![HACS Validate](https://github.com/redchupa/ha_youtube_kit/actions/workflows/hacs.yml/badge.svg)](https://github.com/redchupa/ha_youtube_kit/actions/workflows/hacs.yml)
[![Hassfest](https://github.com/redchupa/ha_youtube_kit/actions/workflows/hassfest.yml/badge.svg)](https://github.com/redchupa/ha_youtube_kit/actions/workflows/hassfest.yml)
[![Tests](https://github.com/redchupa/ha_youtube_kit/actions/workflows/test.yml/badge.svg)](https://github.com/redchupa/ha_youtube_kit/actions/workflows/test.yml)
[![Release](https://img.shields.io/github/v/release/redchupa/ha_youtube_kit?label=release)](https://github.com/redchupa/ha_youtube_kit/releases)
[![License](https://img.shields.io/github/license/redchupa/ha_youtube_kit)](LICENSE)

A native Home Assistant custom integration for tracking YouTube watch history, subscribed channels, monthly subscription changes, and recommended videos using cookies.

Runs directly inside Home Assistant without requiring a separate Docker add-on or MQTT broker. Includes automatic Google cookie rotation (`RotateCookies`), brand-channel multi-account collection, and a built-in sidebar panel.

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=redchupa&repository=ha_youtube_kit&category=integration)

## Features

- Daily watch history list and monthly calendar analytics in the sidebar panel (Shorts are excluded from counts).
- Full subscribed channel list (alphabetical or sorted by subscriber count) plus monthly added/removed tracking with mass-drop false-positive protection.
- Automatic cookie rotation roughly every 10 minutes, plus Home Assistant Repairs warning and native Reauth flow if a session expires.
- Native entities: `sensor` (last watched, today count, monthly count, subscriptions, recommended), `binary_sensor` (cookies valid), and `button` (refresh recommended with a 10-minute cooldown).
- One-click import of `yt_history.json` from the legacy `youtube_monitoring_addon` without duplicates.
- **Do not share one cookie file with the add-on.** Both rotate the same Google session (RotateCookies), so one of them gets logged out. Stop the add-on after migrating, or export a separate Incognito session for this integration.
- Optional real-time Userscript ingest via a native Home Assistant webhook ([docs/userscript.example.js](docs/userscript.example.js)).
- Supports 10 languages (English, Korean, Japanese, Chinese, German, French, Spanish, Portuguese, Italian, Dutch).

## Installation & Setup

1. Click the MY HACS badge above or add `https://github.com/redchupa/ha_youtube_kit` (Integration) in HACS, download, and restart Home Assistant.
2. Go to Settings → Devices & Services → Add Integration and select `YouTube Watch Kit`.
3. Open a **Firefox** private window, sign in to YouTube, export `youtube.com` cookies with `Get cookies.txt LOCALLY`, and close the window without signing out. Chrome/Edge on Windows bind Google sessions to the PC (DBSC), so their cookies cannot be refreshed by Home Assistant and expire within hours.
4. Open `YouTube Watch Kit` from the sidebar and click `Update Cookies` to upload or paste your cookies file.

## Security & Rate Limiting

- Cookies are stored only inside `.storage/ha_youtube_kit/cookies.txt` (mode `0600`), never prefilled in options, and redacted from diagnostics and logs.
- Enforces polling floors (60s minimum history, 180s minimum subscriptions, 10-minute manual recommendation refresh cooldown, and 5-minute backoff on HTTP 429).
- Does not store or automate Google username/password login.

## Issues & License

- Issues: <https://github.com/redchupa/ha_youtube_kit/issues>
- License: AGPL-3.0 — [LICENSE](LICENSE)

---

## ☕ Support

If YouTube Watch Kit is useful to you, a coffee helps a lot ☕

<table>
  <tr>
    <td align="center"><b>Toss</b><br/><img src="https://raw.githubusercontent.com/redchupa/ha_youtube_kit/main/images/toss-donation.png" alt="Toss QR" width="200"/></td>
    <td align="center"><b>PayPal</b><br/><img src="https://raw.githubusercontent.com/redchupa/ha_youtube_kit/main/images/paypal-donation.png" alt="PayPal QR" width="200"/></td>
  </tr>
</table>

<p align="center">
  <a href="https://github.com/sponsors/redchupa"><img src="https://img.shields.io/badge/GitHub_Sponsors-❤️-pink?style=for-the-badge&logo=githubsponsors" alt="GitHub Sponsors"></a>
  <a href="https://www.paypal.com/redchupa"><img src="https://img.shields.io/badge/PayPal-donate-00457C?style=for-the-badge&logo=paypal&logoColor=white" alt="PayPal"></a>
</p>

If it worked for you, a ⭐ on the repository helps others find it.

<!-- ai-policy:start -->
## 🛡️ AI use and server protection

This code includes **server-protection logic** (request pacing, delays, cooldowns) so it does not overload YouTube / Google.
Please be kind to YouTube and keep it, also when you copy only part of the code or rewrite it with AI tools. This is a request, not a license term.
[AGENTS.md](AGENTS.md) lists the author's requests for AI coding tools and agents. The license is in [LICENSE](LICENSE) (AGPL-3.0: modified or network-hosted versions must publish their full source).
<!-- ai-policy:end -->
