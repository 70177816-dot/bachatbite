(function () {
  const form = document.getElementById('recommender-form');
  if (!form) return;

  const budgetInput = document.getElementById('budget-input');
  const studentsInput = document.getElementById('students-input');
  const categorySelect = document.getElementById('category-select');
  const moodInput = document.getElementById('mood-input');
  const errBox = document.getElementById('recommender-error');
  const submitBtn = document.getElementById('recommend-submit-btn');

  const initialState = document.getElementById('recommender-initial-state');
  const loadingState = document.getElementById('recommender-loading');
  const outputArea = document.getElementById('recommender-output');

  const favSet = new Set(window.__BACHATBITE_FAVS__ || []);

  function escapeHtml(str) {
    const div = document.createElement('div');
    div.textContent = str == null ? '' : String(str);
    return div.innerHTML;
  }

  // Toggle preference & dietary chips
  document.querySelectorAll('.js-toggle-chip').forEach((chip) => {
    chip.addEventListener('click', () => {
      chip.classList.toggle('active');
    });
  });

  // Budget presets
  document.querySelectorAll('.js-budget-preset').forEach((btn) => {
    btn.addEventListener('click', () => {
      budgetInput.value = btn.dataset.budget;
    });
  });

  // Example prompts
  document.querySelectorAll('.js-mood-example').forEach((btn) => {
    btn.addEventListener('click', () => {
      budgetInput.value = btn.dataset.budget;
      studentsInput.value = btn.dataset.students;
      moodInput.value = btn.dataset.mood;
      runRecommendation();
    });
  });

  const sampleBtn = document.getElementById('btn-run-sample');
  if (sampleBtn) {
    sampleBtn.addEventListener('click', () => {
      budgetInput.value = 1200;
      studentsInput.value = 4;
      moodInput.value = 'We are 4 friends. Our total budget is Rs. 1,200. We want something spicy and filling.';
      document.querySelectorAll('.js-toggle-chip[data-group="preferences"]').forEach((c) => {
        c.classList.toggle('active', c.dataset.value === 'Spicy' || c.dataset.value === 'Filling');
      });
      runRecommendation();
    });
  }

  function getSelectedChips(group) {
    return Array.from(document.querySelectorAll(`.js-toggle-chip.active[data-group="${group}"]`))
      .map((el) => el.dataset.value);
  }

  function buildShareText(planTitle, items, budget, totalCost, remaining, students) {
    const lines = [
      `BachatBite Plan: ${planTitle}`,
      `Group: ${students} ${students === 1 ? 'Student' : 'Students'} | Budget: Rs. ${Number(budget).toLocaleString()}`,
      '',
    ];
    items.forEach((it) => {
      lines.push(`- ${it.quantity}x ${it.name} (${it.cafe_name}) — Rs. ${Number(it.subtotal_pkr).toLocaleString()}`);
    });
    lines.push('');
    lines.push(`Total Cost: Rs. ${Number(totalCost).toLocaleString()} (~Rs. ${Math.round(totalCost / Math.max(1, students)).toLocaleString()}/person)`);
    lines.push(`Remaining Savings: Rs. ${Number(remaining).toLocaleString()}`);
    return lines.join('\n');
  }

  function renderPlanCards(items, planContext) {
    return items.map((item) => {
      const isFav = favSet.has(item.id) || item.is_favorite;
      const qtyText = item.quantity > 1 ? `${item.quantity}x (${item.servings_covered} servings)` : item.serving_info;
      return `
        <article class="card card-hover food-card">
          <div class="food-card-media">
            <img src="${escapeHtml(item.image_url)}" alt="${escapeHtml(item.name)}" loading="lazy" />
            <button type="button" class="fav-btn js-fav-btn ${isFav ? 'active' : ''}" data-item-id="${item.id}" aria-label="Toggle favourite">
              <svg width="17" height="17" viewBox="0 0 24 24" fill="${isFav ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/></svg>
            </button>
          </div>
          <div class="food-card-body">
            <div class="food-card-header">
              <h3 style="margin:0; font-size:1.06rem;">${escapeHtml(item.name)}</h3>
              <span class="food-price tabular-nums">Rs. ${Number(item.subtotal_pkr).toLocaleString()}</span>
            </div>
            <div class="food-cafe-label">
              ${escapeHtml(item.cafe_name)} &bull; ${escapeHtml(qtyText)}
              ${item.quantity > 1 ? `<span style="color:var(--brand-orange-hover);"> (Rs. ${item.price_pkr} each)</span>` : ''}
            </div>
            <p class="food-desc">${escapeHtml(item.description)}</p>
            <div class="chip-group" style="margin-bottom:8px;">
              <span class="badge badge-orange">${escapeHtml(item.category)}</span>
              ${(item.dietary_tags || []).map((d) => `<span class="badge">${escapeHtml(d)}</span>`).join('')}
            </div>
            <div class="ai-reason-box">
              <strong>Why AI recommended it:</strong> ${escapeHtml(item.reason)}
            </div>
            <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; font-size:0.78rem; color:var(--brand-brown-muted); margin-top:10px; padding-top:8px; border-top:1px solid var(--border-subtle);">
              <span>Group: <strong class="tabular-nums">Rs. ${Number(planContext.total_cost_pkr).toLocaleString()}</strong></span>
              <span>Left: <strong class="tabular-nums" style="color:var(--success-text);">Rs. ${Number(planContext.remaining_pkr).toLocaleString()}</strong></span>
              <a href="/menu?cafe=${encodeURIComponent(item.cafe_slug)}" style="color:var(--brand-orange-hover); font-weight:600; text-decoration:underline;">Menu</a>
            </div>
          </div>
        </article>
      `;
    }).join('');
  }

  function renderResult(data) {
    let html = '';

    // Notices
    if (Array.isArray(data.notices) && data.notices.length > 0) {
      data.notices.forEach((n) => {
        html += `<div class="alert alert-info">${escapeHtml(n)}</div>`;
      });
    }

    // Budget Summary Strip
    html += `
      <div class="budget-summary-grid">
        <div class="summary-stat">
          <span>Total Budget</span>
          <strong class="tabular-nums">Rs. ${Number(data.budget_pkr).toLocaleString()}</strong>
        </div>
        <div class="summary-stat highlight">
          <span>Total Estimated Cost</span>
          <strong class="tabular-nums">Rs. ${Number(data.total_cost_pkr).toLocaleString()}</strong>
        </div>
        <div class="summary-stat">
          <span>Remaining Amount</span>
          <strong class="tabular-nums">Rs. ${Number(data.remaining_pkr).toLocaleString()}</strong>
        </div>
        <div class="summary-stat savings">
          <span>Savings Kept</span>
          <strong class="tabular-nums">Rs. ${Number(data.savings_pkr).toLocaleString()}</strong>
        </div>
      </div>
    `;

    if (data.status === 'insufficient_budget') {
      html += `
        <div class="alert alert-warning">
          <strong>Budget Too Tight:</strong> ${escapeHtml(data.summary)}
        </div>
        <h3 style="margin:18px 0 12px;">Most Affordable Campus Options</h3>
        <div class="grid-3">
          ${(data.cheapest_suggestions || []).map((c) => `
            <article class="card food-card">
              <div class="food-card-media"><img src="${escapeHtml(c.image_url)}" alt="${escapeHtml(c.name)}" /></div>
              <div class="food-card-body">
                <div class="food-card-header">
                  <h3 style="margin:0; font-size:1rem;">${escapeHtml(c.name)}</h3>
                  <span class="food-price tabular-nums">Rs. ${c.price_pkr}</span>
                </div>
                <div class="food-cafe-label">${escapeHtml(c.cafe_name)} &bull; ${escapeHtml(c.serving_info)}</div>
              </div>
            </article>
          `).join('')}
        </div>
      `;
      outputArea.innerHTML = html;
      return;
    }

    // Plan Header
    html += `
      <div class="card" style="margin-bottom:22px; background:var(--brand-cream-soft);">
        <div style="display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:12px; margin-bottom:8px;">
          <div>
            <span class="badge badge-success">100% Within Budget &bull; ${data.students_count} ${data.students_count === 1 ? 'Student' : 'Students'} &bull; ~Rs. ${Number(data.per_student_cost_pkr || 0).toLocaleString()}/student</span>
            <h2 style="margin:8px 0 0; font-size:1.35rem;">${escapeHtml(data.plan_title)}</h2>
          </div>
          <div style="display:flex; flex-direction:column; align-items:flex-end; gap:6px;">
            <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
              <span class="badge badge-demo">Demo Menu Prices</span>
              <button type="button" class="btn btn-secondary btn-sm js-copy-plan" data-plan="primary">Copy Split</button>
            </div>
            ${data.saved_history_id ? '<div style="font-size:0.78rem; color:var(--success-text); font-weight:600;">Saved to Dashboard History</div>' : '<div style="font-size:0.78rem; color:var(--brand-brown-muted);"><a href="/signin" style="text-decoration:underline;">Sign in</a> to save plans</div>'}
          </div>
        </div>
        <p style="margin:0; color:var(--brand-brown-muted); font-size:0.95rem;">${escapeHtml(data.summary)}</p>
      </div>
    `;

    // Primary Recommended Items Grid
    html += `<div class="grid-2">${renderPlanCards(data.items, data)}</div>`;

    // Alternative Cheaper Option
    if (data.alternative_plan) {
      const alt = data.alternative_plan;
      html += `
        <div class="card" style="margin-top:28px; border-color:var(--brand-gold); background:var(--brand-cream);">
          <div style="display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:12px; margin-bottom:14px;">
            <div>
              <span class="badge badge-gold">Save an extra Rs. ${Number(alt.extra_savings_pkr).toLocaleString()}</span>
              <h3 style="margin:8px 0 0; font-size:1.2rem;">${escapeHtml(alt.title)}</h3>
            </div>
            <div style="display:flex; align-items:center; gap:14px; flex-wrap:wrap;">
              <div style="text-align:right;">
                <strong class="tabular-nums" style="font-size:1.15rem; color:var(--brand-brown);">Total: Rs. ${Number(alt.total_cost_pkr).toLocaleString()}</strong>
                <div style="font-size:0.8rem; color:var(--success-text); font-weight:600;">Remaining: Rs. ${Number(alt.remaining_pkr).toLocaleString()}</div>
              </div>
              <button type="button" class="btn btn-secondary btn-sm js-copy-plan" data-plan="alt">Copy Saver Split</button>
            </div>
          </div>
          <div class="grid-2">
            ${renderPlanCards(alt.items, { total_cost_pkr: alt.total_cost_pkr, remaining_pkr: alt.remaining_pkr })}
          </div>
        </div>
      `;
    }

    outputArea.innerHTML = html;

    outputArea.querySelectorAll('.js-copy-plan').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const isAlt = btn.dataset.plan === 'alt' && data.alternative_plan;
        const text = isAlt
          ? buildShareText(data.alternative_plan.title, data.alternative_plan.items, data.budget_pkr, data.alternative_plan.total_cost_pkr, data.alternative_plan.remaining_pkr, data.students_count)
          : buildShareText(data.plan_title, data.items, data.budget_pkr, data.total_cost_pkr, data.remaining_pkr, data.students_count);
        try {
          await navigator.clipboard.writeText(text);
          if (window.showToast) window.showToast('Meal split copied to clipboard!');
        } catch {
          if (window.showToast) window.showToast('Could not copy to clipboard.');
        }
      });
    });
  }

  async function runRecommendation() {
    errBox.style.display = 'none';
    const budget = parseInt(budgetInput.value, 10);
    const students = parseInt(studentsInput.value || '1', 10);

    if (isNaN(budget) || budget < 50) {
      errBox.textContent = 'Please enter a valid budget of at least Rs. 50.';
      errBox.style.display = 'block';
      return;
    }
    if (isNaN(students) || students < 1 || students > 30) {
      errBox.textContent = 'Number of students must be between 1 and 30.';
      errBox.style.display = 'block';
      return;
    }

    initialState.style.display = 'none';
    outputArea.style.display = 'none';
    loadingState.style.display = 'block';
    submitBtn.disabled = true;
    submitBtn.innerHTML = '<span class="spinner"></span> Finding Best Meals...';

    try {
      const res = await fetch('/api/recommend', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          budget_pkr: budget,
          students_count: students,
          category: categorySelect.value,
          preferences: getSelectedChips('preferences'),
          dietary: getSelectedChips('dietary'),
          mood_text: moodInput.value.trim(),
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        errBox.textContent = data.error || 'Could not generate recommendations.';
        errBox.style.display = 'block';
        loadingState.style.display = 'none';
        initialState.style.display = 'block';
        return;
      }
      renderResult(data);
      loadingState.style.display = 'none';
      outputArea.style.display = 'block';
    } catch {
      errBox.textContent = 'Network error while generating recommendations.';
      errBox.style.display = 'block';
      loadingState.style.display = 'none';
      initialState.style.display = 'block';
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = 'Get AI Recommendations';
    }
  }

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    runRecommendation();
  });

  // Pre-fill and auto-run when arriving from Dashboard "Re-run Plan" link
  const urlParams = new URLSearchParams(window.location.search);
  if (urlParams.has('budget')) {
    const qBudget = parseInt(urlParams.get('budget'), 10);
    const qStudents = parseInt(urlParams.get('students') || '1', 10);
    const qCat = urlParams.get('category') || 'All';
    const qMood = urlParams.get('mood') || '';
    if (!isNaN(qBudget) && qBudget >= 50) budgetInput.value = qBudget;
    if (!isNaN(qStudents) && qStudents >= 1 && qStudents <= 30) studentsInput.value = qStudents;
    if (categorySelect.querySelector(`option[value="${CSS.escape(qCat)}"]`)) {
      categorySelect.value = qCat;
    }
    if (qMood) moodInput.value = qMood;
    runRecommendation();
  }
})();
