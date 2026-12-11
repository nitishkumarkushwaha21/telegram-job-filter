const { execSync } = require("child_process");

const port = process.argv[2] || "8000";
const isWin = process.platform === "win32";

function pidsOnPort() {
  if (isWin) {
    try {
      const out = execSync(`netstat -ano | findstr :${port}`, { encoding: "utf8" });
      const pids = new Set();
      for (const line of out.split(/\r?\n/)) {
        if (!line.includes("LISTENING")) continue;
        const parts = line.trim().split(/\s+/);
        const pid = parts[parts.length - 1];
        if (/^\d+$/.test(pid)) pids.add(pid);
      }
      return [...pids];
    } catch {
      return [];
    }
  }
  try {
    const out = execSync(`lsof -ti :${port}`, { encoding: "utf8" });
    return out.trim().split(/\s+/).filter(Boolean);
  } catch {
    return [];
  }
}

const pids = pidsOnPort();
if (!pids.length) {
  console.log(`No process listening on port ${port}.`);
  process.exit(0);
}

for (const pid of pids) {
  try {
    if (isWin) execSync(`taskkill /PID ${pid} /F`, { stdio: "ignore" });
    else execSync(`kill ${pid}`, { stdio: "ignore" });
    console.log(`Stopped process ${pid} on port ${port}.`);
  } catch {
    console.error(`Could not stop process ${pid}.`);
  }
}
