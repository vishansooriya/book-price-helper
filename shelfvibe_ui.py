LOGIN_STAGE_CSS = """
<style>
  .sv-login-stage {
    position: relative;
    min-height: 100vh;
    width: 100%;
    display: grid;
    grid-template-columns: 1.15fr 0.85fr;
    gap: 28px;
    align-items: center;
    padding: 36px;
    box-sizing: border-box;
    overflow: hidden;
    background:
      radial-gradient(circle at 15% 20%, rgba(168, 85, 247, 0.24), transparent 45%),
      radial-gradient(circle at 85% 75%, rgba(34, 211, 238, 0.16), transparent 45%),
      #060710;
    color: #f8fafc;
    font-family: Inter, system-ui, -apple-system, sans-serif;
  }
  @keyframes svFloatBook {
    0%, 100% { transform: translateY(0px) rotate(-1deg); }
    50% { transform: translateY(-9px) rotate(1.2deg); }
  }
  .sv-shelf-badge {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 6px 12px;
    border-radius: 999px;
    background: rgba(168, 85, 247, 0.16);
    border: 1px solid rgba(192, 132, 252, 0.35);
    color: #e9d5ff;
    font-size: 12px;
    font-weight: 600;
    margin-bottom: 14px;
  }
  .sv-hero-title {
    font-size: clamp(28px, 4vw, 44px);
    line-height: 1.12;
    margin: 0 0 12px 0;
    background: linear-gradient(90deg, #f472b6, #a855f7, #22d3ee);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
  }
  .sv-hero-sub {
    color: #94a3b8;
    font-size: 15px;
    line-height: 1.55;
    max-width: 560px;
    margin: 0 0 22px 0;
  }
  .sv-spine-grid {
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    max-width: 620px;
  }
  .sv-spine-btn {
    border: 1px solid rgba(255, 255, 255, 0.14);
    background: linear-gradient(155deg, rgba(255, 255, 255, 0.08), rgba(255, 255, 255, 0.02));
    color: #f1f5f9;
    padding: 12px 15px;
    border-radius: 12px;
    cursor: pointer;
    text-align: left;
    animation: svFloatBook 5.2s ease-in-out infinite;
    transition: transform 0.2s ease, border-color 0.2s ease, box-shadow 0.2s ease;
  }
  .sv-spine-btn:nth-child(2) { animation-delay: 0.7s; }
  .sv-spine-btn:nth-child(3) { animation-delay: 1.4s; }
  .sv-spine-btn:nth-child(4) { animation-delay: 2.1s; }
  .sv-spine-btn:nth-child(5) { animation-delay: 2.8s; }
  .sv-spine-btn:nth-child(6) { animation-delay: 3.5s; }
  .sv-spine-btn:hover, .sv-spine-btn.active {
    border-color: #22d3ee;
    box-shadow: 0 10px 24px rgba(34, 211, 238, 0.18);
    transform: translateY(-4px) scale(1.02);
  }
  .sv-spine-title { display: block; font-weight: 700; font-size: 14px; }
  .sv-spine-author { display: block; color: #94a3b8; font-size: 12px; margin-top: 2px; }
  .sv-vibe-caption {
    margin-top: 16px;
    padding: 12px 14px;
    border-radius: 12px;
    background: rgba(15, 23, 42, 0.72);
    border: 1px solid rgba(148, 163, 184, 0.2);
    color: #e2e8f0;
    font-size: 13px;
    max-width: 620px;
  }
  @media (max-width: 900px) {
    .sv-login-stage {
      grid-template-columns: 1fr;
      padding: 20px 16px 36px 16px;
      gap: 20px;
    }
  }
</style>
"""

