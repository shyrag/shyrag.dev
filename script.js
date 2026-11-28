// Header border on scroll
const siteHeader = document.getElementById('site-header');
const updateHeaderState = () => {
  if (siteHeader) {
    siteHeader.classList.toggle('scrolled', window.scrollY > 12);
  }
};
window.addEventListener('scroll', updateHeaderState, { passive: true });
updateHeaderState();

// Mobile navigation toggle
const navToggle = document.getElementById('nav-toggle');
const navLinks = document.getElementById('nav-links');

const closeNav = () => {
  if (!navToggle || !navLinks) return;
  navToggle.classList.remove('active');
  navLinks.classList.remove('open');
  navToggle.setAttribute('aria-expanded', 'false');
};

if (navToggle && navLinks) {
  navToggle.addEventListener('click', () => {
    const isOpen = navLinks.classList.toggle('open');
    navToggle.classList.toggle('active', isOpen);
    navToggle.setAttribute('aria-expanded', String(isOpen));
  });

  navLinks.querySelectorAll('a').forEach((link) => {
    link.addEventListener('click', closeNav);
  });

  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      closeNav();
    }
  });
}

// Theme toggle (syncs desktop and mobile buttons, persists preference)
const themeButtons = document.querySelectorAll('[data-theme-toggle]');

const syncThemeButtons = (theme) => {
  const isDark = theme === 'dark';
  themeButtons.forEach((btn) => {
    btn.setAttribute('aria-pressed', String(isDark));
    btn.setAttribute('aria-label', isDark ? 'Switch to light mode' : 'Switch to dark mode');
  });
};

const currentTheme = document.documentElement.getAttribute('data-theme') || 'light';
syncThemeButtons(currentTheme);

themeButtons.forEach((btn) => {
  btn.addEventListener('click', () => {
    const active = document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
    const next = active === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    try {
      localStorage.setItem('theme', next);
    } catch (e) {
      // Ignore storage errors in restricted contexts
    }
    syncThemeButtons(next);
  });
});

// Publication topic filter
const filterButtons = document.querySelectorAll('.filter-btn');
const publicationItems = document.querySelectorAll('#pub-list .pub-item');

filterButtons.forEach((button) => {
  button.addEventListener('click', () => {
    const selected = button.dataset.filter || 'all';
    filterButtons.forEach((btn) => {
      const isActive = btn === button;
      btn.classList.toggle('active', isActive);
      btn.setAttribute('aria-pressed', String(isActive));
    });

    publicationItems.forEach((item) => {
      const tags = (item.dataset.tags || '').split(/\s+/);
      const show = selected === 'all' || tags.includes(selected);
      item.classList.toggle('hidden', !show);
      if (show) {
        item.classList.add('visible');
      }
    });
  });
});

// Copyable speaker bio
const copyBioBtn = document.getElementById('copy-bio-btn');
const copyBioLabel = document.getElementById('copy-bio-label');
const speakerBio = document.getElementById('speaker-bio');

if (copyBioBtn && copyBioLabel && speakerBio) {
  copyBioBtn.addEventListener('click', async () => {
    const text = speakerBio.textContent.trim();
    try {
      await navigator.clipboard.writeText(text);
      copyBioLabel.textContent = 'Copied';
      setTimeout(() => {
        copyBioLabel.textContent = 'Copy bio';
      }, 2200);
    } catch (e) {
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(speakerBio);
      selection.removeAllRanges();
      selection.addRange(range);
      copyBioLabel.textContent = 'Selected — Press ⌘C';
      setTimeout(() => {
        copyBioLabel.textContent = 'Copy bio';
      }, 2800);
    }
  });
}

// Progressive scroll reveal
const revealEls = document.querySelectorAll('.reveal');
const prefersReducedMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

if (prefersReducedMotion || !('IntersectionObserver' in window)) {
  revealEls.forEach((el) => el.classList.add('visible'));
} else {
  const observer = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add('visible');
          observer.unobserve(entry.target);
        }
      });
    },
    { threshold: 0.08, rootMargin: '0px 0px -24px 0px' }
  );

  revealEls.forEach((el) => observer.observe(el));
}
