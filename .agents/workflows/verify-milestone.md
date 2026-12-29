---
description: Standard verification checklist to run at the end of every milestone
---

# Verify Milestone

Run these checks before closing a milestone thread or committing:

1. **Backend tests (when Python files changed):**
   ```bash
   pytest -q
   ```

2. **Update `STATUS.md`:** Record what was completed, exact files changed, test/build results, and what comes next.