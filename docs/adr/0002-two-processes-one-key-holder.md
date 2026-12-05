# 0002 Two processes, one key holder

Status: accepted (stub; full text in a later ticket)

## Decision

Two processes on one host: `agent` (the only holder of the signing key) and `web` (read API and the one-way stop endpoint, no signing key). They share one append-only Store file.

## Why

The public web surface never holds the key. The stop endpoint can only write a stop request; the agent applies it.
