const { spawn } = require("child_process");
const fs = require("fs");
const path = require("path");

const root = path.join(__dirname, "..");
const isWin = process.platform === "win32";

function pythonPath() {
  const venvPython = isWin
    ? path.join(root, ".venv", "Scripts", "python.exe")
    : path.join(root, ".venv", "bin", "python");
  if (fs.existsSync(venvPython)) return venvPython;
  return isWin ? "python" : "python3";
}

const [appModule, ...args] = process.argv.slice(2);
if (!appModule) {
  console.error("Usage: node scripts/run.cjs <module> [args...]");
  process.exit(1);
}

const child = spawn(pythonPath(), ["-m", appModule, ...args], {
  cwd: root,
  stdio: "inherit",
});

child.on("exit", (code) => process.exit(code ?? 1));
