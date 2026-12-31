import { spawn, spawnSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { TEST_BASE_URL, TEST_DATA_DIR, TEST_PORT } from './testPaths'

const here = path.dirname(fileURLToPath(import.meta.url))
const projectRoot = path.resolve(here, '../../..')
const backendDir = path.join(projectRoot, 'backend')

function resolvePython(): string {
  if (process.env.LEDGERLENS_PYTHON) return process.env.LEDGERLENS_PYTHON
  const venv =
    process.platform === 'win32'
      ? path.join(projectRoot, '.venv-backend', 'Scripts', 'python.exe')
      : path.join(projectRoot, '.venv-backend', 'bin', 'python')
  if (fs.existsSync(venv)) return venv
  return process.platform === 'win32' ? 'python' : 'python3'
}

const BACKEND_LOG_PATH = path.join(os.tmpdir(), 'ledgerlens-vitest-backend.log')
const MAX_LOG_CHARS = 64 * 1024
const ERROR_LINE_RE = /Traceback|ERROR|Exception|500 Internal Server Error|OperationalError/

function appendTail(current: string, chunk: string): string {
  const next = current + chunk
  return next.length > MAX_LOG_CHARS ? next.slice(-MAX_LOG_CHARS) : next
}

async function waitForHealth(
  timeoutMs: number,
  child: ReturnType<typeof spawn>,
  getStderr: () => string,
): Promise<void> {
  const start = Date.now()
  while (Date.now() - start < timeoutMs) {
    if (child.exitCode !== null) {
      throw new Error(`Backend test server exited early (${child.exitCode}). ${getStderr().slice(-4000)}`)
    }
    try {
      const response = await fetch(`${TEST_BASE_URL}/api/health`)
      if (response.ok) return
    } catch {
      // Server is still starting.
    }
    await new Promise((resolve) => setTimeout(resolve, 300))
  }
  throw new Error(`Backend test server did not start in time. ${getStderr().slice(-4000)}`)
}

export default async function setup() {
  fs.rmSync(TEST_DATA_DIR, { recursive: true, force: true, maxRetries: 3, retryDelay: 200 })
  fs.mkdirSync(TEST_DATA_DIR, { recursive: true })
  fs.writeFileSync(BACKEND_LOG_PATH, '', 'utf8')
  const python = resolvePython()
  const child = spawn(
    python,
    [
      '-m',
      'uvicorn',
      'app.main:create_app',
      '--factory',
      '--app-dir',
      backendDir,
      '--host',
      '127.0.0.1',
      '--port',
      String(TEST_PORT),
    ],
    {
      cwd: projectRoot,
      env: { ...process.env, LEDGERLENS_DATA_DIR: TEST_DATA_DIR, PYTHONUNBUFFERED: '1' },
      stdio: ['ignore', 'pipe', 'pipe'],
    },
  )
  let stderrTail = ''
  const logStream = fs.createWriteStream(BACKEND_LOG_PATH, { flags: 'a' })
  const record = (label: string, chunk: unknown) => {
    const text = String(chunk)
    stderrTail = appendTail(stderrTail, label === 'stderr' ? text : '')
    logStream.write(text)
  }
  child.stdout?.on('data', (chunk) => record('stdout', chunk))
  child.stderr?.on('data', (chunk) => record('stderr', chunk))

  try {
    await waitForHealth(60000, child, () => stderrTail)
  } catch (error) {
    try {
      child.kill()
    } catch {
      // Ignore cleanup errors.
    }
    logStream.end()
    fs.rmSync(TEST_DATA_DIR, { recursive: true, force: true, maxRetries: 3, retryDelay: 200 })
    throw error
  }

  return async () => {
    if (process.platform === 'win32') {
      spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F'], { stdio: 'ignore' })
    } else {
      child.kill('SIGTERM')
    }
    await new Promise((resolve) => setTimeout(resolve, 400))
    logStream.end()
    if (process.env.LEDGERLENS_DEBUG_BACKEND_LOGS || ERROR_LINE_RE.test(stderrTail)) {
      console.error(`\n[backend test server log: ${BACKEND_LOG_PATH}]\n${stderrTail.slice(-12000)}`)
    }
    fs.rmSync(TEST_DATA_DIR, { recursive: true, force: true, maxRetries: 3, retryDelay: 200 })
  }
}
