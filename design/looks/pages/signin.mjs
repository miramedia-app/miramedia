// Pages before sign-in: web/src/app/(login) and web/src/components/auth.
import { VERSION } from '../library.mjs';
import { btn, card, field, icon, input, mark, note } from '../parts.mjs';

/** (login)/layout.tsx: brand top left, the card in the middle, the footer links, and the picture on the right (desktop only). */
export const signinFrame = ({ title, body, corner = '' }) => ({
  title,
  area: 'signin',
  body: `<a class="skip" href="#main">Skip to content</a>
<div class="auth">${corner}
<div class="auth-main">
<header class="auth-brand"><a href="login.html">${mark()}<span><b>MiraMedia</b><small>${VERSION}</small></span></a></header>
<main id="main" class="auth-body"><div class="auth-w">${body}</div></main>
<div class="auth-foot"><a href="#">Trouble logging in?</a><footer><a href="#">GitHub</a><i></i><a href="#">Image Credit</a></footer></div>
</div>
<div class="auth-pic"><img src="/product/images/login-background.jpg" alt="background"></div>
</div>`,
});

const form = (...parts) => `<form class="auth-form" onsubmit="return false">${parts.join('')}</form>`;
const authCard = (title, desc, ...body) => card({ title, desc, body, cls: 'auth-card' });
const email = field('Email', input({ placeholder: 'm@example.com', label: 'Email', type: 'email' }));
const filled = field('Email', input({ value: 'demo@film.test', label: 'Email', type: 'email' }));
const secret = (label, placeholder = '', value = '') => field(label, input({ type: 'password', label, placeholder, value }));
const forgotLink = '<a class="auth-link" href="forgot.html">Forgot your password?</a>';
const oidc = `<div class="auth-or"><span>Or continue with</span></div>${btn('Login with OpenID', { v: 'outline', cls: 'btn-wide' })}`;
const login = (error = '', code = false) => authCard('Login', 'Enter your email below to log in to your account', form(
  error || code ? filled : email,
  field('Password', input({ type: 'password', label: 'Password', value: error || code ? 'not-my-password' : '' }), '', { aside: forgotLink }),
  code && field('Code from your authenticator app', input({ label: 'Code from your authenticator app' }), 'You can also use a recovery code.'),
  error && note(error, { v: 'danger', title: 'Error', icon: 'circle-alert' }),
  btn('Login', { cls: 'btn-wide', href: 'dashboard.html' }),
), oidc);
const back = (...extra) => `<p class="auth-links">${[btn('Back to Login', { v: 'link', href: 'login.html' }), ...extra].join('<span aria-hidden="true">•</span>')}</p>`;

export default {
  'first-visit': () => signinFrame({
    title: 'Set up MiraMedia',
    body: authCard('Set up MiraMedia', 'No account exists yet. Create the administrator account of this install.', form(email, field('Password', input({ type: 'password', label: 'Password' }), 'Use at least 8 characters.'), secret('Confirm Password'), btn('Create administrator', { cls: 'btn-wide', off: true })), oidc, '<p class="auth-links">A member of an administrator group can sign in with the provider.</p>'),
  }),
  login: () => signinFrame({ title: 'Login', body: login() }),
  'login-error': () => signinFrame({ title: 'Login, wrong password', body: login('Login failed! Please check your credentials and try again.') }),
  'login-code': () => signinFrame({ title: 'Login, second factor', body: login('', true) }),
  signup: () => signinFrame({
    title: 'Sign Up',
    body: authCard('Sign Up', 'Enter your information to create an account', form(email, secret('Password'), secret('Confirm Password'), btn('Create an account', { cls: 'btn-wide', off: true })), oidc, `<p class="auth-links">${btn('Already have an account? Login', { v: 'link', href: 'login.html' })}</p>`),
  }),
  activation: () => signinFrame({
    title: 'Account Pending Activation',
    corner: `<div class="auth-corner">${btn('Logout', { v: 'outline' })}</div>`,
    body: `<div class="auth-pending">${icon('user-check')}<h1>Account Pending Activation</h1><p>Your account has been successfully created, but activation by an administrator is required.</p>${btn('Logout')}<p class="auth-small">If you have any questions, please contact an administrator.</p></div>`,
  }),
  forgot: () => signinFrame({
    title: 'Forgot Password',
    body: authCard('Forgot Password', "Enter your email address and we'll send you a link to reset your password.", form(email, btn('Send Reset Email', { cls: 'btn-wide', off: true })), back()),
  }),
  'forgot-sent': () => signinFrame({
    title: 'Reset email sent',
    body: authCard('Forgot Password', 'If password reset emails are enabled and SMTP is configured, check your inbox for instructions. Otherwise, contact an administrator.',
      `<p class="auth-done">Password reset request received.</p><p class="auth-retry">Didn't receive the email? Check your spam folder or <button type="button" class="btn btn-link">try again</button></p>`, back()),
  }),
  reset: () => signinFrame({
    title: 'Reset Password',
    body: authCard('Reset Password', 'Enter your new password below.', form(secret('New Password', 'Enter your new password'), secret('Confirm Password', 'Confirm your new password'), btn('Reset Password', { cls: 'btn-wide', off: true })), back(btn('Request New Reset Link', { v: 'link', href: 'forgot.html' }))),
  }),
};
