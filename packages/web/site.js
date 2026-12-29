// Copy buttons
for (const button of document.querySelectorAll('[data-copy]')) {
  const label = button.querySelector('span');
  button.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(button.dataset.copy);
      label.textContent = 'Copied';
    } catch {
      getSelection().selectAllChildren(button.querySelector('code'));
      label.textContent = 'Press Ctrl or Cmd + C';
    }
    setTimeout(() => { label.textContent = 'Copy'; }, 2000);
  });
}

const $ = (id) => document.getElementById(id);
const all = (selector, root = document) => [...root.querySelectorAll(selector)];
const wide = matchMedia('(min-width: 901px)');
document.documentElement.classList.add('js');
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;

// Draws a wire through points, with cut corners like the ones around the logo
function wire(points, corner = 22) {
  let d = `M${points[0]}`;
  for (let i = 1; i < points.length - 1; i++) {
    const [x, y] = points[i];
    for (const [px, py] of [points[i - 1], points[i + 1]]) {
      const length = Math.hypot(px - x, py - y);
      const c = Math.min(corner, length / 2) / (length || 1);
      d += `L${x + (px - x) * c} ${y + (py - y) * c}`;
    }
  }
  return `${d}L${points.at(-1)}`;
}

// ---- Sample dashboard ----
const screens = all('.screen');
let screen = $('screen-research');

function placeMarkers() {
  const place = $('side').querySelector('[aria-current]');
  const pill = $('side').querySelector('.side-on');
  pill.style.width = `${place.offsetWidth}px`;
  pill.style.height = `${place.offsetHeight}px`;
  pill.style.transform = `translate(${place.offsetLeft}px, ${place.offsetTop}px)`;
  for (const page of screens) {
    const step = page.querySelector('.row:not([hidden]) .step[aria-pressed=true]');
    if (!step) continue;
    const pick = page.querySelector('.pick');
    pick.style.height = `${step.offsetHeight}px`;
    pick.style.transform = `translateY(${step.parentElement.offsetTop}px)`;
    const tab = page.querySelector('[aria-selected=true]');
    const on = page.querySelector('.tab-on');
    on.style.width = `${tab.offsetWidth}px`;
    on.style.transform = `translateX(${tab.offsetLeft}px)`;
  }
}

function showScreen(next) {
  if (next === screen) return;
  next.style.setProperty('--side', next.id === 'screen-list' ? '-24px' : '24px');
  screen.classList.remove('on', 'switched');
  next.classList.add('on', 'switched');
  screen = next;
  placeMarkers(); // on a phone, pages that are not open have no size
}

const LISTS = { all: 'Runs', failed: 'Failed runs', running: 'Running now' };
let listed = 'all';
const versionButton = $('versions').querySelector('button');
const version = () => $('versions').querySelector(':checked').value;

function filterRuns() {
  const words = $('find').value.trim().toLowerCase();
  const items = all('.runs li');
  for (const item of items) {
    const { agent, steps, failed } = item.dataset;
    const inList = listed === 'all' || listed === agent || (listed === 'failed' && failed !== undefined);
    const found = `${agent} ${steps} ${failed === undefined ? '' : item.querySelector('p').textContent}`.toLowerCase().includes(words);
    item.hidden = !(inList && found && (!version() || version() === item.dataset.version));
  }
  const none = items.every((item) => item.hidden);
  $('list-alert').hidden = listed !== 'all' || Boolean(words || version());
  $('list-runs').hidden = none;
  $('list-empty').hidden = !none;
  const idle = listed === 'running' && !words && !version();
  $('list-empty').querySelector('h4').textContent = idle ? 'Nothing is running' : 'No runs match';
  $('list-empty').querySelector('use').setAttribute('href', idle ? '#i-pulse' : '#i-search');
  versionButton.querySelector('span').textContent = version() || 'Any version';
}
function openVersions(open) {
  versionButton.setAttribute('aria-expanded', open);
  $('versions-list').hidden = !open;
}
$('find').addEventListener('input', filterRuns);
$('find-clear').addEventListener('click', () => { $('find').value = ''; filterRuns(); $('find').focus(); });
versionButton.addEventListener('click', () => {
  openVersions($('versions-list').hidden);
  if (!$('versions-list').hidden) $('versions').querySelector(':checked').focus();
});
$('versions-list').addEventListener('change', filterRuns);
$('versions-list').addEventListener('click', ({ detail }) => { if (detail) openVersions(false); }); // a mouse, not the arrow keys
$('versions').addEventListener('keydown', (event) => {
  if (event.key !== 'Escape' && event.key !== 'Enter') return;
  if ($('versions-list').hidden) return;
  event.preventDefault();
  openVersions(false);
  versionButton.focus();
});
$('versions').addEventListener('focusout', ({ relatedTarget }) => {
  if (relatedTarget && !$('versions').contains(relatedTarget)) openVersions(false);
});
document.addEventListener('click', ({ target }) => { if (!$('versions').contains(target)) openVersions(false); });

