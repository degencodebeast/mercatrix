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

// Walk `links.next` from the first page. Returns records in ascending sequence order, the number of pages,
// how many messages were not Mercatrix JSON, and `truncated` when the walk stopped early (page cap or a repeated link).
export async function readTopic({ fetchFn, base, topicId, limit = 100, maxPages = MAX_PAGES }) {
  const root = base.replace(/\/+$/, "");
  let url = `${root}/api/v1/topics/${topicId}/messages?limit=${limit}&order=asc`;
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
    url = next ? new URL(next, root).toString() : null;
  }
  return { records, pages, skipped, truncated };
}
