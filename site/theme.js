// Runs before the page is drawn, so a saved theme does not flash.
try {
  const theme = JSON.parse(localStorage.getItem("jr.theme"));
  if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;
} catch { /* storage blocked: follow the system */ }
