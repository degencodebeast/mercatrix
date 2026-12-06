// The judge path on the home page: three numbered cards in a row (design). A card is a number tile, a title and one line of detail (the link).
import { h } from "./dom.mjs";

export const JUDGE_TITLES = ["Watch a live decision", "Check it on Hedera", "Try to trick it"];

export function judgeCard(n, ...detail) {
  return h("li", { class: "jcard", "data-step": String(n) },
    h("span", { class: "jnum", "aria-hidden": "true" }, String(n)),
    h("div", { class: "jbody" }, h("b", { class: "jtitle" }, JUDGE_TITLES[n - 1]), h("div", { class: "jsub" }, ...detail)));
}
