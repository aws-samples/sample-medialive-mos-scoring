# Software Bill of Materials

**Component:** medialive-mos-scoring
**Version:** 0dc673c
**Supplier:** Amazon.com, Inc. or its affiliates
**Licence:** MIT-0 (see [LICENSE](LICENSE))
**Generated:** 2026-11-30

## Third-party dependencies

**None.** This repository has no third-party dependency of any kind.

That is unusual enough to be worth stating precisely, because an empty SBOM is
normally a sign that one was not produced rather than that there is nothing in
it. The specific absences:

| Dependency class | Present? | Evidence |
|---|---|---|
| Python packages | No | No `requirements.txt`, no `setup.py`, no `pyproject.toml`, no lock file. The two Python files import only `sys`, `os` and each other |
| JavaScript packages | No | No `package.json`, no `package-lock.json`, no `node_modules` |
| Container images | No | No `Dockerfile`, no `compose.yaml`, no registry reference |
| OS packages | No | Nothing is installed; there is no install script |
| Vendored or bundled code | No | No `vendor/`, no minified bundle, no copied third-party source |
| Binary artefacts | No | The only non-text files are four PNG figures generated from `reference/mos_model.py` |
| Trained models or datasets | No | `skill/SKILL.md` is instruction text for a managed agent, not a model |

Verified by `git ls-files` and by `grep` for import statements across every
tracked file at `0dc673c`.

## First-party components

Every file is authored for this sample and licensed MIT-0.

| Path | Type | Lines | Purpose |
|---|---|---|---|
| `README.md` | Documentation | 583 | Derivation of both models, deployment, calibration, glossary |
| `skill/SKILL.md` | Agent instructions | 251 | AWS Ops Agent custom skill |
| `alarms/mos-audio-alarms.yaml` | CloudFormation | 293 | Two `AWS::CloudWatch::Alarm` resources |
| `alarms/mos-video-alarms.yaml` | CloudFormation | 434 | Two `AWS::CloudWatch::Alarm` resources |
| `metric-math/mos-audio.txt` | Configuration text | 77 | Paste-ready CloudWatch expressions |
| `metric-math/mos-video.txt` | Configuration text | 82 | Paste-ready CloudWatch expressions |
| `dashboard/dashboard-body.json` | Configuration | 134 | Two-widget CloudWatch dashboard |
| `reference/mos_model.py` | Python | 95 | Authoritative model implementation |
| `reference/verify.py` | Python | 226 | Regression checks, 75 assertions |
| `docs/*.png` | Images | — | Four figures generated from the model |
| `LICENSE`, `SBOM.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `.gitignore` | Project files | — | Licence, this file, governance |

## Runtime platform requirements

These are prerequisites an adopter already has or provides. They are **not**
bundled, vendored or installed by this repository, so they are not dependencies
in the SBOM sense.

| Requirement | Why | Supplied by |
|---|---|---|
| Python 3 standard library | To run `reference/verify.py` | The contributor's own environment. No version pin is needed: the code uses no version-specific feature |
| AWS CLI or console | To deploy the templates and the dashboard | The adopter |
| Amazon CloudWatch | Evaluates the Metric Math and the alarms | The adopter's AWS account |
| AWS Elemental MediaLive | Publishes the metrics being scored | The adopter's AWS account |
| Amazon SNS | Receives alarm notifications | The adopter supplies an existing topic ARN |
| AWS Ops Agent | Hosts the skill | The adopter's Agent Space |

## Vulnerability posture

With no third-party dependency there is no dependency-derived CVE exposure, and
no dependency audit to run. The corresponding controls in the security review
(`dsr-2026-11-30-medialive-mos-filled-0dc673c.xlsx`, control SC8 and the Code
Scanning Tools sheet) record `pip-audit`, `npm audit` and container scanning as
not run, with that as the stated reason.

What *was* scanned, and is re-runnable by any reader:

- `cfn-lint` 1.61.0 on both templates — 0 findings
- Structural validation of all four alarms against the CloudWatch metric-math
  alarm limits — all within 10 metrics / 10 expressions / 20 structures
- `python3 reference/verify.py` — 75 assertions, exit 0
- Credential, account-identifier and runtime-pattern scans — no finding

## Format note

This file is a human-readable SBOM. If a machine-readable SPDX or CycloneDX
document is required for a downstream process, it would declare a single
component with zero dependency relationships; the content is this file.
