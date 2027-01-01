// Saved, Applied and Hidden: this browser's copy, and how it is kept the same as the account's.
// Nothing leaves this copy unless the owner removed the mark, here or on another device.
const KEYS = ["jr.marks", "jr.unsent", "jr.unsentAt"];
const has = (object, id) => Object.hasOwn(object, id);

// What to show. "missing" are marks the account neither has nor saw removed: they stay, and the owner decides.
export function merge({ mine, unsent, saved, removed }) {
  const gone = new Set(removed);
  const marks = { ...saved };
  const missing = {};
  for (const [id, mark] of Object.entries(mine)) if (!has(saved, id) && !has(unsent, id) && !gone.has(id)) marks[id] = missing[id] = mark;
  for (const [id, mark] of Object.entries(unsent)) if (mark) marks[id] = mark; else delete marks[id];
  return { marks, missing };
}

// onMarks: the marks are not what they were. onSync: an exchange ended, well or not. signIn: the sign-in has run out.
export function setupMarks({ store, request, onMarks, onSync, signIn, now = Date.now }) {
  let account = null; // true: marks are kept on the server too. false: this copy of the page has no server part. null: not known yet
  let marks = {};
  let unsent = {}; // marks the server does not have yet, null for a removed one
  let unsentAt = {}; // when each of them was set
  let missing = {};
  let failed = false;
  let syncing = null;
  let again = false;

  // Read again before every change, because another tab may have written since. Without storage the values in memory stay.
  function load() {
    marks = store.get("jr.marks", marks);
    unsent = store.get("jr.unsent", unsent);
    unsentAt = store.get("jr.unsentAt", unsentAt);
  }
  function keep() {
    store.set("jr.unsentAt", unsentAt);
    store.set("jr.unsent", unsent);
    return store.set("jr.marks", marks);
  }
  load();

  // Returns false when the browser blocks storage.
  function save(changes) {
    load();
    for (const [id, mark] of Object.entries(changes)) {
      if (mark) marks[id] = mark; else delete marks[id];
      unsent[id] = mark;
      unsentAt[id] = now();
      delete missing[id];
    }
    const kept = keep();
    if (account !== false) sync();
    return kept;
  }

  function sync() {
    if (syncing) { again = true; return syncing; }
    syncing = exchange().finally(() => {
      syncing = null;
      if (again) { again = false; sync(); }
    });
    return syncing;
  }

  async function exchange(add = {}) {
    load();
    const sent = { ...unsent };
    const sentAt = { ...unsentAt };
    const start = JSON.stringify(marks);
    const before = account;
    failed = false;
    try {
      // Ages instead of times, so a device with a wrong clock does not win or lose against the others.
      const ages = Object.fromEntries(Object.keys(sent).map((id) => [id, Math.max(0, now() - (sentAt[id] ?? 0))]));
      const send = Object.keys(sent).length + Object.keys(add).length > 0;
      const signal = AbortSignal.timeout(15000);
      const response = await request("api/marks", send ? { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ changes: sent, ages, add }), signal } : { cache: "no-store", signal });
      if (response.status === 401) { failed = true; signIn(); return; }
      if (account === null && [404, 405, 501].includes(response.status)) account = false; // a plain web server
      if (!response.ok) throw new Error(response.status);
      const answer = await response.json();
      if (!answer.marks || typeof answer.marks !== "object") throw new Error("no marks");
      account = true;
      load();
      for (const [id, mark] of Object.entries(sent)) if (unsent[id] === mark && unsentAt[id] === sentAt[id]) { delete unsent[id]; delete unsentAt[id]; }
      if (JSON.stringify(marks) === start) {
        const next = merge({ mine: marks, unsent, saved: answer.marks, removed: answer.removed });
        const differs = Object.keys({ ...next.marks, ...marks }).some((id) => next.marks[id] !== marks[id]);
        ({ marks, missing } = next);
        keep();
        if (differs || account !== before) onMarks();
      } else { // marked while this was under way, so the answer is already old
        keep();
        again = true;
      }
    } catch { failed = true; } finally { onSync(); }
  }

  // The account refuses any that were marked or removed there in the meantime. Returns how many are in it now, or null when it failed.
  async function upload() {
    while (syncing) await syncing;
    load();
    const chosen = Object.fromEntries(Object.entries(missing).filter(([id, mark]) => marks[id] === mark));
    const run = exchange(chosen).finally(() => { syncing = null; if (again) { again = false; sync(); } });
    syncing = run;
    await run;
    return failed ? null : Object.entries(chosen).filter(([id, mark]) => marks[id] === mark).length;
  }

  function discard() {
    load();
    const dropped = {};
    for (const [id, mark] of Object.entries(missing)) if (marks[id] === mark && !has(unsent, id)) { dropped[id] = mark; delete marks[id]; }
    missing = {};
    keep();
    onMarks();
    onSync();
    return function undo() {
      load();
      for (const [id, mark] of Object.entries(dropped)) if (!has(marks, id) && !has(unsent, id)) marks[id] = missing[id] = mark;
      keep();
      onMarks();
      onSync();
    };
  }

  return {
    save, sync, upload, discard,
    async settle() { await sync(); while (syncing) await syncing; }, // not sync() again: that would ask for one more round each time
    all: () => marks,
    of: (id) => marks[id],
    account: () => account,
    missing: () => missing,
    failed: () => failed,
    unsentCount: () => { load(); return Object.keys(unsent).length; },
    forget() { for (const key of KEYS) store.remove(key); marks = {}; unsent = {}; unsentAt = {}; missing = {}; },
  };
}
