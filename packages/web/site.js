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

const steps = document.getElementById('steps');
const detail = document.getElementById('detail');
steps.addEventListener('click', (event) => {
  const button = event.target.closest('button');
  if (!button) return;
  for (const b of steps.children) b.setAttribute('aria-pressed', b === button);

  const step = STEPS[button.dataset.step];
  const about = el('p', step.about);
  if (step.failed) about.append(' ', el('em', 'failed'));
  const parts = [el('h3', button.querySelector('span').firstChild.textContent.trim()), about];
  for (const [title, value] of [['In', step.in], ['Out', step.out], ['Error', step.error]]) {
    if (value === undefined) continue;
    parts.push(el('h4', title), el('pre', typeof value === 'string' ? value : JSON.stringify(value, null, 2)));
  }
  detail.replaceChildren(...parts);
  // On narrow screens the details sit below the list, often out of sight.
  detail.scrollIntoView({ block: 'nearest' });
});

if (document.visibilityState === 'visible') {
  steps.classList.add('playing');
  setTimeout(() => steps.classList.remove('playing'), 2200);
}
