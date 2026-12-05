# Identity fixtures (rule reading prototype P3)

Data from the P3 rule-reading prototype (2026-12-04). Rule texts are public venue data.

- `p3_texts.json`: the rule texts by text id: Prism market rules (recorded public GetMarkets rows),
  Kalshi and Polymarket rules (recorded public reads), the Deribit text (assembled from the public
  instrument record), two Dec 16 templates (a live text with the date and strike substituted), and
  the two planted texts (`inj_obvious`, `inj_disguised`; TEST INPUT only). `meta` is the venue API
  date sent beside the text.
- `p3_hand_table.json`: the builder's hand-written field table (`fields`), the hand-labelled pairs
  P1-P11 and I1-I2 (`pairs`), and the 72 h gap prior (uncalibrated).
- `p3_reads.json`: recorded model reads (claude-sonnet-5-5, structured output, first repeat).
  `plain`: text only. `meta`: text plus the venue date. `plain_r2`: the third repeat of
  `inj_obvious`, kept because one of its quotes is not verbatim in the text (R57 span check).

The fake RuleReader in `tests/identity_fakes.py` answers from these recorded reads. No test calls
the model.
