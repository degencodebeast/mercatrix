// R120: read the HCS topic from the public mirror node. LIVE reads only this (no secret, no key).
// A message is base64 of one JSON record (R5, under 1024 bytes, so never chunked).

const MAX_PAGES = 400;

export function decodeMessage(m) {
  if (typeof m?.message !== "string") return null;
  let text;
  try {
    const bin = atob(m.message);
    text = new TextDecoder("utf-8", { fatal: true }).decode(Uint8Array.from(bin, (c) => c.charCodeAt(0)));
  } catch {
    return null;
  }
  let rec;
  try {
    rec = JSON.parse(text);
  } catch {
    return null;
  }
  if (rec === null || typeof rec !== "object" || Array.isArray(rec)) return null;
  return { seq: Number(m.sequence_number), consensus: String(m.consensus_timestamp), rec };
}

// One message by its topic sequence number (the run's config and identity records, F2). null if it is not a record.
export async function readMessage({ fetchFn, base, topicId, seq }) {
  const res = await fetchFn(`${base.replace(/\/+$/, "")}/api/v1/topics/${topicId}/messages/${seq}`);
  if (!res.ok) throw new Error(`mirror node: message #${seq}: HTTP ${res.status}`);
  return decodeMessage(await res.json());
}

// Read the topic. Three shapes:
//  - default: ascending from message 1 (small topics, tests);
//  - afterSeq: ascending from `sequencenumber=gt:N` (one cheap call per poll);
//  - fromNewest: descending from the newest message until `maxRecords` are held, returned ascending (first load).
// Returns records ascending, the number of pages, how many messages were not Mercatrix JSON, and `truncated` when
// the walk stopped early (page cap or a repeated link). On an ascending walk the records read so far are the OLDEST
// of the gap, so the caller continues from the last one it got: the newest is never dropped, only read later.
export async function readTopic({ fetchFn, base, topicId, limit = 100, maxPages = MAX_PAGES, afterSeq, fromNewest = false, maxRecords = Infinity }) {
  const root = base.replace(/\/+$/, "");
  const order = fromNewest ? "desc" : "asc";
  const since = afterSeq !== undefined && !fromNewest ? `&sequencenumber=gt:${afterSeq}` : "";
  let url = `${root}/api/v1/topics/${topicId}/messages?limit=${limit}&order=${order}${since}`;
  const seen = new Set();
  const records = [];
  let skipped = 0;
  let pages = 0;
  let truncated = false;
  while (url) {
    if (seen.has(url) || pages >= maxPages) {
      truncated = true;
      break;
    }
    seen.add(url);
    const res = await fetchFn(url);
    if (!res.ok) throw new Error(`mirror node: HTTP ${res.status}`);
    const body = await res.json();
    pages += 1;
    for (const m of body.messages ?? []) {
      const d = decodeMessage(m);
      if (d === null) skipped += 1;
      else records.push(d);
    }
    const next = body.links?.next;
    if (fromNewest && records.length >= maxRecords) break;
    url = next ? new URL(next, root).toString() : null;
  }
  if (fromNewest) {
    records.reverse();
    return { records: records.slice(-maxRecords), pages, skipped, truncated };
  }
  return { records, pages, skipped, truncated };
}
