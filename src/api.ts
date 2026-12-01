import type { State } from "./model";

let csrfToken = "";
export async function api<T>(path: string, data?: unknown): Promise<T> {
  const response = await fetch(`/api/${path}/`, {
    method: data === undefined ? "GET" : "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
    ...(data === undefined ? {} : { body: JSON.stringify(data) }),
  });
  const result = await response
    .json()
    .catch(() => ({ detail: "The server returned an unexpected response." }));
  if (!response.ok)
    throw new Error(
      typeof result.detail === "string"
        ? result.detail
        : JSON.stringify(result),
    );
  if (result.csrfToken) csrfToken = result.csrfToken;
  return result as T;
}

const fields = [
  "senders",
  "groups",
  "templates",
  "campaigns",
  "accounts",
  "suppression",
  "conversations",
] as const;
export function changes(before: State, after: State): Record<string, unknown> {
  const patch: Record<string, unknown> = {};
  for (const field of fields) {
    const old = new Map(
      (before[field] as unknown as Record<string, unknown>[]).map((row) => [
        row.id || row.email,
        JSON.stringify(row),
      ]),
    );
    const changed = (
      after[field] as unknown as Record<string, unknown>[]
    ).filter((row) => JSON.stringify(row) !== old.get(row.id || row.email));
    if (changed.length) patch[field] = changed;
  }
  if (JSON.stringify(before.draft) !== JSON.stringify(after.draft))
    patch.draft = after.draft;
  return patch;
}

export function mergePending(
  server: State,
  pending: Record<string, unknown>,
): State {
  const result = { ...server };
  for (const field of fields) {
    const items = pending[field] as Record<string, unknown>[] | undefined;
    if (!items) continue;
    const map = new Map(
      (server[field] as unknown as Record<string, unknown>[]).map((row) => [
        row.id || row.email,
        row,
      ]),
    );
    for (const row of items) map.set(row.id || row.email, row);
    Object.assign(result, { [field]: [...map.values()] });
  }
  if ("draft" in pending) result.draft = pending.draft as State["draft"];
  return result;
}
