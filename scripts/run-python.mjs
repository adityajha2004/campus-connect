#!/usr/bin/env node
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, '..');

function resolvePython() {
  if (process.env.CAMPUSCONNECT_PYTHON) return process.env.CAMPUSCONNECT_PYTHON;
  const candidates = process.platform === 'win32'
    ? [
        path.join(rootDir, '.venv', 'Scripts', 'python.exe'),
        path.join(rootDir, 'apps', 'api', '.venv', 'Scripts', 'python.exe'),
        'python',
        'python3',
      ]
    : [
        path.join(rootDir, '.venv', 'bin', 'python'),
        path.join(rootDir, 'apps', 'api', '.venv', 'bin', 'python'),
        'python3',
        'python',
      ];
  for (const cand of candidates) {
    if (cand.includes(path.sep)) {
      if (fs.existsSync(cand)) return cand;
      continue;
    }
    const probe = spawnSync(cand, ['--version'], { stdio: 'ignore' });
    if (probe.status === 0) return cand;
  }
  throw new Error('No compatible Python >=3.11 interpreter found. Set CAMPUSCONNECT_PYTHON or create .venv.');
}

const args = process.argv.slice(2);
if (args.length === 0) {
  console.error('Usage: node scripts/run-python.mjs <python-args...>');
  process.exit(1);
}

const py = resolvePython();
const res = spawnSync(py, args, { stdio: 'inherit', cwd: process.cwd(), env: process.env });
if (res.error) {
  console.error(res.error.message);
  process.exit(1);
}
process.exit(res.status ?? 1);
