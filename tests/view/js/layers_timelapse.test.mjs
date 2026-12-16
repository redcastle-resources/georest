import { test } from "node:test";
import assert from "node:assert/strict";
import { createStore } from "../../../src/georest/view/static/js/state.js";
import { createLayerEngine } from "../../../src/georest/view/static/js/engine/layers.js";

function fakeMap() {
  const a = [];
  return {
    overlayMapTypes: {
      getLength: () => a.length,
      getAt: (i) => a[i],
      setAt: (i, v) => (a[i] = v),
      push: (v) => a.push(v),
      removeAt: (i) => a.splice(i, 1),
    },
    getZoom: () => 9,
    setZoom() {},
  };
}

// Earth Engine that takes every call and never answers.
const never = new Proxy(function () {}, {
  get: (t, k) => (k === "then" || typeof k === "symbol" ? undefined : never),
  apply: () => never,
  construct: () => never,
});

test("a timelapse turned off while Earth Engine loads is made, and is off", async () => {
  // Two visible timelapses: adding the second turns the first off, before
  // either has its controller.
  const tl = (id) => ({ id, name: id, kind: "timelapse", visible: true, opacity: 1, viz: {}, item: {}, timelapse: {} });
  const store = createStore();
  const first = tl("a");
  store.set({ layers: [first], order: ["a"] });
  let ready;
  const loaded = new Promise((res) => (ready = res));
  const eeLoader = { isReady: () => false, ensure: () => loaded };
  const engine = createLayerEngine(fakeMap(), store, { google: {}, ee: never, eeLoader });
  const a = engine.addLayerToMap(first);
  const second = tl("b");
  store.set({ layers: [{ ...first, visible: false }, second], order: ["b", "a"] });
  const b = engine.addLayerToMap(second);
  ready();
  await Promise.all([a, b]);
  assert.ok(engine.timelapse("a") && engine.timelapse("b"));
  assert.equal(engine.timelapse("a")._visible(), false);
  assert.equal(engine.timelapse("b")._visible(), true);
});