function showList(name) {
  listed = name;
  $('list-name').textContent = LISTS[name] ?? name;
  $('find').value = '';
  $('versions').querySelector('input').checked = true;
  filterRuns();
  markSide(name);
  showScreen($('screen-list'));
}
function markSide(name) {
  for (const button of all('button', $('side'))) {
    if (button.dataset.list === name) button.setAttribute('aria-current', 'true');
    else button.removeAttribute('aria-current');
  }
  placeMarkers();
}

function pickStep(step) {
  const page = step.closest('.screen');
  const steps = all('.step', page);
  const old = steps.findIndex((s) => s.getAttribute('aria-pressed') === 'true');
  const next = steps.indexOf(step);
  if (next === old) return;
  // Details arrive from the direction you moved in
  page.querySelector('.details').style.setProperty('--from', next > old ? '14px' : '-14px');
  steps.forEach((s, i) => {
    s.setAttribute('aria-pressed', i === next);
    $(`step-${s.dataset.step}`).classList.toggle('on', i === next);
  });
  placeMarkers();
  // On narrow screens the details sit below the list, often out of sight
  if (!wide.matches) $(`step-${step.dataset.step}`).scrollIntoView({ block: 'nearest', behavior: calm ? 'auto' : 'smooth' });
}

function openTab(tab) {
  for (const other of all('[role=tab]', tab.parentElement)) {
    const on = other === tab;
    other.setAttribute('aria-selected', on);
    other.tabIndex = on ? 0 : -1;
    $(other.getAttribute('aria-controls')).classList.toggle('on', on);
  }
  placeMarkers();
}

function fold(button) {
  const open = button.getAttribute('aria-expanded') !== 'true';
  button.setAttribute('aria-expanded', open);
  const inside = all('.row[data-depth="1"]', button.closest('.steps'));
  // If the chosen step is about to be hidden, choose the one it is inside
  if (!open && inside.some((row) => row.querySelector('[aria-pressed=true]'))) pickStep(button.nextElementSibling);
  for (const row of inside) row.hidden = !open;
  placeMarkers();
}

// Draws the bars again, in the order the steps happened
let replayTimer = 0;
function labelReplay(button, word, sign) {
  button.querySelector('span').textContent = word;
  button.querySelector('use').setAttribute('href', `#i-${sign}`);
}
function stopReplay() {
  clearTimeout(replayTimer);
  for (const page of screens) {
    page.classList.remove('playing');
    const button = page.querySelector('.replay');
    if (button) labelReplay(button, 'Replay', 'play');
  }
}
function replay(button) {
  const page = button.closest('.screen');
  const playing = page.classList.contains('playing');
  stopReplay();
  if (playing) return;
  openTab(page.querySelector('[role=tab]'));
  page.classList.add('playing');
  labelReplay(button, 'Stop', 'stop');
  replayTimer = setTimeout(stopReplay, 2300);
}

$('sample').addEventListener('click', ({ target }) => {
  const button = target.closest('button');
  if (!button) return;
  if (!button.matches('.replay')) stopReplay();
  const focusLost = screen.contains(button) && (button.dataset.list || button.dataset.open);
  if (button.dataset.list) showList(button.dataset.list);
  if (button.dataset.open) {
    showScreen($(`screen-${button.dataset.open}`));
    markSide(screen.dataset.agent);
  }
  // The button you pressed is gone, so move on to the new page
  if (focusLost) all('button', screen).find((b) => b.offsetParent).focus({ preventScroll: true });
  if (button.matches('.step')) pickStep(button);
  if (button.matches('.fold')) fold(button);
  if (button.matches('.replay')) replay(button);
  if (button.matches('[role=tab]')) openTab(button);
});
$('sample').addEventListener('keydown', (event) => {
  const move = (items, by) => {
    const next = items[items.indexOf(event.target) + by];
    if (!next) return;
    event.preventDefault();
    next.focus();
    next.click();
  };
  const by = { ArrowDown: 1, ArrowUp: -1, ArrowRight: 1, ArrowLeft: -1 }[event.key];
  if (!by) return;
  const sideways = event.key === 'ArrowLeft' || event.key === 'ArrowRight';
  if (!sideways && event.target.matches('.step')) move(all('.row:not([hidden]) .step', screen), by);
  if (sideways && event.target.matches('[role=tab]')) move(all('[role=tab]', event.target.parentElement), by);
});
for (const part of all('.tabs', $('sample'))) part.hidden = false;
if (!calm) for (const part of all('.replay')) part.hidden = false;

