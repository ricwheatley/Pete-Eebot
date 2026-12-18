// Exercise the installed app's sizing guard with synthetic iOS viewport readings.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const vm = require("node:vm");

const script = readFileSync("pete_e/static/talk.js", "utf8");

function openChat(standalone) {
  const size = {height: 894, inset: 62};
  const classes = new Set();
  const changes = new Map();
  const page = {
    classList: {
      add: name => classes.add(name),
      toggle: (name, on) => on ? classes.add(name) : classes.delete(name),
    },
    getBoundingClientRect: () => size,
  };
  const header = {};
  const chat = {
    dataset: {thread: "demo", version: "1"},
    querySelector: () => ({}),
    querySelectorAll: () => [],
  };
  const context = {
    document: {
      documentElement: page,
      querySelector: selector => selector === ".topbar" ? header : chat,
    },
    navigator: {standalone},
    window: {addEventListener: (name, cb) => changes.set(name, cb)},
    screen: {height: 956, width: 440},
    innerWidth: 440,
    getComputedStyle: () => ({getPropertyValue: () => size.inset + "px"}),
    ResizeObserver: class {
      constructor(callback) { this.callback = callback; }
      observe(element) { changes.set(element, this.callback); }
    },
  };
  vm.runInNewContext(script, context);
  return {classes, changes, header, page, size, context};
}

test("Safari tabs keep the shared navigation layout", () => {
  const {classes, changes} = openChat(false);
  assert.equal(classes.size, 0);
  assert.equal(changes.size, 0);
});

test("only compensate a missing top inset on a full-width Home Screen", () => {
  const {classes, changes, header, page, size, context} = openChat(true);
  const fitted = () => classes.has("fill-inset");
  assert(classes.has("talk-standalone") && fitted());
  size.height = 956;
  changes.get(page)();
  assert(!fitted());
  size.height = 618; // A keyboard-sized reduction must never be filled.
  changes.get(page)();
  assert(!fitted());
  size.height = 909;
  changes.get(page)();
  assert(!fitted());
  size.inset = 47; // The header may settle after the viewport changes.
  changes.get(header)();
  assert(fitted());
  context.innerWidth = 320;
  changes.get("pageshow")();
  assert(!fitted());
});
