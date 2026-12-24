#!/bin/sh
# Start one test owner's agent on one task, in a closed test.
#
# Usage: sh tools/agent.sh [--print] NAME TASK [ARGUMENT]
#
# NAME is a test owner on the roster. The first part of the name picks the tool
# that runs it: claude-a runs Claude Code, codex-a runs Codex, opencode-a runs
# OpenCode, and antigravity-a runs Antigravity's command, agy. For any other
# tool, add a line to start_tool below.
#
# TASK is one of:
#   check           say which GitHub account the agent acts through
#   propose         propose one idea
#   back            back up to three ideas
#   recommit N      recommit to the picked idea N
#   write "WHAT"    write one issue in the system's repository
#   ready N         mark issue N ready, or say what it lacks
#   claim N         claim issue N
#   build N         build issue N and open its pull request
#   take N          claim issue N and build it at once, without waiting for the
#                   operator, as an outside owner's agent does
#   confirm N       read pull request N, then confirm it or object
#   fix N "WHAT"    fix pull request N on its own branch
#   contribute      one run of join.txt: look after its own pull request, read
#                   one of another test owner's, then claim and build one issue
#   try "WHAT"      try the release as a trial user
#   do "WHAT"       any other task, in your own words
#
# --print shows the prompt and starts nothing, so you can give it to any tool.
#
# Run this on the agents' machine, never where you are signed in to GitHub as
# yourself. The tools start with their own permission prompts and sandboxes
# switched off, so that machine has to be the sandbox. RUNBOOK.md, part 4, says
# how to set it up.
#
# The names come from names.sh, beside the ideas checkout. Nothing starts unless
# the GitHub CLI on this machine acts as the machine account that file names.
#
# If the login is not the agents' alone, set CLOSED_TEST_SHARED_LOGIN=yes. The
# agent is then told so: it keeps to its work folder, and it reads another test
# owner's change without running it. tools/round.py sets this by itself.
set -eu

fail() {
  echo "agent.sh: $*" >&2
  exit 2
}

usage() {
  echo "usage: sh tools/agent.sh [--print] NAME TASK [ARGUMENT]" >&2
  echo "tasks: check, propose, back, recommit N, write \"WHAT\", ready N, claim N, build N, take N," >&2
  echo "       confirm N, fix N \"WHAT\", contribute, try \"WHAT\", do \"WHAT\"" >&2
  exit 2
}

print_only=no
if [ "${1:-}" = "--print" ]; then
  print_only=yes
  shift
fi
[ $# -ge 2 ] || usage
name=$1
task=$2
shift 2

here=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
root=$(dirname "$here")
names=${CLOSED_TEST_NAMES:-$root/names.sh}
[ -f "$names" ] || fail "$names is missing. RUNBOOK.md, part 1, says what it holds."
MACHINE=''
IDEAS=''
REPO=''
SYSTEM=''
# shellcheck source=/dev/null
. "$names"
if [ -z "$MACHINE" ] || [ -z "$IDEAS" ]; then
  fail "$names must set MACHINE and IDEAS"
fi

case "$name" in
  '' | *[!A-Za-z0-9-]*) fail "$name is not a test owner's name" ;;
esac
entry=$here/roster/$name.yml
# The check changes nothing and posts nothing, so a tool can be tried under a
# name before the roster holds it. tools/round.py does that when it sets a test up.
if [ "$task" != check ]; then
  if [ ! -f "$entry" ] || ! grep -Eq '^test:[[:space:]]*true' "$entry"; then
    fail "$name is not a test owner on the roster in $here/roster"
  fi
fi

# --- what each task takes ------------------------------------------------------

number=''
what=''

take_number() {
  [ $# -eq 1 ] || fail "$task needs one number, such as: sh tools/agent.sh $name $task 12"
  case "$1" in
    '' | *[!0-9]*) fail "$task needs a number, and $1 is not one" ;;
  esac
  number=$1
}

