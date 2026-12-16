import test from "node:test";
import assert from "node:assert/strict";
import { File } from "node:buffer";
import { prepareAttachment } from "../src/state/prepareAttachment.js";

for (const [hex, name, type, expected, mime] of [
  ["89504e470d0a1a0a", "test.jpg", "image/jpeg", "test.png", "image/png"],
  ["ffd8ffe0", "test.png", "image/png", "test.jpg", "image/jpeg"],
  ["ffd8ffe0", "test.jpeg", "", "test.jpeg", "image/jpeg"],
]) {
  test("normalize " + name, async () => {
    const before = new File([Buffer.from(hex, "hex")], name, {type});
    const after = await prepareAttachment(before);
    assert.equal(after.name, expected);
    assert.equal(after.type, mime);
    assert.deepEqual(await after.arrayBuffer(), await before.arrayBuffer());
  });
}
test("unknown bytes are rejected", async () => {
  await assert.rejects(prepareAttachment(new File(["not an image"], "test.png")), /无法识别/);
});
