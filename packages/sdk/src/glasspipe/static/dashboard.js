const $ = (id) => document.getElementById(id);
const all = (selector, root = document) => [...root.querySelectorAll(selector)];

// ---- Light and dark ----
$('theme').addEventListener('click', () => {
  const root = document.documentElement;
  const dark = root.dataset.theme
    ? root.dataset.theme === 'dark'
    : matchMedia('(prefers-color-scheme: dark)').matches;
  root.dataset.theme = dark ? 'light' : 'dark';
  try { localStorage.setItem('glasspipe-theme', root.dataset.theme); } catch { /* not saved */ }
});

// ---- Copy buttons ----
document.addEventListener('click', async (event) => {
  const button = event.target.closest('[data-copy]');
  if (!button) return;
  const text = all('[data-text]', button.closest('.data')).map((part) => part.textContent).join('\n\n');
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = 'Copied';
  } catch {
    getSelection().selectAllChildren(button.closest('.data').lastElementChild);
    button.textContent = 'Selected';
  }
  setTimeout(() => { button.textContent = 'Copy'; }, 1800);
});

// ---- Share windows ----
function openDialog() {
  const dialog = $('dialog').querySelector('dialog');
  if (!dialog || dialog.open) return;
  dialog.showModal();
  dialog.addEventListener('close', () => { if (dialog.isConnected) $('dialog').replaceChildren(); });
}

// ---- Picking two runs to compare ----
let comparing = false;
const chosen = new Set(); // survives the list refreshing itself

function showCompare() {
  const bar = $('compare-bar');
  if (!bar) return;
  document.body.classList.toggle('comparing', comparing);
  $('compare-start')?.setAttribute('aria-pressed', comparing);
  for (const box of all('[data-run]')) {
    box.checked = chosen.has(box.dataset.run);
    box.disabled = chosen.size >= 2 && !box.checked;
  }
  bar.hidden = !comparing;
  $('compare-text').textContent = ['Tick two runs', 'Tick one more run', 'Ready'][chosen.size];
  $('compare-link').hidden = chosen.size !== 2;
  const [a, b] = chosen;
  $('compare-link').href = `/compare?a=${a}&b=${b}`;
}

function setComparing(on) {
  comparing = on;
  if (!on) chosen.clear();
  showCompare();
}

document.addEventListener('change', (event) => {
  const { run } = event.target.dataset;
  if (!run) return;
  if (event.target.checked) chosen.add(run); else chosen.delete(run);
  showCompare();
});
$('compare-start')?.addEventListener('click', () => setComparing(!comparing));
$('compare-clear')?.addEventListener('click', () => setComparing(false));

// The list asks for news with a fingerprint of what it shows, and gets an empty
// answer when nothing changed, so it never redraws under your mouse for nothing.
document.body.addEventListener('htmx:configRequest', ({ detail }) => {
  if (detail.elt.id === 'runs') detail.headers['X-Seen'] = $('runs-seen').dataset.seen;
  if (detail.elt.id === 'run') detail.parameters.step = picked()?.dataset.id ?? '';
  if (detail.elt.id === 'filters') {
    for (const [name, value] of Object.entries(detail.parameters)) if (!value) delete detail.parameters[name];
  }
});

// ---- One run ----
const picked = () => document.querySelector('.step[aria-pressed=true]')?.closest('.row');
const folded = new Set();
let tab = 'steps';

function applyFolds() {
  let hideBelow = Infinity;
  for (const row of all('.row')) {
    const depth = Number(row.dataset.depth);
    row.hidden = depth > hideBelow;
    if (row.hidden) continue;
    const isFolded = folded.has(row.dataset.id);
    row.querySelector('.fold')?.setAttribute('aria-expanded', !isFolded);
    hideBelow = isFolded ? depth : Infinity;
  }
}

function openTab(name) {
  tab = name;
  for (const button of all('[role=tab]')) {
    const on = button.id === `tab-${name}`;
    button.setAttribute('aria-selected', on);
    button.tabIndex = on ? 0 : -1;
    $(button.getAttribute('aria-controls')).hidden = !on;
  }
}

// Plays the run again at a watchable speed: 2 to 8 seconds
let stopTimer = 0;
function replay() {
  const chart = $('chart');
  const stop = () => {
    clearTimeout(stopTimer);
    chart.classList.remove('playing');
    $('replay').textContent = 'Replay';
  };
  if (chart.classList.contains('playing')) return stop();
  openTab('steps');
  const seconds = Math.min(8, Math.max(2, Number(chart.dataset.ms) / 1000));
  chart.style.setProperty('--play', `${seconds}s`);
  chart.classList.add('playing');
  $('replay').textContent = 'Stop';
  stopTimer = setTimeout(stop, seconds * 1000 + 300);
}

document.addEventListener('click', (event) => {
  const step = event.target.closest('.step');
  const fold = event.target.closest('.fold');
  const tabButton = event.target.closest('[role=tab]');
  if (step) all('.step').forEach((other) => other.setAttribute('aria-pressed', other === step));
  if (fold) {
    const { id } = fold.closest('.row').dataset;
    if (!folded.delete(id)) folded.add(id);
    applyFolds();
  }
  if (tabButton) openTab(tabButton.id.replace('tab-', ''));
  if (event.target.closest('#replay')) replay();
});

document.addEventListener('keydown', (event) => {
  const move = (items, from, by) => {
    const next = items[items.indexOf(from) + by];
    if (!next) return;
    event.preventDefault();
    next.focus();
    next.click();
  };
  const step = event.target.closest?.('.step');
  if (step && event.key === 'ArrowDown') move(all('.row:not([hidden]) .step'), step, 1);
  if (step && event.key === 'ArrowUp') move(all('.row:not([hidden]) .step'), step, -1);
  if (event.target.matches?.('[role=tab]')) {
    if (event.key === 'ArrowRight') move(all('[role=tab]'), event.target, 1);
    if (event.key === 'ArrowLeft') move(all('[role=tab]'), event.target, -1);
  }
});

document.body.addEventListener('htmx:afterSwap', ({ detail }) => {
  const seen = detail.xhr.getResponseHeader('X-Seen');
  if (seen && $('runs-seen')) $('runs-seen').dataset.seen = seen;
  openDialog();
  showCompare();
});

// htmx finishes copying attributes a moment after a swap, so redraw after that
document.body.addEventListener('htmx:afterSettle', ({ detail }) => {
  if (detail.target.id === 'run' && $('run')) { // a run that is still going was redrawn
    applyFolds();
    openTab(tab);
  }
});

showCompare();
