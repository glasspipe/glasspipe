// Going from the list to a run, its name and status travel to their new place, and
// back again. The browser does the moving: this only says which row belongs to the
// run. Loaded before the page is drawn, because by then it is too late to say so.
const runIn = (url) => url && new URL(url).pathname.match(/^\/run\/([^/]+)$/)?.[1];

function nameRow(id) {
  const row = id && document.querySelector(`[data-run="${CSS.escape(id)}"]`)?.closest('.run');
  if (!row) return;
  const { top, bottom } = row.getBoundingClientRect();
  if (bottom < 0 || top > innerHeight) return;
  row.querySelector('.state').style.viewTransitionName = 'run-state';
  row.querySelector('a').style.viewTransitionName = 'run-name';
}

function clearNames() {
  document.querySelectorAll('.run :is(.state, a)').forEach((part) => { part.style.viewTransitionName = ''; });
}

addEventListener('pageswap', (event) => {
  if (event.viewTransition) nameRow(runIn(event.activation?.entry.url));
});
addEventListener('pagereveal', (event) => {
  clearNames(); // a page brought back from memory still has the old ones
  if (!event.viewTransition) return;
  nameRow(runIn(window.navigation?.activation?.from?.url));
  event.viewTransition.finished.finally(clearNames);
});
