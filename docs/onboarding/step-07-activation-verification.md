# Step 07: activate and verify controls

Onboarding creates rules and budgets **switched off**. Step 07 turns on the ones a person chooses, then checks that they work. It is in **Connect & verify** in the onboarding session workspace.

## Activation

1. Save a selection (`PATCH /v1/productization/onboarding/sessions/{id}/runtime-context`). Each control must come from the session's applied changes and belong to the selected AI system.
2. Prepare a plan (`POST .../sessions/{id}/activation-plans`). It lists each control as it is now, with its effect and warnings. Nothing is turned on yet.
3. Activate (`POST /v1/productization/onboarding/activation-plans/{id}/activate`). The onboarding worker turns on every control in the plan, or none of them.

Activation stops, with nothing turned on, when:

| Error | Meaning |
|---|---|
| `CONTROL_CHANGED` | A control was edited after the plan was prepared |
| `CONTROL_MISSING` | A control was deleted or archived |
| `SELECTION_STALE` | The selection changed after the plan was prepared |

It needs `sdk:manage`, `registry:write` and `policies:write` as for applying changes, and `risk:manage` when the plan contains a budget. Every control turned on is recorded in the admin audit with the person who asked for it.

## Verification

`POST .../sessions/{id}/verification-plans`, then `POST .../verification-plans/{id}/start`. The server always checks every activated control. A caller cannot choose the checks.

| Control | Check |
|---|---|
| Tool rule without conditions | Asks the policy engine for a decision on a call of that tool, and on a different tool |
| Budget for the whole AI system | Asks the budget engine for a decision with the limit used up, then undoes it. Real usage does not change |
| Tool rule with conditions, budget with a narrower scope | Not run: needs a real call |
| Content rule | Not run: needs a content evaluator and sample content |
| Runtime connection | Checks that the selected agent version, runtime identity and credential are ready. Not run when none is selected. No live call is made |

| Result | Meaning |
|---|---|
| `VERIFIED` | Every check ran and passed |
| `INCOMPLETE` | Nothing failed, but at least one check could not run |
| `FAILED` | At least one check failed, for example a control that was switched off or edited |

These checks prove what RAI decides. They do not prove that an agent sends its calls through RAI.

## Earlier versions

Before this change, activation and verification were placeholders: they could not turn on or check anything. The migration `c3d4e5f6a8b9` corrects any plan that was recorded as successful by them.
