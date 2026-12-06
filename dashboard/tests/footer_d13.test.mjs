// D13: the footer as the design. Every value from the config record, the build config or the records; a missing one is left out.
import { test } from "node:test";
import assert from "node:assert/strict";
import { installFakeDom, textOf, walk } from "./helpers.mjs";

installFakeDom();
const M = await import("../js/model.mjs");
const { renderFooter } = await import("../js/footer.mjs");

const PH = "6b3cb3e4a580b4e83905f54dc19c895c392e9cc50227560962019baf094c3d66";
const run = (config) => ({ config: config ? { seq: 1, rec: config } : null });
const cfgRec = { k: "config", ri: "r1", ph: PH, v: 1, cfg: {} };
const links = (el) => { const out = []; walk(el, (n) => { if (n.tag === "a") out.push([n.attrs.href, textOf(n)]); }); return out; };

test("D13: PAPER footer: rules hash (short, linking to Proof), version, a how-to-read link, no topic", () => {
  const el = renderFooter({ cfg: { MODE: "PAPER", REPO_URL: "" }, run: run(cfgRec) });
  const t = textOf(el);
  assert.ok(t.includes("rules hash 6b3cb3e4") && !t.includes(PH.slice(0, 9)), "the short form only");
  assert.ok(links(el).some(([h, x]) => h === "#proof" && x === "6b3cb3e4"));
  assert.ok(t.includes("version 1"));
  assert.ok(!/EXPERIMENTAL|NOT_PROVEN/.test(t), "no tag text in the footer"); assert.ok(t.includes("No edge is proven. This page shows decisions, not profit.") && t.includes("PAPER data") && t.includes("Built on Hedera") && t.includes("Repo link not set"));
  assert.ok(links(el).some(([h, x]) => h === "#proves" && x === "how to read the board"));
  assert.ok(!/topic/.test(t), "no topic in PAPER");
  assert.ok(!/AI model|trading account/i.test(t), "no field holds the model name or the account, so none is shown");
});

test("D13: LIVE footer adds the topic with its HashScan link (network from the mirror URL)", () => {
  const el = renderFooter({ cfg: { MODE: "LIVE", REPO_URL: "https://example.test/r", HCS_TOPIC_ID: "0.0.123", MIRROR_BASE_URL: "https://mainnet-public.mirrornode.hedera.com" }, run: run(cfgRec) });
  assert.ok(textOf(el).includes("mainnet topic 0.0.123") && textOf(el).includes("Live data"));
  assert.ok(links(el).some(([h, x]) => h === "https://hashscan.io/mainnet/topic/0.0.123" && x === "0.0.123"));
  assert.ok(links(el).some(([h, x]) => h === "https://example.test/r" && x === "Repo"));
  const test = renderFooter({ cfg: { MODE: "LIVE", HCS_TOPIC_ID: "0.0.5", MIRROR_BASE_URL: "https://testnet.mirrornode.hedera.com" }, run: run(cfgRec) });
  assert.ok(textOf(test).includes("testnet topic 0.0.5"));
});

test("D13: a value the sources lack is left out (no config record, no hash, no version, no topic id)", () => {
  const none = textOf(renderFooter({ cfg: { MODE: "PAPER" }, run: run(null) }));
  assert.ok(!/rules hash|version/.test(none));
  const partial = textOf(renderFooter({ cfg: { MODE: "LIVE", MIRROR_BASE_URL: "x" }, run: run({ k: "config", ph: "zz", v: "1" }) }));
  assert.ok(!/rules hash|version|topic/.test(partial), partial);
  assert.ok(partial.includes("No edge is proven"));
});

const LIVE_UAID = "uaid:aid:3Zk8QmR1p9XvYtL2;uid=0;registry=hol;proto=hcs-10;nativeId=hedera:mainnet:0.0.7654321";
const identity = (id) => ({ config: { seq: 1, rec: cfgRec }, identity: { seq: 2, rec: { k: "identity", id } } });

test("topic: 'mainnet' only when the mirror URL names mainnet, 'testnet' only for testnet, else just 'topic' (a default is not data)", () => {
  const f = (mirror) => renderFooter({ cfg: { MODE: "LIVE", HCS_TOPIC_ID: "0.0.9", MIRROR_BASE_URL: mirror }, run: run(cfgRec) });
  assert.ok(textOf(f("https://mainnet-public.mirrornode.hedera.com")).includes("mainnet topic 0.0.9"));
  assert.ok(textOf(f("https://testnet.mirrornode.hedera.com")).includes("testnet topic 0.0.9"));
  for (const url of ["", undefined, "https://mirror.example.test"]) {
    const el = f(url), t = textOf(el);
    assert.ok(/(^|[^a-z])topic 0\.0\.9/.test(t) && !/mainnet topic|testnet topic/.test(t), String(url));
    assert.ok(!links(el).some(([h]) => /hashscan\.io\/[a-z]+\/topic/.test(h)), "no HashScan link for an unnamed network");
  }
  assert.equal(M.networkOfMirror("https://mainnet-public.mirrornode.hedera.com"), "mainnet");
  assert.equal(M.networkOfMirror(""), null);
});

test("accountOfUaid: the account in a LIVE agent id's nativeId; a PAPER id and junk give none", () => {
  assert.deepEqual(M.accountOfUaid(LIVE_UAID), { network: "mainnet", account: "0.0.7654321" });
  assert.deepEqual(M.accountOfUaid("uaid:aid:abc;uid=0;registry=hol;nativeId=hedera:testnet:0.0.12"), { network: "testnet", account: "0.0.12" });
  assert.equal(M.accountOfUaid("uaid:paper:01a24695-a0c6-781e-9209-b148e6492ffc"), null);
  assert.equal(M.accountOfUaid("uaid:aid:abc;nativeId=eip155:1:0xabc"), null);
  assert.equal(M.accountOfUaid(null), null);
  assert.equal(M.accountOfUaid(""), null);
});

test("D13 account: the footer shows the trading account in LIVE (from the identity record, else the status), never in PAPER", () => {
  const live = { MODE: "LIVE", REPO_URL: "", HCS_TOPIC_ID: "0.0.9", MIRROR_BASE_URL: "https://mainnet-public.mirrornode.hedera.com" };
  const el = renderFooter({ cfg: live, run: identity(LIVE_UAID) });
  assert.ok(textOf(el).includes("trading account 0.0.7654321"));
  assert.ok(links(el).some(([h, x]) => h === "https://hashscan.io/mainnet/account/0.0.7654321" && x === "0.0.7654321"));
  const viaStatus = renderFooter({ cfg: live, run: run(cfgRec), status: { uaid: LIVE_UAID } });
  assert.ok(textOf(viaStatus).includes("trading account 0.0.7654321"));
  const paper = renderFooter({ cfg: { ...live, MODE: "PAPER" }, run: identity(LIVE_UAID) });
  assert.ok(!/trading account/.test(textOf(paper)), "hidden in PAPER whatever the id");
  const liveWithPaperId = renderFooter({ cfg: live, run: identity("uaid:paper:01a24695") });
  assert.ok(!/trading account/.test(textOf(liveWithPaperId)), "a PAPER-shaped id names no account");
  assert.ok(!/AI model/i.test(textOf(el)), "the AI model stays out: no data in the records");
});
