(() => {
  function renderMath(root) {
    if (!window.renderMathInElement) return;
    root.querySelectorAll('.math').forEach(element => renderMathInElement(element, {
      delimiters: [{left:'$$', right:'$$', display:true}, {left:'$', right:'$', display:false}],
      throwOnError: false
    }));
  }
  let previous = null;
  function inspectQueue() {
    const node = document.querySelector('.queue-snapshot');
    if (!node) return;
    const state = {pending: Number(node.dataset.pending), done: new Set((node.dataset.done || '').split(',').filter(Boolean))};
    if (previous && document.visibilityState !== 'unloaded' && 'Notification' in window && Notification.permission === 'granted') {
      const finished = [...state.done].filter(id => !previous.done.has(id));
      if (previous.pending > 0 && state.pending === 0) new Notification('Flashback', {body:'La cola se ha vaciado.'});
      else if (finished.length) new Notification('Flashback', {body:`Ha terminado el trabajo #${finished[0]}.`});
    }
    previous = state;
  }
  document.addEventListener('DOMContentLoaded', () => {
    renderMath(document); inspectQueue();
    document.querySelectorAll('select[data-nav]').forEach(select => select.addEventListener('change', () => { window.location.href = select.value; }));
    const button = document.querySelector('#notifications');
    if (button) button.addEventListener('click', async () => {
      const status = document.querySelector('#notification-status');
      if (!('Notification' in window)) { status.textContent = 'Este navegador no admite notificaciones.'; return; }
      const permission = await Notification.requestPermission();
      status.textContent = permission === 'granted' ? 'Notificaciones activadas.' : 'No se han activado las notificaciones.';
    });
  });
  document.addEventListener('htmx:afterSwap', event => {
    renderMath(event.detail.target); inspectQueue();
    const activity = event.detail.target;
    if (activity.id === 'build-activity') {
      const status = activity.querySelector('.build-snapshot')?.dataset.status;
      if (status !== activity.dataset.initialStatus && ['outline_ready', 'ready'].includes(status)) window.location.reload();
    }
  });
})();
