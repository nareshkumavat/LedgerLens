import os from 'node:os'
import path from 'node:path'

export const TEST_PORT = 8765
export const TEST_BASE_URL = `http://127.0.0.1:${TEST_PORT}`
export const TEST_DATA_DIR = path.join(os.tmpdir(), 'ledgerlens-vitest-data')
export const TEST_FIXTURE_DIR = path.join(os.tmpdir(), 'ledgerlens-vitest-fixtures')
