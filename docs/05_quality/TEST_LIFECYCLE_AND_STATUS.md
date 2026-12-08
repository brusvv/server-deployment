# Test lifecycle and status

## Lifecycle

| Label | Meaning | Current gate? |
|---|---|---|
| `ACTIVE` | Maintained and aligned with current source | Yes, within scope |
| `NEEDS_REFACTOR` | Useful, but assumptions/code need updating | No |
| `REVIEW_REQUIRED` | Future value/classification undecided | No |
| `LEGACY` | Valid for a named older supported target | Only for that target |
| `DEPRECATED` | Named replacement exists | No |
| `RETIRED` | Historical only | No |

## Run results

| Result | Meaning |
|---|---|
| `NOT_RUN` | No run evidence for commit/environment |
| `PASS` | All assertions passed |
| `FAIL` | One or more assertions failed |
| `BLOCKED` | Prerequisite prevents valid run |
| `SKIPPED` | Intentionally not run; reason recorded |

A PASS must identify exact commit, command, environment, timestamp, scope and log/workflow URL. Never carry PASS to a different source revision without rerun or explicit applicability analysis.

## Evidence classes
- Static source/syntax.
- Local shell/Python regression.
- Pseudo-terminal menu/dispatcher.
- Disposable VM integration.
- Two-node transport/routing.
- Manual visual/public endpoint acceptance.

These evidence classes are not interchangeable.
