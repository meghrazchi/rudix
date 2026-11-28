# Security Policy

## Supported Versions

| Version | Supported |
|---|---|
| `1.0.x` | Yes: security fixes |
| `0.x` | No: development only; no `0.x` release was deployed or is maintained |

Security fixes after `1.0.0` ship as patch releases (`1.0.1`, `1.0.2`, and so on) and never
as a breaking change to the public API ([29_PUBLIC_API_AND_DEPRECATION_POLICY.md](./29_PUBLIC_API_AND_DEPRECATION_POLICY.md)).
A fix that needs a configuration change says so in the release notes and the upgrade notes. Until `1.0.0`
is tagged, `1.0.0` is the version in preparation and no version is supported yet.

## Supported Scope

Security issues are relevant for:

- API authentication and authorization
- Document upload and storage pipeline
- Vector store and database access controls
- Prompt-injection and data exfiltration defenses
- Secrets and deployment configuration

## How to Report a Vulnerability

Do not open public issues for security vulnerabilities.

Share reports privately with maintainers and include:

1. Affected component and environment
2. Reproduction steps
3. Impact assessment
4. Suggested remediation (if available)

## Response Expectations

Target process:

1. Initial acknowledgement within 2 business days
2. Triage and severity classification
3. Mitigation plan and timeline
4. Fix validation and release communication

## Hardening References

- [11_SECURITY_AND_PRODUCTION_CHECKLIST.md](./11_SECURITY_AND_PRODUCTION_CHECKLIST.md)
- [10_DEPLOYMENT_DOCKER.md](./10_DEPLOYMENT_DOCKER.md)

