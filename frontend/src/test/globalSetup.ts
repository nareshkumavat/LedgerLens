import { spawn, spawnSync } from 'node:child_process'
import fs from 'node:fs'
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

async function waitForHealth(timeoutMs: number, child: ReturnType<typeof spawn>): Promise<void> {
  const start = Date.now()
  let stderr = ''
  child.stderr?.on('data', (chunk) => {
    stderr += String(chunk)
  })
  while (Date.now() - start < timeoutMs) {
    if (child.exitCode !== null) {
      throw new Error(`Backend test server exited early (${child.exitCode}). ${stderr.slice(-2000)}`)
    }
    try {
      const response = await fetch(`${TEST_BASE_URL}/api/health`)
      if (response.ok) return
    } catch {
      // Server is still starting.
    }
    await new Promise((resolve) => setTimeout(resolve, 300))
  }
  throw new Error(`Backend test server did not start in time. ${stderr.slice(-2000)}`)
}

export default async function setup() {
  fs.rmSync(TEST_DATA_DIR, { recursive: true, force: true })
  fs.mkdirSync(TEST_DATA_DIR, { recursive: true })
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
      env: { ...process.env, LEDGERLENS_DATA_DIR: TEST_DATA_DIR },
      stdio: ['ignore', 'pipe', 'pipe'],
    },
  )
  try {
    await waitForHealth(60000, child)
  } catch (error) {
    try {
      child.kill()
    } catch {
      // Ignore cleanup errors.
    }
    fs.rmSync(TEST_DATA_DIR, { recursive: true, force: true })
    throw error
  }

  return async () => {
    if (process.platform === 'win32') {
      spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F'], { stdio: 'ignore' })
    } else {
      child.kill('SIGTERM')
    }
    await new Promise((resolve) => setTimeout(resolve, 400))
    fs.rmSync(TEST_DATA_DIR, { recursive: true, force: true })
  }
}
