# 0003 Plain anthropic SDK, no agent framework

Status: accepted (stub; full text in a later ticket)

## Decision

The LLM is reached through one adapter module (`llm`) on the plain `anthropic` SDK. It implements two ports from `domain`: RuleReader and VetoReviewer.

## Why

Two narrow, schema-checked calls do not need an agent framework. Fewer dependencies, and the fail-closed rules stay in our code.
