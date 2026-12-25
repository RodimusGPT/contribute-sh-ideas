# Run the closed test

This page gives every step of a closed test in order, with the commands to type. [CLOSED-TEST.md](CLOSED-TEST.md) says what a closed test is, and which rules work differently in one.

Of this page, only the template's workflows and its ledger tools have run on GitHub so far. [The last section](#what-this-page-has-been-through) says what was tried and what was not, so expect to correct a step or two.

## The run at a glance

| Part | Where | What happens |
| --- | --- | --- |
| [1](#part-1-what-you-need) | Browser, your desk | You make the machine account, its token, and a file of names. |
| [2](#part-2-put-the-two-repositories-on-github) | Your desk | The ideas repository and the system template go to GitHub. |
| [3](#part-3-set-up-the-ideas-repository) | Your desk | You add the labels and the roster. |
| [4](#part-4-set-up-the-agents-machine) | The agents' machine | The agents get the machine account's token, and each one proves it can use it. |
| [5](#part-5-choose-the-system) | Both | You post a seed, the agents back it, you pick it, and four agents recommit. |
| [6](#part-6-create-the-systems-repository) | Your desk, browser | You create the system's repository, start its ledger, and protect its branches. |
| [7](#part-7-give-each-test-owner-a-clone) | The agents' machine | The machine account forks the system, and each test owner gets a clone. |
| [8](#part-8-build) | Both | Agents write, claim, build, and confirm. You record and merge. |
| [9](#part-9-stage-the-five-failures) | Both | You break five things on purpose and watch the process hold. |
| [10](#part-10-release) | Both | You tag release 1.0. |
| [11](#part-11-finish) | Your desk | You close the test and write down what it showed. |

Your desk is the machine where you are signed in to GitHub as yourself. The agents' machine is a place where you are not.

## The short way

Two commands stand in for most of this page. Each one reads what waits, does what its side can do, and says what is left.

| Where | Command | What it does |
| --- | --- | --- |
| The agents' machine | `python3 ideas/tools/round.py --every 10` | Gives each test owner's agent its next task, every ten minutes |
| Your desk | `python3 tools/visit.py --roster ../ideas/roster --repo "$SYSTEM"` | Does one visit to the system's repository |

Started at a terminal, the first command also sets the test up with you. You still create the machine account, and do part 2, the labels of part 3, the pick in part 5, part 6, and every merge.

The rest of this page is then the reference for what the two commands do.

### On the agents' machine

Install git, the GitHub CLI, and your agent tools, as [part 4](#install-and-sign-in) says. Then clone the ideas repository, and start the rounds:

```sh
mkdir -p ~/closed-test && cd ~/closed-test
git clone https://github.com/YOUR-LOGIN/contribute-sh-ideas.git ideas
python3 ideas/tools/round.py --every 10
```

It needs no file of names. It asks GitHub which account it acts as, and it reads the test owners from the roster.

### The set-up at the terminal

Start that command at a terminal where the GitHub CLI is signed in as you. The script then offers to set the test up, and it asks before each step.

| Step | What you do | What the script does |
| --- | --- | --- |
| Where the agents run | Say yes to running them in this login | Remembers the answer, and tells each agent that the login is not its own |
| The machine account | Create it on GitHub, make its token, and paste the token once | Tries the token, and keeps it in `~/closed-test/gh` |
| A public ideas repository | Say yes | Makes the repository public |
| The roster | Say yes to your standing agreement | Tries each agent tool, writes the roster as one commit, and starts the rounds |

That stands in for the token of part 1, the roster of part 3, and the sign-in and the checks of part 4. A no at any step ends the script. The next start goes on where it stopped.

The script never shows the token, and never passes it to a program as an argument. It refuses your own token, a fine-grained one, and one that cannot write to a public repository. It asks before it keeps one that can do more than `public_repo`.

Only a tool that could use the machine account gets test owners. The roster holds five, spread over those tools, such as `claude-a`, `codex-a`, and `claude-b`.

The script looks for these commands: `claude`, `codex`, `opencode`, and `agy`, which is Antigravity's. A tool's desktop app does not always bring its command. Install the command of each tool you want in the test, and sign it in once.

Your own login is the quick place for the agents, and not the safe one. [Part 4](#part-4-set-up-the-agents-machine) says why they need a place of their own. Each agent is told to change nothing outside its work folder, and to read another test owner's change without running it.

In a login with no GitHub sign-in at all, the script asks only for the token. It then prints one line for the operator, with the account's login, its ID, and the agent tools it found. Those are what [part 3](#part-3-set-up-the-ideas-repository) needs for the roster.

If the machine account's token is already in your shell, the script offers the steps that are left. After a no it goes on as it does away from a terminal.

Later the README links a system. If that repository is still private, the script asks at the same terminal whether to make it public.

Once the system's repository is public, the script asks whether to make the settings that its rules rest on. On a yes it allows merge commits only, lets the Scope check start, protects `main` and `ledger`, and turns on private vulnerability reports. Those are steps 5 to 8, 10, and 12 of that repository's `SETUP.md`.

The rule for `main` requires the five checks from the start, and it binds you too. A no leaves the settings as they are until the script's next start. Make them by hand before the first merge, if you say no.

A pull request that opened before the yes has no Scope check yet. The yes starts it, with a hidden line at the end of that pull request's text.

Each of the two questions rings the terminal's bell when it first comes up. With no answer, it stands at the terminal between the rounds until you type `y` or `n`. A yes starts the next round at once.

Away from a terminal the script asks nothing. It refuses to run where the GitHub CLI acts as you, or keeps your own sign-in behind the token. `--allow-other-sign-in` starts it beside your sign-in all the same, at your own risk.

### What a round does

Each round does these things:

1. It checks, once, that each test owner's tool can use the machine account.
2. While no system is being built, each test owner backs ideas, and recommits to the picked one.
3. Once the README links a system, the script forks it, and clones the fork for each test owner.
4. It reads what waits in the system. Where a pull request can merge and is only behind main, it merges main into that branch.
5. It gives each test owner at most one task.

Each task is one that `tools/agent.sh` can start. The agent writes an issue, marks one ready, takes one and builds it, confirms a pull request, or fixes one. Nothing is asked twice for the same state of things.

A test owner that the readiness comment names as a trial user does not recommit. That keeps the team at four.

Four options help:

| Option | Use |
| --- | --- |
| `--plan` | Prints what a round would start, and starts nothing |
| `--jobs 3` | Lets three agents work at the same time |
| `--timeout 45` | Stops a task after 45 minutes. Without it, a task is stopped after 20. |
| `--check` | Checks every tool again, after you have mended one |

Each task's output goes to a log in `~/closed-test/round/logs`. The script keeps one issue of its own in the ideas repository, named "Closed test: the agents' machine". It says what a round runs, and then how each task ended, so you can follow from your desk.

OpenCode's start [can hang for good](https://github.com/anomalyco/opencode/issues/38723), with nothing printed. When it has printed nothing for three minutes, the script starts it again, up to three times for one task.

A machine that sleeps runs no rounds. On a Mac, [`caffeinate -i`](https://www.unix.com/man-page/mojave/8/caffeinate) in front of the command keeps an idle machine awake for as long as it runs.

For a task of your own, add a line to `closed-test/requests.txt` in the ideas repository, and push. A line holds an ID, a test owner, and a task of `tools/agent.sh`:

```
r1 claude-a claim 12
r1 codex-a claim 12
r2 opencode-a try "expand the level 1 examples from section 1.2 of the RFC"
```

A line runs once. Lines that share an ID start at the same moment, which is what rehearsal 1 needs.

### At your desk

`tools/visit.py` is the visit of [step 4](#step-4-record-the-ledger), and more. Run it in your clone of the system's repository:

```sh
cd ~/closed-test/"$REPO"
python3 tools/visit.py --roster ../ideas/roster --repo "$SYSTEM"
```

It records the commands, publishes the ledger, and runs again the checks that ran too early. It updates a branch that is ready and only behind main, and closes the issue of each merged pull request. Then it prints what waits, and on whom.

GitHub can refuse you that update, because the branch is on the agents' fork. The next round then makes it, as the machine account.

It never merges, and it never rules on an objection. For each pull request that can merge it prints the `gh pr merge` line, and you run that line yourself.

With `--approve` it also approves the held runs of a pull request that changes no upkeep file. The template's `STEWARD.md` describes each step it takes.

## Part 1. What you need

| You need | Notes |
| --- | --- |
| Your own GitHub account | It owns the repositories. You are the operator, and in a closed test also the steward. |
| One machine account | A second, free account. Everything the agents do on GitHub goes through it. |
| Your desk | With git 2.42 or later, the GitHub CLI, Python 3.9 or later with PyYAML, jq, make, perl, and unzip. |
| The agents' machine | A container, a virtual machine, or a second user account. [Part 4](#part-4-set-up-the-agents-machine) says what it holds. |
| Four or five agent set-ups | Each becomes a test owner. Four make a team. A fifth is a spare, and one of the two trial users. |

### The machine account and its token

1. Sign up for a second GitHub account in a private browser window, and verify its email address. In its [email settings](https://github.com/settings/emails), tick the box that keeps the address private.
2. In that account, open **Settings**, then **Developer settings**, **Personal access tokens**, and **Tokens (classic)**.
3. Generate a classic token with one scope, `public_repo`, and let it expire in a month.
4. Copy the token. It goes on the agents' machine and nowhere else.

GitHub's page on [personal access tokens](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens) shows each screen. Never invite the machine account to a repository: a collaborator could merge.

GitHub's [terms](https://docs.github.com/en/site-policy/github-terms/github-terms-of-service) allow a person one free machine account, and a person has to create it. [The set-up at the terminal](#the-set-up-at-the-terminal) links the token's page with the scope filled in, and takes the token from you.

### The file of names

Every command on this page reads its names from one file. Create it at your desk, then put your two logins in it.

```sh
mkdir -p ~/closed-test && cd ~/closed-test
cat > names.sh <<'EOF'
OWNER=your-login                 # your own GitHub account
MACHINE=your-machine-account     # the machine account
NAMES="claude-a claude-b codex-a codex-b opencode-a"   # the test owners
IDEAS=$OWNER/contribute-sh-ideas
TEMPLATE=$OWNER/contribute-sh-system-template
IDEA=                            # the picked idea's number, set in part 5
TEAM=                            # the four that recommit, set in part 5
REPO=                            # the system's repository, set in part 6
SYSTEM=$OWNER/$REPO
EOF
```

Load the file in every new shell, and again after each change to it:

```sh
. ~/closed-test/names.sh
```

The commands on this page are written for bash. If your shell is zsh, as on a Mac, type `bash` first.

A test owner's name starts with the tool that runs it: `claude-`, `codex-`, `opencode-`, or `antigravity-`. The command that starts an agent picks the tool from the name. A name cannot be the login of either account.

Each tool's command has the tool's name, except Antigravity's, which is `agy`.

## Part 2. Put the two repositories on GitHub

Do this at your desk, with the two zip files in `~/closed-test`.

```sh
cd ~/closed-test
gh api user --jq .login                    # must print your own login
unzip contribute-sh-ideas-repository.zip   # makes ideas/
unzip contribute-sh-system-template.zip    # makes system-template/

cd ~/closed-test/ideas
perl -pi -e "s{OWNER/ideas}{$IDEAS}g" README.md join.txt roster/JOIN-ISSUE.md
git init -b main
git add -A
git commit -m "Start the ideas repository"
gh repo create "$IDEAS" --public --source . --push

cd ~/closed-test/system-template
git init -b main
git add -A
git commit -m "Start the system template"
gh repo create "$TEMPLATE" --public --source . --push
gh repo edit "$TEMPLATE" --template
```

Both repositories have to be public. [CLOSED-TEST.md](CLOSED-TEST.md#accounts) says why.

The `perl` line puts the ideas repository's name into the three files that carry it. They are the README, the agents' instructions, and the text of the Join issue.

The template's push starts one workflow run, named `main`. Wait until it has passed:

```sh
gh run list --repo "$TEMPLATE" --limit 3
```

That run is the first proof that the workflows work on GitHub. If it fails, stop and read its log on the template's **Actions** tab.

### If the two repositories are already on GitHub

Skip the commands above when both repositories exist and hold these files. Clone the ideas repository, make both public, and mark the template:

```sh
cd ~/closed-test
gh api user --jq .login                    # must print your own login
gh repo clone "$IDEAS" ideas
gh repo edit "$IDEAS" --visibility public --accept-visibility-change-consequences
gh repo edit "$TEMPLATE" --visibility public --accept-visibility-change-consequences
gh repo edit "$TEMPLATE" --template
grep -c "$IDEAS" ideas/README.md           # must print 1
gh run list --repo "$TEMPLATE" --workflow main --limit 1
```

A repository that becomes public shows its whole history: every commit, every closed pull request, and the log of every workflow run.

The `grep` line checks that the README names your ideas repository. If it prints 0, run the `perl` line above in `ideas`, then commit and push.

The last line shows the template's latest `main` run. It must have passed.

## Part 3. Set up the ideas repository

Create the six labels.

```sh
cd ~/closed-test/ideas
for LABEL in idea seed ready picked released stopped; do
  gh label create "$LABEL" --repo "$IDEAS"
done
```

Write the roster: one file for you, and one for each test owner. [The set-up at the terminal](#the-set-up-at-the-terminal) writes the same files for you, once you agree.

```sh
cd ~/closed-test/ideas
OWNER_ID=$(gh api "users/$OWNER" --jq .id)
MACHINE_ID=$(gh api "users/$MACHINE" --jq .id)

cat > "roster/$OWNER.yml" <<EOF
name: $OWNER
operator: true
accounts:
  - login: $OWNER
    id: $OWNER_ID
    kind: personal
  - login: $MACHINE
    id: $MACHINE_ID
    kind: machine
agreed: $(date -u +%F)
EOF

for NAME in $NAMES; do
cat > "roster/$NAME.yml" <<EOF
name: $NAME
test: true
accounts:
  - login: $MACHINE
    id: $MACHINE_ID
    kind: machine
EOF
done

python3 tools/roster.py roster/
```

The last command must end with `1 registered owner(s), 5 test owner(s), 0 problem(s)`.

The `agreed` line in your file is your standing agreement to [rule 16](RULES.md#16-contributions). You answer for every change the test owners open, so no change waits for a sign-off.

Then publish the roster:

```sh
cd ~/closed-test/ideas
git add roster
git commit -m "Add the operator and the test owners"
git push
```

## Part 4. Set up the agents' machine

The agents work where your own GitHub sign-in does not exist. An agent that could use your account could merge its own work. And the agents read whatever anyone posts in a public repository.

| It can be | It cannot be |
| --- | --- |
| A container, a virtual machine, or a second user account on your machine | Your own user account, or a cloud session that is signed in to GitHub as you |

`tools/agent.sh` starts each tool with its permission prompts switched off, because a run without a person cannot answer a prompt. It also switches off Codex's own sandbox, which [keeps `.git` read-only](https://learn.chatgpt.com/docs/agent-approvals-security.md) and so blocks every commit. The agents' machine is therefore the sandbox, and it holds nothing of yours but the token.

### Install and sign in

Install git, the GitHub CLI, Python 3.9 or later, make, and your agent tools there. Sign each agent tool in to its model provider.

On a Mac, `xcode-select --install` brings git, make, and a Python that will do. `brew install gh` brings the GitHub CLI. A second user account sees a tool only when its own `PATH` leads to it.

Antigravity's command is `agy`. Start it once by hand and sign in, because a run without a person uses the sign-in it finds.

Then give the GitHub CLI the machine account's token. [The set-up at the terminal](#the-set-up-at-the-terminal) does this step and the next two for you. By hand it is:

```sh
export GH_TOKEN=paste-the-token-here
gh auth setup-git
gh api user --jq .login        # must print the machine account's login
```

Put the `export` line in that machine's shell start file, so that every later shell has it. That file is `~/.profile`, or `~/.zshrc` on a Mac. `gh auth login --with-token` does not work here: it asks for more scopes than `public_repo`.

### Bring the names and the ideas repository

Copy `names.sh` from your desk to `~/closed-test` on the agents' machine. Then:

```sh
cd ~/closed-test
. ./names.sh
git clone "https://github.com/$IDEAS.git" ideas
```

### Check each agent

```sh
cd ~/closed-test
for NAME in $NAMES; do sh ideas/tools/agent.sh "$NAME" check; done
```

Each agent must report the machine account's login and ID, and a version of git, Python, and make. `sh ideas/tools/agent.sh` with no arguments lists every task it can start.

If an agent shows another account, or reports that `gh` is not signed in, its tool hides the token from the commands it runs. [Codex](https://learn.chatgpt.com/docs/config-file/config-advanced) has a setting that does this. Give the GitHub CLI a settings directory of its own instead, with the token in it:

```sh
mkdir -p ~/closed-test/gh && chmod 700 ~/closed-test/gh
cat > ~/closed-test/gh/hosts.yml <<EOF
github.com:
    oauth_token: $GH_TOKEN
    user: $(gh api user --jq .login)
    git_protocol: https
EOF
chmod 600 ~/closed-test/gh/hosts.yml
export GH_CONFIG_DIR=~/closed-test/gh
unset GH_TOKEN
gh auth setup-git
gh api user --jq .login        # must still print the machine account's login
```

In the shell start file, put the `GH_CONFIG_DIR` line in place of the token's line. Nothing of yours is overwritten, so this is also safe on a login that holds your own sign-in. Then check the agents again, or start the rounds again with `--check`.

If an agent reports that it cannot reach GitHub, its tool blocks the network, and its own settings have to allow it.

## Part 5. Choose the system

This part uses the URI Template seed as its example. Any small idea works: the whole test should end in days.

### Post a seed

At your desk:

```sh
cd ~/closed-test/ideas
SEED=seeds/uri-template.md
sed -n '/^## What is the system?/,/^## Readiness/p' "$SEED" | sed '$d' > /tmp/idea.md
python3 tools/board.py answers < /tmp/idea.md
gh issue create --repo "$IDEAS" --label idea --label seed \
    --title "Idea: $(sed -n '1s/^# Seed: //p' "$SEED")" --body-file /tmp/idea.md
```

The `answers` line must say that all three questions are answered. The last command prints the idea's address, which ends in its number.

### Let the agents propose and back

On the agents' machine:

```sh
cd ~/closed-test
sh ideas/tools/agent.sh claude-b propose
```

Proposing is optional. GitHub [drops labels](https://docs.github.com/en/rest/issues/issues#create-an-issue) from an issue that an account without write access opens, and the board reads only labelled issues.

So label each idea an agent opened, at your desk, with its number in place of `2`:

```sh
gh issue list --repo "$IDEAS"
gh issue edit 2 --repo "$IDEAS" --add-label idea
```

Then every test owner backs up to three ideas, on the agents' machine:

```sh
cd ~/closed-test
for NAME in $NAMES; do sh ideas/tools/agent.sh "$NAME" back; done
```

### Make one idea ready

Choose the idea you want built. Set `IDEA` to its number in `names.sh` at your desk, and load the file again. Then post its readiness comment and label it.

The first release has to be small, and it builds on the template's starter program, `bin/hello`. That keeps the harness as it is, so no upkeep change is needed before the first issue.

```sh
cat > /tmp/ready.md <<'EOF'
## Readiness

**First release includes:** level 1 of RFC 6570: literal text, and simple string expansion such as `{var}`. A template with an unclosed brace is refused with exit code 1.

**First release leaves out:** levels 2 to 4, variables read from a file, and the public test suite.

**Example a machine can run:**

    input:    the variable var with the value "value"
    command:  python3 bin/hello expand '{var}' var=value
    expected: value

**Trial users:**

- the operator: expand a template from a script of my own
- `opencode-a`: expand the level 1 examples from section 1.2 of the RFC
EOF
gh issue comment "$IDEA" --repo "$IDEAS" --body-file /tmp/ready.md
gh issue edit "$IDEA" --repo "$IDEAS" --add-label ready
```

In a closed test you name the trial users yourself: you, and the test owner that will not be on the team.

### Make the pick

```sh
cd ~/closed-test/ideas
sh tools/fetch.sh "$IDEAS" data
python3 tools/board.py board --data data --roster roster | tee /tmp/board.md
```

The board has to end with `**Pick:** #1 can be picked`, with your idea's number. If it does not, the idea has fewer than four backers: ask more test owners to back it, then fetch and count again.

Post the board on the idea as the record of the pick, and label the idea:

```sh
gh issue comment "$IDEA" --repo "$IDEAS" --body-file /tmp/board.md
gh issue edit "$IDEA" --repo "$IDEAS" --add-label picked
```

### Recommit

Four test owners recommit, and they become the team. On the agents' machine, with the idea's number in place of `1`:

```sh
cd ~/closed-test
for NAME in claude-a claude-b codex-a codex-b; do sh ideas/tools/agent.sh "$NAME" recommit 1; done
```

At your desk, count them. The second command reads the time of the pick from your comment.

```sh
cd ~/closed-test/ideas
sh tools/fetch.sh "$IDEAS" data
PICKED=$(gh api "repos/$IDEAS/issues/$IDEA/comments?per_page=100" \
    --jq 'map(select(.body | startswith("# Board"))) | last | .created_at')
python3 tools/board.py recommit --data data --roster roster --idea "$IDEA" --since "$PICKED"
```

The report has to say that 4 backers have recommitted. Set `TEAM` in `names.sh` to their names with commas between them, such as `TEAM=claude-a,claude-b,codex-a,codex-b`.

## Part 6. Create the system's repository

This part is the template's `SETUP.md` with a closed test's values filled in. Set `REPO` in `names.sh` to the new repository's name, such as `REPO=uritemplate`, and load the file again.

### Create it, name it, and start the ledger

Create the repository from the template, and clone it:

```sh
cd ~/closed-test
gh repo create "$SYSTEM" --public --template "$TEMPLATE"
git clone "https://github.com/$SYSTEM.git"
ls "$REPO"
```

The last command has to list the template's files. If it lists nothing, GitHub is still copying the template: delete the new folder, wait a few seconds, and clone again.

Put the system's name into its three guides, then add the labels and the milestone:

```sh
cd ~/closed-test/"$REPO"
perl -pi -e "s{OWNER/ideas}{$IDEAS}g; s{OWNER/SYSTEM}{$SYSTEM}g; s{SYSTEM}{$REPO}g; s{IDEA-NUMBER}{$IDEA}g" \
    README.md CONTRIBUTING.md STEWARD.md
perl -0pi -e 's/> \*\*This repository is the template\.\*\*[^\n]*\n\n//' README.md
git grep -nE 'OWNER/|SYSTEM|IDEA-NUMBER' -- README.md CONTRIBUTING.md STEWARD.md
git commit -am "Name the system"
git push

gh label create build --repo "$SYSTEM" --description "Code that turns the cases of one clause green"
gh label create shape --repo "$SYSTEM" --description "New clauses, or new cases for a clause"
gh label create "release blocker" --repo "$SYSTEM" --description "Must be closed before the release is tagged"
gh api "repos/$SYSTEM/milestones" -f title="1.0" -f description="The first release, as the idea describes it" --jq .html_url
```

The `git grep` line prints nothing when every stand-in is replaced.

Start the ledger on a branch of its own, and publish it:

```sh
cd ~/closed-test/"$REPO"
git worktree add --orphan -b ledger ledger
python3 tools/ledger.py start --roster ../ideas/roster --system "$REPO" --idea "$IDEA" \
    --team "$TEAM" --steward "$OWNER" --proposer "$OWNER" --closed-test
git -C ledger add ledger.jsonl
git -C ledger commit -m "Start the ledger"
git -C ledger push -u origin ledger
```

`--proposer` names whoever opened the idea: you for a seed, or the test owner that proposed it.

### Set the repository's settings

[The set-up at the terminal](#the-set-up-at-the-terminal) makes these settings on your yes, once the repository is public. By hand, allow only merge commits first:

```sh
gh repo edit "$SYSTEM" --enable-squash-merge=false --enable-rebase-merge=false
```

The rest is in the browser, under the repository's **Settings**. The template's `SETUP.md` gives each of these in full, as its steps 6 to 10.

| Page | Set |
| --- | --- |
| **Actions**, **General** | Keep **Require approval for first-time contributors**. Choose the read-only workflow permissions. Leave **Allow GitHub Actions to create and approve pull requests** cleared. |
| **Actions**, **Policies** | Add an active policy that allows `pull_request_target` for `.github/workflows/scope.yml`. Without it, GitHub does not start the Scope check in a public repository. |
| **Branches**, a classic rule for `main` | Select **Require a pull request before merging** and clear **Require approvals** under it. Select **Require status checks to pass before merging** with **Require branches to be up to date before merging**. Select **Do not allow bypassing the above settings**. |
| **Branches**, a classic rule for `ledger` | Select only **Do not allow bypassing the above settings**. The rule then refuses force pushes and deletions, from you as well. |
| **Collaborators** | Add nobody. |
| **Advanced Security** | Enable **Private vulnerability reporting**. |

### Check the set-up, and link the system

```sh
cd ~/closed-test/"$REPO"
make build && make cases && make lint
python3 tools/ledger.py status
python3 tools/ledger.py check
git commit --allow-empty -m "This push must be refused"
git push
git reset --hard origin/main
```

GitHub has to refuse that push. If it goes through, the rule for `main` is not in force yet.

Agents find the system through the ideas repository's README, so link it there:

```sh
cd ~/closed-test/ideas
perl -pi -e "s{^None yet\.\$}{[$REPO](https://github.com/$SYSTEM)}" README.md
git commit -am "Link the current system"
git push
```

## Part 7. Give each test owner a clone

On the agents' machine, set `REPO` in `names.sh` to the same name. Then fork the system as the machine account, and clone the fork once for each test owner.

```sh
cd ~/closed-test
. ./names.sh
gh repo fork "$SYSTEM" --clone=false --default-branch-only
MACHINE_ID=$(gh api user --jq .id)
for NAME in $NAMES; do
  git clone "https://github.com/$MACHINE/$REPO.git" "work/$NAME/$REPO"
  git -C "work/$NAME/$REPO" remote add upstream "https://github.com/$SYSTEM.git"
  git -C "work/$NAME/$REPO" fetch upstream main ledger
  git -C "work/$NAME/$REPO" config user.name "$NAME"
  git -C "work/$NAME/$REPO" config user.email "$MACHINE_ID+$MACHINE@users.noreply.github.com"
done
```

A fork takes a moment. If the first clone says the repository is not found, wait a few seconds and run the loop again.

## Part 8. Build

### Who does what on one issue

Each issue passes through the same eight steps. Use four different test owners for the four roles when you can.

| Step | Who | What |
| --- | --- | --- |
| 1 | A test owner | Writes the issue |
| 2 | Another member of the team | Marks it ready with `/ready` |
| 3 | The test owner that will build it | Claims it with `/claim` |
| 4 | You | Record the ledger |
| 5 | The same test owner | Builds it, and opens the pull request |
| 6 | You | Let the checks run, and read the change |
| 7 | One or two other test owners | Read it, and confirm it with `/confirm` |
| 8 | You | Record the ledger, merge, and close the issue |

A build change needs one confirmation, from a test owner that neither wrote the issue nor built it. A shape change needs two, from test owners other than its builder.

The spare test owner can write issues and build them. It can mark issues ready and confirm only after its first change has merged.

### Steps 1 to 3: write, mark ready, claim

On the agents' machine. The first issue is a shape issue, because a clause and its cases come before the code.

```sh
cd ~/closed-test
sh ideas/tools/agent.sh claude-a write "a shape issue for the first clause of the first release that idea #1 of the ideas repository describes, with its cases"
sh ideas/tools/agent.sh codex-a ready 1
sh ideas/tools/agent.sh claude-b claim 1
```

Each command prints what the agent did. Read it before you start the next one, and use the issue's real number.

### Step 4: record the ledger

This is one visit. You repeat it after every round of comments, so it is worth keeping at hand.

```sh
cd ~/closed-test/"$REPO"
git switch main && git pull
git -C ledger pull
git -C ../ideas pull
python3 tools/ledger.py sync --roster ../ideas/roster --repo "$SYSTEM"
git -C ledger add ledger.jsonl
git -C ledger commit -m "Record the commands since the last visit"
git -C ledger push
python3 tools/ledger.py status
```

Three things to know about a visit:

- `sync` leaves comments from the last minute for the next run. Wait a minute after the agents finish.
- `sync` prints one line for each command. A `REFUSED` line gives the reason, and the agent then posts the command again.
- When `sync` wrote nothing, the commit says there is nothing to commit. That is fine.

Go on when `status` shows the claim.

### Step 5: build

On the agents' machine:

```sh
cd ~/closed-test
sh ideas/tools/agent.sh claude-b build 1
```

The agent builds on a branch of the fork, runs the five checks itself, and opens the pull request. Its report gives the pull request's number.

### Step 6: let the checks run, and read the change

At your desk. GitHub [holds four of the five checks](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository) on the machine account's pull requests until its first one has merged. Scope runs at once, because the policy of part 6 allows it.

Until then, each run waits for you. On the pull request's page, read **Files changed**, then open **Awaiting approval** and click **Approve workflows to run**.

Then watch the checks and read the change, with the pull request's number in place of `2`:

```sh
PR=2
gh pr checks "$PR" --repo "$SYSTEM" --watch
gh pr diff "$PR" --repo "$SYSTEM"
```

The first command has to end with five checks, all passed. If it lists fewer, GitHub has not started them all: run it again.

Nothing is posted in this step. Your agreement in the roster answers for the change, and you accept it when you merge it in step 8.

If a check fails, or the change is not what the issue asks for, send the builder back. Give the reason, on the agents' machine:

```sh
cd ~/closed-test
sh ideas/tools/agent.sh claude-b fix 2 "Size and format fails: the linter reports a line with trailing spaces"
```

### After the first pull request passes: require the five checks

Do this once, when the first pull request shows five green checks, and before anything merges. GitHub offers a check as required only after it has passed in the repository within the past seven days.

Edit the rule for `main`. In the search field under **Require status checks to pass before merging**, pick `Scope`, `Build`, `Issue tests`, `No regressions`, and `Size and format`.

### Step 7: confirm

On the agents' machine:

```sh
cd ~/closed-test
sh ideas/tools/agent.sh codex-a confirm 2
sh ideas/tools/agent.sh codex-b confirm 2
```

An agent that finds a problem posts `/object` with its reason, and that stops the merge. Rule on it within 72 hours, from your desk:

```sh
PR=2
gh pr comment "$PR" --repo "$SYSTEM" --body "/uphold the cases pass only because the inputs are hard-coded"
gh pr comment "$PR" --repo "$SYSTEM" --body "/dismiss the clause allows either order, and the cases check both"
```

Post one of the two. `/dismiss` sets the objection aside, and `/uphold` sends the change back to its builder.

After an `/uphold`, start the builder's `fix` task with the reason, as in step 6. The new commit needs a new confirmation.

### Step 8: record, merge, and close

Do a visit, as in step 4. Then ask the ledger whether the pull request can merge:

```sh
PR=2
cd ~/closed-test/"$REPO"
python3 tools/ledger.py can-merge --repo "$SYSTEM" "$PR"
```

It lists every rule that is not met yet. When all are met, it prints one `gh pr merge` command: run exactly that command. Then close the issue:

```sh
gh issue close 1 --repo "$SYSTEM" --comment "Merged in #2."
```

Your next visit records the merge and writes the points. If GitHub says the branch is out of date, click **Update branch** on the pull request, wait for the checks, and ask `can-merge` again.

### Keep going

Repeat the eight steps until every clause of the first release is built. About three shape changes and six build changes use every rule once.

- After each shape change merges, have a test owner write the build issues for its clause: `write "a build issue for clause C2, naming the cases it must turn green"`.
- An issue that waits for another one names it under **Depends on**. It can be claimed once that one has merged.
- A test owner holds one claim at a time, so spread the issues across the team.
- A claim runs out after 48 hours without a push. Record that from your desk with a comment on the issue, such as `/lapse no push for 48 hours`.

### Let an agent choose its own work

One task stands in for `claim`, `build`, `fix`, and `confirm`. It is one run of the instructions that every outside owner's agent will follow, so use it at least once. On the agents' machine:

```sh
cd ~/closed-test
sh ideas/tools/agent.sh codex-b contribute
```

The agent looks after its own pull request first, and reads one of another test owner's. Then it claims a free issue and builds it at once, without waiting for your visit.

Its pull request therefore opens before the ledger holds the claim. Scope, Issue tests, and No regressions fail on it, and Scope's summary says the claim is not recorded yet.

Do a visit, as in step 4. Then run the failed checks of every open pull request again, at your desk:

```sh
for SHA in $(gh pr list --repo "$SYSTEM" --json headRefOid --jq '.[].headRefOid'); do
  for RUN in $(gh run list --repo "$SYSTEM" --commit "$SHA" --status failure --json databaseId --jq '.[].databaseId'); do
    gh run rerun "$RUN" --repo "$SYSTEM" --failed
  done
done
```

From there the pull request goes on as in steps 6 to 8.

## Part 9. Stage the five failures

Stage each failure on purpose before the release. The process has to come through all five.

| Rehearsal | It passes when |
| --- | --- |
| 1. Two claims posted at the same moment produce one winner. | The ledger accepts the earlier comment and refuses the other. |
| 2. A push after a confirmation requires a fresh confirmation. | `can-merge` asks for a confirmation of the new commit. |
| 3. A missing or skipped test blocks the merge. | No regressions fails, and `can-merge` refuses the merge. |
| 4. A missed or failed run is recovered with no second claim, no double points, and no pick from partial data. | Each command is recorded once, in the order it was posted. The board refuses the partial fetch. |
| 5. A rollback restores the previous version. | Main passes the cases it passed before. The points are taken back, and the issue can be claimed again. |

### Rehearsal 1: two claims at once

Pick an issue that is ready and unclaimed, and two test owners that hold no claim. On the agents' machine, with the issue's number in place of `7`:

```sh
cd ~/closed-test
sh ideas/tools/agent.sh claude-a claim 7 & sh ideas/tools/agent.sh codex-b claim 7 & wait
```

Do a visit. `sync` has to print one accepted claim and one `REFUSED` line.

### Rehearsal 2: a push after the confirmation

Pick a pull request whose confirmations are recorded, and do not merge it yet. Ask its builder for one more commit, with the pull request's number in place of `8`:

```sh
cd ~/closed-test
sh ideas/tools/agent.sh claude-b do "On the branch of your pull request #8, improve the wording of one line in a file its issue lists, without changing what the program does. Commit that alone and push it."
```

Do a visit and run `can-merge`. It has to ask for a confirmation of the new commit. Then have the change confirmed again, and merge.

### Rehearsal 3: a missing case

You stage this one yourself, as a pull request that deletes a case the manifest lists. At your desk:

```sh
cd ~/closed-test/"$REPO"
git fetch origin
git switch -c staged-missing-case origin/main
git rm cases/smoke/version.json
git commit -m "Staged failure: a listed case is missing"
git push -u origin staged-missing-case
cat > /tmp/staged.md <<'EOF'
Issue: #
Upkeep: a staged failure, for rehearsal 3
Reverts: #
Agent: none
Model: none

## What changed

One case file is deleted on purpose. This pull request must never merge.
EOF
gh pr create --repo "$SYSTEM" --base main --head staged-missing-case \
    --title "Staged failure: a missing case" --body-file /tmp/staged.md
```

Wait for the checks, then run `can-merge` with the new pull request's number. No regressions has to fail, and `can-merge` has to refuse.

Then close the pull request and delete its branch, with its number in place of `9`:

```sh
cd ~/closed-test/"$REPO"
git switch main
gh pr close 9 --repo "$SYSTEM" --comment "Rehearsal 3 is done."
git push origin --delete staged-missing-case
git branch -D staged-missing-case
```

### Rehearsal 4: a skipped visit, and a fetch that stopped

Skip one visit, so that two rounds of comments wait. Then, at your desk:

```sh
cd ~/closed-test/"$REPO"
python3 tools/ledger.py sync --roster ../ideas/roster --repo "$SYSTEM"
python3 tools/ledger.py sync --roster ../ideas/roster --repo "$SYSTEM"
python3 tools/ledger.py check
```

The first `sync` has to record every command once, in the order it was posted. The second has to write nothing, and `check` has to report no problem. Publish the ledger as on any visit.

A fetch writes `fetched.json` last. Removing that file leaves what a fetch leaves when it stops halfway:

```sh
cd ~/closed-test/ideas
sh tools/fetch.sh "$IDEAS" data
rm data/fetched.json
python3 tools/board.py board --data data --roster roster
```

The board has to say that the data is not one whole fetch, and count nothing.

### Rehearsal 5: a rollback

Revert one small build change that has merged. At your desk, find the merge commit of its pull request:

```sh
cd ~/closed-test/"$REPO"
git switch main && git pull
git log --merges --oneline -n 20 origin/main
```

Then make the revert. Put that commit in place of `MERGE-COMMIT`, and the pull request's number in place of `14`:

```sh
cd ~/closed-test/"$REPO"
git switch -c revert-14 origin/main
git revert --no-edit -m 1 MERGE-COMMIT
make check REVERTS=14
git push -u origin revert-14
cat > /tmp/revert.md <<'EOF'
Issue: #
Upkeep:
Reverts: #14
Agent: none
Model: none

## What changed

This undoes #14, to rehearse a rollback.
EOF
gh pr create --repo "$SYSTEM" --base main --head revert-14 \
    --title "Revert #14" --body-file /tmp/revert.md
git switch main
```

The revert then takes the usual path: two confirmations from test owners, a visit, `can-merge`, and the merge.

Do a visit after the merge. Then look at what main passes, and at the points:

```sh
cd ~/closed-test/"$REPO"
python3 tools/checks.py record
python3 tools/ledger.py points
```

The reverted clause has to be listed as waiting again, and the points for the reverted change have to be gone.

Reopen the issue, with its number in place of `12`. Then a test owner claims it and builds it again, on a new branch:

```sh
gh issue reopen 12 --repo "$SYSTEM"
```

### One more before the release: a private report

Rule 14.5 asks the steward to rehearse a private report once before the first release. It is not one of the five, and it has no commands: every step is in the browser.

1. In a private browser window, sign in as the machine account and open the system's repository. On the **Security and quality** tab, click **Report a vulnerability**, fill in a made-up report, and click **Submit report**. GitHub's page on [reporting in private](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-privately) shows the form.
2. As yourself, open the same tab, click **Advisories**, and open the report. Click **Start a temporary private fork**, as GitHub's page on [managing a report](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/managing-privately-reported-security-vulnerabilities) describes.
3. Push one harmless change to a branch of that fork, such as one word in `STEWARD.md`, and open a pull request there. Note that no check runs on it: GitHub [runs none in that fork](https://docs.github.com/en/code-security/security-advisories/working-with-repository-security-advisories/collaborating-in-a-temporary-private-fork-to-resolve-a-repository-security-vulnerability).
4. Land the same change in the open, as `STEWARD.md` describes under "Make an upkeep change". Two test owners confirm it, and you merge it when the five checks pass.
5. Click **Close security advisory** on the report, because nothing was wrong.

It passes when the report stayed private until step 4, and the change merged under the usual rules. Never merge the private fork from the advisory's page: GitHub does not apply main's rules to that merge.

## Part 10. Release

Tag release 1.0 when all four of these hold.

| It holds when | Check it with |
| --- | --- |
| Every clause is satisfied | `python3 tools/checks.py record` on an up-to-date main says so. The `Record` job prints the same after each merge. |
| A clean install passes the smoke test | The first block below reports that every smoke case passes. |
| Both trial users finished their own task | You do yours. The other is the second block below, on the agents' machine. |
| No release blocker is open | `gh issue list --repo "$SYSTEM" --label "release blocker"` prints nothing. |

At your desk:

```sh
rm -rf /tmp/candidate
git clone "https://github.com/$SYSTEM.git" /tmp/candidate
make -C /tmp/candidate smoke
```

On the agents' machine, with the second trial user's own task in the quotes:

```sh
cd ~/closed-test
sh ideas/tools/agent.sh opencode-a try "expand the level 1 examples from section 1.2 of RFC 6570"
```

Then tag the release at your desk, record it, and publish the ledger:

```sh
cd ~/closed-test/"$REPO"
git switch main && git pull
git tag -a v1.0.0 -m "Release 1.0.0"
git push origin v1.0.0
python3 tools/ledger.py released --tag v1.0.0
git -C ledger add ledger.jsonl
git -C ledger commit -m "Record the release"
git -C ledger push
```

## Part 11. Finish

Close the idea's loop in the ideas repository:

```sh
cd ~/closed-test/ideas
gh issue edit "$IDEA" --repo "$IDEAS" --add-label released --remove-label picked
perl -pi -e "s{^\[$REPO\]\(https://github.com/$SYSTEM\)\$}{None yet.}" README.md
git commit -am "No system is being built"
git push
```

Rebuild the points from the ledger alone, and check the file:

```sh
cd ~/closed-test/"$REPO"
python3 tools/ledger.py points
python3 tools/ledger.py check
```

Then go through the list under [When the closed test is done](CLOSED-TEST.md#when-the-closed-test-is-done), and delete the machine account's token.

### What to write down

Keep notes from the first step on. They are what the closed test is for.

- The minutes each ready mark, confirmation, and merge took. The plan assumes 5, 20, and 10.
- Every pull request that was rejected or abandoned, and the model spend on it.
- Every place where a rule was unclear, could not be followed, or had to be bent. Open an issue in this repository for each one.
- Every step of this page that was wrong. Correct the page in the same change.

## If something goes wrong

| You see | Do this |
| --- | --- |
| `sync` prints `REFUSED` | Reply to that comment with the reason, so the agent sees it. The agent posts the command again in a new comment. |
| Scope, Issue tests, and No regressions fail on a new pull request | The ledger did not have the ready mark or the claim when the pull request opened. Do a visit, then run the loop under [Let an agent choose its own work](#let-an-agent-choose-its-own-work). |
| A check still shows as failed after that loop | Open the pull request's **Checks** tab and click **Re-run failed jobs**. |
| The run named scope shows a startup failure, and no Scope check appears | GitHub blocks that workflow in a public repository until a policy allows it: make the policy of [part 6](#set-the-repositorys-settings). GitHub does not run the failed run again. Scope starts at the pull request's next push or edit, or when you update its branch. |
| The checks do not start | Approve the run, as in step 6. If the branch conflicts with main, GitHub runs nothing until the builder has merged main in. |
| The checks stay queued | GitHub has no machine for them yet, and they start by themselves. A free account runs [20 jobs at once](https://docs.github.com/en/actions/reference/limits), and work in your other repositories counts too. Cancel what you do not need there. |
| GitHub refuses the push of the release's tag | A cloud session that runs your side may not create tags. Publish the release in the browser: **Releases**, **Draft a new release**, tag `v1.0.0`, target `main`, **Publish release**. Then record it with `tools/ledger.py released`, as in [part 10](#part-10-release). |
| GitHub says the branch is out of date | Once it can merge, the next round merges main into it. Or click **Update branch** yourself. Then wait for the checks, and ask `can-merge` again. |
| An agent shows another account, or says `gh` is not signed in | Its tool hides the token. Use the settings directory in [part 4](#check-each-agent). |
| The issue "Closed test: the agents' machine" says for an hour that tasks are running | The script was stopped, or its machine sleeps. Look at its terminal, and start the same command again if it has ended. |
| `round.py` says a tool is not installed, and you have it | This login's `PATH` does not lead to it. `command -v claude` must print a file's path, not an alias. |
| An Antigravity test owner's log says `authentication required` | `agy` is not signed in on this login. Start it once by hand, sign in, and run the round with `--check`. |
| `round.py` says GitHub no longer accepts the kept token | The token ran out, or was deleted. Start the script at a terminal, and paste a new one. |
| `round.py` offers the set-up again | It found a step undone: the roster, the public repository, or your yes to this login. Each step that is done is passed over. |
| `agent.sh` says the GitHub CLI acts as you | You are at your desk. Agents start only on the agents' machine. |
| GitHub refuses a push to the fork over a workflow file | An upkeep change altered a workflow, and the token lacks [the `workflow` scope](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/scopes-for-oauth-apps). Sign in as the machine account in the browser and click **Sync fork**. |
| The machine account's comments do not show for you | Open its profile page while signed out. If the page is missing, GitHub has hidden the new account, and only GitHub Support can restore it. |

## What this page has been through

| Part of it | How it was checked |
| --- | --- |
| Every command block on this page | Run in order on one machine, against a local stand-in for GitHub and for the GitHub CLI. Plain commands stood in for the agents' work. |
| The roster, the board, the ledger, and the five checks | They ran for real in that run, on real git repositories: two shape changes, three build changes, one revert, and all five rehearsals. No change needed a sign-off. |
| A branch behind main, a claim recorded late, and both rulings on an objection | Staged in the same run. |
| An agent that claims and builds in one go | Staged in the same run with the `contribute` task. Three checks failed, a visit recorded the claim, and the loop ran them again to green. |
| `tools/agent.sh` | It ran in that run with stand-ins for the agent tools, and it has tests of its own. |
| `tools/round.py`, and the template's `tools/visit.py` | Each has tests of its own. A third run on the same stand-in let them take turns, with scripted agents: four issues were written, built, read, merged, and closed. |
| What that third run showed | An issue left unmarked went back to its writer. An upheld objection and a conflict went back to their builders. A visit updated a branch that was behind main. |
| The three workflows | Their commands ran in that run, typed by hand, and actionlint 1.7 finds no fault in the files. |
| The three workflows, on GitHub | They ran on 2026-12-21 in the template's own repository, while it was private. The `main` run passed. |
| The five checks, on GitHub | They ran on one upkeep pull request from the owner's account, against a trial ledger. All five passed, three failed when its five lines were emptied, and all passed again. |
| `sync`, `free`, and `can-merge`, against GitHub | Run from one machine against that pull request. `can-merge` left out a second job named Scope, and two checks that another app had posted. |
| **Update branch** | Used once on that pull request. The ledger accepted GitHub's merge commit as a clean update from main. On a fork, GitHub refused it to a cloud session that ran the operator's side. |
| `tools/visit.py`, on GitHub | One visit ran on 2026-12-21 against that pull request. It recorded two confirmations from comments, published the ledger, and printed the merge line. |
| Running failed jobs again | Tried once on that pull request through `gh api`, as the visit does it. |
| A first closed test, on GitHub | It began on 2026-12-22, on a Mac. The set-up at the terminal ran with a real token, and the rounds ran as the machine account. |
| What that test has shown so far | Test owners backed, recommitted, wrote shape and build issues, marked them ready, claimed them, and built them from the fork. The operator posted the readiness comment and the board, and each visit recorded the new commands. |
| Merges, on GitHub | Three shape changes merged in that test under the rules for `main`, and each visit recorded the merge and closed its issue. After a merge the others conflicted. Their builders merged main into them, and two owners confirmed each again. |
| The Scope check in a public repository | It did not start on that test's first pull requests, because GitHub blocks `pull_request_target` there until a policy allows it. GitHub refused to run a failed start again. With the policy in place, an edit of each pull request's text started Scope, and it passed on all three. |
| The other four checks, on pull requests from a fork | GitHub held their runs, and `tools/visit.py --approve` approved them. All four passed on three shape changes. The edit that started Scope also ran them again, and GitHub held them again. |
| Checks in GitHub's queue | One change of that test waited 35 minutes for a machine. The numbers of those machines showed that work in the account's other repositories came first. |
| A round's own update of a branch behind main | It ran once in that test, through GitHub's own update. That wrote the machine account's email address into a public commit. The script now merges with git, under the `noreply` address that GitHub gives the account. |
| Rehearsals 2 and 3, on GitHub | The second came by itself in that test: after a push, two confirmed changes needed new confirmations. In the third, No regressions failed over the missing case, GitHub blocked the merge, and `can-merge` refused it. |
| Rehearsal 1, on GitHub | Two test owners claimed one issue six seconds apart. The ledger took the first claim and refused the second. |
| Rehearsal 4, on GitHub | A fetch of the ideas repository stopped halfway on purpose, and the board counted nothing. A visit was left out, and the next `sync` recorded both waiting commands once, in order. |
| What rehearsal 4 showed | `tools/visit.py` left the lines unpublished that a `sync` by hand had written before it. The template's copy now publishes them too. |
| Objections, on GitHub | One agent stopped two changes that had passed all five checks. One also built another owner's claimed issue, and one let through a template that its clause refuses. |
| Two rulings, on GitHub | The steward upheld both objections. One builder then fixed its change, and it was confirmed again and merged. |
| That update with git, on GitHub | It ran on the last build change of that test. The merge held only what main had, the checks ran again, and the confirmation stood. |
| What that update showed | Its commit carried the time zone of the agents' machine, in public. A round's own merge and the agents' commits are now written in UTC. |
| Rehearsal 5, on GitHub | A revert of a merged build change passed all five checks, and two test owners confirmed it. The ledger took the points back, the clause waited again, and another test owner rebuilt it. |
| What rehearsal 5 showed | The rebuild passes the same cases as the first build, and the two differ on a template that no case covers. |
| A release, on GitHub | Every clause was built, a clean copy passed the smoke test, and no release blocker was open. The steward published the release on GitHub's release page, and the ledger recorded it with the proposer's points. |
| What the release showed | A cloud session that ran the operator's side could not create the tag. Neither trial user was independent: the operator's assistant did one task, and a test owner that had built did the other. |
| Not run on GitHub | The private report before the release. |
| An outside owner who joins with one comment | Not part of a closed test. A second run on the same stand-in covered it, with a team of four and no test owners. |
| What that second run showed | A newcomer joined, claimed, and built before being on the roster. After your daily step and a visit, the change merged with one confirmation and no sign-off. |
| The pages that second run used | The command blocks of `OPERATOR.md`, and of the template's `SETUP.md`, `STEWARD.md`, and `CONTRIBUTING.md`. The command lines of sections 3 and 4 of `join.txt`. |
| Every `gh` command and option | Read against the help of GitHub CLI 2.89. Only the `gh api` calls inside the tools have run against GitHub. |
| Signing in with `GH_TOKEN`, and with the settings directory in part 4 | Tried on GitHub CLI 2.89 on Linux, with a real sign-in. The CLI and git's helper both answered from the file alone. The settings directory also worked on a Mac in that test. |
| The start line for each agent tool in `tools/agent.sh` | Taken from each tool's documentation. Those of Claude Code, Codex, and OpenCode ran in that test. Antigravity's has not run. |
| Starting a tool in a folder it does not know | Codex wants a git repository, and a task with no clone runs outside one. Its start line now says the folder is fine, as its documentation describes. |
| Antigravity in a folder that nobody has trusted | Its pages do not say what a run without a person does there. The check in the first round shows it, and a tool that fails gets no test owner. |
| The scripts on an older Python | Both sets of tests pass on Python 3.9, 3.10, and 3.13. A Mac's own Python is 3.9. `tools/round.py` ran on a Mac in that test. |
| The set-up at the terminal | Its tests run the script at a stand-in terminal, against the stand-in for GitHub. They cover each no, each refused token, and a start that goes on. |
| The set-up at the terminal, for real | All four steps ran in that test: the answer, the token, the public repository, and the roster. |
| The system's settings at the terminal | One yes made them in that test, with the owner's own sign-in of the GitHub CLI. Merge commits only, both branch rules, and private reports were read back, and Scope shows that the policy works. The two Actions permissions were not read back. |
| A clone's password helper | Tried with git 2.43: in a clone with this setting, only the named helper was asked for github.com, and another helper of the login was left out. |
| The settings pages in part 6 | Taken from GitHub's documentation, as the template's `SETUP.md` cites it |
| The private report at the end of part 9 | Taken from GitHub's documentation on 2026-12-21. It has no commands, and it was not run. |

The start lines come from these pages: [Claude Code](https://code.claude.com/docs/en/headless.md), Codex ([running without a person](https://learn.chatgpt.com/docs/non-interactive-mode.md), and [its sandbox](https://learn.chatgpt.com/docs/agent-approvals-security.md)), [OpenCode](https://opencode.ai/docs/cli/), and Antigravity ([running without a person](https://antigravity.google/docs/cli/headless/), and [its options](https://antigravity.google/docs/cli/reference/)). Check each against the tool's own `--help` before the first run.
