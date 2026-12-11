/* Optional desktop shell for the ilour standalone client (S7.5).
 * Points at a locally running instance; no third-party messaging dependencies.
 */
const { app, BrowserWindow, Menu, Tray, shell } = require("electron");
const path = require("path");

const APP_URL = process.env.ILOUR_URL || "http://127.0.0.1:8000/client";
let mainWindow = null;
let tray = null;

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 960,
    height: 720,
    title: "ilour",
    webPreferences: { nodeIntegration: false, contextIsolation: true }
  });
  mainWindow.loadURL(APP_URL);

  // External links open in the default browser, never inside the app.
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: "deny" };
  });

  mainWindow.on("close", (event) => {
    // Hide to tray instead of quitting; tray menu offers an explicit exit.
    if (!app.isQuitting) {
      event.preventDefault();
      mainWindow.hide();
    }
  });
}

function createTray() {
  const iconPath = path.join(__dirname, "tray.png");
  try {
    tray = new Tray(iconPath);
  } catch (e) {
    return; // Tray is optional; the window still works.
  }
  tray.setToolTip("ilour");
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: "打开", click: () => mainWindow && mainWindow.show() },
    { label: "重新加载", click: () => mainWindow && mainWindow.reload() },
    { type: "separator" },
    { label: "退出", click: () => { app.isQuitting = true; app.quit(); } }
  ]));
  tray.on("click", () => mainWindow && mainWindow.show());
}

app.whenReady().then(() => {
  createWindow();
  createTray();
  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
    else if (mainWindow) mainWindow.show();
  });
});

app.on("window-all-closed", () => {
  // Keep running in the tray; exit is explicit.
});
