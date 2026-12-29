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

// Sample dashboard: click a step to see its details
$('steps').addEventListener('click', (event) => {
  const button = event.target.closest('button');
  if (!button) return;
  for (const b of $('steps').children) {
    b.setAttribute('aria-pressed', b === button);
    $(`step-${b.dataset.step}`).hidden = b !== button;
  }
  // On narrow screens the details sit below the list, often out of sight.
  $(`step-${button.dataset.step}`).scrollIntoView({ block: 'nearest' });
});

// Timeline and Cost tabs
const tabs = [...$('tabs').children];
function openTab(tab) {
  for (const t of tabs) {
    t.setAttribute('aria-selected', t === tab);
    t.tabIndex = t === tab ? 0 : -1;
    $(t.getAttribute('aria-controls')).hidden = t !== tab;
  }
}
$('tabs').hidden = false;
$('tabs').addEventListener('click', (event) => {
  const tab = event.target.closest('button');
  if (tab) openTab(tab);
});
$('tabs').addEventListener('keydown', (event) => {
  if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
  const other = tabs.find((t) => t.tabIndex === -1);
  openTab(other);
  other.focus();
});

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
