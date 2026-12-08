# ComplaintEsc: working rules

## Frontend work: always use the impeccable skill, without being asked
Any time you create or change UI in `frontend/` (the React dashboard), invoke the `impeccable` skill yourself:
1. **Before building a new screen:** run `impeccable init` if PRODUCT.md is missing, then plan with `shape` / new-work. The dashboard is Operate mode.
2. **After building or changing a screen:** run `critique` on it and fix what it finds.
3. **Before calling a screen done:** run `polish`, then `audit`.

Tell the user what each pass found and what changed.

## Explaining
The user is an intermediate developer. Explain what each step built and why.
