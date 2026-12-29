import assert from "node:assert/strict";
import test from "node:test";
import { rememberSubmission, checkedChoices, retainsNews, retryRequest, updateBatch } from "../src/lib/workbench-flow.ts";

test("选择仅保留本风格有效讲法，尊重空选和多选顺序", () => {
  const options = [{ id: "a" }, { id: "b" }];
  assert.deepEqual(checkedChoices([], options), []);
  assert.deepEqual(checkedChoices(["b", "a", "b", "missing"], options), ["b", "a"]);
});

test("热点选题小幅润色保留关联，清空或整体换题解除关联", () => {
  const source = "今年新能源车值不值得买？";
  assert.ok(retainsNews(source, "今年的新能源车，到底值不值得买？"));
  assert.equal(retainsNews(source, "今年留学选校有哪些误区"), false);
  assert.equal(retainsNews(source, ""), false);
});

test("三篇一篇失败，重试只提交失败项，保留其余结果和原顺序", () => {
  const original = { topic: "示例", mode: "mock", ip_profile_id: "general_creator", architecture_ids: ["a","b","c"] };
  const items = original.architecture_ids.map(id => ({
    architecture_id: id, status: id === "b" ? "error" : "done", script: id === "b" ? null : { body: id },
  }));
  assert.deepEqual(retryRequest(original, items, "b", "mock"), { ...original, architecture_ids: ["b"] });
  assert.equal(retryRequest(original, items, "a", "mock"), null);
  assert.equal(retryRequest({ ...original, mode: "live" }, items, "b", "mock"), null);
  const pending = updateBatch(items, [{ architecture_id: "b", status: "queued" }]);
  assert.equal(retryRequest(original, pending, "b", "mock"), null);
  const done = updateBatch(pending, [{ architecture_id: "b", status: "done", script: { body: "b" } }]);
  assert.equal(done[0], items[0]);
  assert.equal(done[2], items[2]);
  assert.deepEqual(done.map(item => item.script.body), ["a", "b", "c"]);
});

test("响应丢失后刷新沿用编号，区分账号、选题和已确认的新生成", async () => {
  const data = new Map();
  const storage = { getItem: key => data.get(key), setItem: (key, v) => data.set(key, v), removeItem: key => data.delete(key) };
  const submit = (account, body, next) => rememberSubmission(account, body, next, storage);
  const first = await submit("a", "选题", "first");
  assert.equal((await submit("a", "选题", "again")).token, "first");
  assert.equal((await submit("b", "选题", "peer")).token, "peer");
  assert.equal((await submit("a", "其他", "other")).token, "other");
  assert.ok(!JSON.stringify([...data]).includes("选题"));
  first.acknowledge();
  assert.equal((await submit("a", "选题", "new")).token, "new");
});
