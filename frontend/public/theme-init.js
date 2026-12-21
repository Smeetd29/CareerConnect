// Applies the saved colour theme before the first paint (kept as a file so the CSP can stay script-src 'self').
try {
  if (localStorage.getItem('cc-theme') === 'dark') document.documentElement.classList.add('dark');
} catch {
  /* storage blocked: stay light */
}
