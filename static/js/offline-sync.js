// IndexedDB queue + auto-sync. Loaded on every page via base.html.
(function () {
  const DB_NAME = 'medpracticum';
  const STORE = 'offline_logs';
  const RETRY_MS = 30000;   // retry while logs are still waiting and we are online
  let syncing = false;
  let lastError = '';

  function openDB() {
    return new Promise((resolve, reject) => {
      if (!window.indexedDB) {
        reject(new Error('This browser cannot store data on the device.'));
        return;
      }
      const req = indexedDB.open(DB_NAME, 1);
      req.onupgradeneeded = () => req.result.createObjectStore(STORE, { keyPath: 'key' });
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
  }

  async function tx(mode, fn) {
    const db = await openDB();
    return new Promise((resolve, reject) => {
      const t = db.transaction(STORE, mode);
      const req = fn(t.objectStore(STORE));
      t.oncomplete = () => resolve(req ? req.result : undefined);
      t.onerror = () => reject(t.error);
      t.onabort = () => reject(t.error);
    });
  }

  function getCookie(name) {
    const match = document.cookie.split('; ').find((c) => c.startsWith(name + '='));
    return match ? decodeURIComponent(match.split('=')[1]) : '';
  }

  async function sendLogs(logs) {
    const res = await fetch('/api/logs/sync/', {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': getCookie('csrftoken'),
      },
      body: JSON.stringify({ logs }),
    });
    if (res.status === 401 || res.status === 403) {
      const err = new Error('Please log in again.');
      err.code = 'auth';
      throw err;
    }
    if (!res.ok) {
      throw new Error('Server error (' + res.status + ')');
    }
    return res.json();
  }

  async function queueLog(original) {
    // Copy into plain data first: Alpine's proxy objects can't be stored in IndexedDB
    const payload = JSON.parse(JSON.stringify(original));
    payload.key = payload.attachment_id + '-' + payload.date; // same day = overwrite
    payload.created_offline = true;
    await tx('readwrite', (s) => s.put(payload));
    updateBanner();
  }

  function pendingCount() {
    return tx('readonly', (s) => s.count()).catch(() => 0);
  }

  /* The banner element (#mp-banner) is hidden by default in base.html and
     only becomes visible with the "show" class. */
  async function updateBanner() {
    const el = document.getElementById('mp-banner');
    if (!el) return;
    const n = await pendingCount();
    const offline = !navigator.onLine;
    if (!offline && n === 0) {
      el.classList.remove('show');
      el.classList.add('hidden');
      return;
    }
    const waiting = n + ' log' + (n === 1 ? '' : 's') + ' waiting to sync';
    let text = offline
      ? "You're offline" + (n ? ' · ' + waiting : ' · new logs will be saved on this device')
      : waiting + '…';
    if (lastError) text += ' (' + lastError + ')';
    el.textContent = text;
    el.classList.remove('hidden');
    el.classList.add('show');
  }

  async function syncQueue() {
    if (syncing || !navigator.onLine) return;
    syncing = true;
    try {
      const logs = await tx('readonly', (s) => s.getAll());
      if (!logs || !logs.length) {
        lastError = '';
        return;
      }
      const result = await sendLogs(logs);
      for (const key of result.synced || []) {
        await tx('readwrite', (s) => s.delete(key));
      }
      lastError = result.errors && result.errors.length ? result.errors[0].error : '';
      if ((result.synced || []).length) {
        window.dispatchEvent(new CustomEvent('mp:synced', { detail: result }));
      }
    } catch (e) {
      // Stay queued; we'll try again on the next retry.
      lastError = (e && e.code === 'auth') ? e.message : '';
    } finally {
      syncing = false;
      updateBanner();
    }
  }

  window.addEventListener('online', () => { updateBanner(); syncQueue(); });
  window.addEventListener('offline', updateBanner);
  document.addEventListener('DOMContentLoaded', () => { updateBanner(); syncQueue(); });

  // Coming back to the tab / app: try again straight away
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) { updateBanner(); syncQueue(); }
  });

  // The "online" event can fire before the connection really works,
  // so keep retrying while logs are still waiting.
  setInterval(async () => {
    if (document.hidden || !navigator.onLine) return;
    if (await pendingCount()) syncQueue();
  }, RETRY_MS);

  window.MPOffline = { queueLog, syncQueue, sendLogs, pendingCount };
})();