// ---- Sharing: switch between the original data and what gets sent ----
const choices = all('button', $('guard-bar'));
function showOriginal(original) {
  $('guard').classList.toggle('original', original);
  for (const button of choices) button.setAttribute('aria-pressed', button.dataset.original === String(original));
  $('raw').setAttribute('aria-hidden', !original);
  $('safe').setAttribute('aria-hidden', original);
  $('guard-foot').textContent = original ? '4 secrets found. Nothing has left your computer.' : '4 secrets hidden. Ready to share.';
}
$('guard-bar').hidden = false;
for (const button of choices) button.addEventListener('click', () => showOriginal(button.dataset.original === 'true'));

// ---- When to use: pick a need, and the tool that fits switches on ----
const ways = all('.way').map((way) => ({
  way,
  bus: way.querySelector('.bus'),
  buttons: all('button', way),
  answers: all('.answers p', way),
}));
let need = ways[0].buttons[0];

function showNeed() {
  for (const { way, bus, buttons, answers } of ways) {
    const chosen = buttons.indexOf(need);
    way.classList.toggle('live', chosen >= 0);
    buttons.forEach((button, i) => button.setAttribute('aria-pressed', i === chosen));
    // A tool that isn't chosen keeps the answer it had
    if (chosen >= 0 || !answers.some((a) => a.classList.contains('on'))) {
      answers.forEach((answer, i) => answer.classList.toggle('on', i === Math.max(0, chosen)));
    }
    bus.querySelector('.signal')?.remove();
    const paths = [...bus.children];
    paths.forEach((path, i) => path.classList.toggle('on', i === chosen));
    if (paths[chosen]) {
      bus.append(paths[chosen]); // draw it above the others
      const signal = paths[chosen].cloneNode();
      signal.setAttribute('class', 'signal');
      bus.append(signal);
    }
  }
}

function drawBuses() {
  for (const { bus, buttons } of ways) {
    const frame = bus.getBoundingClientRect();
    bus.innerHTML = buttons.map((button, i) => {
      const box = button.getBoundingClientRect();
      const from = box.top + box.height / 2 - frame.top;
      const to = frame.height / 2 + (i - (buttons.length - 1) / 2) * 16;
      // Outer wires turn first, so they never cross
      const turn = 24 + Math.min(i, buttons.length - 1 - i) * 18;
      return `<path pathLength="1" d="M0 ${from}H${turn}L${turn + Math.min(50, Math.abs(to - from))} ${to}H130"/>`;
    }).join('');
  }
  showNeed();
}
for (const { bus, buttons } of ways) {
  for (const button of buttons) {
    button.addEventListener('click', () => {
      need = button;
      all('.fresh').forEach((w) => w.classList.remove('fresh'));
      drawBuses();
    });
    // Pointing at a need follows its wire to the tool
    button.addEventListener('pointerenter', () => {
      if (!wide.matches) return; // the wires are hidden on small screens
      const from = button.getBoundingClientRect();
      const y = from.top + from.height / 2 - bus.getBoundingClientRect().top;
      const path = all('path:not(.on, .signal)', bus).find((p) => Math.abs(p.getPointAtLength(0).y - y) < 2);
      if (!path) return;
      const near = path.cloneNode();
      near.setAttribute('class', 'near');
      path.after(near);
    });
    button.addEventListener('pointerleave', () => bus.querySelector('.near')?.remove());
  }
}
showNeed();

// ---- Questions ----
const questions = all('.q');
function placeSlab() {
  const open = questions.find((q) => q.getAttribute('aria-expanded') === 'true');
  if (!open) return;
  $('slab').style.height = `${open.offsetHeight}px`;
  $('slab').style.transform = `translateY(${open.offsetTop}px)`;
}
for (const question of questions) {
  question.addEventListener('click', () => {
    // On a phone, pressing an open question closes it
    const close = !wide.matches && question.getAttribute('aria-expanded') === 'true';
    for (const q of questions) {
      const open = q === question && !close;
      q.setAttribute('aria-expanded', open);
      $(q.getAttribute('aria-controls')).classList.toggle('on', open);
    }
    placeSlab();
  });
}

