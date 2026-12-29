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

// Sample run: select a step to see its details
const customer = { customer: 'c_1042' };
const timeout = 'Timed out after 1.5 seconds';
const STEPS = {
  understand: { about: 'AI call, 1.2s, claude-haiku-4-5, 270 tokens, $0.0005', in: 'Where is my refund?', out: { topic: 'refund', order: 'A-7781' } },
  customer: { about: 'Tool, 0.4s', in: { order: 'A-7781' }, out: customer },
  refund: { about: 'Tool, 4.0s, 3 tries', in: customer, out: { refund: 'sent', date: '12 May' } },
  try1: { about: 'Tool, 1.5s,', failed: true, in: customer, error: timeout },
  try2: { about: 'Tool, 1.5s,', failed: true, in: customer, error: timeout },
  try3: { about: 'Tool, 1.0s', in: customer, out: { refund: 'sent', date: '12 May' } },
  reply: { about: 'AI call, 1.8s, claude-haiku-4-5, 820 tokens, $0.0015', in: { refund: 'sent', date: '12 May' }, out: 'Good news: your refund was sent on 12 May.' },
};

function el(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

const $ = (id) => document.getElementById(id);
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
const TOTAL = 7.4;
const SPEED = 1.4;
// Tokens and cost add up while each AI call runs
const AI_CALLS = [
  { start: 0, length: 1.2, tokens: 270, cost: 0.0005 },
  { start: 5.6, length: 1.8, tokens: 820, cost: 0.0015 },
];
const rows = [...$('steps').children].map((button) => ({
  button,
  start: Number(button.style.getPropertyValue('--s')),
  length: Number(button.style.getPropertyValue('--d')),
}));
const share = (time, { start, length }) => Math.min(1, Math.max(0, (time - start) / length));
let shown;

function showDetail(button) {
  if (button === shown) return;
  shown = button;
  for (const { button: b } of rows) b.setAttribute('aria-pressed', b === button);

  const step = STEPS[button.dataset.step];
  const about = el('p', step.about);
  if (step.failed) about.append(' ', el('em', 'failed'));
  const parts = [el('h3', button.querySelector('span').firstChild.textContent.trim()), about];
  for (const [title, value] of [['In', step.in], ['Out', step.out], ['Error', step.error]]) {
    if (value === undefined) continue;
    parts.push(el('h4', title), el('pre', typeof value === 'string' ? value : JSON.stringify(value, null, 2)));
  }
  $('detail').replaceChildren(...parts);
}

function showTime(time) {
  $('deck').style.setProperty('--t', time);
  $('scrub').value = time;
  $('scrub').setAttribute('aria-valuetext', `${time.toFixed(1)} seconds`);
  let tokens = 0;
  let cost = 0;
  for (const call of AI_CALLS) {
    tokens += call.tokens * share(time, call);
    cost += call.cost * share(time, call);
  }
  $('m-time').textContent = `${time.toFixed(1)}s`;
  $('m-tokens').textContent = Math.round(tokens).toLocaleString('en-US');
  $('m-cost').textContent = `$${cost.toFixed(4)}`;
  for (const row of rows) {
    const done = share(time, row);
    row.button.style.setProperty('--p', done);
    row.button.classList.toggle('waiting', done === 0);
    row.button.classList.toggle('running', done > 0 && done < 1);
  }
}

// The innermost step running at this moment
const stepAt = (time) => rows.findLast((row) => time >= row.start && time < row.start + row.length) ?? rows.at(-1);

let frame = 0;
function stop() {
  cancelAnimationFrame(frame);
  frame = 0;
  $('play').textContent = 'Replay';
}
function play() {
  stop();
  $('play').textContent = 'Stop';
  let began;
  const tick = (now) => {
    began ??= now;
    const time = Math.min(TOTAL, ((now - began) / 1000) * SPEED);
    showTime(time);
    showDetail(stepAt(time).button);
    if (time < TOTAL) frame = requestAnimationFrame(tick);
    else stop();
  };
  frame = requestAnimationFrame(tick);
}

$('play').hidden = $('scrub').hidden = false;
$('play').addEventListener('click', () => {
  if (!frame) return play();
  stop();
  showTime(TOTAL);
});
$('scrub').addEventListener('input', (event) => {
  stop();
  const time = Number(event.target.value);
  showTime(time);
  showDetail(stepAt(time).button);
});
$('steps').addEventListener('click', (event) => {
  const button = event.target.closest('button');
  if (!button) return;
  stop();
  showTime(TOTAL);
  $('detail').setAttribute('aria-live', 'polite');
  showDetail(button);
  // On narrow screens the details sit below the list, often out of sight.
  $('detail').scrollIntoView({ block: 'nearest' });
});

// Calls back once, the first time an element is mostly on screen
function whenSeen(element, callback) {
  new IntersectionObserver((entries, observer) => {
    if (!entries.some((entry) => entry.isIntersecting)) return;
    observer.disconnect();
    callback();
  }, { threshold: 0.4 }).observe(element);
}
if (!calm) whenSeen($('deck'), () => { if (!frame && !shown) play(); });

// Sharing: switch between the original data and what gets sent
function showOriginal(original) {
  $('guard').classList.toggle('original', original);
  $('guard-title').textContent = original ? 'On your computer' : 'In the shared link';
  $('guard-toggle').textContent = original ? 'Hide the secrets' : 'Show the original';
  $('raw').setAttribute('aria-hidden', !original);
  $('safe').setAttribute('aria-hidden', original);
}
$('guard-toggle').hidden = false;
$('guard-toggle').addEventListener('click', () => showOriginal(!$('guard').classList.contains('original')));
