# Security policy

## Reporting a vulnerability

Do not open a public issue for a suspected vulnerability. Use the repository's
[private vulnerability reporting form](https://github.com/groovemap-music/python-libraries/security/advisories/new)
and include the affected package and module, the impact, and a minimal synthetic reproduction.

Do not include organization credentials, live endpoints, customer information, production logs,
or unrelated repository data. If the private form is unavailable, wait for a maintainer-approved
private reporting channel rather than disclosing the issue publicly.

## Supported versions

Security fixes target the current default branch. `groovemap-runtime` and `groovemap-agent-tools`
are consumed from Git pins, so callers remain responsible for raising their pinned revision after a fix.
