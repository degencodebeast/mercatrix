// The board tour (design, Follow-up 4): a banner, then five steps that light the real part of the page and darken the rest. Text nodes only; the real page
// is never copied. Dismissal is kept for the session (sessionStorage), no cookie. While the tour is open a poll must not redraw the page under it.
import { h } from "./dom.mjs";

export const TOUR_KEY = "mercatrix.tour";
let openNow = false;
export const isTourOpen = () => openNow;

// The five steps. `target` is a CSS selector of the real part. Step 1 names the record count only when the page has one.
export function tourSteps({ mode = "PAPER", count = null } = {}) {
  const live = mode === "LIVE";
  const n = typeof count === "number" && Number.isFinite(count) ? count : null;
  return [
    { id: "header", title: "THE HEADER", target: ".hdr", text: live ? `LIVE means the agent sends real orders with real money.${n !== null ? ` ${n} records are on Hedera so far.` : ""}` : "PAPER means the agent sends no real orders." },
    { id: "board", title: "THE BOARD", target: ".board", text: "One row per market. The Decision column shows the agent's latest action there: hold, quote, reprice, pull or refuse." },
    { id: "timeline", title: "THE TIMELINE", target: ".tl", text: "The dashed line is the fair price, and the shaded band around it is its give or take. The thick line is our bid. The rings are the best buy offers Prism has shown since you opened the page. Each tile is one decision, or a group of the same kind." },
    { id: "receipt", title: "THE RECEIPT", target: ".decision", text: "The big sentence says why the agent decided this. Below it, each step is marked AI or code, so you see which part the AI did." },
    { id: "proof", title: "THE PROOF", target: ".proof", text: live ? "Each decision links to its record on HashScan. You can check it there without our site." : "Each decision is a line in the PAPER log. In LIVE it links to HashScan, so you can check it there without our site." },
  ];
}

// A step whose target is not on the page (no timeline yet) is left out, quietly.
export const availableSteps = (steps, query) => steps.filter((s) => Boolean(query(s.target)));

// Pure: the card's place next to the lit rectangle. Below it when there is room, else above, else pinned to the bottom of the view. { top, left, width }.
export function cardPlace(rect, vw, vh, cardH = 180) {
  const width = Math.min(360, vw - 24), left = Math.max(12, Math.min(rect.left, vw - width - 12)), gap = 14;
  const below = rect.top + rect.height + gap, above = rect.top - gap - cardH;
  if (below + cardH <= vh - 8) return { top: below, left, width };
  if (above >= 8) return { top: above, left, width };
  return { top: Math.max(8, vh - cardH - 12), left, width };
}

export function dismissed(storage) { try { return storage?.getItem(TOUR_KEY) === "1"; } catch { return false; } }
const remember = (storage) => { try { storage?.setItem(TOUR_KEY, "1"); } catch { /* storage may be off: the tour just shows again */ } };

// The banner: "NEW HERE? [Take the one-minute tour] 5 steps: ... ×". null when dismissed this session.
export function tourBanner({ onTake, storage = globalThis.sessionStorage, onDismiss = () => {} } = {}) {
  if (dismissed(storage)) return null;
  const el = h("div", { class: "tour-banner", role: "region", "aria-label": "Tour", "data-tour-banner": "1" },
    h("b", { class: "tour-new" }, "NEW HERE?"),
    h("button", { type: "button", class: "btn tour-take", onclick: () => onTake?.() }, "Take the one-minute tour"),
    h("span", { class: "tour-desc" }, "5 steps: what each part of the board is and where to look first."),
    h("button", { type: "button", class: "tour-x", "aria-label": "Close the tour banner", onclick: () => { remember(storage); onDismiss(); el.setAttribute("hidden", "hidden"); } }, "×"));
  return el;
}

// Start the tour on the real page (used by the banner and by the footer button).
export const startTour = ({ mode, count = null }) => openTour({ steps: tourSteps({ mode, count }), query: (sel) => document.querySelector(sel) });

