const { app, BrowserWindow, ipcMain, screen, Menu, MenuItem } = require('electron');
const path = require('path');
const fs = require('fs');
const http = require('http');
const os = require('os');
const { spawn } = require('child_process');

// Required for Ubuntu 24.04 unprivileged user namespaces and Wayland coordinate positioning
app.commandLine.appendSwitch('no-sandbox');
app.commandLine.appendSwitch('ozone-platform', 'x11');

let mainWindow = null;
let overlayWindow = null;
let orbWindow = null;
let activePyProcess = null;
let abortedByUser = false;
let resizeInterval = null;
let uiControlServer = null;
let uiControlPort = null;
let guiSessionActive = false;
const stateFile = path.join(os.homedir(), '.config', 'ghost', 'window-state.json');

function animateWindowOpacity(targetWindow, steps, stepMs, done) {
  let idx = 0;
  const tick = () => {
    if (!targetWindow || targetWindow.isDestroyed()) {
      done();
      return;
    }
    targetWindow.setOpacity(steps[idx]);
    idx += 1;
    if (idx < steps.length) {
      setTimeout(tick, stepMs);
    } else {
      done();
    }
  };
  tick();
}

function hideMainWindowSmooth(done) {
  if (!mainWindow || mainWindow.isDestroyed() || !mainWindow.isVisible()) {
    done();
    return;
  }
  animateWindowOpacity(mainWindow, [0.65, 0.3, 0], 30, () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.hide();
    }
    // Allow compositor one frame cycle to clear the window before capture/action
    setTimeout(done, 60);
  });
}

function showMainWindowSmooth(done) {
  if (!mainWindow || mainWindow.isDestroyed()) {
    done();
    return;
  }
  if (mainWindow.isVisible()) {
    mainWindow.setOpacity(1);
    mainWindow.focus();
    done();
    return;
  }
  mainWindow.setOpacity(0);
  mainWindow.show();
  mainWindow.focus();
  animateWindowOpacity(mainWindow, [0.35, 0.7, 1], 25, done);
}

function ensureOverlayWindow(onReady) {
  if (overlayWindow && !overlayWindow.isDestroyed()) {
    onReady(overlayWindow);
    return;
  }
  const { width, height } = screen.getPrimaryDisplay().bounds;
  overlayWindow = new BrowserWindow({
    x: 0,
    y: 0,
    width,
    height,
    frame: false,
    transparent: true,
    alwaysOnTop: true,
    focusable: false,
    skipTaskbar: true,
    resizable: false,
    movable: false,
    hasShadow: false,
    show: false,
    backgroundColor: '#00000000',
    webPreferences: {
      nodeIntegration: true,
      contextIsolation: false,
    },
  });
  overlayWindow.setIgnoreMouseEvents(true, { forward: true });
  overlayWindow.loadFile(path.join(__dirname, 'overlay.html'));
  overlayWindow.webContents.once('did-finish-load', () => {
    if (overlayWindow && !overlayWindow.isDestroyed()) {
      onReady(overlayWindow);
    }
  });
  overlayWindow.on('closed', () => {
    overlayWindow = null;
  });
}

function ensureOrbWindow(onReady) {
  if (orbWindow && !orbWindow.isDestroyed()) {
    onReady(orbWindow);
    return;
  }
  const { workArea } = screen.getPrimaryDisplay();
  const orbX = Math.round(workArea.x + (workArea.width - 44) / 2);
  const orbY = workArea.y + 12;
  orbWindow = new BrowserWindow({
    x: orbX,
    y: orbY,
    width: 44,
    height: 44,
    frame: false,
    transparent: true,
    alwaysOnTop: true,
    focusable: false,
    skipTaskbar: true,
    resizable: false,
    movable: true,
    hasShadow: false,
    show: false,
    backgroundColor: '#00000000',
    webPreferences: {
      nodeIntegration: true,
      contextIsolation: false,
    },
  });
  orbWindow.loadFile(path.join(__dirname, 'orb.html'));
  orbWindow.webContents.once('did-finish-load', () => {
    if (orbWindow && !orbWindow.isDestroyed()) {
      onReady(orbWindow);
    }
  });
  orbWindow.on('closed', () => {
    orbWindow = null;
  });
}

function showOrbPill() {
  ensureOrbWindow((win) => {
    if (!win.isVisible()) win.showInactive();
  });
}

function hideOrbPill() {
  if (orbWindow && !orbWindow.isDestroyed() && orbWindow.isVisible()) {
    orbWindow.hide();
  }
}

