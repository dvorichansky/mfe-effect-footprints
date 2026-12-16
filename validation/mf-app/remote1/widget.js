// Remote 1. Planted conflicts with remote 2 (W/W and R/W): sharedConfig, localStorage "auth",
// id "toast", .button, --brand. Own locations (no conflict): r1Private, "r1:cart", "r1-panel", .r1-card.
// Host-remote conflict: reads id "root" written by the host HTML (R/W).
function css(text) { const s = document.createElement('style'); s.textContent = text; document.head.appendChild(s); }
export function mount(el) {
  window.sharedConfig = { owner: 'remote1' };
  window.r1Private = 1;
  localStorage.setItem('auth', 'r1-token');
  localStorage.setItem('r1:cart', '[]');
  css(':root { --brand: #c00; } .button { padding: 4px; } .r1-card { margin: 2px; }');
  const panel = document.createElement('div');
  panel.id = 'r1-panel';
  panel.innerHTML = '<button class="button">r1</button>';
  el.appendChild(panel);
  const toast = document.createElement('div');
  toast.id = 'toast';
  document.body.appendChild(toast);
  setTimeout(() => {
    const t = document.getElementById('toast');
    const root = document.getElementById('root');
    t.textContent = 'remote1 ' + (window.sharedConfig.owner) + ' ' + localStorage.getItem('auth') + ' ' + !!root;
  }, 300);
}
