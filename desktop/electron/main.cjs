const { app, BrowserWindow, ipcMain, session, shell } = require('electron');
const crypto = require('crypto');
const fs = require('fs');
const http = require('http');
const path = require('path');
const { execFileSync, spawn } = require('child_process');

function resolveNestorRoot() {
  if (process.env.NESTOR_ROOT && fs.existsSync(process.env.NESTOR_ROOT)) {
    return process.env.NESTOR_ROOT;
  }
  const exeDir = path.dirname(process.execPath);
  if (fs.existsSync(path.join(exeDir, 'backend', 'run_server.py'))) {
    return exeDir;
  }
  return path.resolve(__dirname, '..', '..');
}

const NESTOR_ROOT = resolveNestorRoot();
const BACKEND_PORT = Number(process.env.NESTOR_PORT || 8775);
const LLAMA_PORT = 11436;
const AUTH_TOKEN = process.env.NESTOR_AUTH_TOKEN || crypto.randomBytes(32).toString('base64url');

let mainWindow = null;
let backendProc = null;
let llmProc = null;

// Prevent duplicate backend processes if user double-clicks Desktop shortcut twice
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });
}

function checkLocalPort(port, pathUrl = '/') {
  return new Promise((resolve) => {
    const req = http.get({ host: '127.0.0.1', port, path: pathUrl, timeout: 1200 }, (res) => {
      res.resume();
      resolve(res.statusCode >= 200 && res.statusCode < 500);
    });
    req.on('error', () => resolve(false));
    req.on('timeout', () => {
      req.destroy();
      resolve(false);
    });
  });
}

function detectVulkanDevices(llamaExe) {
  try {
    const out = execFileSync(llamaExe, ['--list-devices'], {
      cwd: path.dirname(llamaExe),
      timeout: 5000,
      encoding: 'utf8',
      windowsHide: true,
    });
    const devices = [];
    for (const line of out.split(/\r?\n/)) {
      const m = line.match(/(Vulkan\d+):\s*(.+?)\s*\((\d+)\s*MiB(?:,\s*(\d+)\s*MiB\s*free)?\)/i);
      if (m) {
        const id = m[1];
        const name = m[2];
        const totalMib = Number(m[3] || 0);
        const freeMib = Number(m[4] || totalMib);
        let priority = 1;
        if (/nvidia|rtx|gtx/i.test(name)) priority = 3;
        else if (/radeon\s*rx|amd.*xt/i.test(name)) priority = 3;
        else if (/amd|radeon|arc/i.test(name)) priority = 2;
        devices.push({ id, name, totalMib, freeMib, priority });
      }
    }
    return devices;
  } catch {
    return [];
  }
}

function chooseBestVulkanDevice(devices, modelSizeGb) {
  if (!devices || !devices.length) return null;
  const neededGb = modelSizeGb + 1.2;
  const fullFit = devices.filter((d) => (d.freeMib / 1024) >= neededGb);
  if (fullFit.length) {
    fullFit.sort((a, b) => b.priority - a.priority || b.freeMib - a.freeMib);
    return { device: fullFit[0], fullFit: true };
  }
  const byMem = [...devices].sort((a, b) => b.freeMib - a.freeMib || b.priority - a.priority);
  return { device: byMem[0], fullFit: false };
}

async function spawnAndWaitLlama(llamaExe, args, waitSteps = 150) {
  const stderrTail = [];
  const proc = spawn(llamaExe, args, {
    cwd: path.dirname(llamaExe),
    windowsHide: true,
    stdio: ['ignore', 'ignore', 'pipe'],
  });
  if (proc.stderr) {
    proc.stderr.on('data', (chunk) => {
      const lines = String(chunk).split(/\r?\n/).filter(Boolean);
      for (const ln of lines) {
        stderrTail.push(ln);
        if (stderrTail.length > 25) stderrTail.shift();
      }
    });
  }

  let exited = false;
  proc.on('exit', () => { exited = true; });
  llmProc = proc;

  for (let i = 0; i < waitSteps; i++) {
    if (exited || proc.exitCode !== null) {
      console.error('[Nestor LLM] exited early:', stderrTail.slice(-6).join(' | '));
      return false;
    }
    if (await checkLocalPort(LLAMA_PORT, '/health')) return true;
    await new Promise((r) => setTimeout(r, 400));
  }
  return false;
}

