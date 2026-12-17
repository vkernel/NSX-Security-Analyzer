// Show only the conditions for the selected object type. Switching type clears the
// hidden choices so a rule never keeps a condition the editor no longer shows.
(() => {
  const form = document.querySelector('[data-approval-rule-form]');
  if (!form) return;
  const select = form.querySelector('select[name="applies_to"]');
  const source = document.getElementById('approval-rule-kind-scopes');
  const kindScopes = source ? JSON.parse(source.textContent) : {};
  if (!select) return;
  const clear = (root) => root.querySelectorAll('input[type=checkbox]').forEach((input) => { input.checked = false; });
  const update = (switching) => {
    const scope = select.value;
    form.querySelectorAll('[data-rule-scope]').forEach((block) => {
      const used = block.querySelector('input:checked, .errorlist') || [...block.querySelectorAll('select')].some((item) => item.value);
      // On load, keep a block with saved values or errors visible so nothing is silently hidden.
      const visible = block.dataset.ruleScope.split(' ').includes(scope) || (!switching && Boolean(used));
      if (!visible && switching) {
        clear(block);
        block.querySelectorAll('select').forEach((item) => { item.value = ''; });
      }
      block.hidden = !visible;
    });
    form.querySelectorAll('input[name="finding_kinds"]').forEach((input) => {
      // Django wraps each option as <div><label><input> text</label></div>; hide the wrapper.
      const label = input.closest('label');
      const wrapper = label && label.parentElement && label.parentElement.children.length === 1 ? label.parentElement : null;
      const row = input.closest('li') || wrapper || label || input.parentElement;
      const visible = kindScopes[input.value] === scope || (!switching && input.checked);
      if (!visible && switching) input.checked = false;
      if (row) row.hidden = !visible;
    });
  };
  select.addEventListener('change', () => update(true));
  update(false);
})();
