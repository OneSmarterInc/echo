// Executes the actual refresh body with controlled network completion order.
import fs from 'node:fs';
import assert from 'node:assert/strict';
const source = fs.readFileSync('frontend/src/Production.tsx', 'utf8');
const body = source.split('  async function refresh() {')[1].split('\n  useEffect')[0];
assert.ok(body);
const baseline = { current: { draft: 'old' } };
const latest = { current: baseline.current };
let finish;
const response = new Promise(resolve => { finish = resolve; });
const refresh = new Function('busy', 'latest', 'baseline', 'changes', 'accept', 'api', 'setError',
  'return async function refresh() {' + body.replace('api<State>', 'api'))(
  { current: false }, latest, baseline,
  (a, b) => JSON.stringify(a) === JSON.stringify(b) ? {} : { draft: b.draft },
  value => { baseline.current = value; latest.current = value; },
  () => response, () => {});
const pending = refresh();
latest.current = { draft: 'unsaved user edit' };
finish({ draft: 'old' });
await pending;
assert.equal(latest.current.draft, 'old');
console.log('CONFIRMED: delayed refresh overwrites an edit made during its request.');
