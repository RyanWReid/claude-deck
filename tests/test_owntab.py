"""Runs tests/owntab.test.ts against src/owntab.tsx: the repo's TypeScript transpiles both to .mjs, Node runs them."""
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
for (const [src, dst] of [["src/owntab.tsx", "owntab.mjs"], ["tests/owntab.test.ts", "owntab.test.mjs"]]) {
  const code = fs.readFileSync(process.argv[1] + "/" + src, "utf8");
  const js = ts.transpileModule(code, { compilerOptions: { module: ts.ModuleKind.ES2022, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.React } }).outputText;
  fs.writeFileSync(out + "/" + dst, js.replace("./owntab.ts", "./owntab.mjs"));
}
"""
subprocess.run(["node", "-e", JS, repo, d], check=True)
sys.exit(subprocess.run(["node", os.path.join(d, "owntab.test.mjs")]).returncode)
