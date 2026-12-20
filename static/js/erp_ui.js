(function () {
  const shell = document.getElementById('erp-shell');
  const collapseBtn = document.getElementById('sidebar-collapse-btn');
  const mobileBtn = document.getElementById('mobile-nav-toggle');

  if (shell && collapseBtn) {
    if (localStorage.getItem('unitrack_sidebar_collapsed') === '1') {
      shell.classList.add('sidebar-collapsed');
    }
    collapseBtn.addEventListener('click', () => {
      shell.classList.toggle('sidebar-collapsed');
      localStorage.setItem(
        'unitrack_sidebar_collapsed',
        shell.classList.contains('sidebar-collapsed') ? '1' : '0'
      );
    });
  }

  if (shell && mobileBtn) {
    mobileBtn.addEventListener('click', () => {
      shell.classList.toggle('mobile-nav-open');
    });
  }

  // Let wide tables scroll inside their container instead of widening the page.
  document.querySelectorAll('.erp-content table').forEach((table) => {
    if (table.closest('.table-wrap, .table-responsive, .table-scroll')) return;
    const wrap = document.createElement('div');
    wrap.className = 'table-scroll';
    table.parentNode.insertBefore(wrap, table);
    wrap.appendChild(table);
  });

  // Prevent accidental double submissions while preserving form submission
  document.addEventListener('submit', (e) => {
    const form = e.target;
    if (!(form instanceof HTMLFormElement)) return;
    if (form.dataset.noLock === '1') return;
    const submitBtn = form.querySelector('button[type="submit"]:not([name])');
    if (submitBtn && !submitBtn.disabled) {
      setTimeout(() => { submitBtn.disabled = true; }, 10);
    }
  });
})();
