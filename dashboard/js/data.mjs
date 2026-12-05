// Data loading (R120). PAPER: GET /records + GET /status. LIVE: the mirror node + GET /status.
// A failed read is reported, never replaced by sample data. `starting` is "no data yet", never a live state.
import { readTopic } from "./mirror_reader.mjs";
import { isStarting } from "./model.mjs";

async function getJson(fetchFn, url) {
  const res = await fetchFn(url);
  if (!res.ok) throw new Error(`${url.replace(/^https?:\/\/[^/]+/, "")}: HTTP ${res.status}`);
  return res.json();
}

export async function loadAll(cfg, fetchFn = fetch) {
  const api = (cfg.API_BASE_URL ?? "").replace(/\/+$/, "");
  const out = { mode: cfg.MODE, rows: [], status: null, starting: false, errors: [], truncated: false, records_source: "" };
  const records = async () => {
    if (cfg.MODE === "LIVE") {
      if (!cfg.HCS_TOPIC_ID) throw new Error("LIVE needs HCS_TOPIC_ID in config.js");
      const r = await readTopic({ fetchFn, base: cfg.MIRROR_BASE_URL, topicId: cfg.HCS_TOPIC_ID });
      out.truncated = r.truncated;
      out.records_source = "mirror node";
      return r.records;
    }
    out.records_source = "GET /records";
    return (await getJson(fetchFn, `${api}/records`)).map((x) => ({ seq: x.seq, rec: x.rec }));
  };
  const [rec, st] = await Promise.allSettled([records(), getJson(fetchFn, `${api}/status`)]);
  if (rec.status === "fulfilled") out.rows = rec.value;
  else out.errors.push(String(rec.reason?.message ?? rec.reason));
  if (st.status === "fulfilled") {
    if (isStarting(st.value)) out.starting = true;
    else out.status = st.value;
  } else out.errors.push(String(st.reason?.message ?? st.reason));
  if (out.status && out.status.mode && out.status.mode !== cfg.MODE) {
    out.errors.push(`mode mismatch: this page is set to ${cfg.MODE} but the agent says ${out.status.mode}`);
  }
  return out;
}

// The topic's newest sequence number = the count of messages (first message is #1). Mirror node only.
export async function topicCount(cfg, fetchFn = fetch) {
  if (cfg.MODE !== "LIVE" || !cfg.HCS_TOPIC_ID) return null;
  const body = await getJson(fetchFn, `${cfg.MIRROR_BASE_URL.replace(/\/+$/, "")}/api/v1/topics/${cfg.HCS_TOPIC_ID}/messages?limit=1&order=desc`);
  const n = body.messages?.[0]?.sequence_number;
  return typeof n === "number" ? n : null;
}
