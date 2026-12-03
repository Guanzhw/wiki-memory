import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

const bridge = fileURLToPath(new URL("./bridge.py", import.meta.url));

// One JSONL request per process. Python owns durable state and resolves the project.
export async function requestMemory(cwd, operation, signal, python) {
  const configured = process.env.WIKI_NOTES_PYTHON || process.env.WIKI_MEMORY_PYTHON || python;
  const command = configured || (process.platform === "win32" ? "python" : "python3");
  try {
    return await invoke(command, [], cwd, operation, signal);
  } catch (error) {
    if (configured || process.platform !== "win32" || error.code !== "ENOENT") throw error;
    return invoke("py", ["-3"], cwd, operation, signal);
  }
}

function invoke(command, prefix, cwd, operation, signal) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, [...prefix, "-X", "utf8", "-B", bridge, "--project-dir", cwd], {
      stdio: ["pipe", "pipe", "pipe"], signal, windowsHide: true,
    });
    let output = "";
    child.stdout.setEncoding("utf8").on("data", (chunk) => { output += chunk; });
    child.stderr.resume();
    child.on("error", (cause) => reject(Object.assign(new Error(`wiki-notes bridge: ${cause.code || cause.name}`), { code: cause.code })));
    // ENOENT, cancellation, and early exits are reported by the child's error/close events.
    child.stdin.on("error", (cause) => {
      if (cause.code !== "EPIPE" && cause.code !== "ERR_STREAM_DESTROYED") reject(new Error(`wiki-notes input: ${cause.code}`));
    });
    child.on("close", (code, name) => {
      try {
        if (code !== 0) throw new Error(`wiki-notes bridge exited (${name || code})`);
        const reply = JSON.parse(output);
        if (!reply.ok) throw new Error(reply.error || "wiki-notes operation failed");
        resolve(reply.result);
      } catch (error) {
        reject(error);
      }
    });
    child.stdin.end(JSON.stringify(operation) + "\n");
  });
}