LOGIN_SHELF_HTML = """
<div class="sv-login-stage">
  <div class="sv-login-left">
    <div class="sv-shelf-badge">Personal Book Vault &bull; Paperbacks &amp; Cheapest Hardbacks</div>
    <h1 class="sv-hero-title">Your ShelfVibe Collection</h1>
    <p class="sv-hero-sub">
      Tap any book spine from your reading shelf to preview its vibe while you unlock your private price tracker.
    </p>
    <div class="sv-spine-grid" id="svSpineGrid">
      <button type="button" class="sv-spine-btn active" data-vibe="Red Rising (Pierce Brown) — High-stakes sci-fi rebellion and Institute trials.">
        <span class="sv-spine-title">Red Rising</span>
        <span class="sv-spine-author">Pierce Brown</span>
      </button>
      <button type="button" class="sv-spine-btn" data-vibe="Fourth Wing (Rebecca Yarros) — Dragon riders, war college, and fierce survival.">
        <span class="sv-spine-title">Fourth Wing</span>
        <span class="sv-spine-author">Rebecca Yarros</span>
      </button>
      <button type="button" class="sv-spine-btn" data-vibe="Sandstorm (James Rollins) — Sigma Force action, ancient mysteries, and desert chases.">
        <span class="sv-spine-title">Sandstorm</span>
        <span class="sv-spine-author">James Rollins</span>
      </button>
      <button type="button" class="sv-spine-btn" data-vibe="Project Hail Mary (Andy Weir) — Clever space survival and interstellar mystery.">
        <span class="sv-spine-title">Project Hail Mary</span>
        <span class="sv-spine-author">Andy Weir</span>
      </button>
      <button type="button" class="sv-spine-btn" data-vibe="Six of Crows (Leigh Bardugo) — High-risk heists and sharp-witted outcasts.">
        <span class="sv-spine-title">Six of Crows</span>
        <span class="sv-spine-author">Leigh Bardugo</span>
      </button>
      <button type="button" class="sv-spine-btn" data-vibe="Mistborn: The Final Empire (Brandon Sanderson) — Ash-covered skies and Allomancy.">
        <span class="sv-spine-title">Mistborn: The Final Empire</span>
        <span class="sv-spine-author">Brandon Sanderson</span>
      </button>
    </div>
    <div class="sv-vibe-caption" id="svVibeCaption">
      Red Rising (Pierce Brown) — High-stakes sci-fi rebellion and Institute trials.
    </div>
  </div>
  <div class="sv-login-right">
"""

LOGIN_SHELF_END_AND_SCRIPT = """
  </div>
</div>
<script>
  (function () {
    const buttons = document.querySelectorAll('#svSpineGrid .sv-spine-btn');
    const caption = document.getElementById('svVibeCaption');
    buttons.forEach((btn) => {
      btn.addEventListener('click', () => {
        buttons.forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        if (caption) caption.textContent = btn.getAttribute('data-vibe');
      });
    });
  })();
</script>
"""

