// Tick / untick a workout (checklist)
document.addEventListener('click', async (e) => {
  const check = e.target.closest('.check');
  if (check) {
    check.disabled = true;
    try {
      const r = await fetch('/api/workout/' + check.dataset.id + '/toggle', { method: 'POST' });
      if (r.status === 401) { location.href = '/login'; return; }
      if (r.ok) { location.reload(); return; }
    } catch (_) { /* offline */ }
    check.disabled = false;
    return;
  }
});
