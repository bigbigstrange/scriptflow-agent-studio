import type { ApiMode, BatchItemState, GenerateBatchPayload } from "./api-client";

export function updateBatch(previous: BatchItemState[], updates: BatchItemState[]) {
  return previous.map(item => updates.find(next => next.architecture_id === item.architecture_id) ?? item);
}

export function retryRequest(original: GenerateBatchPayload, items: BatchItemState[], id: string, mode: ApiMode) {
  if (original.mode !== mode || !original.architecture_ids.includes(id)) return null;
  if (!items.some(item => item.architecture_id === id && item.status === "error")) return null;
  return { ...original, architecture_ids: [id] };
}

// 输入法连续编辑时与最初的热点选题比较，避免一次次改写后仍携带旧新闻。
export function retainsNews(source: string, next: string) {
  const clean = (value: string) => value.replace(/[\s\p{P}]/gu, "").toLowerCase();
  const before = clean(source);
  const after = clean(next);
  if (!before || !after) return false;
  if (after.includes(before) || (after.length >= before.length / 2 && before.includes(after))) return true;
  const fragments = (value: string) => Array.from({ length: value.length - 1 }, (_, i) => value.slice(i, i + 2));
  const seen = new Set(fragments(after));
  return fragments(before).filter(pair => seen.has(pair)).length >= Math.max(1, (before.length - 1) * 0.4);
}

export function checkedChoices(ids: string[], options: { id: string }[]) {
  return [...new Set(ids.filter(id => options.some(option => option.id === id)))];
}

// 只保存当前标签页、当前身份未收到确认的提交编号。请求正文不进幂等记录。
export async function rememberSubmission(account: string, body: string, next: string, storage: Storage) {
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(body));
  const key = "wb.submission/" + account + "/" +
    Array.from(new Uint8Array(hash), n => n.toString(16).padStart(2, "0")).join("");
  const token = storage.getItem(key) || next;
  storage.setItem(key, token);
  return { token, acknowledge: () => {
    try { if (storage.getItem(key) === token) storage.removeItem(key); } catch { /* 存储已被禁用 */ }
  } };
}
