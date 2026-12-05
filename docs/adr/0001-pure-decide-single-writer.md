# 0001 Pure decide() and single-writer owners

Status: accepted (stub; full text in a later ticket)

## Decision

One tick reads inputs; a pure `decide(MarketView, Policy)` returns Decisions; one RiskGate approves or turns them into Pull; one Executor is the only caller of the order client. Each piece of state has exactly one owner.

## Why

Per-market workers were rejected: the capital cap and the loss stops are account-wide, so every worker would need a shared counter (two owners of one number). Judge-try calls the same pure function with no Executor, so "no order path" is an import fact, not a flag.
