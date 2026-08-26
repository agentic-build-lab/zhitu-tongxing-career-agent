# Security policy

## Supported version

Only the latest commit on the default branch receives security fixes.

## Reporting a vulnerability

Please use GitHub Private Vulnerability Reporting for this repository. Do not
open a public issue containing credentials, personal information, live account
details, patient data, candidate data, or exploit instructions.

## Credential and data boundary

- Never commit `.env` files, tokens, cookies, browser profiles, databases, or
  production exports.
- Use only synthetic data in examples and tests.
- External writes, automated decisions, trading, and production integrations
  must remain disabled until an authorized operator explicitly configures and
  reviews them.
- Rotate any credential immediately if it is accidentally exposed.