async function ensureLocalLlmRunning(forceRestart = false) {
  if (forceRestart && llmProc && !llmProc.killed) {
    try { llmProc.kill(); } catch {}
    llmProc = null;
    await new Promise((r) => setTimeout(r, 500));
  }

  if (!forceRestart && await checkLocalPort(LLAMA_PORT, '/health')) {
    return true;
  }

  const llamaExe = path.join(NESTOR_ROOT, 'tools', 'llama', 'llama-server.exe');
  const ggufDir = path.join(NESTOR_ROOT, 'models', 'gguf');
  if (!fs.existsSync(llamaExe) || !fs.existsSync(ggufDir)) {
    return false;
  }

  const ggufs = fs.readdirSync(ggufDir).filter((f) => f.toLowerCase().endsWith('.gguf')).sort();
  if (!ggufs.length) return false;

  let preferred = null;
  const activeHintPath = path.join(ggufDir, '.active_model');
  if (fs.existsSync(activeHintPath)) {
    const hinted = fs.readFileSync(activeHintPath, 'utf8').trim();
    if (hinted && ggufs.includes(hinted)) preferred = hinted;
  }
  if (!preferred) {
    preferred =
      ggufs.find((f) => /32b/i.test(f)) ||
      ggufs.find((f) => /27b/i.test(f)) ||
      ggufs.find((f) => /14b/i.test(f)) ||
      ggufs.find((f) => /12b/i.test(f)) ||
      ggufs.find((f) => /9b/i.test(f)) ||
      ggufs.find((f) => /7b/i.test(f)) ||
      ggufs.find((f) => /e4b/i.test(f)) ||
      ggufs[0];
  }

  const modelPath = path.join(ggufDir, preferred);
  const sizeGb = fs.statSync(modelPath).size / (1024 * 1024 * 1024);
  const devices = detectVulkanDevices(llamaExe);
  const picked = chooseBestVulkanDevice(devices, sizeGb);

  const baseArgs = [
    '-m', modelPath,
    '--host', '127.0.0.1',
    '--port', String(LLAMA_PORT),
    '-c', '16384',
    '-np', '1',
    '-ctk', 'q8_0',
    '-ctv', 'q8_0',
    '--reasoning', 'off',
    '--alias', preferred,
  ];

  const gpuArgs = [...baseArgs];
  if (picked && picked.device) {
    const dev = picked.device;
    const freeGb = dev.freeMib / 1024;
    if (picked.fullFit) {
      gpuArgs.push('--device', dev.id, '-ngl', '99');
    } else if (freeGb >= 2.6) {
      const ratio = Math.min(0.75, Math.max(0.25, (freeGb - 1.4) / Math.max(sizeGb, 1)));
      const estLayers = sizeGb > 15 ? 64 : sizeGb > 6 ? 48 : 32;
      const ngl = String(Math.max(8, Math.round(estLayers * ratio)));
      gpuArgs.push('--device', dev.id, '-ngl', ngl);
    } else {
      gpuArgs.push('-ngl', '0');
    }
  } else {
    gpuArgs.push('-ngl', '0');
  }

  if (await spawnAndWaitLlama(llamaExe, gpuArgs, 150)) {
    return true;
  }

  // Fallback to safe CPU mode with 8192 context if GPU offload OOMs or fails
  if (llmProc && !llmProc.killed) {
    try { llmProc.kill(); } catch {}
    llmProc = null;
    await new Promise((r) => setTimeout(r, 400));
  }
  const cpuFallbackArgs = [
    '-m', modelPath,
    '--host', '127.0.0.1',
    '--port', String(LLAMA_PORT),
    '-c', '8192',
    '-np', '1',
    '--reasoning', 'off',
    '-ngl', '0',
    '--alias', preferred,
  ];
  return spawnAndWaitLlama(llamaExe, cpuFallbackArgs, 150);
}

function findPythonExe() {
  const embedded = path.join(NESTOR_ROOT, 'runtime', 'python', 'python.exe');
  if (fs.existsSync(embedded)) return embedded;
  const venv = path.join(NESTOR_ROOT, 'backend', '.venv', 'Scripts', 'python.exe');
  if (fs.existsSync(venv)) return venv;
  return null;
}

async function ensureBackendRunning() {
  const pyExe = findPythonExe();
  const script = path.join(NESTOR_ROOT, 'backend', 'run_server.py');
  if (!pyExe || !fs.existsSync(script)) {
    console.error('[Nestor] Python backend not found in', NESTOR_ROOT);
    return;
  }

  backendProc = spawn(pyExe, [script], {
    cwd: path.join(NESTOR_ROOT, 'backend'),
    env: {
      ...process.env,
      NESTOR_ROOT,
      NESTOR_PORT: String(BACKEND_PORT),
      NESTOR_LLAMA_URL: `http://127.0.0.1:${LLAMA_PORT}`,
      NESTOR_AUTH_TOKEN: AUTH_TOKEN,
      PYTHONUTF8: '1',
    },
    windowsHide: true,
    stdio: ['ignore', 'pipe', 'pipe'],
  });

  backendProc.stdout.on('data', (d) => process.stdout.write(`[Nestor Backend] ${d}`));
  backendProc.stderr.on('data', (d) => process.stderr.write(`[Nestor Backend] ${d}`));

  for (let i = 0; i < 50; i++) {
    if (await checkLocalPort(BACKEND_PORT, '/api/health')) break;
    await new Promise((r) => setTimeout(r, 300));
  }
}