$('circuit-button').addEventListener('click', () => {
  const closed = $('circuit').classList.toggle('closed');
  $('circuit-button').setAttribute('aria-pressed', closed);
  $('circuit-button').textContent = closed ? 'Stop' : 'Press Share';
  $('circuit-text').textContent = closed ? 'Only the run you picked is sent.' : 'Nothing is being sent.';
});

$('day').addEventListener('input', () => {
  const day = Number($('day').value);
  [...$('days').children].forEach((box, i) => box.classList.toggle('gone', i < day - 1));
  $('day-text').textContent = day > 30 ? 'After 30 days: the link is gone.' : `Day ${day}: the link works.`;
});

// The same rules the Python package uses for these (redact.py)
const SECRETS = new RegExp([
  '(?<anthropic_key>sk-ant-[a-zA-Z0-9\\-_]{20,})',
  '(?<openai_key>sk-(?:proj-)?[a-zA-Z0-9_-]{20,})',
  '(?<github_token>gh[pousr]_[A-Za-z0-9]{36,})',
  '(?<email>[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\\.[a-zA-Z]{2,})',
  '(?<credit_card>\\b(?:\\d{4}[-\\s]?){3}\\d{4}\\b)',
  '(?<us_ssn>\\b\\d{3}-\\d{2}-\\d{4}\\b)',
  '(?<phone_us>\\b(?:\\+?1[-.\\s]?)?\\(?[0-9]{3}\\)?[-.\\s]?[0-9]{3}[-.\\s]?[0-9]{4}\\b)',
].join('|'), 'g');
function redacted(name) {
  const mark = document.createElement('mark');
  mark.textContent = `[REDACTED:${name}]`;
  return mark;
}
function hideSecrets(text) {
  const parts = [];
  let at = 0;
  for (const match of text.matchAll(SECRETS)) {
    parts.push(text.slice(at, match.index), redacted(Object.keys(match.groups).find((name) => match.groups[name])));
    at = match.index + match[0].length;
  }
  return [...parts, text.slice(at)];
}
$('try-in').addEventListener('input', () => $('try-out').replaceChildren(...hideSecrets($('try-in').value)));

// ---- Your visit, recorded like a run. Nothing is stored or sent. ----
const parts = [
  ['Start of the page', '.hero', 'the start of the page'], ['Dashboard', '#dashboard', 'the dashboard'],
  ['Getting started', '#start', 'how to get started'], ['Sharing', '.share', 'the part about sharing'],
  ['When to use it', '.choose', 'when to use it'], ['Questions', '#questions', 'the questions'],
  ['This timeline', '#visit', 'this timeline'],
].map(([name, selector, words]) => ({ name, words, section: document.querySelector(selector), time: 0, spans: [], clicks: 0 }));
const visit = { time: 0, last: performance.now(), clicks: 0, on: true, visible: false, current: null };
$('visit').hidden = false;

function addRow(name) {
  const row = document.createElement('li');
  row.innerHTML = '<span><span></span> <em>longest</em></span><span class="track" aria-hidden="true"></span><b></b>';
  row.querySelector('span span').textContent = name;
  $('visit-rows').append(row);
  return { row, track: row.querySelector('.track'), label: row.querySelector('b') };
}
const whole = addRow('your_visit');
whole.track.append(document.createElement('i'));
for (const part of parts) Object.assign(part, addRow(part.name));

const clock = (seconds) => (seconds < 60 ? `${seconds.toFixed(1)}s` : `${Math.floor(seconds / 60)}m ${String(Math.floor(seconds % 60)).padStart(2, '0')}s`);

// Adds the time since the last call to the part in the middle of the screen
function record() {
  const now = performance.now();
  const seconds = (now - visit.last) / 1000;
  visit.last = now;
  if (!visit.on || document.hidden) return;
  const part = parts.findLast(({ section }) => section.getBoundingClientRect().top <= innerHeight / 2) ?? parts[0];
  if (part !== visit.current) {
    const bar = document.createElement('i');
    part.track.prepend(bar);
    part.spans.push({ bar, from: visit.time, to: visit.time });
    visit.current = part;
  }
  visit.time += seconds;
  part.time += seconds;
  part.spans.at(-1).to = visit.time;
}

