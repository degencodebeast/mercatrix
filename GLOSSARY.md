# Mercatrix glossary

An agent that keeps quotes on a thin prediction-market **Venue** by pricing each market from **Reference venues**, after it checks that both settle on the same event.

## People

**Venue team**:
The business that runs a **Venue**: lists markets, resolves them, sets maker rewards. The user and the buyer of the kit.
_Avoid_: venue operator, exchange, platform owner

**Operator**:
Whoever runs the kit: holds the key, funds the account and sets the limits. A **Venue team** or an independent maker.
_Avoid_: user, owner, maker (a maker is a role in the order book)

## Markets and venues

**Venue**:
The thin prediction market where the agent quotes and trades. First venue: Prism Market on Hedera.
_Avoid_: exchange, target market, platform

**Reference venue**:
A deep market whose prices the agent uses to compute the **Fair price** (Polymarket, Kalshi, Deribit options).
_Avoid_: deep venue, source, anchor, oracle

**Price model**:
A **Fair price** built from a spot price feed and a volatility estimate, used when no **Reference venue** lists the event (HBAR, SAUCE). Its **Match class** is always ADJUSTABLE.
_Avoid_: reference venue (for a feed), oracle, model venue

**Mirror venue**:
A venue that resolves by another venue's result (Limitless resolves by Polymarket). It never counts as a **Reference venue**.
_Avoid_: derivative venue, copy venue

**Resolution rules**:
The free text that defines what event a market settles on: data source, reading time, comparison, cancelled clause, resolver.
_Avoid_: terms, description, market text

## Matching

**Identity check**:
The comparison of a **Venue** market's **Resolution rules** with a **Reference venue** market's rules. Its result is a **Match class**.
_Avoid_: rule check, mapping, matching (as a noun)

**Rejected reference**:
A **Reference venue** market whose **Identity check** gives DIFFERENT. It is logged with the clause that differs and adds nothing to the **Fair price**. The **Venue** market may still be quoted from other references; it is not a **Refuse**.
_Avoid_: refused reference, bad match, filtered market

**Match class**:
The result of an **Identity check**: SAME (all fields equal), ADJUSTABLE (differences with a known numeric model), or DIFFERENT (a difference changes the event).
_Avoid_: match score, confidence

## Pricing

**Fair price (F)**:
The agent's estimate of the YES probability of a **Venue** market, from SAME and ADJUSTABLE **Reference venues** only.
_Avoid_: mid, fair value, theo, model price

**Uncertainty (u)**:
How far the **Fair price** may be wrong because of mapping, basis or disagreement between **Reference venues**.
_Avoid_: error, confidence, risk

**Half-spread (delta)**:
The distance from the **Fair price** to each side of a **Quote**.
_Avoid_: margin, edge

## Decisions

**Decision**:
One choice the agent makes about one market, logged with its reason: **Quote**, **Reprice**, **Hold**, **Refuse**, **Pull** or **Take**.
_Avoid_: action, event, signal

**Quote**:
A resting two-sided maker order pair around the **Fair price**.
_Avoid_: post, offer (as a noun for both sides)

**Reprice**:
Cancel and replace a **Quote** because the **Fair price** moved more than half the **Half-spread**.
_Avoid_: refresh, update

**Hold**:
Leave the current **Quote** as it is.
_Avoid_: skip, no-op

**Refuse**:
Do not quote a market, and cite the rule clause or gate that caused it.
_Avoid_: decline, skip, reject

**Pull**:
Cancel all **Quotes** because a risk gate fired (kill switch, stale reference, loss limit).
_Avoid_: halt, stop, kill

**Take**:
Cross a resting order on the **Venue** because it is stale: it is old, and our **Reference venue** price moved past it after we first saw it. A large gap from the **Fair price** alone is a reason to recheck the **Identity check**, not to **Take**.
_Avoid_: snipe, arb, hit

**Seed account**:
An account the **Venue team** uses to place its own starting quotes. The **Operator** lists it, and the agent never **Takes** against it.
_Avoid_: house account, venue maker

## Records

**Record kind**:
The type of one message in the agent's HCS log. Market **Decisions**: quote, reprice, hold, refuse, pull, take. Account records: `state` (a **Trading state** change), `config` (the **Policy hash**, first message of a run and after any policy change), `identity` (the **Agent ID**, posted once).
_Avoid_: event type, message type

**Policy hash**:
The hash of the **Operator**'s limits and lists (including **Seed accounts**). It is posted as a `config` record before any order, so a limit cannot change without a new record.
_Avoid_: config hash, settings hash

**Agent ID**:
The agent's public identifier under the HCS-14 standard (a UAID), computed from fixed agent fields and posted once as an `identity` record. Every **Decision** record carries it.
_Avoid_: identity (alone; it clashes with **Identity check**), DID, agent name

## Review

**Veto review**:
An LLM check of the decision record before a **Take** or the first **Quote** on a market. It returns proceed, or **Hold** with a reason. It can stop an order; it can never start, enlarge or reprice one. Any failure counts as **Hold**.
_Avoid_: approval, sign-off, second opinion

## Risk state

**Trading state**:
The account-wide state of the agent, owned by the risk gate: ACTIVE (approved orders may go out), REDUCING (only orders that shrink inventory) or HALTED (no new orders; cancels allowed; leaves only by re-arm). Each change is logged as a record of kind `state` with its cause tag. It is not a **Decision**.
_Avoid_: mode, status, kill switch (as a state)

**Reduce-only (market)**:
One market quotes only the side that shrinks its inventory, because its inventory is at the per-market limit. It is a market fact shown on that market's **Quote** record, not a **Trading state**.
_Avoid_: REDUCING (for one market), one-sided mode
