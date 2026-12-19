(function () {
  const navbar = document.getElementById('main-navbar');
  const navToggle = document.getElementById('nav-toggle');
  const mobileDrawer = document.getElementById('mobile-drawer');

  // Sticky navbar shadow on scroll
  window.addEventListener('scroll', () => {
    if (!navbar) return;
    if (window.scrollY > 12) {
      navbar.classList.add('scrolled');
    } else {
      navbar.classList.remove('scrolled');
    }
  });

  // Mobile navigation toggle
  if (navToggle && mobileDrawer) {
    navToggle.addEventListener('click', () => {
      const open = mobileDrawer.classList.toggle('open');
      navToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
  }

  // Toast notifications
  window.showToast = function (message) {
    const container = document.getElementById('toast-container');
    if (!container) return;
    const toast = document.createElement('div');
    toast.className = 'toast';
    toast.textContent = message;
    container.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = '0';
      toast.style.transition = 'opacity 0.2s ease';
      setTimeout(() => toast.remove(), 220);
    }, 3000);
  };

  // Sign out buttons
  async function handleSignout() {
    await fetch('/api/auth/signout', { method: 'POST' });
    window.location.href = '/';
  }
  const btnSignout = document.getElementById('btn-signout');
  const btnSignoutMobile = document.getElementById('btn-signout-mobile');
  if (btnSignout) btnSignout.addEventListener('click', handleSignout);
  if (btnSignoutMobile) btnSignoutMobile.addEventListener('click', handleSignout);

  // Delegated Favorite Item Toggle
  document.addEventListener('click', async (e) => {
    const favBtn = e.target.closest('.js-fav-btn');
    if (favBtn) {
      const itemId = parseInt(favBtn.dataset.itemId, 10);
      try {
        const res = await fetch('/api/favorites/toggle', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ menu_item_id: itemId }),
        });
        const data = await res.json();
        if (res.status === 401) {
          window.showToast('Sign in to save favourite meals.');
          setTimeout(() => { window.location.href = '/signin?next=' + encodeURIComponent(window.location.pathname); }, 700);
          return;
        }
        if (res.ok) {
          favBtn.classList.toggle('active', data.is_favorite);
          const svg = favBtn.querySelector('svg');
          if (svg) svg.setAttribute('fill', data.is_favorite ? 'currentColor' : 'none');
          window.showToast(data.is_favorite ? 'Added to Favourite Meals' : 'Removed from Favourites');
        }
      } catch {
        window.showToast('Could not update favourite.');
      }
      return;
    }

    const cafeBtn = e.target.closest('.js-save-cafe');
    if (cafeBtn) {
      const cafeId = parseInt(cafeBtn.dataset.cafeId, 10);
      try {
        const res = await fetch('/api/saved-cafes/toggle', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ cafe_id: cafeId }),
        });
        const data = await res.json();
        if (res.status === 401) {
          window.showToast('Sign in to save campus cafes.');
          setTimeout(() => { window.location.href = '/signin?next=' + encodeURIComponent(window.location.pathname); }, 700);
          return;
        }
        if (res.ok) {
          cafeBtn.textContent = data.is_saved ? 'Saved' : 'Save Cafe';
          window.showToast(data.is_saved ? 'Cafe saved to your dashboard' : 'Cafe removed from saved list');
        }
      } catch {
        window.showToast('Could not update saved cafe.');
      }
    }
  });

  // =========================================================================
  // BachatBite Assistant Floating Widget
  // =========================================================================
  const launcher = document.getElementById('assistant-launcher');
  const drawer = document.getElementById('assistant-drawer');
  const closeBtn = document.getElementById('assistant-close');
  const resetChatBtn = document.getElementById('assistant-reset');
  const msgList = document.getElementById('assistant-messages');
  const chatForm = document.getElementById('assistant-form');
  const chatInput = document.getElementById('assistant-input');
  const suggestionsBox = document.getElementById('assistant-suggestions');

  const INITIAL_BOT_HTML = `
    <div class="chat-msg bot">
      Hi! I'm <strong>BachatBite Assistant</strong>. Tell me your budget, group size, or craving and I'll recommend real campus meals without exceeding your limit.
    </div>
  `;
  const INITIAL_SUGGESTIONS_HTML = `
    <button type="button" class="chat-sug-btn" data-prompt="We are 4 friends with Rs. 1,200 wanting spicy and filling food">4 friends • Rs. 1,200</button>
    <button type="button" class="chat-sug-btn" data-prompt="Compare biryani prices across cafes">Compare biryani</button>
    <button type="button" class="chat-sug-btn" data-prompt="Best solo lunch under Rs. 250">Solo under Rs. 250</button>
  `;

  let assistantContext = {};

  function escapeHtml(str) {
    const div = document.createElement('div');
    div.textContent = str == null ? '' : String(str);
    return div.innerHTML;
  }

  function formatReplyHtml(text) {
    return escapeHtml(text)
      .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
      .replace(/\n\n/g, '<br><br>')
      .replace(/\n/g, '<br>');
  }

  function appendChatMessage(role, contentHtml) {
    if (!msgList) return;
    const div = document.createElement('div');
    div.className = 'chat-msg ' + role;
    div.innerHTML = contentHtml;
    msgList.appendChild(div);
    msgList.scrollTop = msgList.scrollHeight;
    return div;
  }

  async function sendAssistantMessage(text) {
    const clean = (text || '').trim();
    if (!clean) return;

    appendChatMessage('user', escapeHtml(clean));
    if (chatInput) chatInput.value = '';

    const typingNode = appendChatMessage('bot', '<span style="color:var(--brand-brown-muted);">Checking campus menus...</span>');

    try {
      const res = await fetch('/api/assistant/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: clean, context: assistantContext }),
      });
      const data = await res.json();
      if (data.context) {
        assistantContext = { ...assistantContext, ...data.context };
      }

      let html = '<div>' + formatReplyHtml(data.reply || 'Here is what I found:') + '</div>';

      if (data.summary_card) {
        const sc = data.summary_card;
        if (sc.budget_pkr !== undefined) {
          html += `
            <div style="margin-top:8px; padding:8px 10px; border-radius:10px; background:var(--brand-cream); font-size:0.78rem; display:flex; justify-content:space-between; gap:8px;">
              <span>Budget: <strong>Rs. ${sc.budget_pkr.toLocaleString()}</strong></span>
              <span>Cost: <strong>Rs. ${(sc.total_cost_pkr || 0).toLocaleString()}</strong></span>
              <span style="color:var(--success-text);">Left: <strong>Rs. ${(sc.remaining_pkr || 0).toLocaleString()}</strong></span>
            </div>
          `;
        }
      }

      if (Array.isArray(data.items) && data.items.length > 0) {
        html += '<div class="chat-mini-cards">';
        data.items.slice(0, 6).forEach((item) => {
          const qtyLabel = item.quantity && item.quantity > 1 ? `${item.quantity}x ` : '';
          const price = item.subtotal_pkr || item.price_pkr;
          const menuHref = `/menu?q=${encodeURIComponent(item.name)}`;
          html += `
            <a href="${menuHref}" class="chat-mini-card" title="View in Menu Explorer">
              <img src="${escapeHtml(item.image_url)}" alt="${escapeHtml(item.name)}" />
              <div class="chat-mini-info">
                <strong>${qtyLabel}${escapeHtml(item.name)}</strong>
                <span>${escapeHtml(item.cafe_name)} &bull; ${escapeHtml(item.serving_info || '')}</span>
              </div>
              <div class="chat-mini-price tabular-nums">Rs. ${Number(price).toLocaleString()}</div>
            </a>
          `;
        });
        html += '</div>';
      }

      typingNode.innerHTML = html;

      if (suggestionsBox && Array.isArray(data.suggestions) && data.suggestions.length > 0) {
        suggestionsBox.innerHTML = data.suggestions
          .slice(0, 3)
          .map((s) => `<button type="button" class="chat-sug-btn" data-prompt="${escapeHtml(s)}">${escapeHtml(s)}</button>`)
          .join('');
      }
      msgList.scrollTop = msgList.scrollHeight;
    } catch {
      typingNode.innerHTML = 'Sorry, I had trouble reaching the menu server. Please try again.';
    }
  }

  function setDrawerOpen(open) {
    if (!drawer || !launcher) return;
    drawer.classList.toggle('open', open);
    launcher.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open && chatInput) {
      chatInput.focus();
    }
  }

  if (launcher && drawer) {
    launcher.addEventListener('click', () => {
      setDrawerOpen(!drawer.classList.contains('open'));
    });
  }

  if (closeBtn && drawer) {
    closeBtn.addEventListener('click', () => setDrawerOpen(false));
  }

  if (resetChatBtn && msgList) {
    resetChatBtn.addEventListener('click', () => {
      assistantContext = {};
      msgList.innerHTML = INITIAL_BOT_HTML;
      if (suggestionsBox) suggestionsBox.innerHTML = INITIAL_SUGGESTIONS_HTML;
      if (chatInput) chatInput.focus();
    });
  }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      if (drawer && drawer.classList.contains('open')) setDrawerOpen(false);
      if (mobileDrawer && mobileDrawer.classList.contains('open')) {
        mobileDrawer.classList.remove('open');
        if (navToggle) navToggle.setAttribute('aria-expanded', 'false');
      }
    }
  });

  document.addEventListener('click', (e) => {
    if (
      mobileDrawer &&
      mobileDrawer.classList.contains('open') &&
      !mobileDrawer.contains(e.target) &&
      navToggle &&
      !navToggle.contains(e.target)
    ) {
      mobileDrawer.classList.remove('open');
      navToggle.setAttribute('aria-expanded', 'false');
    }
  });

  if (chatForm) {
    chatForm.addEventListener('submit', (e) => {
      e.preventDefault();
      sendAssistantMessage(chatInput ? chatInput.value : '');
    });
  }

  if (suggestionsBox) {
    suggestionsBox.addEventListener('click', (e) => {
      const btn = e.target.closest('.chat-sug-btn');
      if (btn) {
        sendAssistantMessage(btn.dataset.prompt || btn.textContent);
      }
    });
  }
})();
