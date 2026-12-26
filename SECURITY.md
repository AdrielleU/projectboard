# Security policy

## Reporting a vulnerability
Do not open a public issue. Use GitHub's "Report a vulnerability" (private advisory) on this repository.
We acknowledge within 3 business days and say what happens next.

## Supported versions
Only the latest release gets security fixes.

## Our targets
- Actively exploited (CISA KEV): fixed within 24 hours of a fix existing
- Critical: 7 days · High: 30 days

## How this project is checked
- Dependency audit and image scan on every push, plus weekly (see `.github/workflows/`)
- Accepted findings: `security/EXCEPTIONS.md`
- Data handling: `security/DATA.md` · Threats: `security/THREAT-MODEL.md`
