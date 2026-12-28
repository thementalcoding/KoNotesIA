# Security Policy

## Supported Versions

| Version | Supported |
|---|---|
| `0.0.1+` | ✅ |

## Reporting a Vulnerability

Please **do not** open a public issue for security vulnerabilities.
Use GitHub's **Private Vulnerability Reporting** ("Security" tab → "Report a vulnerability") or contact the repository owner directly.

## Built-in Security Controls

- All Pull Requests require maintainer (`CODEOWNERS`) approval and passing automated security checks:
  - **Pytest** unit & API test suite
  - **Bandit** Python SAST
  - **pip-audit** dependency CVE check
  - **Gitleaks** secret scanning
  - **LuaJIT** syntax validation + malicious pattern / Trojan Source guard
  - **Docker** build verification
- KOReader OTA updates validate **CRC-32** and ZIP integrity (`unzip -t`), preserve `.env`, and never execute untrusted code.