const longestPart = () => parts.reduce((a, b) => (b.time > a.time ? b : a));
function drawVisit() {
  const share = (seconds) => `${(seconds / (visit.time || 1)) * 100}%`;
  const longest = longestPart();
  $('visit-time').textContent = whole.label.textContent = clock(visit.time);
  $('visit-seen').textContent = `${parts.filter((part) => part.spans.length).length} of ${parts.length}`;
  $('visit-clicks').textContent = visit.clicks;
  whole.track.firstChild.style.width = '100%';
  for (const part of parts) {
    part.row.classList.toggle('longest', part === longest);
    part.row.classList.toggle('unseen', !part.spans.length);
    part.label.textContent = part.spans.length ? clock(part.time) : 'skipped';
    for (const { bar, from, to } of part.spans) {
      bar.style.left = share(from);
      bar.style.width = share(to - from);
    }
    for (const mark of part.track.querySelectorAll('u')) mark.style.left = share(mark.dataset.at);
  }
  const gap = [1, 2, 5, 10, 20, 30, 60, 120, 300, 600, 1800].find((s) => visit.time / s <= 5) ?? 3600;
  const ticks = [];
  // Leave out a last label that would not fit
  for (let at = 0; at < visit.time * 0.94; at += gap) {
    ticks.push(`<span style="--at:${share(at)}">${at < 60 ? `${at}s` : `${+(at / 60).toFixed(1)}m`}</span>`);
  }
  $('visit-ticks').innerHTML = ticks.join('');
}

document.addEventListener('click', (event) => {
  const target = event.target.closest('button, a');
  if (!target || !visit.on || target === $('visit-stop') || $('visit-share').contains(target)) return;
  record();
  visit.clicks += 1;
  const part = parts.find(({ section }) => section.contains(target)) ?? visit.current;
  const mark = document.createElement('u');
  mark.dataset.at = visit.time;
  part.track.append(mark);
});
document.addEventListener('visibilitychange', () => { visit.last = performance.now(); });
function setRecording(on) {
  record();
  visit.on = on;
  $('visit-status').textContent = on ? 'running' : 'ok';
  $('visit-stop').textContent = on ? 'Stop recording' : 'Keep recording';
  drawVisit();
}
$('visit-stop').addEventListener('click', () => setRecording(!visit.on));

// ---- Sharing your visit: the check, then the other person's side ----
// Only a preview. It is all drawn here, and no link is made.
function browserName() {
  const find = (names) => names.find(([, pattern]) => pattern.test(navigator.userAgent))?.[0];
  const browser = find([['Edge', /Edg/], ['Opera', /OPR/], ['Samsung Internet', /SamsungBrowser/], ['Firefox', /Firefox|FxiOS/], ['Chrome', /Chrome|CriOS/], ['Safari', /Safari/]]);
  const system = find([['iPhone', /iPhone/], ['iPad', /iPad/], ['Android', /Android/], ['Mac', /Mac OS/], ['Windows', /Windows/], ['Chromebook', /CrOS/], ['Linux', /Linux/]]);
  return [browser ?? 'Browser', system].filter(Boolean).join(' on ');
}

let factsWidth = 0;
function drawFacts() {
  factsWidth = innerWidth;
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'Unknown';
  const screenSize = `${innerWidth} × ${innerHeight}`;
  const typed = $('try-in').value.trim();
  const facts = [
    ['Browser', browserName(), [redacted('browser')]],
    ['Time zone', zone, [redacted('time_zone')]],
    ['Window size', screenSize, [screenSize]],
  ];
  // Only if they changed the text in "Try it"
  if (typed && typed !== $('try-in').defaultValue.trim()) facts.push(['You typed', typed, hideSecrets(typed)]);
  $('visit-facts').replaceChildren(...facts.map(([name, before, after]) => {
    const fact = document.createElement('div');
    fact.innerHTML = '<dt></dt><dd><span class="before"></span><span class="after"></span></dd>';
    fact.querySelector('dt').textContent = name;
    fact.querySelector('.before').textContent = before;
    fact.querySelector('.after').replaceChildren(...after);
    return fact;
  }));
  $('visit-facts').querySelectorAll('.after:has(mark)').forEach((after, i) => {
    after.parentElement.classList.add('private');
    after.style.setProperty('--i', i);
  });
}

