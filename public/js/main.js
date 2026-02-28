/* eslint-disable @typescript-eslint/no-unused-vars */
// â”€â”€ Dropdown menu toggle â”€â”€
function toggleMenu() {
  const ham = document.getElementById('hamburger');
  const dropdown = document.getElementById('navDropdown');
  const overlay = document.getElementById('navOverlay');
  ham.classList.toggle('active');
  dropdown.classList.toggle('open');
  overlay.classList.toggle('open');
  document.body.style.overflow = dropdown.classList.contains('open') ? 'hidden' : '';
}

// Close dropdown when clicking a link
document.querySelectorAll('.nav-dropdown a').forEach(link => {
  link.addEventListener('click', () => {
    const ham = document.getElementById('hamburger');
    const dropdown = document.getElementById('navDropdown');
    const overlay = document.getElementById('navOverlay');
    ham.classList.remove('active');
    dropdown.classList.remove('open');
    overlay.classList.remove('open');
    document.body.style.overflow = '';
  });
});

// â”€â”€ Copy discord â”€â”€
function copyDiscord() {
  navigator.clipboard.writeText('@bxserkk');
  const toast = document.getElementById('toast');
  toast.classList.add('show');
  setTimeout(() => toast.classList.remove('show'), 2000);
}

// â”€â”€ Scroll reveal â”€â”€
const observer = new IntersectionObserver((entries) => {
  entries.forEach(entry => {
    if (entry.isIntersecting) {
      entry.target.classList.add('visible');
    }
  });
}, { threshold: 0.1, rootMargin: '0px 0px -40px 0px' });

document.querySelectorAll('.reveal').forEach(el => observer.observe(el));

// â”€â”€ FAQ accordion â”€â”€
document.querySelectorAll('.faq-question').forEach(btn => {
  btn.addEventListener('click', () => {
    const item = btn.parentElement;
    const isOpen = item.classList.contains('open');
    // Close all others
    document.querySelectorAll('.faq-item.open').forEach(el => el.classList.remove('open'));
    // Toggle clicked
    if (!isOpen) item.classList.add('open');
  });
});

