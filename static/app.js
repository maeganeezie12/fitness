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

  // Exercise rows in workout / preset forms
  if (e.target.id === 'add-row') {
    const tpl = document.getElementById('row-tpl');
    document.getElementById('rows').appendChild(tpl.content.cloneNode(true));
    const inputs = document.querySelectorAll('#rows .ex-row input[name=ex_name]');
    inputs[inputs.length - 1].focus();
  }
  if (e.target.classList.contains('rm')) {
    e.target.closest('.ex-row').remove();
  }
});

// Make sure a new form always has at least one empty exercise row to type into
window.addEventListener('DOMContentLoaded', () => {
  const rows = document.getElementById('rows');
  if (rows && !rows.children.length) {
    rows.appendChild(document.getElementById('row-tpl').content.cloneNode(true));
  }
});
