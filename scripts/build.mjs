// The app has no bundling step: "build" checks that every JavaScript file parses and every Python file compiles.
import { execFileSync } from "node:child_process";
import { existsSync, readdirSync } from "node:fs";

for (const file of readdirSync("frontend/js").filter((f) => f.endsWith(".js"))) {
  execFileSync(process.execPath, ["--check", `frontend/js/${file}`], { stdio: "inherit" });
  console.log(`ok  frontend/js/${file}`);
}

const local = [".venv/Scripts/python.exe", ".venv/bin/python"].find(existsSync);
execFileSync(local || "python", ["-c",
  "import pathlib, sys\nfiles = [pathlib.Path('app.py'), *pathlib.Path('backend').rglob('*.py')]\n" +
  "[compile(f.read_bytes(), str(f), 'exec') for f in files]\nprint(f'ok  {len(files)} Python files')"],
  { stdio: "inherit" });
