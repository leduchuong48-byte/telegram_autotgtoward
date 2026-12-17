# AutoTG Toward Bot Operations

The WebUI is the primary administration surface. Bot commands remain available in `active` mode for quick rule and runtime operations.

## Common Commands

- `/start`: open the main Bot menu.
- `/help`: show available commands.
- `/bind`: bind the current source chat.
- `/forward`: configure or trigger forwarding actions.
- `/list`: list forwarding rules.
- `/settings`: edit rule settings.
- `/backfill`: enqueue historical messages for a rule.
- `/backfill_status`: inspect a running backfill scan.
- `/backfill_stop`: stop the current backfill scan.

The exact command set shown by Telegram is registered by `main.py`. WebUI rule CRUD and status APIs remain available when Bot controls are not used.

## Safety Model

- Commands that can send messages are available only in `FORWARDING_MODE=active`.
- Standard backfill enqueues durable jobs and does not bypass the worker.
- Duplicate events are rejected by job or receipt uniqueness.
- Failed jobs retry automatically and move to dead letter after the retry budget is exhausted.
- Telegram sessions should be reset only when credentials change or the session is known to be invalid.

## WebUI Operations

Use the WebUI for rule creation, source/target selection, filtering, enable/disable, Telegram setup, logs, runtime status, dead-letter inspection, and retry. The external port is `1008` by default.
