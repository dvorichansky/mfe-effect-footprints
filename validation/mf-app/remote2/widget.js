// Remote 2. Planted conflicts with remote 1 (W/W and R/W): sharedConfig, localStorage "auth",
// id "toast", .button, --brand. Own locations (no conflict): r2Private, "r2:cart", "r2-panel", .r2-card.
// Host-remote conflict: none planted.
function css(text) { const s = document.createElement('style'); s.textContent = text; document.head.appendChild(s); }
export function mount(el) {
  window.sharedConfig = { owner: 'remote2' };
  window.r2Private = 1;
  localStorage.setItem('auth', 'r2-token');
  localStorage.setItem('r2:cart', '[]');
  css(':root { --brand: #0a0; } .button { padding: 8px; } .r2-card { margin: 2px; }');
  const panel = document.createElement('div');
  panel.id = 'r2-panel';
  panel.innerHTML = '<button class="button">r2</button>';
  el.appendChild(panel);
  const toast = document.createElement('div');
  toast.id = 'toast';
  document.body.appendChild(toast);
  setTimeout(() => {
    const t = document.getElementById('toast');
    t.textContent = 'remote2 ' + (window.sharedConfig.owner) + ' ' + localStorage.getItem('auth');
  }, 300);
}
