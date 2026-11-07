const form = document.getElementById('login-form');
const err = document.getElementById('err');
form.addEventListener('submit', async (e) => {
  e.preventDefault();
  err.textContent = '';
  const btn = document.getElementById('submit');
  btn.disabled = true;
  try {
    const res = await fetch('/api/login', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        email: document.getElementById('email').value,
        password: document.getElementById('password').value,
      }),
    });
    const data = await res.json();
    if (!res.ok) { err.textContent = data.error || 'Sign in failed.'; return; }
    window.location.href = '/';
  } catch (ex) {
    err.textContent = 'Network error.';
  } finally {
    btn.disabled = false;
  }
});