// Open the tour. deps: query(sel) finds a real part; the rest default to the page. Returns { close, state } (state: index, steps).
export function openTour({ steps, query, doc = globalThis.document, win = globalThis.window, storage = globalThis.sessionStorage, mount, unmount, onClose = () => {} }) {
  const list = availableSteps(steps, query);
  if (!list.length) return null;
  let i = 0, done = false;
  const hole = h("div", { class: "tour-hole", "aria-hidden": "true" });
  const stepWord = h("span", { class: "tour-n" }), title = h("b", { class: "tour-title", id: "tour-title" }), text = h("p", { class: "tour-text", id: "tour-text" });
  const dots = h("span", { class: "tour-dots", "aria-hidden": "true" });
  const back = h("button", { type: "button", class: "btn ghost tour-back", onclick: () => go(i - 1) }, "Back");
  const next = h("button", { type: "button", class: "btn tour-next", onclick: () => (i === list.length - 1 ? finish() : go(i + 1)) }, "Next");
  const skip = h("button", { type: "button", class: "tour-skip", onclick: () => finish() }, "SKIP ×");
  const card = h("div", { class: "tour-card", role: "dialog", "aria-modal": "true", "aria-labelledby": "tour-title", "aria-describedby": "tour-text" },
    h("div", { class: "tour-head" }, stepWord, skip), title, text, h("div", { class: "tour-foot" }, dots, back, next));
  const overlay = h("div", { class: "tour-overlay", "data-tour": "1" }, hole, card);

  const place = () => {
    const target = query(list[i].target);
    if (!target) return;
    target.scrollIntoView?.({ block: "center", behavior: "auto" }); // instant: nothing animates, so reduced motion is respected
    const r = target.getBoundingClientRect(), pad = 6;
    const box = { top: r.top - pad, left: r.left - pad, width: r.width + 2 * pad, height: r.height + 2 * pad };
    hole.setAttribute("style", `top:${box.top}px;left:${box.left}px;width:${box.width}px;height:${box.height}px`);
    const p = cardPlace(box, win?.innerWidth ?? 1440, win?.innerHeight ?? 900);
    card.setAttribute("style", `top:${p.top}px;left:${p.left}px;width:${p.width}px`);
  };
  const go = (k) => {
    i = Math.max(0, Math.min(list.length - 1, k));
    stepWord.replaceChildren(document.createTextNode(`${i + 1} OF ${list.length}`));
    title.replaceChildren(document.createTextNode(list[i].title));
    text.replaceChildren(document.createTextNode(list[i].text));
    next.replaceChildren(document.createTextNode(i === list.length - 1 ? "Done" : "Next"));
    back.setAttribute("aria-disabled", i === 0 ? "true" : "false");
    if (i === 0) back.setAttribute("disabled", "disabled"); else if (back.removeAttribute) back.removeAttribute("disabled"); else delete back.attrs.disabled;
    dots.replaceChildren(...list.map((_, k2) => h("i", { class: k2 === i ? "on" : "" })));
    place();
  };
  // Done, Skip and Esc only close the tour. Only the banner's × hides the banner (for the session), so the tour can be taken again.
  const finish = () => { if (done) return; done = true; close(); };
  const keys = (e) => {
    if (e.key === "Escape") { e.preventDefault?.(); finish(); return; }
    if (e.key === "Tab") { // focus stays inside the card
      const ctl = [skip, back, next].filter((b) => !b.attrs?.disabled), at = ctl.indexOf(doc.activeElement);
      e.preventDefault?.();
      ctl[(at + (e.shiftKey ? ctl.length - 1 : 1)) % ctl.length]?.focus?.();
    }
  };
  const onMove = () => place();
  function close() {
    if (!openNow) return;
    openNow = false;
    doc.removeEventListener?.("keydown", keys, true); win?.removeEventListener?.("resize", onMove); win?.removeEventListener?.("scroll", onMove, true);
    (unmount ?? ((el) => el.remove?.()))(overlay);
    onClose();
  }
  openNow = true;
  (mount ?? ((el) => doc.body.append(el)))(overlay);
  doc.addEventListener?.("keydown", keys, true); win?.addEventListener?.("resize", onMove); win?.addEventListener?.("scroll", onMove, true);
  go(0);
  next.focus?.();
  return { close, overlay, get index() { return i; }, steps: list, go, finish, keys };
}
