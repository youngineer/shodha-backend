// The page's helpers without a browser. Each one is compared with the plain, slower way to get the same answer.
import assert from "node:assert/strict";
import { test } from "node:test";

globalThis.matchMedia = () => ({ matches: false, addEventListener() {} });
const { countBy, dateText, plural, timeText, vectorId } = await import("../site/lib.js");

test("dates and numbers read the same as before the formatters were kept", () => {
  for (const iso of ["2026-12-25", "2026-01-02T03:04:05Z", "1999-07-31T23:59:59Z"]) {
    assert.equal(dateText(iso), new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }));
    assert.equal(timeText(iso), new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }));
  }
  assert.equal(dateText(""), "");
  assert.equal(dateText("not a date"), "Invalid Date");
  assert.equal(plural(1, "job"), "1 job");
  assert.equal(plural(12345, "job"), `${(12345).toLocaleString()} jobs`);
});

test("countBy counts lists and single values, most first, then by name", () => {
  const items = [{ s: ["b", "a"] }, { s: ["a", "é"] }, { s: [] }, {}, { s: null }, { s: "b" }, { s: "C" }, { s: 0 }];
  assert.deepEqual(countBy(items, (x) => x.s), [["a", 2], ["b", 2], [0, 1], ["C", 1], ["é", 1]]);
});

test("vectorId keeps <=64-byte ids verbatim and deterministically hashes longer ids", () => {
  assert.equal(vectorId("greenhouse-tenstorrent:5316738007"), "greenhouse-tenstorrent:5316738007");
  assert.equal(vectorId("a".repeat(64)), "a".repeat(64));
  const longId = "ashby-airspace-intelligence.com:a035a6a4-0aee-4611-ae43-d0592995416a";
  const hashed = vectorId(longId);
  assert.equal(hashed, "~f6ca14d14d9260c643917a2617201bb1");
  assert.equal(Buffer.byteLength(hashed, "utf8"), 33);
});
