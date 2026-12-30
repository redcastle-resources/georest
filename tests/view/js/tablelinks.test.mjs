// A query table's web addresses are links: a feature's "url" (a USGS event
// page) showed as plain text that had to be copied by hand. Only http and
// https become links, opened in a new tab without access to this page.
import { test } from "node:test";
import assert from "node:assert/strict";
import { webLink, tableBody } from "../../../src/georest/view/static/js/ui/output.js";

test("webLink: one http(s) address, nothing else", () => {
  assert.equal(webLink("https://earthquake.usgs.gov/earthquakes/eventpage/uu60363602"), "https://earthquake.usgs.gov/earthquakes/eventpage/uu60363602");
  assert.equal(webLink("http://example.org/a?b=1"), "http://example.org/a?b=1");
  assert.equal(webLink("javascript:alert(1)"), null);
  assert.equal(webLink("data:text/html,<b>x</b>"), null);
  assert.equal(webLink("see https://example.org"), null); // text around it: stays text
  assert.equal(webLink("https://"), null);
  assert.equal(webLink("5.7"), null);
  assert.equal(webLink(null), null);
  assert.equal(webLink(12), null);
});

// Just enough of a DOM for tableBody.
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.className = ""; this.textContent = ""; }
  append(...n) { this.children.push(...n); }
  appendChild(n) { this.children.push(n); return n; }
}
globalThis.document = { createElement: (tag) => new Node(tag) };

const cells = (body) => body.children[0].children[0].children.map((tr) => tr.children[1]);

test("a url row is a link that opens in a new tab; other rows stay text", () => {
  const url = "https://earthquake.usgs.gov/earthquakes/eventpage/uu60363602";
  const body = tableBody({ data: { rows: [["magnitude", "5.7"], ["url", url], ["note", "javascript:alert(1)"]] }, meta: "" });
  const [mag, link, note] = cells(body);
  assert.equal(mag.textContent, "5.7");
  assert.equal(mag.children.length, 0);
  const a = link.children[0];
  assert.equal(a.tag, "a");
  assert.equal(a.href, url);
  assert.equal(a.textContent, url);
  assert.equal(a.target, "_blank");
  assert.equal(a.rel, "noopener noreferrer");
  assert.equal(note.children.length, 0);
  assert.equal(note.textContent, "javascript:alert(1)");
});

test("no rows: the meta line, as before", () => {
  const body = tableBody({ data: { rows: [] }, meta: "No features here" });
  assert.equal(body.children[0].textContent, "No features here");
});
