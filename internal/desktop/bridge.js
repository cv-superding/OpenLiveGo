// Only the bundled launcher page receives this adapter. The Python launcher
// continues to supply its own pywebview object and ready event.
(() => {
  const channel = window.chrome.webview;
  const pending = new Map();
  let next = 0;
  function call(method, args) {
    return new Promise((resolve, reject) => {
      const id = ++next;
      pending.set(id, resolve);
      try {
        channel.postMessage(JSON.stringify({id, method, args}));
      } catch (error) {
        pending.delete(id);
        reject(error);
      }
    });
  }
  channel.addEventListener('message', event => {
    const message = JSON.parse(event.data);
    // go-webview2 also echoes requests. Only the host supplies a result.
    if (!message.result || !pending.has(message.id)) return;
    pending.get(message.id)(message.result);
    pending.delete(message.id);
  });
  // Surface bootstrap failures even while the native window is still hidden.
  // Do not forward error text, arguments or form values to the native log.
  function startupError(event) {
    if (event.target === window || event.target?.tagName === 'SCRIPT') {
      call('launcher_error', [event.lineno || 0]);
    }
  }
  window.addEventListener('error', startupError, true);
  window.openliveDesktop = true;
  window.pywebview = {api: new Proxy({}, {
    get: (_, key) => typeof key === 'string' && key !== 'then' ? (...args) => call(key, args) : undefined,
  })};
  document.addEventListener('click', event => {
    if (event.target.closest('a')) event.preventDefault();
  }, true);
  window.addEventListener('DOMContentLoaded', () => {
    window.dispatchEvent(new Event('pywebviewready'));
    window.removeEventListener('error', startupError, true);
  }, {once: true});
})();
