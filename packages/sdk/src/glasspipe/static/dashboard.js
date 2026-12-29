const $ = (id) => document.getElementById(id);
const all = (selector, root = document) => [...root.querySelectorAll(selector)];

// ---- Motion ----
const calm = matchMedia('(prefers-reduced-motion: reduce)');
const GLIDE = 'cubic-bezier(.22, .9, .24, 1)';
const move = (el, from, duration = 320, delay = 0) => {
  if (!calm.matches) el.animate([from, {}], { duration, delay, easing: GLIDE, fill: 'backwards' });
};

// Where everything marked data-spot sits, so that after a change each piece can
// glide from its old place to its new one. offsetTop ignores moves in progress.
const spots = (root) => new Map(all('[data-spot]', root).filter((el) => !el.hidden).map((el) => [el.dataset.spot, el.offsetTop]));
function glideFrom(before, root) {
  for (const el of all('[data-spot]', root)) {
    if (el.hidden) continue;
    const old = before.get(el.dataset.spot);
    if (old === undefined) move(el, { opacity: 0, transform: 'translateY(8px)' });
    else if (old !== el.offsetTop) move(el, { transform: `translateY(${old - el.offsetTop}px)` });
  }
}

// Lets a box grow or shrink to fit its new contents
function resizeFrom(el, before) {
  const after = el.offsetHeight;
  if (calm.matches || before === after) return;
  el.animate([{ height: `${before}px`, overflow: 'clip' }, { height: `${after}px`, overflow: 'clip' }], { duration: 300, easing: GLIDE });
}

const sign = (el, name) => el.querySelector('use').setAttribute('href', `#i-${name}`);

// ---- Copy buttons ----
document.addEventListener('click', async (event) => {
  const button = event.target.closest('[data-copy]');
  if (!button) return;
  const say = (word, name) => { button.lastElementChild.textContent = word; sign(button, name); };
  const text = all('[data-text]', button.closest('.data')).map((part) => part.textContent).join('\n\n');
  try {
    await navigator.clipboard.writeText(text);
    say('Copied', 'check');
  } catch {
    getSelection().selectAllChildren(button.closest('.data').lastElementChild);
    say('Selected', 'check');
  }
  setTimeout(() => say('Copy', 'copy'), 1800);
});

// ---- Windows ----
function openDialog(last) {
  const dialog = $('dialog').querySelector('dialog');
  if (!dialog || dialog.open) return;
  dialog.classList.toggle('next', Boolean(last));
  dialog.showModal();
  if (last) {
    resizeFrom(dialog, last);
    [...dialog.children].forEach((part, i) => move(part, { opacity: 0, transform: 'translateY(8px)' }, 300, i * 35));
    dialog.offsetWidth; // let it open without the effect before it gets it back for closing
    dialog.classList.remove('next');
  }
  dialog.addEventListener('close', async () => {
    await Promise.allSettled(dialog.getAnimations().map((a) => a.finished));
    if (dialog.isConnected && !dialog.open) dialog.remove();
  });
}

// Pressing the dark area around a window closes it
document.addEventListener('click', (event) => {
  if (event.target.tagName !== 'DIALOG') return;
  const box = event.target.getBoundingClientRect();
  const inside = event.clientX >= box.left && event.clientX <= box.right && event.clientY >= box.top && event.clientY <= box.bottom;
  if (!inside) event.target.close('no');
});

// Our own "are you sure?" in place of the browser's
document.body.addEventListener('htmx:confirm', (event) => {
  if (!event.detail.question) return;
  event.preventDefault();
  const dialog = $('confirm');
  $('confirm-text').textContent = event.detail.question;
  dialog.returnValue = 'no';
  dialog.addEventListener('close', () => {
    if (dialog.returnValue === 'yes') event.detail.issueRequest(true);
  }, { once: true });
  dialog.showModal();
});

