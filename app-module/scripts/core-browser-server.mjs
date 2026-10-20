import { spawn } from 'node:child_process'
const child = spawn(process.env.CORE_PYTHON || '/tmp/bitacora-app-venv/bin/python', ['scripts/isolated-core.py'], { stdio: 'inherit', env: { ...process.env, CORE_TEST_PORT: '8100' } })
child.on('error', error => { console.error(error.message); process.exitCode = 1 })
for (const signal of ['SIGINT','SIGTERM']) process.on(signal, () => child.kill(signal))
child.on('exit', code => { process.exitCode = code ?? 0 })
