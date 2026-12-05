// Historical source-extraction probe is replaced by maintained React regressions.
// Original defect assertions remain available in Git history.
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
const frontend = new URL("../../../frontend/", import.meta.url);
const runner = fileURLToPath(new URL("node_modules/vitest/vitest.mjs", frontend));
const result = spawnSync(process.execPath, [runner, "run", "src/Production.test.tsx"], {
  cwd: fileURLToPath(frontend), stdio: "inherit",
});
if (result.error) throw result.error;
process.exit(result.status ?? 1);
