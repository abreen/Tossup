# Merging

Merging a task in Review fast-forwards the main checkout to the commit that was
reviewed. Nothing is pushed.

It is refused when:

- The branch has moved since the review, or the worktree is on another branch
- The integration branch has moved on, so a fast-forward is impossible
- The worktree is not [clean](worktrees.md#clean)
- The main checkout has uncommitted changes. Untracked files, and changes Git was
  told to ignore, are fine there unless the merge would overwrite one
- Either checkout has a reservation, or an app has it open. The reason names
  the app and file
- A changed file is missing its [claim](file-claims.md)

A refused task stays in Review with the reason in its
[history](task-history.md). Diverged work is sent back to the agent.

Work that is already in the integration branch counts as merged. The task becomes
Done and nothing moves.

Both checkouts are closed to new reservations during a merge. If Tossup stops
partway, [recover](recovery.md) the merge and check the branch.