SIDEBAR_AND_NAV_SNIPPET = """
<style>
  .sv-drawer-toggle {
    display: none;
    align-items: center;
    gap: 8px;
    padding: 9px 14px;
    border-radius: 10px;
    border: 1px solid rgba(255, 255, 255, 0.16);
    background: rgba(15, 23, 42, 0.9);
    color: #f8fafc;
    font-size: 14px;
    font-weight: 600;
    cursor: pointer;
    margin-bottom: 8px;
  }
  .sv-sidebar-backdrop {
    display: none;
    position: fixed;
    inset: 0;
    background: rgba(2, 6, 23, 0.68);
    z-index: 998;
  }
  .sv-sidebar-backdrop.open { display: block; }
  .sv-sidebar-drawer {
    position: fixed;
    top: 0;
    left: 0;
    bottom: 0;
    width: 270px;
    background: #0b0e1c;
    border-right: 1px solid rgba(255, 255, 255, 0.14);
    padding: 20px 16px;
    box-sizing: border-box;
    transform: translateX(-100%);
    transition: transform 0.25s ease;
    z-index: 999;
    display: flex;
    flex-direction: column;
    gap: 8px;
    overflow-y: auto;
  }
  .sv-sidebar-drawer.open { transform: translateX(0); }
  .sv-drawer-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding-bottom: 12px;
    margin-bottom: 6px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.1);
    color: #f8fafc;
    font-weight: 700;
  }
  .sv-drawer-close {
    background: transparent;
    border: 1px solid rgba(255, 255, 255, 0.16);
    color: #e2e8f0;
    border-radius: 8px;
    padding: 4px 10px;
    cursor: pointer;
  }
  .sv-drawer-link {
    display: block;
    width: 100%;
    text-align: left;
    padding: 11px 14px;
    border-radius: 10px;
    color: #e2e8f0;
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.06);
    font-size: 14px;
    font-weight: 500;
    cursor: pointer;
    box-sizing: border-box;
  }
  .sv-drawer-link:hover {
    border-color: #a855f7;
    background: rgba(168, 85, 247, 0.14);
  }
  @media (max-width: 860px) {
    .sv-drawer-toggle { display: inline-flex; }
  }
</style>

<div class="sv-sidebar-backdrop" id="svSidebarBackdrop"></div>
<aside class="sv-sidebar-drawer" id="svSidebarDrawer" aria-label="ShelfVibe Navigation">
  <div class="sv-drawer-header">
    <span>ShelfVibe Menu</span>
    <button type="button" class="sv-drawer-close" id="svSidebarClose">&times;</button>
  </div>
  <div id="svDynamicDrawerItems"></div>
</aside>

<script>
  (function () {
    const drawer = document.getElementById('svSidebarDrawer');
    const backdrop = document.getElementById('svSidebarBackdrop');
    const closeBtn = document.getElementById('svSidebarClose');
    const listContainer = document.getElementById('svDynamicDrawerItems');
    if (!drawer || !backdrop || !listContainer) return;

    function openDrawer() {
      drawer.classList.add('open');
      backdrop.classList.add('open');
    }
    function closeDrawer() {
      drawer.classList.remove('open');
      backdrop.classList.remove('open');
    }

    const candidates = Array.from(document.querySelectorAll('nav a, nav button, header a, header button, [role="tab"], .nav-link, .tab-btn'));
    const menuLabels = ['home', 'by bookstore', 'compare book', 'add & mark bought', 'results & sync', 'api keys', 'refresh sheet'];
    const matched = [];

    menuLabels.forEach((labelText) => {
      const found = candidates.find((el) => {
        if (el.id === 'svMobileMenuBtn' || el.closest('#svSidebarDrawer')) return false;
        const txt = (el.innerText || el.textContent || '').trim().toLowerCase();
        return txt === labelText || txt.startsWith(labelText);
      });
      if (found) matched.push(found);
    });

    const itemsToRender = matched.length > 0 ? matched : candidates.filter((el) => {
      if (el.id === 'svMobileMenuBtn' || el.closest('#svSidebarDrawer')) return false;
      const txt = (el.innerText || '').trim();
      return txt.length > 0 && txt.length < 35;
    });

    itemsToRender.forEach((origEl) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'sv-drawer-link';
      btn.textContent = (origEl.innerText || origEl.textContent || '').trim();
      btn.addEventListener('click', () => {
        closeDrawer();
        if (origEl.tagName === 'A' && origEl.href && !origEl.href.endsWith('#')) {
          window.location.href = origEl.href;
        } else {
          origEl.click();
        }
      });
      listContainer.appendChild(btn);
    });

    const headerTarget = document.querySelector('header, nav, .topbar, .navbar') || document.body;
    if (headerTarget && !document.getElementById('svMobileMenuBtn')) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.id = 'svMobileMenuBtn';
      btn.className = 'sv-drawer-toggle';
      btn.innerHTML = '&#9776; Menu';
      btn.addEventListener('click', openDrawer);
      if (headerTarget === document.body) {
        document.body.insertBefore(btn, document.body.firstChild);
      } else {
        headerTarget.insertBefore(btn, headerTarget.firstChild);
      }
    }

    if (closeBtn) closeBtn.addEventListener('click', closeDrawer);
    backdrop.addEventListener('click', closeDrawer);
  })();
</script>
"""