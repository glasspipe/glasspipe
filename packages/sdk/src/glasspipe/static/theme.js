// Runs before the page is drawn, so a saved choice never flashes the other look
try {
  const saved = localStorage.getItem('glasspipe-theme');
  if (saved === 'light' || saved === 'dark') document.documentElement.dataset.theme = saved;
} catch { /* storage is blocked: follow the computer's setting */ }
