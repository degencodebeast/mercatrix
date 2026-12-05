# Dashboard views

Routes: `/` home (view 0), `/board` the live board; hash views `#receipt=<seq>`, `#try`, `#rules=<market>`, `#audit`.

- Header on every view: PAPER or LIVE label, EXPERIMENTAL, NOT_PROVEN_EDGE, AI role sentence, UTC clock, run id (`ri`), Trading state.
- `/status` answering `{"state": "starting"}` shows STARTING and "starting since HH:MM UTC"; after 5 minutes "agent not ticking".
- `drive.py` takes one screenshot per view into `logs/verify/` (home, board, try, rules, audit, starting). The judge-try reader is a recorded fake at the RuleReader port.
- Also shot: `receipt-cut-clause` (R130), `receipt-cancel` (R134), a 2-market board with an HBAR timeline, `stale` (M1: agent ran 10 minutes ago), `starting`. Appended records and status are stand-ins and say so in the red banner.
- Dashboard unit tests: `node --test dashboard/tests/*.test.mjs` (the folder form fails on Node 24).
