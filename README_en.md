<div align="center">

<img src="./web/app/static/icons/icon-192.png" width="88" alt="Telegram AutoTG Toward" />

# Telegram AutoTG Toward

**Telegram Bot Menu-first self-hosted message forwarding hub with an auxiliary WebUI**

![Version](https://img.shields.io/badge/Version-3.5-0a84ff?style=flat-square)
![BotFirst](https://img.shields.io/badge/Control-Telegram_Bot_Menu-26A5E4?style=flat-square&logo=telegram&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.11+-3776ab?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/Auxiliary-FastAPI_WebUI-009688?style=flat-square&logo=fastapi&logoColor=white)
![Storage](https://img.shields.io/badge/SQLite-Job_Queue-34c759?style=flat-square&logo=sqlite&logoColor=white)
![License](https://img.shields.io/badge/License-GPL--3.0-blue?style=flat-square)

[简体中文](./README.md) · English

[Preview](#preview) · [Features](#features) · [Deployment](#deployment) · [Configuration](#configuration) · [Security](#security)

</div>

---

## Introduction

**Telegram AutoTG Toward (v3.5)** is a self-hosted Telegram forwarding controller centered on **interactive Telegram Bot slash commands and inline Menus**. Binding channels, toggling rule options, managing keywords/replacements, enabling strict source hiding, forwarding discussion comments, and starting backfills all happen directly inside Telegram via `/` commands and `/settings`. The built-in **WebUI** acts as an auxiliary companion for inspecting rule overviews, logs, and dead-letter retries.

> [!NOTE]
> Safe startup default: when `FORWARDING_MODE` is omitted, the container boots in `disabled` mode (without connecting to Telegram) to prevent unintended delivery during initial setup or upgrades.

---

## Preview

### 1. Telegram Bot Command Menu (Annotated)

![Telegram Bot Command Menu Annotated](./docs/screenshots/bot-command-menu.png)

### 2. `/settings` Compact 2-Column Rule Menu (Annotated)

![/settings Compact 2-Column Rule Menu Annotated](./docs/screenshots/bot-settings-menu.png)

### 3. Bot Submenus: AI, Media & Comment Forwarding (Annotated)

![Bot Submenus Annotated](./docs/screenshots/bot-submenus.png)

<details>
<summary>Expand auxiliary view: WebUI Dashboard Overview</summary>

<br />

![Auxiliary WebUI Dashboard](./docs/screenshots/dashboard.png)

</details>

---

## Features

| Module | Capabilities | Operational Boundaries |
| :--- | :--- | :--- |
| **Bot Command & Inline Menus** | Full slash command menu (`/bind`, `/settings`, `/add`, `/replace`, `/backfill`, `/copy_rule`) and instant-save 2-column inline keyboards | `/settings` resolves rules bound to the current target chat, or accepts `/settings <rule_id>` directly |
| **Persistent Job Queue** | Unified SQLite queue for live events and historical backfill (`queued`, `running`, `retry`, `succeeded`, `rejected`, `dead_letter`) | Designed for single-instance SQLite persistence; do not share one writable DB across multiple active containers |
| **Zero-Download Media Policy** | Prohibits disk/memory media downloads for forwardable sources; rewrites copy via Telegram server-side media references | Conflicting download requests (such as external attachment push or AI vision upload) are explicitly rejected with `download_policy` |
| **Privacy & Comment Sync** | Independent hide-source mode, strict video source verification, and zero-download discussion comment forwarding | Media references are never shared across user/bot sessions; the active sender refreshes its own reference |
| **Auxiliary WebUI & Modes** | Three isolated modes (`disabled`, `canary`, `active`) plus an optional FastAPI WebUI for monitoring and dead-letter retries | `canary` must run against isolated copies of the database and session directory |

---

## Deployment

```yaml
services:
  autotgtoward:
    image: leduchuong/telegram_chanel_autotoward:3.5
    container_name: autotgtoward
    restart: always
    ports:
      - "1008:${WEB_PORT:-8000}"
    env_file:
      - .env
    environment:
      - INVITE_CODE=${INVITE_CODE}
      - JWT_SECRET_KEY=${JWT_SECRET_KEY}
      - TZ=${TZ:-Asia/Shanghai}
      - WEB_HOST=0.0.0.0
      - WEB_PORT=${WEB_PORT:-8000}
      - FORWARDING_MODE=${FORWARDING_MODE:-disabled}
      - FORWARD_TEMP_DIR=/app/runtime/temp
    volumes:
      - ./db:/app/db
      - ./logs:/app/logs
      - ./sessions:/app/sessions
      - ./runtime/temp:/app/runtime/temp
      - ./ufb/config:/app/ufb/config
      - ./config:/app/config
```

Start the service:

```bash
cp .env.example .env
# Fill in API_ID, API_HASH, BOT_TOKEN, USER_ID, INVITE_CODE, and JWT_SECRET_KEY
docker compose pull && docker compose up -d
```

---

## Configuration

| Variable | Placeholder | Purpose |
| :--- | :--- | :--- |
| `API_ID` | `12345678` | Telegram application ID |
| `API_HASH` | `your-api-key` | Telegram application hash |
| `BOT_TOKEN` | `your-token` | Telegram Bot token |
| `USER_ID` | `100000000` | Administrator numeric Telegram ID |
| `INVITE_CODE` | `change-me` | Invitation code for auxiliary WebUI registration |
| `JWT_SECRET_KEY` | `change-me` | Secret key used to sign auxiliary WebUI JWT tokens |
| `FORWARDING_MODE` | `disabled` | Runtime mode: `disabled`, `canary`, or `active` |
| `WEB_PORT` | `8000` | Internal auxiliary WebUI port (mapped to host `1008` by default) |

---

## Usage

1. Configure Telegram credentials, set `FORWARDING_MODE=active`, and send `/bind` in the target chat followed by `/settings` to configure rules via the interactive Bot Menu.
2. Optionally open `http://localhost:1008` for the auxiliary WebUI dashboard, logs, and dead-letter retry view.

---

## Security

> [!IMPORTANT]
> Always replace default `INVITE_CODE` and `JWT_SECRET_KEY` values before deployment.

> [!WARNING]
> Place the auxiliary WebUI behind HTTPS and proper access controls if exposed beyond a private network.

---

## License

GPL-3.0. See [LICENSE](./LICENSE) and [Disclaimer](./DISCLAIMER.md).
