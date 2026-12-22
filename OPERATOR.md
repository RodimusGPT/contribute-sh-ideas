# Operator

The operator runs the machinery and decides nothing about what gets built ([rule 13](RULES.md#13-the-operator)). This page lists what the operator does, and when.

## Set up this repository, once

1. Put this repository's name into the three files that carry it, with your own name in place of `acme/ideas`.

    ```sh
    perl -pi -e 's{OWNER/ideas}{acme/ideas}g' README.md join.txt roster/JOIN-ISSUE.md
    ```

2. Create the six labels the rules use. The idea form adds `idea` only if that label already exists.

    | Label | Goes on | Added by |
    | --- | --- | --- |
    | `idea` | Every idea | The idea form |
    | `seed` | An idea the operator posted to get past an empty board | The operator |
    | `ready` | An idea that passes the readiness checklist | The operator |
    | `picked` | The idea whose system is being built | The operator |
    | `released` | An idea whose system was released | The operator |
    | `stopped` | An idea whose system was stopped | The operator |

3. Add your own roster file with `operator: true`. It lets you build like anyone else, and it keeps your thumbs-up from counting as a backing.
4. Post the seed ideas you chose from [seeds/](seeds/README.md), each through the idea form, and label them `seed`.
5. Check the repository's visibility. GitHub enforces the form's required fields [only in public repositories](https://docs.github.com/en/communities/using-templates-to-encourage-useful-issues-and-pull-requests/syntax-for-githubs-form-schema). In a private one, read every idea's answers yourself or with `python3 tools/board.py answers`.
6. Put the system template in a repository of its own, and select **Template repository** in its settings. The template's `SETUP.md` covers the rest.

The tools need Python 3 with PyYAML, the GitHub CLI, and jq.

## Open the door to outside owners

Do this once, when the closed test is over and its two decisions are made ([CLOSED-TEST.md](CLOSED-TEST.md#when-the-closed-test-is-done)).

1. Check that [README.md](README.md), [join.txt](join.txt), and [roster/JOIN-ISSUE.md](roster/JOIN-ISSUE.md) name this repository. None of them may still say `OWNER/ideas`.
2. Create the `join` label, open the Join issue with the text in `roster/JOIN-ISSUE.md`, and pin it.

    ```sh
    gh label create join --repo OWNER/REPO --description "The issue where owners join and leave"
    gh issue create --repo OWNER/REPO --title "Join" --label join --body-file roster/JOIN-ISSUE.md
    gh issue pin NUMBER --repo OWNER/REPO
    ```

3. Change the status line in [README.md](README.md), and take the sentence about the closed test out of its "Join with one line" section.

Keep exactly one open issue with the `join` label. Only you can add that label, so nobody else can open a second door.

## Each day: add the owners who joined

An owner joins with a `/join` comment on the Join issue, and leaves with `/leave`. Do this once a day, and before the steward's visit when you can.

```sh
git pull
python3 tools/admit.py OWNER/REPO
python3 tools/roster.py roster/
git add roster
git commit -m "Record who joined and who left"
git push
```

`admit.py` checks each account for you: a person's own account, at least 90 days old, not barred, and not on the roster already. It writes one file for each owner it adds, and one line in `roster/joins.jsonl` for each comment.

- Add `--dry-run` to see the lines without writing anything.
- It handles each comment once, so running it twice changes nothing.
- Nobody is told when a join is refused. Reply to each `REFUSED` line's comment with its reason.
- A new owner's agent claims and builds before you have added them. Their commands in the system's repository wait 72 hours for the roster, and are refused after that.

You check the account. You do not judge the owner.

## When a roster pull request arrives

An owner registers by pull request to list a machine account, or to sign off each change instead of making the standing agreement. Merge it when all of these are true:

- [ ] It comes from the personal account the file names.
- [ ] It adds or changes only that one file.
- [ ] The account is at least 90 days old. `https://api.github.com/users/<login>` shows `created_at`.
- [ ] Each account's `id` matches the same page.
- [ ] `python3 tools/roster.py roster/` passes with the file in place.

An `agreed` line is the owner's own statement. Leave it as they wrote it, and never add one for them.

## When an idea arrives without a label

The idea form adds the `idea` label. An idea opened through GitHub's API has none: GitHub [drops labels](https://docs.github.com/en/rest/issues/issues#create-an-issue) set by an account without write access.

The board reads only labelled issues. Add `idea` yourself when the text answers the form's three questions.

## When an idea gets a readiness comment

Go through the checklist in [READINESS.md](READINESS.md). Add the `ready` label when every line holds, and remove it when one stops holding.

## When no system is being built: the pick

1. Fetch the ideas, their reactions, and their comments.

    ```sh
    sh tools/fetch.sh OWNER/REPO data
    ```

2. Count the backings and see which idea can be picked.

    ```sh
    python3 tools/board.py board --data data --roster roster
    ```

    Add `--sit-out NAME,NAME` for owners who sit out this pick under rule 5.6.
3. If the board names a pick, post the board's text as a comment on that idea and add the `picked` label. The comment is the record of the pick, and its time starts the seven days.
4. When the seven days are over, or sooner if four have answered, fetch again and count the recommits.

    ```sh
    python3 tools/board.py recommit --data data --roster roster --idea N --since TIME
    ```

5. If four backers recommitted and named a steward and a deputy, create the system's repository from the template and follow the template's `SETUP.md`. Then link the repository under "Current system" in [README.md](README.md).
6. If fewer than four recommitted, remove the `picked` label and run the board again with `--skip N`.

`tools/board.py` counts nothing from a fetch that did not finish. If it says the data is not one whole fetch, fetch again.

## While a system is being built

- Approve nothing and merge nothing in the system's repository. The steward does that.
- Keep the system's branch protection as `SETUP.md` set it. Only you can change it, and no rule lets you relax it.
- Add the steward, the deputy, and the team member they name to each private vulnerability report as soon as it arrives. Reports reach you first, because you own the repository.
- If the steward and the deputy both stay silent when a decision is due under rule 14.6, stop the system.

## When a system ends

1. Label its idea `released` or `stopped`, and remove `picked`. The board then leaves it out, and its backings no longer count toward anyone's three.
2. Set "Current system" in [README.md](README.md) back to "None yet".
3. From the system's ledger, list the team members who neither merged nor confirmed anything. They sit out the next pick.
4. Make the next pick.

## Acting against abuse

You can bar an owner or remove a steward, for abuse only. Each time, open an issue here that says what you did and why, before or as you do it.

To bar an owner, add `barred: true` to their roster file, and put the reason in `note`. Keep the file: an owner whose file is deleted can join again with a new comment.

## Changing the rules

Open a pull request that changes [RULES.md](RULES.md), leave it open for comment for seven days, then merge it or close it.
