document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-copy-target]");
  if (!button) return;

  const target = document.getElementById(button.dataset.copyTarget);
  const status = document.getElementById(button.dataset.copyStatus);
  if (!target) return;

  try {
    await navigator.clipboard.writeText(target.href || target.value || target.textContent.trim());
    if (status) status.textContent = "Link kopeeritud.";
  } catch {
    if (status) status.textContent = "Kopeerimine ei õnnestunud. Hoia lingil sõrme ja vali Kopeeri link.";
  }
});