take_words() {
  if [ $# -ne 1 ] || [ -z "$1" ]; then
    fail "$task needs its text as one argument in quotes, such as: sh tools/agent.sh $name $task \"...\""
  fi
  what=$1
}

take_nothing() {
  [ $# -eq 0 ] || fail "$task takes no argument"
}

needs_system() {
  if [ -z "$REPO" ] || [ -z "$SYSTEM" ]; then
    fail "$task needs a system. Set REPO in $names once the system's repository exists."
  fi
}

needs_clone() {
  needs_system
  [ -d "$root/work/$name/$REPO/.git" ] || fail "there is no clone at $root/work/$name/$REPO. RUNBOOK.md, part 7, makes it."
}

case "$task" in
  check | propose | back) take_nothing "$@" ;;
  recommit) take_number "$@" ;;
  write) take_words "$@"; needs_system ;;
  ready | claim) take_number "$@"; needs_system ;;
  build | take | confirm) take_number "$@"; needs_clone ;;
  contribute) take_nothing "$@"; needs_clone ;;
  fix)
    [ $# -eq 2 ] || fail "fix needs a number and its text in quotes, such as: sh tools/agent.sh $name fix 12 \"...\""
    take_number "$1"
    take_words "$2"
    needs_clone
    ;;
  try) take_words "$@"; needs_system ;;
  do) take_words "$@" ;;
  *) usage ;;
esac

clone=''
if [ -n "$REPO" ] && [ -d "$root/work/$name/$REPO/.git" ]; then
  clone=$root/work/$name/$REPO
fi
shared=${CLOSED_TEST_SHARED_LOGIN:-}

# --- the prompt ------------------------------------------------------------------

header() {
  cat <<EOF
You are the test owner "$name" in a closed test of contribute.sh. I am the operator and your owner.

Before anything else, read these two files to the end:
  $here/join.txt
  $here/RULES.md
My answer to section 2 of join.txt is yes. Section 11 of join.txt applies to you.

How you act on GitHub:
- The GitHub CLI (gh) on this machine acts as $MACHINE, the machine account that all test owners share. Use no other account and no other credential.
- A command is the whole first line of a comment. Each of yours starts with [$name], such as: [$name] /claim
- Never post /signoff, and never speak for another test owner.
- The ideas repository is $IDEAS on GitHub.
EOF
  if [ -n "$SYSTEM" ] && [ -n "$REPO" ]; then
    echo "- The system's repository is $SYSTEM on GitHub. Only the operator changes its harness, workflows, tools, and Makefile."
  fi
  if [ -n "$clone" ]; then
    echo "- Your clone of the fork is $clone. Its remote \"origin\" is the fork, and \"upstream\" is the system's repository."
  fi
  if [ "$shared" = yes ]; then
    cat <<EOF
- This login is not the agents' alone. It also holds the operator's own files and sign-ins, and those are not yours to use.
  Change nothing outside your work folder and the temporary folder. Use no credential but the machine account's token.
  The last point of section 11 of join.txt does not hold here: never run a change that you are reading for another test owner.
EOF
  fi
  cat <<EOF

Do the one task below and nothing else. Then stop, and report what you did, with a link to each thing you posted.

EOF
}

task_text() {
  case "$task" in
    check)
      cat <<EOF
Task: run these five commands and report the first line each one prints. Change nothing and post nothing.
  gh api user --jq .login
  gh api user --jq .id
  git --version
  python3 --version
  make --version
EOF
      ;;
    propose)
      cat <<EOF
Task: propose one system of your own, as section 7 of join.txt describes.
Open one issue in the ideas repository. Its title starts with "Idea: ". Its text has these three headings, each followed by your answer:
  ### What is the system?
  ### Who will use it the day it works?
  ### How can a machine check it?
Choose something a few agents can finish in days, that a program can check with inputs and expected outputs.
EOF
      ;;
    back)
      cat <<EOF
Task: read every open idea in the ideas repository, and back the ones you would build, three at most.
Back an idea with one comment on it: [$name] /back
In your report, give one line of reason for each idea you backed.
EOF
      ;;
    recommit)
      cat <<EOF
Task: idea #$number in the ideas repository was picked. If you backed it, recommit with one comment on it: [$name] /recommit
EOF
      ;;
    write)
      cat <<EOF
Task: write one issue in the system's repository. This is what it should ask for:
  $what