// ---- Search and the version menu ----
function openMenu(on, focus = true) {
  const button = $('versions')?.querySelector('button');
  if (!button || (button.getAttribute('aria-expanded') === 'true') === on) return;
  button.setAttribute('aria-expanded', on);
  $('versions-list').hidden = !on;
  if (focus) (on ? $('versions-list').querySelector(':checked') : button).focus();
}

document.addEventListener('click', (event) => {
  if (event.target.closest('#versions > button')) return openMenu($('versions-list').hidden);
  // Arrow keys also "click" a choice, without a position: the menu stays open for those
  if (event.target.closest('#versions-list label')) { if (event.clientX || event.clientY) openMenu(false); } else openMenu(false, false);
  if (event.target.closest('#q-clear')) {
    $('q').value = '';
    $('q').dispatchEvent(new Event('input', { bubbles: true }));
    $('q').focus();
  }
  if (event.target.closest('#compare-start')) setComparing(!comparing);
  if (event.target.closest('#compare-clear')) setComparing(false);
});
document.addEventListener('focusout', (event) => {
  if (event.target.closest('#versions') && event.relatedTarget && !event.relatedTarget.closest('#versions')) openMenu(false, false);
});
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' || (event.key === 'Enter' && event.target.closest?.('#versions-list'))) {
    if ($('versions-list')?.hidden === false) { event.preventDefault(); openMenu(false); }
  }
  if (event.key === '/' && $('q') && !event.target.matches('input') && !document.querySelector('dialog[open]')) {
    event.preventDefault();
    $('q').select();
  }
});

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
  if (!comparing) return; // leave the words alone while the bar slides away
  $('compare-text').textContent = ['Tick two runs', 'Tick one more run', 'Ready to compare'][chosen.size];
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
  if (event.target.name === 'version') $('versions').querySelector('button span').textContent = event.target.value || 'Any version';
  const { run } = event.target.dataset;
  if (!run) return;
  if (event.target.checked) chosen.add(run); else chosen.delete(run);
  showCompare();
});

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
  const before = $('chart') && spots($('chart'));
  let hideBelow = Infinity;
  for (const row of all('.row')) {
    const depth = Number(row.dataset.depth);
    row.hidden = depth > hideBelow;
    if (row.hidden) continue;
    const isFolded = folded.has(row.dataset.id);
    row.querySelector('.fold')?.setAttribute('aria-expanded', !isFolded);
    hideBelow = isFolded ? depth : Infinity;
  }
  return before;
}

// Puts the two highlights where they belong. They glide there by themselves.
function place() {
  const thumb = document.querySelector('.thumb');
  const on = document.querySelector('.tabs [aria-selected=true]');
  if (thumb && on) {
    thumb.style.width = `${on.offsetWidth}px`;
    thumb.style.transform = `translateX(${on.offsetLeft}px)`;
  }
  const cursor = document.querySelector('.cursor');
  if (!cursor) return;
  const row = picked();
  cursor.hidden = !row || row.hidden;
  if (!cursor.hidden) cursor.style.transform = `translateY(${row.offsetTop}px)`;
}

function openTab(name) {
  const names = all('[role=tab]').map((button) => button.id.replace('tab-', ''));
  const way = Math.sign(names.indexOf(name) - names.indexOf(tab));
  tab = name;
  for (const button of all('[role=tab]')) {
    const on = button.id === `tab-${name}`;
    button.setAttribute('aria-selected', on);
    button.tabIndex = on ? 0 : -1;
    $(button.getAttribute('aria-controls')).hidden = !on;
    if (on && way) move($(button.getAttribute('aria-controls')), { opacity: 0, transform: `translateX(${way * 16}px)` });
  }
  place();
}

