# 0005 No post-only flag; would_cross book check

Status: accepted (stub; full text in a later ticket)

## Decision

The venue offers no post-only flag. Before each send, the Executor reads the book and refuses an order that would cross (YES-equivalent prices).

## Why

A maker must never take by accident. Without a venue flag, a fresh book check before each send is the guard.
