// npm run dev -> start PocketPay at http://localhost:8501
// First run: creates the Python virtual environment (.venv) and installs requirements.txt.
// Other uses (see package.json): --setup-only, or --run <python args> to run anything with the venv's Python.
const { spawnSync, spawn } = require("child_process");
const fs = require("fs");
const path = require("path");

const root = path.resolve(__dirname, "..");
const win = process.platform === "win32";
const venvPy = path.join(root, ".venv", win ? "Scripts/python.exe" : "bin/python");
const args = process.argv.slice(2);

function run(cmd, cmdArgs) {
  const r = spawnSync(cmd, cmdArgs, { cwd: root, stdio: "inherit" });
  if (r.error || r.status !== 0) {
    console.error(`\nFailed: ${cmd} ${cmdArgs.join(" ")}`);
    process.exit(r.status || 1);
  }
}

function findSystemPython() {
  for (const c of win ? ["py", "python", "python3"] : ["python3", "python"]) {
    const r = spawnSync(c, c === "py" ? ["-3", "--version"] : ["--version"], { encoding: "utf8" });
    if (!r.error && r.status === 0) return c === "py" ? ["py", "-3"] : [c];
  }
  console.error("Python 3.11+ was not found. Install it from python.org, then run npm run dev again.");
  process.exit(1);
}

// 1. Make sure the virtual environment exists, with the libraries installed
if (!fs.existsSync(venvPy)) {
  const [py, ...pre] = findSystemPython();
  console.log("Creating the Python environment (.venv), first run only...");
  run(py, [...pre, "-m", "venv", ".venv"]);
  console.log("Installing libraries from requirements.txt...");
  run(venvPy, ["-m", "pip", "install", "-q", "-r", "requirements.txt"]);
}
if (args[0] === "--setup-only") {
  console.log("Setup done. Start the app with: npm run dev");
  process.exit(0);
}

// 2. Anything else with the venv's Python (npm test, npm run demo, npm run seed)
if (args[0] === "--run") {
  run(venvPy, args.slice(1));
  process.exit(0);
}

// 3. Start the app. Ctrl+C stops it.
console.log("Starting PocketPay at http://localhost:8501  (Ctrl+C to stop)\n");
const app = spawn(venvPy, ["app.py"], { cwd: root, stdio: "inherit" });
const stop = () => app.kill("SIGINT");
process.on("SIGINT", stop);
process.on("SIGTERM", stop);
app.on("exit", (code) => process.exit(code ?? 0));