let stage = 0; // 0: your visit, 1: the check, 2: what the other person sees
let resume = true;
let checkedAt = 0;
function showStage(next) {
  if (next > 0 && stage === 0) {
    resume = visit.on;
    setRecording(false);
    $('visit-hidden').textContent = `${$('visit-facts').querySelectorAll('mark').length} details hidden.`;
    const { clicks } = visit;
    const clicked = clicks ? `clicked ${clicks === 1 ? 'once' : `${clicks} times`}` : "didn't click anything";
    $('visit-told').textContent = `They can tell you spent longest on ${longestPart().words} and ${clicked}. They can't tell which browser you use or what time zone you're in.`;
  }
  const back = next === 0 && stage > 0;
  stage = next;
  $('visit').classList.toggle('checked', stage > 0);
  $('visit').classList.toggle('shared', stage === 2);
  all('.says p', $('visit')).forEach((text, i) => text.classList.toggle('on', i === stage));
  $('visit-next').textContent = ['Share this visit', 'See their side', 'Back to your visit'][stage];
  $('visit-place').textContent = ['live', 'not sent', 'preview'][stage];
  if (back) {
    setRecording(resume);
    if (factsWidth !== innerWidth) drawFacts();
  }
}

// Crossing to the other side: one line passes over the screen and the same
// visit carries on behind it, as the other person sees it. Pressing again on
// the way turns the line round.
let crossing = null;
const still = (on) => $('visit').classList.toggle('still', on);
function swap(next) {
  showStage(next);
  drawTrail();
  follow(performance.now());
}
function cross(next) {
  if (calm || !document.startViewTransition) return swap(next);
  const root = document.documentElement;
  const trip = { from: next === 2 ? 0 : 2, lines: [], turned: false };
  crossing = trip;
  root.classList.add('crossing');
  root.classList.toggle('returning', next === 0);
  still(true); // the line does the moving, so nothing else should
  const transition = document.startViewTransition(() => swap(next));
  transition.ready.then(() => {
    trip.lines = document.getAnimations().filter(({ animationName }) => animationName === 'come' || animationName === 'leave');
    if (trip.turned) trip.lines.forEach((line) => line.reverse());
    // Turned round: put the first side back just before the picture of it goes
    trip.lines[0]?.finished.then(() => {
      if (!trip.turned) return;
      still(false);
      swap(trip.from);
    }, () => {});
  }, () => {});
  transition.finished.finally(() => {
    crossing = null;
    root.classList.remove('crossing', 'returning');
    still(false);
  });
}
function turnRound() {
  crossing.turned = !crossing.turned;
  crossing.lines.forEach((line) => line.reverse());
}
// While the line moves, the browser gives every mouse press to the page itself,
// so check if it was on the button
document.addEventListener('pointerdown', ({ target, clientX: x, clientY: y }) => {
  if (!crossing || target !== document.documentElement) return;
  const { left, right, top, bottom } = $('visit-next').getBoundingClientRect();
  if (x >= left && x <= right && y >= top && y <= bottom) turnRound();
});
$('visit-next').addEventListener('click', () => {
  if (crossing) turnRound();
  else if (stage === 0) {
    checkedAt = performance.now();
    showStage(1);
  } else if (stage === 2 || performance.now() - checkedAt > 400) { // a double click should not skip the check
    cross(stage === 1 ? 2 : 0);
  }
});
$('visit-cancel').addEventListener('click', () => {
  showStage(0);
  $('visit-next').focus({ preventScroll: true });
});
const updateFacts = () => { if (stage === 0) drawFacts(); };
$('try-in').addEventListener('input', updateFacts);
addEventListener('resize', updateFacts);
drawFacts();

record();
drawVisit();
setInterval(() => {
  record();
  if (visit.visible && visit.on && calm) drawVisit();
}, calm ? 1000 : 100);
function playVisit() {
  if (!visit.visible) return;
  if (visit.on) { record(); drawVisit(); }
  if (!calm) requestAnimationFrame(playVisit);
}
new IntersectionObserver(([entry]) => {
  const was = visit.visible;
  visit.visible = entry.isIntersecting;
  if (!was) playVisit();
}).observe($('visit'));