function startUiControlServer() {
  if (uiControlServer) return;
  uiControlServer = http.createServer((req, res) => {
    const respondOk = () => {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end('{"ok":true}');
    };

    if (req.url === '/gui/begin') {
      guiSessionActive = true;
      hideMainWindowSmooth(() => {
        showOrbPill();
        respondOk();
      });
      return;
    }

    if (req.url === '/gui/end') {
      guiSessionActive = false;
      hideOrbPill();
      showMainWindowSmooth(respondOk);
      return;
    }

    if (req.url === '/hide') {
      hideOrbPill();
      hideMainWindowSmooth(respondOk);
      return;
    }

    if (req.url === '/show') {
      if (guiSessionActive) {
        showOrbPill();
        respondOk();
        return;
      }
      hideOrbPill();
      showMainWindowSmooth(respondOk);
      return;
    }

    if (req.url === '/overlay/draw') {
      let body = '';
      req.on('data', (chunk) => { body += chunk.toString(); });
      req.on('end', () => {
        try {
          const payload = JSON.parse(body || '{}');
          ensureOverlayWindow((win) => {
            if (!win.isVisible()) win.showInactive();
            win.webContents.send('overlay:draw', payload);
            respondOk();
          });
        } catch (err) {
          res.writeHead(400, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ error: err.message }));
        }
      });
      return;
    }

    if (req.url === '/overlay/clear') {
      if (overlayWindow && !overlayWindow.isDestroyed()) {
        overlayWindow.webContents.send('overlay:clear');
        overlayWindow.hide();
      }
      respondOk();
      return;
    }

    res.writeHead(404, { 'Content-Type': 'application/json' });
    res.end('{"error":"not found"}');
  });

  uiControlServer.listen(0, '127.0.0.1', () => {
    const addr = uiControlServer.address();
    uiControlPort = addr && typeof addr === 'object' ? addr.port : null;
  });
}

function loadWindowState() {
  try {
    if (fs.existsSync(stateFile)) {
      return JSON.parse(fs.readFileSync(stateFile, 'utf8'));
    }
  } catch (e) {}
  return null;
}

function saveWindowState() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  try {
    const [x, y] = mainWindow.getPosition();
    if (x > 10 && y > 10) {
      fs.mkdirSync(path.dirname(stateFile), { recursive: true });
      fs.writeFileSync(stateFile, JSON.stringify({ x, y }));
    }
  } catch (e) {}
}

