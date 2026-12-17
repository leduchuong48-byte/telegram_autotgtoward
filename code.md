# AutoTG Toward v4 Architecture

## Runtime

`main.py` initializes the SQLite schema and FastAPI control plane first. Telegram clients are started according to `FORWARDING_MODE`:

- `disabled`: Web and database only.
- `canary`: Telegram capture into an isolated database, with no delivery worker.
- `active`: capture, durable worker, Bot handlers, schedulers, and chat cache updates.

All Telethon event handlers are owned by the process-wide `ListenerRegistry`. Recovery unregisters the full registry before reconnecting, preventing duplicate handlers.

## Forwarding Jobs

The live listener and standard backfill both call `ForwardingRuntime.enqueue`. The SQLite store owns deduplication and creates stable random IDs before delivery.

Job lifecycle:

1. `queued`: accepted and durable.
2. `running`: exclusively claimed by the worker.
3. `retry`: transient failure with a future attempt time.
4. `succeeded`: Telegram delivery completed and a receipt was written.
5. `rejected`: a deterministic rule filter blocked the message and a terminal receipt was written.
6. `dead_letter`: retry budget exhausted; operators can inspect and requeue it.

On startup, interrupted `running` jobs return to the queue. A receipt is never created before delivery succeeds or a deterministic filter rejects the message.

## Telegram Delivery

The worker reloads the rule and source message for each job. Native forwarding uses persisted MTProto random IDs so retries do not create duplicate Telegram messages.

Rules that preserve the original content use Telegram native forwarding and do not materialize media. Rules that rewrite content, add metadata, run AI transformations, or deliver attachments to external push services use the rebuild path and temporary files under `runtime/temp`.

## Backfill

Standard history backfill scans Telegram history and enqueues the same durable jobs as live events. It does not invoke the sender directly and does not write receipts. Progress reports distinguish scanned, queued, duplicate, and enqueue-failed counts.

The specialized video-forward workflow retains its existing selection semantics and is only available in `active` mode.

## Database Migration

`storage/migrate_v4.py` performs a side-by-side migration:

- opens the source database read-only;
- copies it to a new target database;
- removes retired feed-specific tables and columns;
- creates forwarding jobs, receipts, and migration metadata;
- converts legacy dedup rows into assumed-success receipts;
- validates foreign keys before committing.

Production cutover must always migrate a final SQLite backup into a new file and keep the old file for rollback.

## Operations

The system API exposes runtime mode, listener counts, job counts, dead letters, and manual retry. A shadow container must use copied database, config, and session directories on a different host port. Only one container may use the production writable state.
