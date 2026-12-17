# Telegram Direct Forward Without Temp Design

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Ensure Telegram forwarding never downloads media into `/app/temp` when the message can be forwarded directly with `forward_messages`.

**Architecture:** Keep all existing filter checks, but separate "can this message be forwarded directly?" from "should this message pass filters?". Direct forwarding stays allowed when the rule only depends on metadata-based filtering and does not require message rewriting, button injection, or temp-file-backed delivery for Telegram itself.

**Tech Stack:** Python, Telethon, pytest

---

### Task 1: Lock the direct-forward contract with tests

**Files:**
- Create: `tests/test_direct_forward_without_temp.py`
- Modify: `filters/init_filter.py`
- Modify: `filters/media_filter.py`

**Step 1: Write the failing test**

Cover:
- A rule with media duration filtering still qualifies for direct forwarding.
- A directly-forwardable single-media message does not call `download_media`.

**Step 2: Run test to verify it fails**

Run: `pytest tests/test_direct_forward_without_temp.py -q`

Expected: FAIL because the current direct-forward predicate is too narrow.

**Step 3: Write minimal implementation**

Update the direct-forward predicate so it stays enabled for metadata-only filters that do not require Telegram resend.

**Step 4: Run test to verify it passes**

Run: `pytest tests/test_direct_forward_without_temp.py -q`

Expected: PASS

### Task 2: Guard the sender path against temp-file fallback

**Files:**
- Modify: `filters/sender_filter.py`
- Test: `tests/test_direct_forward_without_temp.py`

**Step 1: Extend the failing test**

Cover:
- A directly-forwardable media group uses `forward_messages`.
- No media-group item calls `download_media` for Telegram delivery.

**Step 2: Run test to verify it fails**

Run: `pytest tests/test_direct_forward_without_temp.py -q`

Expected: FAIL if any Telegram delivery path still downloads media.

**Step 3: Write minimal implementation**

Keep the early `forward_messages` branch authoritative for Telegram delivery and avoid fallback to resend logic when direct-forward mode is active.

**Step 4: Run test to verify it passes**

Run: `pytest tests/test_direct_forward_without_temp.py -q`

Expected: PASS

### Task 3: Verify no regression in targeted runtime path

**Files:**
- Modify: `tests/test_direct_forward_without_temp.py`

**Step 1: Run focused verification**

Run: `pytest tests/test_direct_forward_without_temp.py -q`

Expected: PASS

**Step 2: Sync minimal files to runtime and rerun focused verification there**

Run on server: `pytest tests/test_direct_forward_without_temp.py -q`

Expected: PASS