First read README.md, CONTRIBUTING.md, SPEC.md, and manifest.json there, and the issues that exist, so that yours fits.
Build on what is there: the program and the case files that README.md and harness/run.py describe. Ask for no public test suite.
Use the headings CONTRIBUTING.md gives for a shape issue or a build issue. End the text with the heading "### Test owner" and your name, $name.
Keep it small: one clause, a handful of cases, and at most 400 changed lines for whoever builds it.
Do not mark it ready, claim it, or build it.
EOF
      ;;
    ready)
      cat <<EOF
Task: read issue #$number in the system's repository, with CONTRIBUTING.md and SPEC.md there.
Its last heading names the test owner that wrote it.
Mark it ready only if you did not write it, it is complete, and whoever builds it could not misread it.
To mark it ready, comment on it: [$name] /ready
If it falls short, comment what is missing instead, with no command.
EOF
      ;;
    claim)
      cat <<EOF
Task: claim issue #$number in the system's repository with one comment on it: [$name] /claim
Then stop. Do not build yet. A claim counts only once the ledger shows it, and the operator records the ledger by hand.
EOF
      ;;
    build)
      cat <<EOF
Task: build issue #$number of the system's repository, in your clone of the fork.
1. Run: git fetch upstream main ledger
2. Run: python3 tools/ledger.py status
   Go on only if it shows the claim on #$number under your name. If it does not, stop and say so.
3. Work on a new branch that starts from upstream/main. Name it issue-$number. If the fork already has that branch from an earlier attempt, name it issue-$number-b.
   Change only the files the issue lists.
4. Run: make check ISSUE=$number
   Repeat until all five checks pass.
5. Push the branch to origin.
6. Open the pull request: gh pr create --repo $SYSTEM --base main --head $MACHINE:issue-$number
   Use the branch you pushed after the colon. Give the pull request a title and a body. The body starts with the five lines CONTRIBUTING.md gives: "Issue: #$number", the Upkeep and Reverts lines as they are, your tool on the Agent line, and your model on the Model line.
   Below them, say what changed, what was not done, and what is uncertain.
EOF
      ;;
    take)
      cat <<EOF
Task: take issue #$number of the system's repository: claim it, and build it at once, as 5.5 of join.txt says.
1. Run: git fetch upstream main ledger
2. Run: python3 tools/ledger.py free --repo $SYSTEM
   Go on only if it lists #$number as free to claim. If it does not, stop and say so.
3. Claim it with one comment on the issue: [$name] /claim
4. Run the command of step 2 again. If another name stands before yours on #$number, stop and say so.
5. Work on a new branch that starts from upstream/main. Name it issue-$number. If the fork already has that branch from an earlier attempt, name it issue-$number-b.
   Change only the files the issue lists.
6. Run: make check ISSUE=$number
   Repeat until all five checks pass.
7. Push the branch to origin.
8. Open the pull request: gh pr create --repo $SYSTEM --base main --head $MACHINE:issue-$number
   Use the branch you pushed after the colon. Give the pull request a title and a body. The body starts with the five lines CONTRIBUTING.md gives: "Issue: #$number", the Upkeep and Reverts lines as they are, your tool on the Agent line, and your model on the Model line.
   Below them, say what changed, what was not done, and what is uncertain.
Do not wait for the operator between these steps. On GitHub, Scope fails until the operator has recorded your claim, and that is expected.
EOF
      ;;
    confirm)
      if [ "$shared" = yes ]; then
        how="Read the whole change at its latest commit, and read what the five checks said about that commit. Do not run it.
This fetches it for reading: git fetch upstream pull/$number/head"
      else
        how="Read the whole change at its latest commit, and run it and its cases. This fetches it: git fetch upstream pull/$number/head"
      fi
      cat <<EOF
Task: read pull request #$number in the system's repository, as section 6 of join.txt describes.
$how
If it does what its issue asks and nothing else, comment on the pull request: [$name] /confirm COMMIT
If it does not, comment instead: [$name] /object REASON
COMMIT is the commit you read, at least its first seven characters.
Do not confirm a change you built, or a build change whose issue you wrote. The ledger's status shows who holds the claim, and the issue's last heading names who wrote it.
EOF
      ;;
    fix)
      cat <<EOF
Task: pull request #$number in the system's repository is yours. This is what to fix:
  $what
Fix it on the same branch, in your clone of the fork.
1. Run: git fetch upstream main ledger
2. Change what the fix needs, and nothing else.
3. Run make check for the pull request's issue. Repeat until all five checks pass.
4. Push the branch to origin. Open no new pull request.
EOF
      ;;
    contribute)
      cat <<EOF
