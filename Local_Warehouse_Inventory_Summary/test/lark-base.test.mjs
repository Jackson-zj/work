import test from "node:test";
import assert from "node:assert/strict";

import { baseCellText, buildLarkArgs } from "../src/lark-base.mjs";

test("background synchronization uses the bot identity", () => {
  assert.deepEqual(buildLarkArgs(["base", "+record-list"]), [
    "base", "+record-list", "--as", "bot", "--format", "json",
  ]);
});

test("baseCellText handles structured Base cell values", () => {
  assert.equal(baseCellText("WD000008"), "WD000008");
  assert.equal(baseCellText([{ text: "WD" }, { text: "000008" }]), "WD000008");
  assert.equal(baseCellText({ name: "TY000001" }), "TY000001");
  assert.equal(baseCellText(null), "");
});
