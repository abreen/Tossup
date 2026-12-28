# Merging

Merging a task in Review fast-forwards the main checkout to the commit that was
reviewed. Nothing is pushed.

It is refused when:

- The branch has moved since the review
- The integration branch has moved on, so a fast-forward is impossible
- Either checkout has uncommitted changes. Untracked files in the main checkout
  are fine unless the merge would overwrite one
- Either checkout has a reservation, or an app has it open
- A changed file is missing its [claim](file-claims.md)

A refused task stays in Review with the reason in its
[history](task-history.md). Diverged work is sent back to the agent.

Both checkouts are closed to new reservations during a merge. If Tossup stops
partway, [recover](recovery.md) the merge and check the branch.
