// The build default for MIRROR_BASE_URL must equal the Python mainnet value (src/mercatrix/venue/endpoints.py, MIRROR_BASE_URLS).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const py = readFileSync(new URL("../../src/mercatrix/venue/endpoints.py", import.meta.url), "utf8");
const pyMainnet = /"mainnet":\s*"([^"]+)"/.exec(py)?.[1];

test("build-config default mirror equals the Python mainnet mirror", () => {
  assert.ok(pyMainnet, "endpoints.py names a mainnet mirror");
  const build = readFileSync(new URL("../build-config.mjs", import.meta.url), "utf8");
  const dflt = /MIRROR_BASE_URL \?\?\s*"([^"]+)"/.exec(build)?.[1];
  assert.equal(dflt, pyMainnet);
});

test("committed config.js uses the same mirror", () => {
  const cfg = readFileSync(new URL("../config.js", import.meta.url), "utf8");
  assert.equal(/MIRROR_BASE_URL:\s*"([^"]+)"/.exec(cfg)?.[1], pyMainnet);
});
