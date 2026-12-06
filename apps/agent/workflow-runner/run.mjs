import vm from "node:vm";
import { createInterface } from "node:readline";

// Bounded JSON-line protocol between the Agent host and a fresh Node process.
// The guest has no require/process/fetch and code generation (eval/new Function) is disabled.
// This is a controlled runner, not the lesson-18 full sandbox.
const MAX_FRAME = 64 * 1024;
const MAX_SOURCE = 16384;
const MAX_CHILDREN = 3;
const input = createInterface({ input: process.stdin, crlfDelay: Infinity });
const pending = new Map();
let nextRequest = 1;
let started = false;
let finished = false;
let childCount = 0;
let terminator;

function send(message) {
  const line = JSON.stringify(message);
  if (Buffer.byteLength(line) >= MAX_FRAME) throw new Error("frame_limit");
  process.stdout.write(line + "\n");
}

function finish(message) {
  if (finished) return;
  finished = true;
  clearTimeout(terminator);
  send(message);
  input.close();
  process.stdin.pause();
  setImmediate(() => process.exit(0));
}

function fail(code = "script_failed") {
  finish({ type: "error", code });
}

function bounded(value) {
  let text;
  try {
    text = JSON.stringify(value);
  } catch {
    throw new Error("result_not_serializable");
  }
  if (text === undefined) return null;
  if (Buffer.byteLength(text) > MAX_FRAME) throw new Error("result_too_large");
  return JSON.parse(text);
}

function agent(profile, value) {
  if (finished) throw new Error("script_closed");
  if (typeof profile !== "string" || !profile) throw new Error("invalid_profile");
  if (childCount >= MAX_CHILDREN) throw new Error("child_limit");
  childCount += 1;
  const requestId = nextRequest++;
  return new Promise((resolve, reject) => {
    pending.set(requestId, { resolve, reject });
    send({ type: "agent", requestId, profile, input: value ?? {} });
  });
}

function parallel(tasks) {
  if (!Array.isArray(tasks)) throw new Error("parallel_requires_array");
  if (tasks.length > MAX_CHILDREN) throw new Error("parallel_limit");
  return Promise.all(tasks.map((task) => (typeof task === "function" ? task() : task)));
}

function start(message) {
  if (started) return fail("already_started");
  started = true;
  const source = message.source;
  if (typeof source !== "string" || Buffer.byteLength(source) > MAX_SOURCE) {
    return fail("invalid_source");
  }
  const args = message.args && typeof message.args === "object" ? message.args : {};
  const context = vm.createContext(
    { args, agent, parallel },
    { codeGeneration: { strings: false, wasm: false } },
  );
  terminator = setTimeout(() => fail("script_timeout"), 60000);
  let promise;
  try {
    const script = new vm.Script(`(async () => {\n${source}\n})()`, {
      filename: "workflow.js",
    });
    promise = script.runInContext(context, { timeout: 1000 });
  } catch {
    return fail("invalid_script");
  }
  Promise.resolve(promise).then(
    (value) => {
      try {
        finish({ type: "result", value: bounded(value) });
      } catch (error) {
        fail(error instanceof Error ? error.message : "result_invalid");
      }
    },
    () => fail("script_failed"),
  );
}

function settle(message) {
  const record = pending.get(message.requestId);
  if (!record) return fail("unknown_request");
  pending.delete(message.requestId);
  if (message.ok) record.resolve(message.value);
  else record.reject(new Error(String(message.error || "child_failed")));
}

input.on("line", (line) => {
  if (finished) return;
  let message;
  try {
    message = JSON.parse(line);
  } catch {
    return fail("invalid_frame");
  }
  if (message.type === "start") start(message);
  else if (message.type === "agentResult") settle(message);
  else fail("unknown_frame");
});

input.on("close", () => {
  if (!finished) fail("host_closed");
});

process.on("uncaughtException", () => fail("script_failed"));
process.on("unhandledRejection", () => fail("script_failed"));