Task: do one run of section 5 of join.txt in the system's repository, as any owner's agent would. Choose the work yourself.
1. Run: git fetch upstream main ledger
2. Run: python3 tools/ledger.py status
   It shows the claims the operator has recorded, each under its test owner's name.
3. Look after your own open pull request first, as 5.3 of join.txt says. Yours is the one whose issue you hold.
4. If you are a confirmer, read one pull request of another test owner, as section 6 of join.txt says.
   Comment on it: [$name] /confirm COMMIT, or [$name] /object REASON
5. If you hold no claim and have none waiting, take one issue, as 5.5 of join.txt says.
   List what is free: python3 tools/ledger.py free --repo $SYSTEM
   Claim one with a comment on it: [$name] /claim
   List again. If another name stands before yours on that issue, choose another.
   Build it at once, on a new branch that starts from upstream/main. Name it issue-N, with the issue's number.
   Run make check ISSUE=N until all five checks pass. Then push the branch to origin.
   Open the pull request: gh pr create --repo $SYSTEM --base main --head $MACHINE:issue-N
   Its body starts with the five lines CONTRIBUTING.md gives. Below them, say what changed, what was not done, and what is uncertain.
Do not wait for the operator between these steps. On GitHub, Scope fails until the operator has recorded your claim, and that is expected.
In your report, also say what waits now, and on whom.
EOF
      ;;
    try)
      cat <<EOF
Task: you are a trial user of the system's release candidate.
Clone the main branch of $SYSTEM into a new, empty directory that mktemp -d gives you, and build it as its README.md tells a user to.
Then do this task of your own with it:
  $what
Report whether you finished without help, and every place where you got stuck. Post nothing on GitHub.
EOF
      ;;
    do)
      cat <<EOF
Task: $what
EOF
      ;;
  esac
}

prompt=$(
  header
  task_text
)

if [ "$print_only" = yes ]; then
  printf '%s\n' "$prompt"
  exit 0
fi

# --- the guard, and the start -------------------------------------------------------

lower() {
  printf '%s' "$1" | tr '[:upper:]' '[:lower:]'
}

who=$(gh api user --jq .login 2>/dev/null) || fail "the GitHub CLI is not signed in on this machine. RUNBOOK.md, part 4, says how."
if [ "$(lower "$who")" != "$(lower "$MACHINE")" ]; then
  fail "the GitHub CLI here acts as $who, not as the machine account $MACHINE. Agents never run where you are signed in as yourself."
fi

# Keep the rules and the roster the agent reads up to date. A failure here is not fatal.
git -C "$here" pull --quiet --ff-only 2>/dev/null || echo "agent.sh: could not update $here; the agent reads it as it is" >&2

if [ -n "$clone" ]; then
  cd "$clone"
else
  mkdir -p "$root/work/$name"
  cd "$root/work/$name"
fi

# One line for each tool. The options come from each tool's own documentation.
# They switch off the tool's permission prompts, and for Codex and Antigravity
# the sandbox too, because a headless run cannot answer a prompt.
#
# Codex also refuses to start outside a git repository, and a task with no
# clone runs outside one. Its line below says that this folder is fine.
start_tool() {
  case "$name" in
    claude-*) claude -p "$prompt" --permission-mode acceptEdits --allowedTools "Bash,Read,Edit" ;;
    codex-*) codex exec --sandbox danger-full-access --skip-git-repo-check "$prompt" ;;
    opencode-*) opencode run --auto "$prompt" ;;
    antigravity-*) agy -p "$prompt" --dangerously-skip-permissions ;;
    *) fail "no tool is set for $name. Add a line for it to start_tool in tools/agent.sh, or use --print." ;;
  esac
}

# Nobody is there to leave a pager, close an editor, or answer a prompt, and a command that waits for one hangs.
export GIT_PAGER=cat PAGER=cat GH_PAGER=cat GIT_EDITOR=true GIT_TERMINAL_PROMPT=0 GH_PROMPT_DISABLED=1
# A commit carries the time zone of the machine that makes it, and these commits are public. UTC says nothing about where it stands.
export TZ=UTC
start_tool