// ---- The wires around the logo light up near the mouse ----
if (!calm && matchMedia('(hover: hover)').matches) {
  const hero = document.querySelector('.hero');
  const art = document.querySelector('.art');
  const reach = 520; // in the drawing's own units
  const wires = all('.wires path', art).map((path) => {
    const lit = path.cloneNode();
    $('touched').append(lit);
    const points = [];
    for (let at = 0; at <= Math.min(1800, path.getTotalLength()); at += 20) {
      const { x, y } = path.getPointAtLength(at);
      points.push({ at, x, y });
    }
    return { lit, points, at: 0, size: 0, toSize: 0, toAt: 0 };
  });
  let moving = 0;
  const glide = () => {
    moving = 0;
    for (const w of wires) {
      w.at += (w.toAt - w.at) * 0.22;
      w.size += (w.toSize - w.size) * 0.16;
      const start = Math.max(0, w.at - w.size / 2);
      const length = Math.max(0, w.at + w.size / 2 - start);
      w.lit.style.strokeDasharray = `0 ${start} ${length} 9999`;
      if (Math.abs(w.toSize - w.size) > 1 || (w.size > 1 && Math.abs(w.toAt - w.at) > 1)) moving ||= requestAnimationFrame(glide);
    }
  };
  hero.addEventListener('pointermove', (event) => {
    const mouse = new DOMPoint(event.clientX, event.clientY).matrixTransform(art.getScreenCTM().inverse());
    for (const w of wires) {
      let best = { far: Infinity };
      for (const p of w.points) {
        const far = Math.hypot(p.x - mouse.x, p.y - mouse.y);
        if (far < best.far) best = { far, at: p.at };
      }
      w.toAt = best.at;
      if (w.size < 1) w.at = best.at;
      w.toSize = Math.max(0, 1 - best.far / reach) * 520;
    }
    moving ||= requestAnimationFrame(glide);
  });
  hero.addEventListener('pointerleave', () => {
    for (const w of wires) w.toSize = 0;
    moving ||= requestAnimationFrame(glide);
  });
}

// ---- The wire that runs down the page ----
const NS = 'http://www.w3.org/2000/svg';
let trail = null;

// Position in the page, ignoring any scroll animation on the element
function place(el) {
  let x = 0;
  let y = 0;
  for (let node = el; node; node = node.offsetParent) {
    x += node.offsetLeft;
    y += node.offsetTop;
  }
  return { left: x, top: y, right: x + el.offsetWidth, bottom: y + el.offsetHeight, height: el.offsetHeight };
}

function drawTrail() {
  trail = null;
  $('trail').replaceChildren();
  if (!wide.matches) return;

  const width = document.documentElement.clientWidth;
  const height = document.body.offsetHeight;
  const art = document.querySelector('.art').getBoundingClientRect();
  const hero = place(document.querySelector('.hero'));
  const win = place(document.querySelector('.window'));
  const steps = place(document.querySelector('.three'));
  const share = place(document.querySelector('.share'));
  const guard = place($('guard'));
  const tool = place($('to-glasspipe'));
  const other = place($('to-other'));
  const visit = place(document.querySelector('#visit .window'));
  const logo = place($('end-logo'));
  const dot = art.left + art.width * 0.5195; // the dot at the bottom of the logo
  const gutter = Math.min(26, win.left / 2);
  const left = win.left - gutter;
  const right = Math.min(width - 6, win.right + gutter);
  const line = steps.top + 9;
  const down = tool.right - 60; // clear of the heading next to it

  const routes = [
    [[dot, hero.bottom], [dot, win.top]],
    [[win.left, win.bottom - 40], [left, win.bottom - 40], [left, line], [right, line], [right, guard.top + 28], [guard.right, guard.top + 28]],
    [[down, guard.bottom], [down, tool.top]],
    [[other.right, other.top + other.height / 2], [right, other.top + other.height / 2], [right, visit.top + 24], [visit.right, visit.top + 24]],
    [[visit.right, visit.bottom - 40], [right, visit.bottom - 40], [right, logo.top + logo.height * 0.527], [logo.right - 6, logo.top + logo.height * 0.527]],
  ];

  // Orange everywhere, black where the page itself is orange
  const orangeParts = all('.share, .shared').map(place);
  const stop = (y, colour) => `<stop offset="${y / height}" stop-color="${colour}"/>`;
  $('trail').innerHTML = `<linearGradient id="trail-ink" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="0" y2="${height}">
    ${stop(0, '#ff5a1f')}${orangeParts.map(({ top, bottom }) => stop(top, '#ff5a1f') + stop(top, '#1b0c05') + stop(bottom, '#1b0c05') + stop(bottom, '#ff5a1f')).join('')}</linearGradient>`;

  let total = 0;
  const samples = []; // how far along the wire each height on the page is
  const lines = routes.map((points) => {
    const path = document.createElementNS(NS, 'path');
    path.setAttribute('d', wire(points));
    $('trail').append(path);
    const length = path.getTotalLength();
    for (let at = 0; at <= length; at += 10) {
      const { x, y } = path.getPointAtLength(at);
      samples.push({ at: total + at, x, y });
    }
    samples.push({ at: total + length, x: points.at(-1)[0], y: points.at(-1)[1] });
    const start = total;
    total += length;
    path.style.strokeDasharray = `${length} ${length}`;
    return { path, start, length };
  });
  const head = document.createElementNS(NS, 'circle');
  head.setAttribute('r', 8);
  head.setAttribute('fill', 'url(#trail-ink)');
  $('trail').append(head);

  const nodes = all('.three li').map((item) => {
    const { left: x } = place(item);
    return { item, at: samples.find((s) => Math.abs(s.y - line) < 1 && s.x >= x)?.at ?? 0 };
  });
  const across = samples.filter((s) => Math.abs(s.y - line) < 1);
  trail = { lines, samples, nodes, head, total, line, from: across[0].at, to: across.at(-1).at };
}

