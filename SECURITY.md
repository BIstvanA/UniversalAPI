# Security

## Reporting a vulnerability

Please do not report security vulnerabilities in public issues. Contact the repository
maintainer privately with a description, impact, and steps to reproduce.

## Before publishing or deploying

- Never commit `.env`, API keys, key backups, uploaded files, or runtime storage.
- Create fresh API keys in each environment and store them in a password manager or
  deployment secret manager.
- If a credential was ever committed or shared, revoke/rotate it. Removing a file
  from the latest commit does not remove it from Git history.
- Use HTTPS for non-local deployments and give clients read-only keys restricted to
  the datasets they need.
- Keep the API key backup outside any static web root and restrict filesystem access.
