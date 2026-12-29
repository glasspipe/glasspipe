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
  const text = all('pre', button.closest('.data')).map((pre) => pre.textContent).join('\n\n');
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = 'Copied';
  } catch {
    getSelection().selectAllChildren(button.closest('.data').querySelector('pre'));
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

// ---- The list of runs ----
const chosen = new Set(); // runs ticked for comparing; survives the list refreshing itself

function showCompare() {
  const boxes = all('[data-run]');
  for (const box of boxes) {
    box.checked = chosen.has(box.dataset.run);
    box.disabled = chosen.size >= 2 && !box.checked;
  }
  const bar = $('compare-bar');
  if (!bar) return;
  bar.hidden = chosen.size === 0;
  $('compare-text').textContent = chosen.size === 2 ? '2 runs picked' : 'Pick one more run to compare';
  $('compare-link').hidden = chosen.size !== 2;
  // The older run is A, so "slower" and "faster" read from before to after
  const order = boxes.map((box) => box.dataset.run);
  const [b, a] = [...chosen].sort((x, y) => order.indexOf(x) - order.indexOf(y));
  $('compare-link').href = `/compare?a=${a}&b=${b}`;
}

document.addEventListener('change', (event) => {
  const { run } = event.target.dataset;
  if (!run) return;
  if (event.target.checked) chosen.add(run); else chosen.delete(run);
  showCompare();
});
$('compare-clear')?.addEventListener('click', () => { chosen.clear(); showCompare(); });

// The list asks for news with a fingerprint of what it shows, and gets an empty
// answer when nothing changed, so it never redraws under your mouse for nothing.
document.body.addEventListener('htmx:configRequest', ({ detail }) => {
  if (detail.elt.id === 'runs') detail.headers['X-Seen'] = $('runs-seen').dataset.seen;
  if (detail.elt.id === 'run') detail.parameters.step = picked()?.dataset.id ?? 'run';
  if (detail.elt.id === 'filters') {
    for (const [name, value] of Object.entries(detail.parameters)) if (!value) delete detail.parameters[name];
  }
});

// ---- One run ----
const picked = () => document.querySelector('.step[aria-pressed=true]')?.closest('.row');
const folded = new Set();
let closed = false;
let tab = 'timeline';

function drawPick(glide = true) {
  const row = picked();
  if (!row || !$('chart')) return;
  const layout = $('view-timeline');
  layout.classList.toggle('closed', closed);
  layout.classList.toggle('still', !glide);
  $('pick').hidden = row.hidden;
  $('pick').style.height = `${row.offsetHeight}px`;
  $('pick').style.transform = `translateY(${row.offsetTop}px)`;

  // The wire from the step to its details. The details stay on screen while a
  // long timeline scrolls, so the wire follows them.
  const frame = $('link').getBoundingClientRect();
  const from = row.getBoundingClientRect();
  const panel = layout.querySelector('.details').getBoundingClientRect();
  const y1 = from.top + from.height / 2 - frame.top;
  const y2 = panel.top + 34 - frame.top;
  const width = frame.width;
  const d = `M0 ${y1}L${width * 0.25} ${y1}L${width * 0.75} ${y2}L${width} ${y2}`;
  const path = $('link').querySelector('path');
  path.setAttribute('d', d);
  path.style.d = `path("${d}")`;
  $('link').querySelector('circle').setAttribute('transform', `translate(${width} ${y2})`);
  $('link').style.visibility = row.hidden ? 'hidden' : '';
}

function pick(row) {
  all('.step').forEach((step) => step.setAttribute('aria-pressed', step.closest('.row') === row));
  closed = false;
  drawPick();
}

function applyFolds() {
  let hideBelow = Infinity;
  for (const row of all('.row')) {
    const depth = Number(row.dataset.depth);
    row.hidden = depth > hideBelow;
    if (row.hidden) continue;
    const fold = row.querySelector('.fold');
    const isFolded = folded.has(row.dataset.id);
    fold?.setAttribute('aria-expanded', !isFolded);
    hideBelow = isFolded ? depth : Infinity;
  }
}

function openTab(name) {
  tab = name;
  for (const button of all('.tabs [role=tab]')) {
    const on = button.id === `tab-${name}`;
    button.setAttribute('aria-selected', on);
    button.tabIndex = on ? 0 : -1;
    $(button.getAttribute('aria-controls')).hidden = !on;
  }
  if (name === 'timeline') drawPick(false);
}

// Plays the run again at a watchable speed: 2 to 8 seconds
let stopTimer = 0;
function replay() {
  const chart = $('chart');
  clearTimeout(stopTimer);
  if (chart.classList.contains('playing')) {
    chart.classList.remove('playing');
    $('replay').textContent = 'Replay';
    return;
  }
  openTab('timeline');
  const seconds = Math.min(8, Math.max(2, Number(chart.dataset.ms) / 1000));
  chart.style.setProperty('--play', `${seconds}s`);
  chart.classList.add('playing');
  $('replay').textContent = 'Stop';
  stopTimer = setTimeout(() => {
    chart.classList.remove('playing');
    $('replay').textContent = 'Replay';
  }, seconds * 1000 + 300);
}

document.addEventListener('click', (event) => {
  const step = event.target.closest('.step');
  const fold = event.target.closest('.fold');
  const tabButton = event.target.closest('.tabs [role=tab]');
  if (step) pick(step.closest('.row'));
  if (fold) {
    const { id } = fold.closest('.row').dataset;
    if (!folded.delete(id)) folded.add(id);
    applyFolds();
    drawPick();
  }
  if (tabButton) openTab(tabButton.id.replace('tab-', ''));
  if (event.target.closest('#close')) { closed = true; drawPick(); picked()?.querySelector('.step').focus(); }
  if (event.target.closest('#replay')) replay();
});

document.addEventListener('keydown', (event) => {
  const step = event.target.closest?.('.step');
  if (step && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
    const steps = all('.row:not([hidden]) .step');
    const next = steps[steps.indexOf(step) + (event.key === 'ArrowDown' ? 1 : -1)];
    if (!next) return;
    event.preventDefault();
    next.focus();
    next.click();
  }
  if (event.target.matches?.('[role=tab]') && (event.key === 'ArrowRight' || event.key === 'ArrowLeft')) {
    openTab(tab === 'timeline' ? 'cost' : 'timeline');
    $(`tab-${tab}`).focus();
  }
});

addEventListener('resize', () => drawPick(false));
addEventListener('scroll', () => drawPick(false), { passive: true });

document.body.addEventListener('htmx:afterSwap', ({ detail }) => {
  const seen = detail.xhr.getResponseHeader('X-Seen');
  if (seen && $('runs-seen')) $('runs-seen').dataset.seen = seen;
  openDialog();
  showCompare();
  drawPick(false);
});

// htmx finishes copying attributes a moment after a swap, so redraw after that
document.body.addEventListener('htmx:afterSettle', ({ detail }) => {
  if (detail.target.id === 'run' && $('run')) { // a run that is still going was redrawn
    applyFolds();
    openTab(tab);
    drawPick(false);
  }
});

showCompare();
if ($('chart')) {
  drawPick(false);
  document.fonts?.ready.then(() => drawPick(false));
}
