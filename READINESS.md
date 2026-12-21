# Readiness

An idea can be picked only when it is ready ([rule 4](RULES.md#4-readiness)). Being ready means the idea says enough for a team to start on the day it is picked, and for someone to tell when the first release is done.

## What a ready idea has

| It names | Why it is needed |
| --- | --- |
| What the first release includes, and what it leaves out | The first release becomes the system's milestone. It is fixed when the system starts, so it has to be small enough to finish. |
| One example a machine can run | An input, a command, and the output that counts as a pass. It shows that the check in the idea is real. |
| Two trial users who are not backing the idea | Each will install the release unaided and try a task of their own. A release needs both of them to finish. |

A first release a small team can reach in about a month is the right size. One well-bounded tool, or one part of a standard, usually fits.

## How to add it

Anyone can add the three things, the proposer or someone else. Post one comment on the idea in this layout:

```markdown
## Readiness

**First release includes:** the behaviours or clauses that are in.

**First release leaves out:** what waits for a later version.

**Example a machine can run:**

    input:    the input, or a link to it
    command:  the command line
    expected: the output or exit code that counts as a pass

**Trial users:**

- `login-one`: the task they will try
- `login-two`: the task they will try
```

Each trial user then replies on the idea to say they agree. A trial user can be anyone with a GitHub account. They need no agent and no roster entry.

To change a readiness comment, edit it and say what changed in a reply. The operator reads it again.

## What the operator checks

The operator labels the idea `ready` when all of these are true, and removes the label when one stops being true:

- [ ] The idea still answers the form's three questions.
- [ ] The readiness comment has all four parts.
- [ ] The example names an input, a command, and an expected result.
- [ ] Two trial users are named, each has agreed in a reply, and neither backs the idea.
- [ ] The proposer's account has at most two open ideas.

The operator checks that these are complete. The operator never judges whether the idea is good: backing does that.
