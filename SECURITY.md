# Security policy

## Reporting a vulnerability

Please do **not** open a public issue for security problems. Report them privately through
GitHub: open the **Security** tab of this repository and choose **Report a vulnerability**.

Please include what you found, how to reproduce it, and which version (commit) you used.
You will get an answer as soon as possible. This is a spare-time project, so there is no
guaranteed response time.

## Scope

In scope: this client's own code, for example leaks the leak test misses, the D-Bus
interface, the `apvc` command, event commands, files the app writes, and the problem report.

Out of scope: Proton's servers, apps, API and Linux libraries. Report those to Proton through
its [bug bounty program](https://proton.me/security/bug-bounty).

## Supported versions

Only the latest commit on `main` gets fixes.
