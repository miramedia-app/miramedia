// Emails. Subjects and texts come from miramedia/auth/users.py, notifications/manager.py and the notify calls in the services.
// A message is one column of table rows, so a real mail app can draw it. Styles: css/surfaces.css (Emails).
import { esc, mark } from '../parts.mjs';
import { elaine, general, houdini, pauline, raider, train, world, VERSION } from '../library.mjs';

const HOST = 'https://media.example.org';
const FROM = 'miramedia@example.org';
const AUTO = 'This is an automated message from MiraMedia.';
const row = (cls, html) => `<tr class="${cls}"><td>${html}</td></tr>`;
const button = (label, url) => `<table role="presentation" cellpadding="0" cellspacing="0"><tr><td class="x-mail-btn"><a href="${url}">${label}</a></td></tr></table>
<p class="x-mail-alt">If the button does not work, copy this link into your browser:<br><a href="${url}">${url}</a></p>`;
const kv = (pairs) => `<table role="presentation" class="x-mail-kv">${pairs.map(([k, v]) => `<tr><th scope="row">${k}</th><td>${v}</td></tr>`).join('')}</table>`;
const lead = (m, html) => `<table role="presentation" class="x-mail-lead"><tr><td><img src="${m.img}" alt="Poster of ${esc(m.name)}" width="96" height="144"></td><td>${html}</td></tr></table>`;
const posters = (list) => `<table role="presentation" class="x-mail-posters"><tr>${list.map((m) => `<td><img src="${m.img}" alt="Poster of ${esc(m.name)}" width="160" height="240"><b>${m.name}</b>${m.year}</td>`).join('')}</tr></table>`;

/** subject, to, heading, body (html), action: [label, path], foot: the line under the message. */
const MAILS = {
  'mail-reset': {
    subject: 'MiraMedia - Password Reset Request', to: 'alex@film.test', h: 'Reset your password',
    body: `<p>Hi alex@film.test,</p><p>If you forgot your password, reset your password here. If you did not request a password reset, you can ignore this email.</p>`,
    action: ['Reset your password', 'web/login/reset-password?token=3f9a1c'],
    foot: 'You get this email because someone asked to reset the password of this account.',
  },
  'mail-approval': {
    subject: 'MiraMedia - Account waiting for approval', to: 'demo@film.test', h: 'An account waits for approval',
    body: `<p>The account <b>sam@film.test</b> waits for approval.</p><p>Approve it in System &rarr; Users by marking it verified.</p>`,
    action: ['Open Users', 'web/dashboard/system/users'],
    foot: 'You get this email because you are an administrator of this MiraMedia server. It is sent at most once an hour for each account.',
  },
  'mail-invite': {
    subject: 'MiraMedia - You are invited', to: 'casey@film.test', h: 'You are invited to MiraMedia',
    body: `<p>An administrator created an account for <b>casey@film.test</b> on this MiraMedia server.</p><p>Choose a password to sign in. If you do not know this server, you can ignore this email.</p>`,
    action: ['Choose a password', 'web/login/reset-password?token=8d27be'],
    foot: 'The invitation is a password reset link. It works once.',
  },
  'mail-ready': {
    subject: 'MiraMedia - Movie Downloaded', to: 'demo@film.test', h: 'Movie Downloaded',
    body: lead(train, `<p>Movie <b>${train.name}</b> has been successfully downloaded and imported.</p>`),
    action: [`Watch ${train.name}`, 'web/dashboard/movies/the-great-train-robbery'], foot: AUTO,
  },
  'mail-request': {
    subject: 'MiraMedia - Request approved', to: 'alex@film.test', h: 'Your request was approved',
    body: lead(raider, `<p>An administrator approved your request for <b>${raider.name}</b> (${raider.year}).</p><p>MiraMedia now searches for it. You get a message when it is ready to watch.</p>`),
    action: ['Open Requests', 'web/dashboard/requests'], foot: AUTO,
  },
  'mail-failed': {
    subject: 'MiraMedia - Failed to import TV Show', to: 'demo@film.test', h: 'Failed to import TV Show',
    body: `<p>Importing <b>${elaine.name} (${elaine.year})</b> from torrent <b>The Exploits of Elaine 1914 S01E07 720p</b> completed with errors. Please check the logs for details.</p>`,
    action: ['Open Imports', 'web/dashboard/imports'], foot: AUTO,
  },
  'mail-update': {
    subject: 'MiraMedia - MiraMedia update available', to: 'demo@film.test', h: 'MiraMedia update available',
    body: `<p>New version <b>${VERSION}</b> available (current 1.1.0).</p><p>Highlights:</p><ul><li>Library prune with a preview. It is off by default, and a preview deletes nothing.</li><li>A native ffmpeg encode queue. A file is replaced only after verification.</li><li>The Status page, which replaces Diagnostics.</li></ul>`,
    action: ['Read the release notes', 'https://github.com/miramedia-app/miramedia/releases/tag/v1.2.0'], foot: AUTO, abs: true,
  },
  'mail-digest': {
    subject: 'MiraMedia - Weekly summary', to: 'demo@film.test', h: 'Your week in the library',
    body: `<p>Imported this week:</p>${posters([general, train])}${kv([['Downloading', `${elaine.name}, ${general.name}, ${world.name}`], ['Waiting for a decision', '1 request'], ['Needs attention', '1 import']])}<p>Also on its way: <b>${houdini.name}</b> and <b>${pauline.name}</b>.</p>`,
    action: ['Open the dashboard', 'web/dashboard'], foot: AUTO,
  },
  'mail-test': {
    subject: 'MiraMedia - Test message', to: 'demo@film.test', h: 'Test message',
    body: '<p>This is a test message. If you can read it, email notifications work.</p>',
    action: null, foot: AUTO,
  },
};

const message = (m) => `<main id="main" class="x-mail-wrap"><table class="x-mail" role="presentation" cellpadding="0" cellspacing="0">
${row('x-mail-top', `<div class="line">${mark()}<b>MiraMedia</b></div>`)}
${row('x-mail-title', `<h1>${m.h}</h1>`)}
${row('x-mail-body', m.body)}
${m.action ? row('x-mail-act', button(m.action[0], m.abs ? m.action[1] : `${HOST}/${m.action[1]}`)) : ''}
${row('x-mail-foot', `<p>${m.foot}</p>`)}
</table></main>`;

const page = (m) => ({
  title: m.subject, area: 'mail',
  body: `<header class="x-client">${mark()}<b>MiraMedia</b><address>${FROM} &middot; to ${m.to}</address><h2>${m.subject}</h2></header>${message(m)}`,
});

export default Object.fromEntries(Object.entries(MAILS).map(([key, m]) => [key, () => page(m)]));
