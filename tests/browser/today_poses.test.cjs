const {test} = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const vm = require("node:vm");

const script = readFileSync("pete_e/static/operator_console.js", "utf8");
const poses = Array.from({length: 8}, (_, i) => `/static/pose-${i}.webp?v=test`);

function openToday(random, localStorage) {
  const requests = [];
  const slot = {
    dataset: {petePoses: poses.join(" ")},
    replaceChildren(image) { this.image = image; },
  };
  vm.runInNewContext(script, {
    document: {
      querySelector: selector => selector === "[data-pete-poses]" ? slot : null,
      querySelectorAll: () => [],
      getElementById: () => null,
      addEventListener() {},
    },
    window: {addEventListener() {}},
    Math: {floor: Math.floor, random: () => random},
    localStorage,
    Image: class {
      set src(url) {
        requests.push(url);
        this.onload();
      }
    },
  });
  assert.equal(requests.length, 1);
  assert.equal(slot.image.alt, "");
  return requests[0];
}

test("all eight local poses are reachable and storage cannot supply a URL", () => {
  const storage = {getItem: () => "https://example.invalid/pose", setItem() {}};
  poses.forEach((pose, index) => {
    assert.equal(openToday((index + 0.5) / poses.length, storage), pose);
  });
});

test("the last displayed pose is excluded on the next visit", () => {
  const saved = new Map();
  const storage = {getItem: saved.get.bind(saved), setItem: saved.set.bind(saved)};
  assert.equal(openToday(0, storage), poses[0]);
  assert.equal(openToday(0, storage), poses[1]);
  assert.equal(openToday(0, storage), poses[0]);
});

test("Today can still show Pete if storage is blocked", () => {
  const blocked = () => { throw new Error("Storage unavailable"); };
  assert.equal(openToday(0.99, {getItem: blocked, setItem: blocked}), poses[7]);
});