function setupSecurityHeaders() {
  const csp =
    `default-src 'self' http://127.0.0.1:${BACKEND_PORT}; ` +
    `script-src 'self' 'unsafe-inline'; ` +
    `style-src 'self' 'unsafe-inline'; ` +
    `connect-src 'self' blob: data: http://127.0.0.1:${BACKEND_PORT}; ` +
    `img-src 'self' data: blob:;`;

  session.defaultSession.webRequest.onHeadersReceived((details, callback) => {
    const url = details.url || '';
    if (url.startsWith(`http://127.0.0.1:${BACKEND_PORT}`)) {
      callback({
        responseHeaders: {
          ...details.responseHeaders,
          'Content-Security-Policy': [csp],
          'X-Content-Type-Options': ['nosniff'],
        },
      });
    } else {
      callback({ responseHeaders: details.responseHeaders });
    }
  });
}

function buildSplashDataUrl() {
  const html = `<!DOCTYPE html>
<html lang="vi"><head><meta charset="utf-8"><style>
body{margin:0;height:100vh;display:flex;align-items:center;justify-content:center;background:#f8fafc;font-family:"Segoe UI",system-ui,sans-serif;color:#0f172a;}
.card{background:#fff;border:1px solid #e2e8f0;border-radius:16px;padding:36px 44px;text-align:center;box-shadow:0 8px 24px rgba(15,23,42,.08);}
.logo{width:56px;height:56px;margin:0 auto 14px;border-radius:14px;background:#1e3a5f;color:#fff;font-size:28px;font-weight:700;display:flex;align-items:center;justify-content:center;border:2px solid #d4af37;}
h2{margin:0 0 6px;color:#1e3a5f;font-size:20px;}
p{margin:0;color:#64748b;font-size:13px;}
</style></head><body><div class="card"><div class="logo">N</div><h2>Nestor</h2><p>Đang khởi động hệ thống chấm bài &amp; kiểm chứng Văn học...</p></div></body></html>`;
  return 'data:text/html;charset=utf-8,' + encodeURIComponent(html);
}

function createWindow() {
  const iconCandidates = [
    path.join(NESTOR_ROOT, 'resources', 'app', 'assets', 'nestor.ico'),
    path.join(NESTOR_ROOT, 'desktop', 'assets', 'nestor.ico'),
  ];
  const iconPath = iconCandidates.find((p) => fs.existsSync(p));
  mainWindow = new BrowserWindow({
    width: 1360,
    height: 860,
    minWidth: 960,
    minHeight: 640,
    title: 'Nestor — AI Chấm bài & Phê bình Văn học',
    icon: iconPath,
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      allowRunningInsecureContent: false,
    },
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('https://') || url.startsWith('http://')) {
      shell.openExternal(url);
    }
    return { action: 'deny' };
  });

  mainWindow.loadURL(buildSplashDataUrl());
}

ipcMain.handle('nestor:get-config', () => ({
  apiBase: `http://127.0.0.1:${BACKEND_PORT}`,
  token: AUTH_TOKEN,
}));

ipcMain.handle('nestor:start-llm', async () => ensureLocalLlmRunning(false));
ipcMain.handle('nestor:restart-llm', async () => ensureLocalLlmRunning(true));
ipcMain.handle('nestor:open-external', async (_ev, url) => {
  if (url.startsWith('https://') || url.startsWith('http://')) {
    await shell.openExternal(url);
  }
});

function killProcessTree(proc) {
  if (!proc || !proc.pid) return;
  if (process.platform === 'win32') {
    try {
      execFileSync('taskkill', ['/PID', String(proc.pid), '/T', '/F'], {
        stdio: 'ignore',
        windowsHide: true,
      });
    } catch {}
  }
  if (!proc.killed) {
    try { proc.kill(); } catch {}
  }
}

function stopChildProcesses() {
  killProcessTree(backendProc);
  backendProc = null;
  killProcessTree(llmProc);
  llmProc = null;
}

app.whenReady().then(async () => {
  if (!gotLock) return;
  await session.defaultSession.clearCache().catch(() => {});
  setupSecurityHeaders();
  createWindow();
  // Start local LLM in background if a GGUF is present (non-blocking)
  ensureLocalLlmRunning(false).catch(() => {});
  await ensureBackendRunning();
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.loadURL(`http://127.0.0.1:${BACKEND_PORT}/?boot=${Date.now()}`, {
      extraHeaders: 'pragma: no-cache\nCache-Control: no-cache\n',
    });
  }
});

app.on('window-all-closed', () => {
  stopChildProcesses();
  app.quit();
});

app.on('before-quit', () => {
  stopChildProcesses();
});
