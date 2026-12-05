"""Runs tests/pttanswer.test.ts against src/pttanswer.ts (job 990): TypeScript transpiles both to .mjs, Node runs them."""
import os
import subprocess
import sys
import tempfile

here = os.path.dirname(os.path.abspath(__file__))
repo = os.path.abspath(os.path.join(here, ".."))
d = tempfile.mkdtemp()
JS = r"""
const ts = require(process.argv[1] + "/node_modules/typescript");
const fs = require("fs");
const out = process.argv[2];
for (const [src, dst] of [["src/pttanswer.ts", "pttanswer.mjs"], ["tests/pttanswer.test.ts", "pttanswer.test.mjs"]]) {
  const code = fs.readFileSync(process.argv[1] + "/" + src, "utf8");
  const js = ts.transpileModule(code, { compilerOptions: { module: ts.ModuleKind.ES2022, target: ts.ScriptTarget.ES2022 } }).outputText;
  fs.writeFileSync(out + "/" + dst, js.replace("./pttanswer.ts", "./pttanswer.mjs"));
}
"""
subprocess.run(["node", "-e", JS, repo, d], check=True)
sys.exit(subprocess.run(["node", os.path.join(d, "pttanswer.test.mjs")]).returncode)
