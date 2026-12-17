'use strict';
const {app, BrowserWindow, ipcMain, session, dialog} = require('electron');
const {randomUUID} = require('node:crypto');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const policy = require('./policy.cjs');

let launcher = null;
let phone = null;
let opening = false;
const launcherPath = path.join(__dirname, 'launcher.html');
const launcherUrl = pathToFileURL(launcherPath).href;
const securePreferences = {
  nodeIntegration: false, contextIsolation: true, sandbox: true,
  webSecurity: true, allowRunningInsecureContent: false,
  webviewTag: false, devTools: false
};
function lockNavigation(contents, allowed) {
  contents.on('will-navigate', event => { if (!allowed(event.url)) event.preventDefault(); });
  contents.on('will-frame-navigate', event => {
    if (!event.isMainFrame || !allowed(event.url)) event.preventDefault();
  });
  contents.on('will-redirect', event => { if (!event.isMainFrame || !allowed(event.url)) event.preventDefault(); });
  contents.on('will-attach-webview', event => event.preventDefault());
  contents.setWindowOpenHandler(() => ({action: 'deny'}));
}
function denyPermissions(ses) {
  ses.setPermissionCheckHandler(() => false);
  ses.setPermissionRequestHandler((_wc, _permission, callback) => callback(false));
  ses.on('will-download', event => event.preventDefault());
}
function createLauncher() {
  const ses = session.fromPartition('launcher-' + randomUUID());
  denyPermissions(ses);
  launcher = new BrowserWindow({
    width: 560, height: 450, minWidth: 450, minHeight: 380,
    title: 'PBX Desktop', autoHideMenuBar: true,
    webPreferences: {...securePreferences, session: ses, preload: path.join(__dirname,'preload.cjs')}
  });
  lockNavigation(launcher.webContents, url => url === launcherUrl);
  launcher.on('closed', () => { launcher = null; });
  launcher.loadFile(launcherPath).catch(() => app.quit());
}
ipcMain.handle('pbx:connect', async (event, value) => {
  if (!launcher || event.sender !== launcher.webContents || event.senderFrame !== launcher.webContents.mainFrame ||
      event.senderFrame.url !== launcherUrl || opening || phone) return {ok: false, error: 'Connection unavailable.'};
  let origin;
  try { origin = policy.validateOrigin(value); } catch (e) {return {ok: false, error: e.message};}
  opening = true;
  try {
    const ses = session.fromPartition('phone-' + randomUUID());
    const win = new BrowserWindow({
      width: 1120, height: 800, minWidth: 460, minHeight: 550, show: false,
      title: 'PBX Desktop — ' + origin, autoHideMenuBar: true,
      webPreferences: {...securePreferences, session: ses}
    });
    phone = win;
    ses.setPermissionCheckHandler((wc, permission, requestingOrigin, details) =>
      wc === win.webContents && policy.sameOrigin(wc.getURL(), origin) &&
      policy.allowMediaCheck(permission, requestingOrigin, details, origin));
    ses.setPermissionRequestHandler((wc, permission, callback, details) =>
      callback(wc === win.webContents && policy.sameOrigin(wc.getURL(), origin) &&
        policy.allowMediaRequest(permission, details, origin)));
    ses.on('will-download', event => event.preventDefault());
    lockNavigation(win.webContents, url => policy.sameOrigin(url, origin));
    win.on('page-title-updated', event => event.preventDefault());
    win.on('closed', () => {
      phone = null;
      if (launcher && !launcher.isDestroyed()) launcher.show();
      else if (!app.isQuitting) createLauncher();
    });
    await win.loadURL(origin + '/');
    if (win.isDestroyed() || !policy.sameOrigin(win.webContents.getURL(), origin)) throw new Error('Server not loaded.');
    launcher.hide();
    win.show();
    return {ok: true};
  } catch {
    if (phone && !phone.isDestroyed()) phone.destroy();
    return {ok: false, error: 'Could not open the server. Check its address, network/VPN, HTTPS certificate and availability.'};
  } finally {opening = false;}
});
if (!app.requestSingleInstanceLock()) app.quit();
else {
  app.on('second-instance', () => {
    const win = phone || launcher;
    if (win && !win.isDestroyed()) { if (win.isMinimized()) win.restore(); win.show(); win.focus(); }
  });
  app.on('before-quit', () => {app.isQuitting = true;});
  app.on('window-all-closed', () => app.quit());
  app.whenReady().then(createLauncher).catch(() => {dialog.showErrorBox('PBX Desktop','Unable to start the client.'); app.quit();});
}
