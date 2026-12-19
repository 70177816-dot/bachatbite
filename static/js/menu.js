(function () {
  const searchInput = document.getElementById('menu-search');
  const cafeSelect = document.getElementById('menu-cafe');
  const categorySelect = document.getElementById('menu-category');
  const dietarySelect = document.getElementById('menu-dietary');
  const sortSelect = document.getElementById('menu-sort');
  const maxPriceRange = document.getElementById('menu-max-price');
  const maxPriceLabel = document.getElementById('max-price-label');
  const countLabel = document.getElementById('menu-count-label');
  const menuGrid = document.getElementById('menu-grid');
  const emptyState = document.getElementById('menu-empty-state');
  const resetBtn = document.getElementById('menu-reset-btn');
  const emptyResetBtn = document.getElementById('menu-empty-reset');
  const catChips = document.querySelectorAll('.js-menu-cat-chip');

  if (!menuGrid) return;

  function syncCategoryChips() {
    catChips.forEach((chip) => {
      chip.classList.toggle('active', chip.dataset.cat === categorySelect.value);
    });
  }

  function escapeHtml(str) {
    const div = document.createElement('div');
    div.textContent = str == null ? '' : String(str);
    return div.innerHTML;
  }

  let debounceTimer = null;

  async function refreshMenu() {
    const params = new URLSearchParams();
    if (searchInput.value.trim()) params.set('q', searchInput.value.trim());
    if (cafeSelect.value !== 'all') params.set('cafe', cafeSelect.value);
    if (categorySelect.value !== 'All') params.set('category', categorySelect.value);
    if (dietarySelect.value !== 'All') params.set('dietary', dietarySelect.value);
    if (sortSelect.value !== 'recommended') params.set('sort', sortSelect.value);
    params.set('max_price', maxPriceRange.value);

    const newUrl = window.location.pathname + (params.toString() ? '?' + params.toString() : '');
    window.history.replaceState(null, '', newUrl);

    try {
      const res = await fetch('/api/menu?' + params.toString());
      const data = await res.json();
      const items = data.items || [];
      countLabel.textContent = `Showing ${items.length} item${items.length === 1 ? '' : 's'}`;

      if (items.length === 0) {
        menuGrid.innerHTML = '';
        emptyState.style.display = 'block';
        return;
      }

      emptyState.style.display = 'none';
      menuGrid.innerHTML = items.map((item) => `
        <article class="card card-hover food-card">
          <div class="food-card-media">
            <img src="${escapeHtml(item.image_url)}" alt="${escapeHtml(item.name)}" loading="lazy" />
            <button type="button" class="fav-btn js-fav-btn ${item.is_favorite ? 'active' : ''}" data-item-id="${item.id}" aria-label="Toggle favourite">
              <svg width="17" height="17" viewBox="0 0 24 24" fill="${item.is_favorite ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/></svg>
            </button>
          </div>
          <div class="food-card-body">
            <div class="food-card-header">
              <h3 style="margin:0; font-size:1.06rem;">${escapeHtml(item.name)}</h3>
              <span class="food-price tabular-nums">Rs. ${item.price_pkr}</span>
            </div>
            <div class="food-cafe-label">${escapeHtml(item.cafe_name)} &bull; ${escapeHtml(item.serving_info)}</div>
            <p class="food-desc">${escapeHtml(item.description)}</p>
            <div class="chip-group">
              <span class="badge badge-orange">${escapeHtml(item.category)}</span>
              ${(item.dietary_tags || []).map((t) => `<span class="badge">${escapeHtml(t)}</span>`).join('')}
            </div>
          </div>
        </article>
      `).join('');
    } catch {
      window.showToast('Could not load menu items.');
    }
  }

  function resetAllFilters() {
    searchInput.value = '';
    cafeSelect.value = 'all';
    categorySelect.value = 'All';
    dietarySelect.value = 'All';
    sortSelect.value = 'recommended';
    maxPriceRange.value = 600;
    maxPriceLabel.textContent = 'Rs. 600';
    syncCategoryChips();
    refreshMenu();
  }

  catChips.forEach((chip) => {
    chip.addEventListener('click', () => {
      categorySelect.value = chip.dataset.cat;
      syncCategoryChips();
      refreshMenu();
    });
  });

  searchInput.addEventListener('input', () => {
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(refreshMenu, 220);
  });

  [cafeSelect, categorySelect, dietarySelect, sortSelect].forEach((el) => {
    el.addEventListener('change', () => {
      if (el === categorySelect) syncCategoryChips();
      refreshMenu();
    });
  });

  maxPriceRange.addEventListener('input', () => {
    maxPriceLabel.textContent = 'Rs. ' + maxPriceRange.value;
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(refreshMenu, 140);
  });

  if (resetBtn) resetBtn.addEventListener('click', resetAllFilters);
  if (emptyResetBtn) emptyResetBtn.addEventListener('click', resetAllFilters);
})();
