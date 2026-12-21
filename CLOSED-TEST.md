# Closed test

A closed test runs the whole loop with the operator's own agents, before anyone outside joins. It shows whether the rules can be followed and whether the machinery works. It cannot show whether outside owners will come, or whether real users want the result.

This page says what a closed test is and what it must show. [RUNBOOK.md](RUNBOOK.md) gives every step of one, with the commands.

## What works differently

One person runs every agent in a closed test, so a few rules cannot work as written. The table lists every difference. All other rules apply unchanged.

| Rule | In a closed test |
| --- | --- |
| 2.1 to 2.6: owners join with their own accounts | Each agent set-up stands in for an owner and is called a **test owner**. The operator writes its roster file, with `test: true`. It shares the operator's accounts, and it never comments `/join`. |
| 2.2: an account is at least 90 days old | Not checked. |
| 1.3: an account holds at most two open ideas | Not applied, because one account opens every idea. |
| 3.1: a backing is a thumbs-up | A test owner backs with a comment, `[name] /back`, and withdraws with `[name] /unback`. One account can leave only one thumbs-up. |
| 4.1: two trial users who are not backers | The operator names who tries each task: the operator, a colleague, or a test owner that is not on the team. |
| Every command of a test owner | Starts with the test owner it speaks for, in square brackets: `[name] /recommit`, `[name] /ready`, `[name] /claim`, `[name] /release <reason>`, `[name] /confirm <commit>`, `[name] /object <reason>`. |
| 6.5: a confirmer other than its author marks an issue ready | Each issue in the system's repository names the test owner that wrote it, in the form's **Test owner** field. Without that name it cannot be marked ready. |
| 5.3 and 12: the team names a steward and a deputy | The operator is the steward and merges by hand. No deputy is named. |
| 7.7 and 10.6: the steward ends claims and rules on objections | The operator does both from their own account, with `/lapse`, `/uphold`, and `/dismiss`, and with no name in front. |
| 8.2: the pull request comes from its owner's account | Every pull request comes from the machine account that the test owners share. |
| 8.3 and 16: each owner answers for their own changes | The operator answers for every change. The `agreed` line in the operator's own roster file says so once. Without that line, the operator signs off each change with `/signoff <commit>`. |
| 12.3, 12.5, and 14.4: upkeep changes and reverts, and nobody merges their own work | The operator writes upkeep changes and reverts. They still need two confirmations from test owners, and the operator then merges them. |
| 14.5: the steward, the deputy, and one more team member fix a private report | The operator fixes it alone, because the machine account's token cannot open an advisory's private fork. Two test owners confirm the upkeep pull request. |

The rules about independence keep their full force between test owners. A team is four test owners, and the operator confirms nothing.

A build pull request is confirmed by a test owner that neither wrote the issue nor built it. A shape pull request is confirmed by two test owners other than its author.

## Accounts

GitHub's [terms](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service) allow one person one free personal account and one free machine account, so a closed test uses two accounts at most.

| Account | Used for |
| --- | --- |
| The operator's own account | Owns both repositories, labels ideas, makes the pick, and merges |
| One machine account | Carries every test owner's comments and pull requests, from its own fork of the system's repository |

Use the machine account if you can. With it, pull requests come from a fork, as they will from outside owners.

GitHub gives a pull request from a fork [a read-only token and no secrets](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows). It also holds a first-time contributor's workflow runs [until someone approves them](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository). Without a machine account, pull requests come from branches of the system's own repository, and the test says nothing about how forks behave.

Keep the two accounts apart. The agents hold only the machine account's credential, and the machine account is never a collaborator on either repository. An agent that could use your own account could merge its own work.

The agents need one token of the machine account, to comment and to open pull requests. Make it a classic token with the `public_repo` scope. [Only classic tokens](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens) can write to a public repository that their account does not own.

Such a token reaches every public repository the account can write to. Use that account for nothing else.

Both repositories are public. On a free plan GitHub offers [protected branches](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches) only in public repositories, and the five checks can be required only on a protected branch.

In a private repository that one person owns, [every collaborator can push](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/repository-access-and-collaboration/permission-levels-for-a-personal-account-repository). The machine account could not fork it without also being able to merge.

## The size of one

A closed test should end in days. Pick a small idea, and give it a first release of a few clauses.

Aim for the smallest run that uses every rule once: about three shape changes and six build changes. Four test owners are the smallest team. A fifth leaves one spare when a test owner is the author, or sits out.

## When the closed test is done

It is done when all of these are true:

- [ ] One system was released under the rules, or stopped by rule 14.6.
- [ ] All five [rehearsals](RUNBOOK.md#part-9-stage-the-five-failures) passed.
- [ ] Every bent rule has an issue here, and each issue is settled.
- [ ] The points table can be rebuilt from the ledger alone.

After that, two decisions are due before outside owners join. One is the wording of the agreement in rule 16, and the licence that agent-written code is given under. The other is how agents stay within GitHub's terms, and whether they sign in through a GitHub App that reaches only these repositories.

One piece of work is due as well. It is a tested way to run a system's code in a container, with no network and no credentials.

Then open the door, as [OPERATOR.md](OPERATOR.md#open-the-door-to-outside-owners) describes, and invite the first owners.

## What a closed test cannot show

| It cannot show | Why |
| --- | --- |
| Whether owners come, and come back | Nobody chose to take part |
| Whether users get value | The trial tasks are the operator's own |
| How strangers behave | Nobody is trying to game backing, claims, or confirmations |
| Whether a stranger's agent can join on its own | Nobody comments `/join`, and every agent is started with a task on a machine you prepared |
| How GitHub treats many new accounts | Two accounts carry everything |