// Plays the run again at a watchable speed: 2 to 8 seconds
let stopTimer = 0;
function replay() {
  const chart = $('chart');
  const label = (word, name) => { $('replay').lastElementChild.textContent = word; sign($('replay'), name); };
  const stop = () => {
    clearTimeout(stopTimer);
    chart.classList.remove('playing');
    label('Replay', 'play');
  };
  if (chart.classList.contains('playing')) return stop();
  openTab('steps');
  const seconds = Math.min(8, Math.max(2, Number(chart.dataset.ms) / 1000));
  chart.style.setProperty('--play', `${seconds}s`);
  chart.classList.add('playing');
  label('Stop', 'stop');
  stopTimer = setTimeout(stop, seconds * 1000 + 300);
}

document.addEventListener('click', (event) => {
  const step = event.target.closest('.step');
  const fold = event.target.closest('.fold');
  const tabButton = event.target.closest('[role=tab]');
  if (step) {
    all('.step').forEach((other) => other.setAttribute('aria-pressed', other === step));
    place();
  }
  if (fold) {
    const { id } = fold.closest('.row').dataset;
    if (!folded.delete(id)) folded.add(id);
    glideFrom(applyFolds(), $('chart'));
    place();
  }
  if (tabButton) openTab(tabButton.id.replace('tab-', ''));
  if (event.target.closest('#replay')) replay();
});

document.addEventListener('keydown', (event) => {
  const go = (items, from, by) => {
    const next = items[items.indexOf(from) + by];
    if (!next) return;
    event.preventDefault();
    next.focus();
    next.click();
  };
  const step = event.target.closest?.('.step');
  if (step && event.key === 'ArrowDown') go(all('.row:not([hidden]) .step'), step, 1);
  if (step && event.key === 'ArrowUp') go(all('.row:not([hidden]) .step'), step, -1);
  if (event.target.matches?.('[role=tab]')) {
    if (event.key === 'ArrowRight') go(all('[role=tab]'), event.target, 1);
    if (event.key === 'ArrowLeft') go(all('[role=tab]'), event.target, -1);
  }
});

let before = {};
document.body.addEventListener('htmx:beforeSwap', ({ detail }) => {
  if (detail.elt.id === 'runs' && $('confirm').open) { // don't redraw behind the question
    detail.shouldSwap = false;
    return;
  }
  before = {
    runs: $('runs') && spots($('runs')),
    view: $('view-steps')?.offsetHeight,
    dialog: $('dialog').querySelector('dialog[open]')?.offsetHeight,
  };
});

document.body.addEventListener('htmx:afterSwap', ({ detail }) => {
  const seen = detail.xhr.getResponseHeader('X-Seen');
  if (seen && $('runs-seen')) $('runs-seen').dataset.seen = seen;
  if (detail.target.id === 'runs' && before.runs) glideFrom(before.runs, $('runs'));
  if (detail.target.id === 'details') {
    resizeFrom($('view-steps'), before.view);
    [...$('details').children].forEach((part, i) => move(part, { opacity: 0, transform: 'translateY(8px)' }, 300, Math.min(i, 5) * 30));
  }
  if (detail.target.id === 'dialog') openDialog(before.dialog);
  showCompare();
});

// htmx finishes copying attributes a moment after a swap, so redraw after that
document.body.addEventListener('htmx:afterSettle', ({ detail }) => {
  if (detail.target.id === 'run' && $('run')) { // a run that is still going was redrawn
    applyFolds();
    openTab(tab);
  }
});

// The bars draw themselves once, in the order the steps ran
const chart = $('chart');
if (chart && !calm.matches && !$('run').hasAttribute('data-live')) {
  chart.style.setProperty('--play', '.6s');
  chart.classList.add('drawing');
  setTimeout(() => chart.classList.remove('drawing'), 900);
}

// The font changes how wide the tabs are, so only start gliding after it arrived
document.fonts.ready.then(() => {
  place();
  requestAnimationFrame(() => requestAnimationFrame(() => document.body.classList.add('ready')));
});
addEventListener('resize', place);
place();
showCompare();
