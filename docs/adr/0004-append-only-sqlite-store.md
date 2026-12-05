# 0004 Append-only SQLite Store

Status: accepted (stub; full text in a later ticket)

## Decision

The Store is stdlib sqlite3 in WAL mode with synchronous=FULL, one `events` table, and triggers that raise on UPDATE and DELETE. Current values are folds over events.

## Why

Values a restart must not reset (trading state, breaker trips, spend, fills) must survive and must not be rewritten. Append-only keeps the history that a fold needs.
