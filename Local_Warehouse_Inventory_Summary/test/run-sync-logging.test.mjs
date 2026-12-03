import test from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, readFile, writeFile, access } from "node:fs/promises";
import { spawnSync } from "node:child_process";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const runner = path.join(projectRoot, "scripts", "run-sync.ps1");
const windowsPowerShell = "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe";

function runRunner({ logFile, syncScriptPath, maxLogBytes = 10_485_760, maxArchivedLogs = 5, legacyConsoleEncoding = false }) {
  const fileArguments = [
    "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", runner,
    "-LogFile", logFile,
    "-MaxLogBytes", String(maxLogBytes),
    "-MaxArchivedLogs", String(maxArchivedLogs),
    "-SyncScriptPath", syncScriptPath,
  ];
  if (!legacyConsoleEncoding) return spawnSync(windowsPowerShell, fileArguments, { cwd: projectRoot, encoding: "utf8" });
  const quote = (value) => `'${String(value).replaceAll("'", "''")}'`;
  const command = `[Console]::OutputEncoding=[Text.Encoding]::GetEncoding(936); & ${quote(runner)} -LogFile ${quote(logFile)} -MaxLogBytes ${maxLogBytes} -MaxArchivedLogs ${maxArchivedLogs} -SyncScriptPath ${quote(syncScriptPath)}`;
  return spawnSync(windowsPowerShell, ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command], { cwd: projectRoot, encoding: "utf8" });
}

test("run-sync writes a readable single-file log with Beijing timestamps", async () => {
  const tempDir = await mkdtemp(path.join(os.tmpdir(), "inventory-log-success-"));
  const logFile = path.join(tempDir, "inventory-sync.log");
  const fixture = path.join(tempDir, "success.mjs");
  await writeFile(fixture, 'console.log(JSON.stringify({ mappingRows: 2, inventoryRows: 3, desiredRecords: 4, shards: [{ scanned: 4, records: 4, created: 0, updated: 1, unchanged: 3, deleted: 0 }] }));\n', "utf8");

  const result = runRunner({ logFile, syncScriptPath: fixture });
  assert.equal(result.status, 0, result.stderr || result.stdout);
  const log = await readFile(logFile, "utf8");
  assert.match(log, /\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} Asia\/Shanghai\] \[INFO\] Task started/);
  assert.match(log, /\[SUCCESS\] Task completed; duration=\d+(\.\d+)?s; exitCode=0/);
  assert.match(log, /Mapping rows=2; inventory rows=3; target rows=4/);
  assert.match(log, /Shard 1: scanned=4; target=4; created=0; updated=1; unchanged=3; deleted=0/);
});

test("run-sync rotates an oversized log and keeps only the configured archives", async () => {
  const tempDir = await mkdtemp(path.join(os.tmpdir(), "inventory-log-rotate-"));
  const logFile = path.join(tempDir, "inventory-sync.log");
  const fixture = path.join(tempDir, "success.mjs");
  await writeFile(fixture, 'console.log("ok");\n', "utf8");
  await writeFile(logFile, "current-log".repeat(20), "utf8");
  await writeFile(`${logFile}.1`, "previous-one", "utf8");
  await writeFile(`${logFile}.2`, "previous-two", "utf8");

  const result = runRunner({ logFile, syncScriptPath: fixture, maxLogBytes: 100, maxArchivedLogs: 2 });
  assert.equal(result.status, 0, result.stderr || result.stdout);
  assert.equal(await readFile(`${logFile}.1`, "utf8"), "current-log".repeat(20));
  assert.equal(await readFile(`${logFile}.2`, "utf8"), "previous-one");
  await assert.rejects(access(`${logFile}.3`));
});

test("run-sync records failures and returns the child exit code", async () => {
  const tempDir = await mkdtemp(path.join(os.tmpdir(), "inventory-log-failure-"));
  const logFile = path.join(tempDir, "inventory-sync.log");
  const fixture = path.join(tempDir, "failure.mjs");
  await writeFile(fixture, 'process.on("uncaughtException", (error) => { console.error(error.stack); process.exit(7); }); throw new Error("飞书命令失败：缺少权限");\n', "utf8");

  const result = runRunner({ logFile, syncScriptPath: fixture });
  assert.equal(result.status, 7, result.stderr || result.stdout);
  const log = await readFile(logFile, "utf8");
  assert.match(log, /\[ERROR\] Error: 飞书命令失败：缺少权限/);
  assert.match(log, /\[ERROR\] Task failed; duration=\d+(\.\d+)?s; exitCode=7/);
});

test("run-sync preserves Chinese output when the parent console uses GBK", async () => {
  const tempDir = await mkdtemp(path.join(os.tmpdir(), "inventory-log-encoding-"));
  const logFile = path.join(tempDir, "inventory-sync.log");
  const fixture = path.join(tempDir, "chinese.mjs");
  await writeFile(fixture, 'console.log("中文日志：库存同步完成");\n', "utf8");

  const result = runRunner({ logFile, syncScriptPath: fixture, legacyConsoleEncoding: true });
  assert.equal(result.status, 0, result.stderr || result.stdout);
  const log = await readFile(logFile, "utf8");
  assert.match(log, /\[INFO\] 中文日志：库存同步完成/);
});