function createWindow() {
  const primaryDisplay = screen.getPrimaryDisplay();
  const { width: screenWidth, height: screenHeight } = primaryDisplay.workAreaSize;
  const width = 650;
  const height = 54;

  const defaultX = Math.round((screenWidth - width) / 2);
  const defaultY = Math.round(screenHeight / 4);

  const saved = loadWindowState();
  let x = (saved && typeof saved.x === 'number') ? saved.x : defaultX;
  let y = (saved && typeof saved.y === 'number') ? saved.y : defaultY;

  if (x < 10 || x > screenWidth - 100) x = defaultX;
  if (y < 10 || y > screenHeight - 60) y = defaultY;

  mainWindow = new BrowserWindow({
    width: width,
    height: height,
    minWidth: 460,
    minHeight: 54,
    x: x,
    y: y,
    frame: false,
    transparent: true,
    alwaysOnTop: true,
    skipTaskbar: true,
    resizable: true,
    movable: true,
    show: false,
    backgroundColor: '#00000000',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.loadFile(path.join(__dirname, 'index.html'));

  let isWindowInitialized = false;
  let isMaximizedBySnap = false;
  let preSnapBounds = null;

  mainWindow.once('ready-to-show', () => {
    // Explicitly apply coordinates so Linux WM does not force top-left
    mainWindow.setPosition(x, y);
    mainWindow.setSize(width, 54);
    mainWindow.show();
    mainWindow.focus();

    setTimeout(() => {
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.setPosition(x, y);
        isWindowInitialized = true;
      }
    }, 150);
  });

  mainWindow.on('moved', () => {
    if (!mainWindow || mainWindow.isDestroyed() || !isWindowInitialized) return;
    const [currentX, currentY] = mainWindow.getPosition();
    const primaryDisplay = screen.getPrimaryDisplay();
    const { workArea } = primaryDisplay;

    // Check if dragged to the top boundary (currentY <= workArea.y + 5)
    if (currentY <= workArea.y + 5 && !isMaximizedBySnap) {
      isMaximizedBySnap = true;
      preSnapBounds = mainWindow.getBounds();
      mainWindow.setBounds({
        x: workArea.x,
        y: workArea.y,
        width: workArea.width,
        height: workArea.height,
      });
      return;
    }

    // Check if dragged away from top when snapped
    if (isMaximizedBySnap && currentY > workArea.y + 30) {
      isMaximizedBySnap = false;
      if (preSnapBounds) {
        mainWindow.setBounds(preSnapBounds);
      }
      return;
    }

    if (!isMaximizedBySnap && currentX > 10 && currentY > 10) {
      saveWindowState();
    }
  });

  mainWindow.webContents.on('context-menu', (event, params) => {
    const menu = new Menu();

    if (params.selectionText && params.selectionText.trim().length > 0) {
      menu.append(new MenuItem({ label: 'Copy', role: 'copy' }));
      menu.append(new MenuItem({ type: 'separator' }));
    }

    if (params.isEditable) {
      menu.append(new MenuItem({ label: 'Cut', role: 'cut' }));
      menu.append(new MenuItem({ label: 'Copy', role: 'copy' }));
      menu.append(new MenuItem({ label: 'Paste', role: 'paste' }));
      menu.append(new MenuItem({ type: 'separator' }));
    }

    menu.append(new MenuItem({ label: 'Select All', role: 'selectAll' }));
    menu.popup({ window: mainWindow, x: params.x, y: params.y });
  });

  mainWindow.on('closed', () => {
    if (resizeInterval) {
      clearInterval(resizeInterval);
      resizeInterval = null;
    }
    mainWindow = null;
  });
}

// Single instance handling
const gotTheLock = app.requestSingleInstanceLock();

if (!gotTheLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      if (!mainWindow.isVisible()) mainWindow.show();
      mainWindow.focus();
      mainWindow.webContents.send('ghost:reset-focus');
    }
  });

  ipcMain.handle('ghost:set-height', (event, newHeight, animate = false) => {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    if (resizeInterval) {
      clearInterval(resizeInterval);
      resizeInterval = null;
    }

    const [w, currentH] = mainWindow.getSize();
    if (currentH === newHeight) return;

    if (!animate) {
      if (!mainWindow.isDestroyed()) mainWindow.setSize(w, newHeight);
      return;
    }

    // Smooth interpolation across ~140ms
    const stepCount = 8;
    const diff = newHeight - currentH;
    const stepH = diff / stepCount;
    let step = 0;

    resizeInterval = setInterval(() => {
      if (!mainWindow || mainWindow.isDestroyed()) {
        if (resizeInterval) clearInterval(resizeInterval);
        resizeInterval = null;
        return;
      }

      step++;
      if (step >= stepCount) {
        clearInterval(resizeInterval);
        resizeInterval = null;
        if (!mainWindow.isDestroyed()) mainWindow.setSize(w, newHeight);
      } else {
        if (!mainWindow.isDestroyed()) {
          const target = Math.round(currentH + stepH * step);
          mainWindow.setSize(w, target);
        }
      }
    }, 16);
  });

  ipcMain.handle('ghost:save-position', () => {
    saveWindowState();
  });

  ipcMain.handle('ghost:run-prompt', async (event, prompt) => {
    return new Promise((resolve) => {
      const rootDir = path.join(__dirname, '..');
      const venvPython = path.join(rootDir, '.venv', 'bin', 'python');
      const pythonExec = fs.existsSync(venvPython) ? venvPython : 'python3';
      const backendScript = path.join(rootDir, 'backend', 'main.py');

      const spawnEnv = { ...process.env };
      if (uiControlPort) {
        spawnEnv.GHOST_UI_URL = `http://127.0.0.1:${uiControlPort}`;
      }
      abortedByUser = false;
      const pyProcess = spawn(pythonExec, [backendScript, prompt], { cwd: rootDir, env: spawnEnv });
      activePyProcess = pyProcess;

      let stdout = '';
      let stderr = '';

      pyProcess.stdout.on('data', (d) => { stdout += d.toString(); });
      pyProcess.stderr.on('data', (d) => { stderr += d.toString(); });

      pyProcess.on('close', () => {
        if (activePyProcess === pyProcess) activePyProcess = null;
        if (abortedByUser) {
          abortedByUser = false;
          resolve(JSON.stringify({
            display: 'line',
            title: 'Task Stopped',
            body: '[info] Stopped background GUI task.',
            items: [],
            actions: [],
            auto_close: false,
          }));
          return;
        }
        const lines = stdout.split('\n').filter((l) => {
          const t = l.trim();
          return t && !t.startsWith('Direct use of automatic function calling');
        });
        const result = lines.join('\n').trim();
        resolve(result || stderr.trim() || 'Done.');
      });

      pyProcess.on('error', (err) => {
        if (activePyProcess === pyProcess) activePyProcess = null;
        resolve(`Error: ${err.message}`);
      });
    });
  });

  ipcMain.handle('ghost:list-sessions', async () => {
    return new Promise((resolve) => {
      const rootDir = path.join(__dirname, '..');
      const venvPython = path.join(rootDir, '.venv', 'bin', 'python');
      const pythonExec = fs.existsSync(venvPython) ? venvPython : 'python3';
      const backendScript = path.join(rootDir, 'backend', 'main.py');

      const pyProcess = spawn(pythonExec, [backendScript, '--list-sessions'], { cwd: rootDir });
      let stdout = '';
      pyProcess.stdout.on('data', (d) => { stdout += d.toString(); });
      pyProcess.on('close', () => {
        try {
          const sessions = JSON.parse(stdout.trim());
          resolve(sessions);
        } catch {
          resolve([]);
        }
      });
      pyProcess.on('error', () => resolve([]));
    });
  });

  ipcMain.handle('ghost:load-session', async (event, sessionId) => {
    return new Promise((resolve) => {
      const rootDir = path.join(__dirname, '..');
      const venvPython = path.join(rootDir, '.venv', 'bin', 'python');
      const pythonExec = fs.existsSync(venvPython) ? venvPython : 'python3';
      const backendScript = path.join(rootDir, 'backend', 'main.py');

      const pyProcess = spawn(pythonExec, [backendScript, '--load-session', sessionId], { cwd: rootDir });
      let stdout = '';
      pyProcess.stdout.on('data', (d) => { stdout += d.toString(); });
      pyProcess.on('close', () => {
        try {
          const sessionData = JSON.parse(stdout.trim());
          resolve(sessionData);
        } catch {
          resolve(null);
        }
      });
      pyProcess.on('error', () => resolve(null));
    });
  });

  ipcMain.handle('ghost:delete-session', async (event, sessionId) => {
    return new Promise((resolve) => {
      const rootDir = path.join(__dirname, '..');
      const venvPython = path.join(rootDir, '.venv', 'bin', 'python');
      const pythonExec = fs.existsSync(venvPython) ? venvPython : 'python3';
      const backendScript = path.join(rootDir, 'backend', 'main.py');

      const pyProcess = spawn(pythonExec, [backendScript, '--delete-session', sessionId], { cwd: rootDir });
      let stdout = '';
      pyProcess.stdout.on('data', (d) => { stdout += d.toString(); });
      pyProcess.on('close', () => {
        try {
          const res = JSON.parse(stdout.trim());
          resolve(res);
        } catch {
          resolve({ success: false });
        }
      });
      pyProcess.on('error', () => resolve({ success: false }));
    });
  });

  ipcMain.on('overlay:idle', () => {
    if (overlayWindow && !overlayWindow.isDestroyed() && overlayWindow.isVisible()) {
      overlayWindow.hide();
    }
  });

  ipcMain.on('orb:restore', () => {
    guiSessionActive = false;
    hideOrbPill();
    if (overlayWindow && !overlayWindow.isDestroyed()) {
      overlayWindow.webContents.send('overlay:clear');
      overlayWindow.hide();
    }
    if (activePyProcess) {
      abortedByUser = true;
      try { activePyProcess.kill('SIGTERM'); } catch (e) {}
    }
    showMainWindowSmooth(() => {});
  });

  ipcMain.handle('ghost:close-window', () => {
    if (resizeInterval) {
      clearInterval(resizeInterval);
      resizeInterval = null;
    }
    if (orbWindow && !orbWindow.isDestroyed()) {
      try { orbWindow.close(); } catch (e) {}
      orbWindow = null;
    }
    if (overlayWindow && !overlayWindow.isDestroyed()) {
      try { overlayWindow.close(); } catch (e) {}
      overlayWindow = null;
    }
    if (uiControlServer) {
      try { uiControlServer.close(); } catch (e) {}
      uiControlServer = null;
    }
    saveWindowState();
    app.quit();
  });

  app.whenReady().then(() => {
    startUiControlServer();
    createWindow();
  });

  app.on('window-all-closed', () => {
    if (uiControlServer) {
      try { uiControlServer.close(); } catch (e) {}
      uiControlServer = null;
    }
    app.quit();
  });
}
