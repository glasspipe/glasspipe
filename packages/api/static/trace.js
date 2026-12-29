// The page works without this file: steps are plain <details>. This adds the side
// panel on wide screens, filtering, copying and the replay.
const $ = (id) => document.getElementById(id);
const all = (selector, root = document) => [...root.querySelectorAll(selector)];
const steps = all('.step');
const wide = matchMedia('(min-width: 960px)');
const calm = matchMedia('(prefers-reduced-motion: reduce)');

// ---- Motion, as in the dashboard. A new press takes over from where things are now. ----
const GLIDE = 'cubic-bezier(.22, .9, .24, 1)';
const moving = new WeakMap();
function move(el, from, to = {}, duration = 320, delay = 0) {
  moving.get(el)?.cancel();
  if (!calm.matches) moving.set(el, el.animate([from, to], { duration, delay, easing: GLIDE, fill: 'backwards' }));
}
const arrive = (parts) => parts.forEach((part, i) => move(part, { opacity: 0, transform: 'translateY(8px)' }, {}, 300, Math.min(i, 5) * 30));

// Lets a box grow or shrink to fit its new contents
function resizeFrom(el, before) {
  moving.get(el)?.cancel();
  const after = el.offsetHeight;
  if (before !== after) move(el, { height: `${before}px`, overflow: 'clip' }, { height: `${after}px`, overflow: 'clip' }, 300);
}

const sign = (el, name) => el.querySelector('use').setAttribute('href', `#i-${name}`);

// ---- Picking a step ----
const panel = $('details');
const hint = panel?.firstElementChild;
const cursor = document.querySelector('.cursor');
const split = document.querySelector('.split');
let picked = null; // the step in the side panel
let inPanel = null; // its details, on loan from the step

function giveBack() {
  if (inPanel) picked.append(inPanel);
  inPanel = null;
}

function select(step) {
  if (step === picked && inPanel) return;
  const before = split.offsetHeight;
  const first = !picked;
  giveBack();
  picked?.firstElementChild.setAttribute('aria-pressed', false);
  picked = step;
  step.firstElementChild.setAttribute('aria-pressed', true);
  inPanel = step.querySelector('.body');
  panel.replaceChildren(inPanel);
  inPanel.scrollTop = 0;
  place();
  if (first) return;
  resizeFrom(split, before);
  arrive([...inPanel.children]);
}

// Puts the two highlights where they belong. They glide there by themselves.
function place() {
  const thumb = document.querySelector('.thumb');
  if (thumb) {
    const on = document.querySelector('.kinds [aria-pressed=true]');
    thumb.style.width = `${on.offsetWidth}px`;
    thumb.style.height = `${on.offsetHeight}px`;
    thumb.style.transform = `translate(${on.offsetLeft}px, ${on.offsetTop}px)`;
  }
  if (!cursor) return;
  cursor.hidden = !wide.matches || !picked || picked.hidden;
  if (!cursor.hidden) cursor.style.transform = `translateY(${picked.offsetTop}px)`;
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
  place();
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
  const buttons = all('.kinds button');
  if (!buttons.length || buttons.find((button) => button.dataset.kind === kind).getAttribute('aria-pressed') === 'true') return;
  const top = (step) => step.getBoundingClientRect().top;
  const before = new Map(steps.filter((step) => !step.hidden).map((step) => [step, top(step)]));
  const height = split.offsetHeight;
  for (const step of steps) step.hidden = Boolean(kind) && step.dataset.kind !== kind;
  for (const button of buttons) button.setAttribute('aria-pressed', button.dataset.kind === kind);
  for (const step of steps) moving.get(step)?.cancel();
  place();
  resizeFrom(split, height);
  // Only what is on screen needs to move. Steps from far away just appear.
  const after = steps.filter((step) => !step.hidden).map((step) => [step, top(step)]);
  for (const [step, now] of after.filter(([, now]) => now > -60 && now < innerHeight)) {
    const old = before.get(step);
    if (old === undefined || Math.abs(old - now) > innerHeight) move(step, { opacity: 0, transform: 'translateY(8px)' });
    else if (old !== now) move(step, { transform: `translateY(${old - now}px)` });
  }
}

// ---- Copying ----
async function copy(button, text) {
  const label = button.querySelector('span');
  const before = button.dataset.label ??= label.textContent;
  try {
    await navigator.clipboard.writeText(text);
    label.textContent = 'Copied';
    sign(button, 'check');
  } catch {
    label.textContent = "Couldn't copy";
  }
  setTimeout(() => { label.textContent = before; sign(button, button.id === 'copy-link' ? 'link' : 'copy'); }, 1800);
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
  chart.classList.remove('drawing');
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
  addEventListener('resize', place);
  const linked = /^#step-\d+$/.test(location.hash) && $(location.hash.slice(1));
  if (linked) show(linked);
  if (!calm.matches) { // the bars draw themselves once, in the order the steps ran
    $('chart').style.setProperty('--play', '.6s');
    $('chart').classList.add('drawing');
    setTimeout(() => $('chart').classList.remove('drawing'), 900);
  }
  // The font changes how wide the filter is, so only start gliding after it arrived
  document.fonts.ready.then(() => {
    place();
    requestAnimationFrame(() => requestAnimationFrame(() => document.body.classList.add('ready')));
  });
}
