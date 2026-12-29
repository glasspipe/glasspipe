// The page works without this file: steps are plain <details>. This adds the side
// panel on wide screens, filtering, copying and the replay.
const $ = (id) => document.getElementById(id);
const all = (selector, root = document) => [...root.querySelectorAll(selector)];
const steps = all('.step');
const wide = matchMedia('(min-width: 960px)');
const calm = matchMedia('(prefers-reduced-motion: reduce)');

// ---- Picking a step ----
const panel = $('details');
const hint = panel?.firstElementChild;
const pick = document.querySelector('.pick');
let picked = null; // the step in the side panel
let inPanel = null; // its details, on loan from the step

function giveBack() {
  if (inPanel) picked.append(inPanel);
  inPanel = null;
}

function select(step) {
  if (step === picked && inPanel) return;
  giveBack();
  picked?.firstElementChild.setAttribute('aria-pressed', false);
  picked = step;
  step.firstElementChild.setAttribute('aria-pressed', true);
  inPanel = step.querySelector('.body');
  panel.replaceChildren(inPanel);
  inPanel.scrollTop = 0;
  movePick();
}

function movePick() {
  pick.hidden = !wide.matches || !picked || picked.hidden;
  if (pick.hidden) return pick.classList.remove('ready');
  pick.style.transform = `translateY(${picked.offsetTop}px)`;
  // Only glide from one step to another, not into place the first time
  requestAnimationFrame(() => pick.classList.add('ready'));
}

function fit() {
  for (const step of steps) {
    const row = step.firstElementChild;
    if (wide.matches) {
      step.open = false;
      row.setAttribute('role', 'button');
      row.setAttribute('aria-pressed', step === picked);
    } else {
      row.removeAttribute('role');
      row.removeAttribute('aria-pressed');
    }
  }
  if (wide.matches) return select(picked ?? $(panel.dataset.first));
  giveBack();
  panel.replaceChildren(hint);
  movePick();
}

function show(step) {
  if (step.hidden) filter('');
  if (wide.matches) select(step); else step.open = true;
  step.scrollIntoView({ block: wide.matches ? 'nearest' : 'start', behavior: calm.matches ? 'auto' : 'smooth' });
  step.firstElementChild.focus({ preventScroll: true });
}

$('steps')?.addEventListener('click', (event) => {
  const row = event.target.closest('.step > summary');
  if (!row || !wide.matches) return;
  event.preventDefault();
  select(row.parentElement);
});

$('steps')?.addEventListener('keydown', (event) => {
  const by = { ArrowDown: 1, ArrowUp: -1 }[event.key];
  const step = event.target.matches('.step > summary') && event.target.parentElement;
  if (!by || !step) return;
  const shown = steps.filter((other) => !other.hidden);
  const next = shown[shown.indexOf(step) + by];
  if (!next) return;
  event.preventDefault();
  next.firstElementChild.focus();
  if (wide.matches) select(next);
});

// ---- Showing one kind of step ----
function filter(kind) {
  for (const step of steps) step.hidden = Boolean(kind) && step.dataset.kind !== kind;
  for (const button of all('.kinds button')) button.setAttribute('aria-pressed', button.dataset.kind === kind);
  pick.classList.remove('ready');
  movePick();
}

// ---- Copying ----
async function copy(button, text) {
  const label = button.querySelector('span');
  const before = button.dataset.label ??= label.textContent;
  try {
    await navigator.clipboard.writeText(text);
    label.textContent = 'Copied';
  } catch {
    label.textContent = "Couldn't copy";
  }
  setTimeout(() => { label.textContent = before; }, 1800);
}

document.addEventListener('click', (event) => {
  const jump = event.target.closest('[data-jump]');
  const kind = event.target.closest('.kinds button');
  const copier = event.target.closest('[data-copy]');
  if (jump) {
    event.preventDefault();
    show($(jump.hash.slice(1)));
  }
  if (kind) filter(kind.dataset.kind);
  if (copier) copy(copier, copier.closest('.data').querySelector('[data-text]').innerText.trim());
});
$('copy-link')?.addEventListener('click', () => copy($('copy-link'), location.origin + location.pathname));

// ---- Replay: the run again, at a speed you can watch (3 to 10 seconds) ----
let frame = 0;
function stop() {
  cancelAnimationFrame(frame);
  frame = 0;
  $('chart').classList.remove('playing');
  $('player').hidden = true;
}

function replay() {
  if (frame) stop();
  filter('');
  const chart = $('chart');
  const total = Number(chart.dataset.ms);
  const seconds = Math.min(10, Math.max(3, total / 1000, steps.length / 12));
  const order = steps.map((step) => ({ step, at: Number(step.style.getPropertyValue('--s')), top: step.getBoundingClientRect().top + scrollY })).sort((a, b) => a.at - b.at);
  const [bar, time, name] = [$('player').querySelector('i'), $('player-time'), $('player-step')];
  let began = null;
  let last = 0;
  let now = -1;
  let follow = true;
  const letGo = () => { follow = false; };
  for (const sign of ['wheel', 'touchmove']) addEventListener(sign, letGo, { once: true, passive: true });
  chart.style.setProperty('--play', `${seconds}s`);
  chart.classList.add('playing');
  $('player').hidden = false;

  const tick = (clock) => {
    if (began === null) began = last = clock;
    const part = Math.min((clock - began) / 1000 / seconds, 1);
    const before = now;
    while (now + 1 < order.length && order[now + 1].at <= part) now += 1;
    if (now !== before) name.textContent = order[now].step.querySelector('.name').textContent;
    // Keep the current step in view until the reader scrolls for themselves
    const ahead = order[Math.max(now, 0)].top - innerHeight * 0.6 - scrollY;
    if (follow && ahead > 1) scrollTo({ top: scrollY + Math.max(1, ahead * (1 - Math.exp((last - clock) / 150))), behavior: 'instant' });
    last = clock;
    bar.style.transform = `scaleX(${part})`;
    time.textContent = total < 1000 ? `${Math.round(part * total)}ms` : `${(part * total / 1000).toFixed(1)}s`;
    if (part < 1) frame = requestAnimationFrame(tick); else frame = setTimeout(stop, 900);
  };
  frame = requestAnimationFrame(tick);
}
$('replay')?.addEventListener('click', replay);
$('player-stop').addEventListener('click', () => { stop(); $('replay').focus({ preventScroll: true }); });
if (calm.matches && $('replay')) $('replay').hidden = true;

// ---- Start ----
if (steps.length) {
  fit();
  wide.addEventListener('change', fit);
  const linked = /^#step-\d+$/.test(location.hash) && $(location.hash.slice(1));
  if (linked) show(linked);
}