let reached = 0; // how much of the wire is drawn
let frame = 0;
let before = 0;
let holdUntil = 0;

// How far the wire gets in this frame. It chases your scrolling, but takes its
// time across the three steps, stopping a moment at each one.
function advance(target, now) {
  const { nodes, line, from, to } = trail;
  const seconds = Math.min(0.05, (now - before) / 1000);
  const gap = target - reached;
  if (Math.abs(gap) < 1) return target;
  let next = reached + gap * (1 - Math.exp(-8 * seconds));

  const inView = line > scrollY && line < scrollY + innerHeight;
  if (gap < 0 || !inView || reached >= to) return next;
  if (reached < from) {
    if (next >= from) holdUntil = now + 380;
    return Math.min(next, from);
  }
  if (now < holdUntil) return reached;
  next = Math.min(next, reached + 560 * seconds);
  const stop = nodes.find(({ at }) => at > reached && at <= next);
  if (!stop) return next;
  holdUntil = now + 380;
  return stop.at;
}

function follow(now) {
  frame = 0;
  if (!trail) return;
  const { lines, samples, nodes, head, total } = trail;
  const end = document.documentElement.scrollHeight - innerHeight;
  const eye = scrollY + innerHeight * (0.6 + 0.4 * (scrollY / (end || 1)));
  let target = total;
  if (!calm) target = samples.findLast((s) => s.y <= eye)?.at ?? 0;
  reached = calm ? target : advance(target, now);
  before = now;
  for (const { path, start, length } of lines) {
    path.style.strokeDashoffset = length - Math.min(length, Math.max(0, reached - start));
  }
  const tip = samples.findLast((s) => s.at <= reached) ?? samples[0];
  const line = lines.findLast((l) => l.start <= reached) ?? lines[0];
  const point = line.path.getPointAtLength(reached - line.start);
  head.setAttribute('cx', point.x);
  head.setAttribute('cy', point.y);
  head.style.opacity = tip.at > 0 ? 1 : 0;
  for (const { item, at } of nodes) item.classList.toggle('lit', reached >= at);
  if (reached > total - 8) $('end-logo').classList.add('lit');
  if (reached !== target) frame = requestAnimationFrame(follow);
}
const queueFollow = () => { frame ||= requestAnimationFrame(follow); };

function layout() {
  placeMarkers();
  placeSlab();
  if (wide.matches) drawBuses();
  drawTrail();
  queueFollow();
}
new ResizeObserver(layout).observe(document.body);
document.fonts?.ready.then(layout);
addEventListener('scroll', queueFollow, { passive: true });
layout();

// ---- Things that happen once, when you reach them ----
if (!calm) {
  document.documentElement.classList.add('motion');
  const watch = (elements, threshold, callback) => {
    const observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        observer.unobserve(entry.target);
        callback(entry.target);
      }
    }, { threshold });
    elements.forEach((element) => observer.observe(element));
  };
  const seen = (element) => element.classList.add('seen');
  watch(all('.intro, .share-text, .end'), 0.25, seen);
  all('.way').forEach((way) => way.classList.add('fresh'));
  watch(all('.way'), 0.4, seen);
  watch(all('.window'), 0.35, seen);
  if (!wide.matches) watch([...all('.three li'), $('end-logo')], 0.5, (item) => item.classList.add('lit'));

  // Start with the original data, then sweep the secrets away
  showOriginal(true);
  let touched = false;
  $('guard-bar').addEventListener('click', () => { touched = true; });
  watch([$('guard')], 0.7, () => setTimeout(() => { if (!touched) showOriginal(false); }, 900));
}
