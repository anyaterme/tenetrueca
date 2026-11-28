(function () {
  'use strict';
  document.querySelectorAll('[data-transfer-categories]').forEach(function (notice) {
    const form = notice.closest('form');
    const recycling = new Set(notice.dataset.transferCategories.split(' ').filter(Boolean));
    function update() {
      let selected = form.elements.category.value || form.elements.parent_category?.value;
      const accepted = form.querySelector('[data-field="category"] [data-suggestion-check]:checked');
      if (accepted) selected = accepted.closest('[data-field]').querySelector('select').value;
      notice.querySelector('p').hidden = !recycling.has(selected);
    }
    form.addEventListener('change', update);
    form.addEventListener('publication:category-changed', update);
    update();
  });
})();
