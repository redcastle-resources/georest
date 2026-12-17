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

test("turning on one timelapse while another shows leaves the one turned on showing", async () => {
  const tl = (id, visible) => ({ id, name: id, kind: "tile.timelapse", visible, opacity: 1, viz: {}, timelapse: {},
    item: ["2020", "2021"].map((y) => ({ label: y, url: `https://tiles.test/${id}/${y}/{z}/{x}/{y}.png` })) });
  const google = { Size: class {}, Point: class {}, event: { addListener: () => ({ remove() {} }), trigger() {} } };
  globalThis.document ??= { createElement: () => ({ style: {}, appendChild() {}, remove() {} }) };
  const store = createStore({ layers: [tl("a", false), tl("b", true)], order: ["b", "a"] });
  const engine = createLayerEngine(fakeMap(), store, { google });
  await Promise.all(store.get().layers.map((l) => engine.addLayerToMap(l)));
  await new Promise((res) => setTimeout(res, 20));
  const on = () => store.get().layers.filter((l) => l.visible).map((l) => l.id);
  const loaded = () => store.get().layers.every((l) => l.timelapse.loaded);
  assert.ok(loaded());
  assert.deepEqual(on(), ["b"]);
  const toggle = (id) => store.update((s) => ({ ...s, layers: s.layers.map((l) => (l.id === id ? { ...l, visible: !l.visible } : l)) }), "layer-toggle");
  for (const id of ["a", "b", "a"]) {
    toggle(id);
    assert.deepEqual(on(), [id]);
    for (const l of store.get().layers) assert.equal(engine.timelapse(l.id)._visible(), l.id === id);
  }
  toggle("a");
  assert.deepEqual(on(), []);
});
