# Security policy

## Supported versions

Only the latest release gets security fixes. Upgrade before you report a problem.

## Report a vulnerability

Do not open a public issue, a discussion, or a pull request for a vulnerability.

1. Open the [private report form](https://github.com/miramedia-app/miramedia/security/advisories/new).
2. Describe the problem, the version, and the steps to repeat it.
3. Say which account type the attack needs: none, an ordinary user, or a superuser.

Remove passwords, API keys, and host names from logs before you attach them.

Only the maintainers can read the report. They answer in the report, prepare the
fix there, and publish an advisory with the release. You get credit in the
advisory unless you ask for no credit.

## What counts

MiraMedia is made for a private network. A report is in scope when a person gets
more access than their account allows, reads data of another user, reads a stored
secret, or runs code on the server.

A superuser can set file paths, commands of integrations, and server addresses by
design. That access alone is not a vulnerability.
