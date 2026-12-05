# 0006 LLM has stop authority, never trade authority

Status: accepted (stub; full text in a later ticket)

## Decision

The LLM may only turn a Decision into a Hold (Veto review) or a market into a Refuse (rule read). It never starts, enlarges or reprices an order. Any LLM failure counts as Hold.

## Why

A wrong or manipulated LLM answer can then only cost a missed trade, never a bad one.
