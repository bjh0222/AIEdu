// ReaderTarget/URI pure-function regression; browser behavior remains covered by Playwright.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { Script } from "node:vm";
import ts from "typescript";

const source = readFileSync(new URL("../lib/v2/reader-core.ts", import.meta.url), "utf8");
const output = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } });
const loaded = { exports: {} };
new Script(`(function(require,module,exports){${output.outputText}\n})`).runInThisContext()(() => ({}), loaded, loaded.exports);
const {
  safeDecodeURIComponent,
  encodeReaderTargetHref,
  decodeReaderTargetHref,
  resolveWikiLinks,
  READER_INVALID_HREF_PREFIX,
  READER_MISSING_HREF_PREFIX,
} = loaded.exports;

assert.equal(safeDecodeURIComponent("%E6%96%B9%E6%B3%95"), "方法");
assert.equal(safeDecodeURIComponent("bad%ZZ"), null);
assert.equal(decodeReaderTargetHref("#reader-target:%ZZ"), null);
assert.equal(decodeReaderTargetHref("#reader-target:not-json"), null);
assert.equal(decodeReaderTargetHref(encodeReaderTargetHref({ unitId: "" })), null);

const roundTrip = { unitId: "unit-two", headingId: "方法" };
assert.deepEqual(decodeReaderTargetHref(encodeReaderTargetHref(roundTrip)), roundTrip);

const targets = new Map([
  ["方法", { unitId: "decoded-unit", headingId: "方法" }],
  ["%E6%96%B9%E6%B3%95", { unitId: "raw-unit", headingId: "raw-heading" }],
]);
const encoded = resolveWikiLinks("[[%E6%96%B9%E6%B3%95|编码目标]]", targets).text;
const encodedHref = encoded.match(/\]\((#[^)]+)\)/)?.[1];
assert.ok(encodedHref);
assert.deepEqual(decodeReaderTargetHref(encodedHref), { unitId: "raw-unit", headingId: "raw-heading" });

const decodedOnly = new Map([["方法", { unitId: "unit-two", headingId: "方法" }]]);
const decodedHref = resolveWikiLinks("[[%E6%96%B9%E6%B3%95]]", decodedOnly).text.match(/\]\((#[^)]+)\)/)?.[1];
assert.deepEqual(decodeReaderTargetHref(decodedHref), { unitId: "unit-two", headingId: "方法" });

const invalid = resolveWikiLinks("[[坏%ZZ]]", new Map()).text;
assert.ok(invalid.includes(READER_INVALID_HREF_PREFIX));
const missing = resolveWikiLinks("[[不存在]]", new Map()).text;
assert.ok(missing.includes(READER_MISSING_HREF_PREFIX));

console.log("ReaderTarget: safe decode, raw-key priority, encoded lookup, invalid/missing degradation passed");
