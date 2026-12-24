#!/usr/bin/env python3
"""Give each test owner's agent its turn, in a closed test.

Usage:
  python3 tools/round.py               one round, then stop
  python3 tools/round.py --every 10    a round every ten minutes, until you stop it
  python3 tools/round.py --plan        say what a round would start, and start nothing
  python3 tools/round.py --check       check every test owner's tool again, then go on

Run it where the agents are to work, from a clone of the ideas repository. It
needs no file of names. It asks GitHub which account it acts as, and reads
everything else from this repository: the test owners from roster/, and the
system from README.md.

Started at a terminal where the GitHub CLI acts as the repository's owner, it
offers to set the test up, and it asks before each step. Three things take a
person: creating the machine account on GitHub, pasting its token once, and
saying yes to what becomes public. The script keeps the token in gh/, beside
this checkout, tries each agent tool, writes the roster, and starts the rounds.
After that the same command asks nothing more. Later it asks two more things at
that terminal: whether the system's repository becomes public, and whether it
gets the settings that its rules rest on, such as the rule that protects main.
With --every, a question that nobody answers stays open between the rounds.

The agents act as the machine account, never as an owner. Away from a terminal
the script asks nothing. It does not run where the GitHub CLI acts as an owner.
It does not run either where the CLI keeps another sign-in behind the token,
unless the owner agreed to that at the set-up, or you add --allow-other-sign-in:
the agents start with their prompts off, and could use it. And it gives no turn
in a repository that the machine account cannot see, or can write to: the
agents work in public repositories, as any stranger does.

One round does this:
  1. Pulls this repository.
  2. Finds the test owners whose roster files name the account it acts as.
     If there are none, and the owner is not at the terminal, it prints one
     line to send to the operator.
  3. Checks, once, that each test owner's tool can use that account.
  4. Starts what the operator asked for in closed-test/requests.txt.
  5. Reads what waits, and on whom. While no system is being built, the test
     owners back ideas and recommit. After that, tools/waits.py in the
     system's repository says what waits.
  6. Merges main into the branch of a pull request that can merge and is only
     behind main. The machine account can push it, because it owns the fork.
  7. Gives each test owner at most one task, through tools/agent.sh.

It never records the ledger, never rules, and never merges: those are the
operator's. Nothing is asked twice for the same state of things, so a round
with nothing new to do starts nothing.

closed-test/requests.txt holds the operator's own tasks, one on a line:
    ID NAME TASK [ARGUMENT ...]
such as `r1 claude-a claim 12`. NAME, TASK, and ARGUMENT are what tools/agent.sh
takes. A line runs once. Lines that share an ID start at the same moment.

The script keeps its own files beside this checkout, in round/: what it has
asked so far (state.json), one log for each task (logs/), and a clone of the
system's repository that it reads from. Each test owner's clone of the fork
is in work/, where tools/agent.sh expects it. In each of those clones git takes
its GitHub password from the GitHub CLI alone, and so from the machine account.

After each round it writes what it did into one issue of its own in the
ideas repository, so that the operator can follow from their desk. The issue
names the tasks and how each ended. It holds no output of an agent, and no
path on this machine. --no-report leaves the issue alone.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import getpass
import hashlib
import json
import os
import pathlib
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import termios
import threading
import time
import traceback
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import commands

TOOLS = ("claude", "codex", "opencode", "antigravity")  # a test owner's name starts with its tool, as in agent.sh
PROGRAMS = {"antigravity": "agy"}  # the command of a tool that is not named after it
SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
REQUESTS = "closed-test/requests.txt"
REPORT_TITLE = "Closed test: the agents' machine"
CLOSING = "`tools/round.py` rewrites this text in each round. It is a report, and it instructs nobody."
AHEAD = 2  # a new issue is asked for while fewer than this many wait to be built
MOST_OPEN = 6  # and never while this many are open
TRIES = 2  # how often a task that did not run to its end is started again
QUIET = {"opencode": 180}  # a tool that prints as it works, and the seconds it has for its first line: its start can hang for good (github.com/anomalyco/opencode/issues/38723)
MOST_STARTS = 3  # how often one that printed nothing is started for the same task
MOST_FIXES = 6  # how often one pull request is sent back to its builder, over all its commits
MOST_READINGS = 6  # how often one issue is read for a ready mark, over all its texts
MOST_REVISIONS = 4  # how often one issue goes back to its writer
HEARTBEAT = 3600  # the report is rewritten when it changes, and at least this often, in seconds
NO_ROSTER, NOT_READY = 3, 4  # exit codes: the roster does not name this account; the system is not set up yet
OLDEST = (3, 9)  # the Python a Mac brings with its developer tools, and the oldest one the tests run on
TOKENS = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")  # what the GitHub CLI reads before its own sign-in
HIDES = (*TOKENS, "GH_CONFIG_DIR")  # and what can stand in front of the sign-in this login keeps: a token, or settings kept elsewhere
HELD = (signal.SIGINT, signal.SIGTERM)  # a stop that arrives while the script starts again waits for the new copy to take it
KEPT = "gh"  # the folder beside this checkout that holds the machine account's token, once the set-up has taken it
OWNERS = 5  # the test owners that the set-up writes into the roster: four make the team, and the fifth is the spare
TOKEN_PAGE = "https://github.com/settings/tokens/new?scopes=public_repo&description=closed-test"
HELPER = "!gh auth git-credential"  # in a test owner's clone, git takes its GitHub password from the GitHub CLI
CHECK_MINUTES = 5  # how long a tool may take over the check that the set-up runs
ANSWER_WAIT = 120  # how long a round waits for a person's answer, in seconds
DECLINED = "CLOSED_TEST_NO_SET_UP"  # set once the owner said no to the set-up, so that the rounds of this run do not offer it again
CHECKS = ("Scope", "Build", "Issue tests", "No regressions", "Size and format")  # the five checks that a system's workflows report on a pull request
ACTIONS = "github-actions"  # the app that runs a repository's workflows, by the name GitHub gives it
SCOPE_WORKFLOW = ".github/workflows/scope.yml"  # the one workflow of a system that starts on pull_request_target, from the default branch
POLICY = "Allow the Scope check"  # the name of the policy that lets it start
STARTS = "<!-- The repository's owner edited this text, to start the Scope check. -->"  # the line that does so on a pull request
PRIVATE = "CLOSED_TEST_PRIVATE"  # set once this run has asked whether the system's repository becomes public
UNSETTLED = "CLOSED_TEST_NO_SETTINGS"  # set once this run has asked about the system's settings, and "no" once they are to stay as they are
RANG = "CLOSED_TEST_RANG"  # the question that rang the terminal's bell last, so that one that stays open rings only once

FIX = {
    "checks-failed": "{why}. Read what each failed check says on the pull request's page, and fix what it names.",
    "sent-back": "{why}. Fix what the objection names, as the ruling says.",
    "conflicts": "The branch conflicts with main. Merge upstream/main into it, settle each conflict, and keep to the files the issue lists.",
    "draft": "The pull request is a draft, and a draft cannot merge. Mark it ready for review with gh pr ready, and change nothing else.",
}
CORRECT = (
    "Pull request #{number} in the system's repository is yours. The ledger does not accept it: {why}. "
    "If another test owner holds its issue, close the pull request. Otherwise correct the pull request's own text, "
    "so that it starts with the five lines CONTRIBUTING.md gives. Open no new pull request, and post no command."
)
COMPLETE = (
    "Issue #{number} in the system's repository is yours, and {why}. Edit the issue's own text so that it is complete, "
    'with the headings CONTRIBUTING.md gives. Keep the heading "### Test owner" and your name at its end. '
    "Open no new issue, and post no command."
)
ANSWER = (
    "Issue #{number} in the system's repository is yours. {reader} read it, and it is not marked ready.{refusal} "
    "Read the comments on the issue. Then edit the issue's own text so that it answers them, with the headings "
    'CONTRIBUTING.md gives. Keep the heading "### Test owner" and your name at its end. If the issue is right as it '
    "stands, say why in one comment with no command. Open no new issue."
)
NEXT_ISSUE = (
    "the next issue that the first release needs, and no more. {idea} Compare that with SPEC.md and manifest.json on "
    "main, and with every open issue and pull request. Write a shape issue for a clause that the first release includes "
    "and no issue covers yet. Or write a build issue for a clause that main already has, when its cases fail and no open "
    "issue builds it. If neither is missing, write no issue, and say so."
)


class Stopped(Exception):
    """The round cannot go on. `code` is the exit code. `final` ends the script even with --every: a person said no."""

    def __init__(self, message: str, code: int = 2, final: bool = False):
        super().__init__(message)
        self.code = code
        self.final = final


class GitHubError(RuntimeError):
    """GitHub, or the GitHub CLI, did not answer."""


def say(text: str = "") -> None:
    print(text, flush=True)


def low(name: object) -> str:
    return str(name or "").lower()


def digest(*parts: object) -> str:
    return hashlib.sha256("\n".join(str(part) for part in parts).encode("utf-8")).hexdigest()[:12]


def command_of(tool: str) -> str:
    """The command that starts a tool. Most are named after their tool, and Antigravity's is `agy`."""
    return PROGRAMS.get(tool, tool)


def some(count: int, one: str, more: str | None = None) -> str:
    """A count with its word: 1 file, 6 files."""
    return f"{count} {one if count == 1 else more or one + 's'}"


def lasted(seconds: float) -> str:
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"


# --- GitHub and git ------------------------------------------------------------------


def gh(*args: str, env: dict[str, str] | None = None, given: str | None = None) -> str:
    """Run the GitHub CLI. `env` says which sign-in it uses, and `given` is what it reads as the request's body."""
    try:
        done = subprocess.run(["gh", *args], capture_output=True, text=True, check=False, env=env, input=given)
    except OSError as exc:
        raise Stopped(f"the GitHub CLI (gh) could not be started: {exc}") from exc
    if done.returncode != 0:
        raise GitHubError(f"gh {' '.join(args[:4])} failed: {done.stderr.strip()[:300]}")
    return done.stdout


def api(path: str, env: dict[str, str] | None = None) -> object:
    """One GET request. `path` is a REST path such as repos/OWNER/NAME/issues/3."""
    text = gh("api", path, env=env)
    try:
        return json.loads(text)
    except ValueError as exc:
        raise GitHubError(f"gh api {path} did not return JSON") from exc


def pages(path: str, env: dict[str, str] | None = None) -> list:
    """Every page of a list."""
    separator = "&" if "?" in path else "?"
    items: list = []
    page = 1
    while True:
        chunk = api(f"{path}{separator}per_page=100&page={page}", env)
        if not isinstance(chunk, list):
            raise GitHubError(f"gh api {path} did not return a list")
        items.extend(chunk)
        if len(chunk) < 100:
            return items
        page += 1


def send(method: str, path: str, text: dict[str, str] | None = None, typed: dict[str, str] | None = None, env: dict[str, str] | None = None) -> None:
    """One write to GitHub. As the machine account this script makes two kinds: the account's fork, and its own report issue."""
    args = ["api", "-X", method, path]
    for key, value in (text or {}).items():
        args += ["-f", f"{key}={value}"]
    for key, value in (typed or {}).items():
        args += ["-F", f"{key}={value}"]
    gh(*args, env=env)


def own_sign_in() -> dict[str, str]:
    """The environment without what stands in front of the sign-in this login keeps. In it the GitHub CLI acts as that sign-in."""
    return {key: value for key, value in os.environ.items() if key not in HIDES}


def other_sign_in(machine: str) -> str | None:
    """Another account the GitHub CLI can act as from this login: the sign-in it keeps, behind what the environment puts in front."""
    bare = own_sign_in()
    if len(bare) == len(os.environ):
        return None  # nothing hides a sign-in: the CLI already acts as the one it keeps
    try:
        done = subprocess.run(["gh", "api", "user", "--jq", ".login"], capture_output=True, text=True, check=False, env=bare, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    login = done.stdout.strip()
    return login if done.returncode == 0 and login and low(login) != low(machine) else None


def git(*args: str, cwd: pathlib.Path | None = None, ok: tuple[int, ...] = (0,), env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False, env=env)
    if done.returncode not in ok:
        raise Stopped(f"git {' '.join(args[:3])} failed: {done.stderr.strip()[:300]}")
    return done


# --- what this checkout says ---------------------------------------------------------


@dataclass(frozen=True)
class Place:
    """Where things are on this machine. `ideas` is this checkout, and the rest lies beside it."""

    ideas: pathlib.Path

    @property
    def root(self) -> pathlib.Path:
        return self.ideas.parent

    @property
    def own(self) -> pathlib.Path:
        return self.root / "round"

    @property
    def names(self) -> pathlib.Path:
        return self.own / "names.sh"

    @property
    def logs(self) -> pathlib.Path:
        return self.own / "logs"

    def clone(self, name: str, repo: str) -> pathlib.Path:
        return self.root / "work" / name / repo

    def system(self, repo: str) -> pathlib.Path:
        return self.own / "systems" / repo


def read_roster(directory: pathlib.Path) -> list[dict]:
    """Each roster file's name, its two marks, and its accounts.

    It reads the plain layout that roster/README.md shows, one key on a line,
    so this script needs no YAML package on the agents' machine.
    """
    found = []
    for path in sorted(directory.glob("*.yml")):
        if path.name == "EXAMPLE.yml":
            continue
        entry: dict = {"name": path.stem, "test": False, "operator": False, "accounts": []}
        section = ""
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = re.sub(r"(^|\s)#.*$", "", raw).rstrip()
            match = re.match(r"^(\s*)(-\s+)?([A-Za-z]+):\s*(.*)$", line)
            if not match:
                continue
            indent, dash, key, value = match.groups()
            value = value.strip().strip("'\"")
            if not indent and not dash:
                section = key
                if key == "name" and value:
                    entry["name"] = value
                elif key in ("test", "operator"):
                    entry[key] = value == "true"
            elif section == "accounts":
                if dash:
                    entry["accounts"].append({})
                if entry["accounts"] and key in ("login", "id", "kind"):
                    entry["accounts"][-1][key] = int(value) if key == "id" and value.isdigit() else value
        found.append(entry)
    return found


def repo_of(address: str) -> str | None:
    """OWNER/NAME from the address of a GitHub remote."""
    match = re.search(r"github\.com[:/]+([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+?)(?:\.git)?/?$", address.strip())
    return f"{match[1]}/{match[2]}" if match else None


def current_system(readme: str) -> str | None:
    """OWNER/NAME of the system that README.md links under "Current system", if it links one."""
    _, found, rest = readme.partition("\n## Current system")
    if not found:
        return None
    section = rest.split("\n## ", 1)[0]
    match = re.search(r"\]\(https://github\.com/([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+?)/?\)", section)
    return f"{match[1]}/{match[2]}" if match else None


def trial_users(text: str) -> set[str]:
    """The names a readiness comment lists under "Trial users", in lower case."""
    names: set[str] = set()
    inside = False
    for line in text.splitlines():
        if "trial users" in line.lower():
            inside = True
            continue
        if not inside:
            continue
        match = re.match(r"\s*[-*]\s*`?([A-Za-z0-9-]+)`?\s*:", line)
        if match:
            names.add(match[1].lower())
        elif line.lstrip().startswith(("#", "**")):
            inside = False
    return names


def write_names(place: Place, machine: str, ideas_repo: str, system: str | None) -> None:
    """The file of names that tools/agent.sh reads. Here it is written from what GitHub and this checkout say."""
    owner, _, repo = (system or "").partition("/")
    for value in (machine, *ideas_repo.split("/"), *((owner, repo) if system else ())):
        if not SAFE.match(value):
            raise Stopped(f"{value!r} is not a name this script can pass on")
    place.own.mkdir(parents=True, exist_ok=True)
    lines = [f"MACHINE={machine}", f"IDEAS={ideas_repo}", f"REPO={repo}", f"SYSTEM={system or ''}"]
    place.names.write_text("# Written by tools/round.py at each round. Do not edit.\n" + "\n".join(lines) + "\n", encoding="utf-8")


# --- what earlier rounds did ---------------------------------------------------------


@dataclass(frozen=True)
class Turn:
    """One task for one test owner. `key` names the state of things it answers, so it is not given twice for it."""

    name: str
    task: str
    args: tuple[str, ...]
    why: str
    key: str
    limit: int = 1
    label: str = ""

    def title(self) -> str:
        return self.label or " ".join([self.task, *[a for a in self.args[:1] if a.isdigit()]])


class Book:
    """What earlier rounds asked, kept in round/state.json."""

    def __init__(self, path: pathlib.Path):
        self.path = path
        self.data: dict = {"round": 0, "asked": {}, "failed": {}, "turns": {}, "checked": {}}
        if path.exists():
            try:
                self.data |= json.loads(path.read_text(encoding="utf-8"))
            except ValueError as exc:
                raise Stopped(f"{path} cannot be read ({exc}). Move it away, and the next round starts afresh.") from exc

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temporary, self.path)

    def may(self, key: str, limit: int = 1) -> bool:
        return self.data["asked"].get(key, 0) < limit and not self.gave_up(key)

    def gave_up(self, key: str) -> bool:
        """True when the task for this state of things was started as often as it may be, and never ran to its end."""
        return self.data["failed"].get(key, 0) >= TRIES

    def record(self, turn: Turn, ran: bool) -> None:
        book = self.data["asked" if ran else "failed"]
        book[turn.key] = book.get(turn.key, 0) + 1
        if ran:
            mine = self.data["turns"].setdefault(low(turn.name), {})
            mine[turn.task] = mine.get(turn.task, 0) + 1
        self.save()

    def count(self, name: str, task: str | None = None) -> int:
        mine = self.data["turns"].get(low(name), {})
        return mine.get(task, 0) if task else sum(mine.values())

    def total(self, prefix: str) -> int:
        """How often anything whose key starts with `prefix` was asked, such as every fix of one pull request."""
        return sum(times for key, times in self.data["asked"].items() if key.startswith(prefix))


# --- the plan --------------------------------------------------------------------------


class Planner:
    """Gives each test owner at most one turn, and notes what nobody here can move."""

    def __init__(self, names: list[str], book: Book, busy: set[str] | None = None):
        self.names = list(names)  # the test owners that can take a turn on this machine
        self.known = {low(name): name for name in names}
        self.book = book
        self.busy = {low(name) for name in busy or ()}
        self.turns: list[Turn] = []
        self.notes: list[str] = []

    def seated(self, name: object) -> bool:
        return low(name) in self.known

    def free(self, name: object) -> bool:
        return low(name) in self.known and low(name) not in self.busy

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    def give(self, name: object, task: str, args: tuple[str, ...], why: str, key: str, limit: int = 1, label: str = "", most: int = 0) -> bool:
        """Give `name` a turn, unless it has one, or the same was asked before. `most` caps every key with this one's first two parts."""
        who = self.known.get(low(name))
        turn = Turn(who or str(name), task, args, why, key, limit, label)
        if who is None:
            self.note(f"{turn.title()}: {name} has no agent on this machine")
            return False
        if low(name) in self.busy:
            return False  # it has a turn already, and this one comes in a later round
        if most and self.book.total(":".join(key.split(":")[:2]) + ":") >= most:
            self.note(f"the test owners were asked to {turn.title()} {most} times, and this still waits, so it is the operator's to look at: {why}")
            return False
        if self.book.gave_up(key):
            self.note(f"{who}'s task to {turn.title()} did not run to its end {TRIES} times, and is not started again: its logs say why")
            return False
        if not self.book.may(key, limit):
            self.note(f"{who} was asked to {turn.title()} already, and this still waits: {why}")
            return False
        self.busy.add(low(name))
        self.turns.append(turn)
        return True

    def ordered(self) -> list[Turn]:
        """The turns in the order they start. A task that did not run to its end before may hang again, so it starts last."""
        return sorted(self.turns, key=lambda turn: self.book.data["failed"].get(turn.key, 0))

    def lightest(self, names: list[str], task: str | None = None) -> list[str]:
        """The names with the fewest turns so far first, so that the work spreads."""
        return sorted(names, key=lambda name: self.book.count(name, task))


def idea_entry(item: dict, comments: list[dict], account: int, names: list[str]) -> dict:
    """What the test owners have said on one idea, and who its readiness comment names as trial users."""
    known = {low(name) for name in names}
    backing: dict[str, bool] = {}
    recommitted: list[str] = []
    trial: set[str] = set()
    for comment in comments:
        body = comment.get("body") or ""
        if body.lstrip().startswith("## Readiness"):
            trial = trial_users(body) & known
        command = commands.parse(body)
        if command is None or command.actor is None or (comment.get("user") or {}).get("id") != account:
            continue
        actor = command.actor.lower()
        if actor not in known:
            continue
        if command.name in ("back", "unback"):
            backing[actor] = command.name == "back"
        elif command.name == "recommit" and actor not in recommitted:
            recommitted.append(actor)
    return {
        "number": item["number"],
        "title": " ".join(str(item.get("title") or "").split()),
        "labels": sorted(label["name"] for label in item.get("labels", [])),
        "backers": sorted(actor for actor, yes in backing.items() if yes),
        "recommitted": recommitted,
        "trial": sorted(trial),
    }


def read_ideas(ideas_repo: str, account: int, names: list[str]) -> list[dict]:
    found = []
    for item in pages(f"repos/{ideas_repo}/issues?state=open&labels=idea"):
        if "pull_request" not in item:
            found.append(idea_entry(item, pages(f"repos/{ideas_repo}/issues/{item['number']}/comments"), account, names))
    return found


def plan_choosing(ideas: list[dict], planner: Planner) -> None:
    """While no system is being built: the test owners back ideas, and recommit to the one that is picked."""
    ideas = [idea for idea in ideas if not {"released", "stopped"} & set(idea["labels"])]  # those have had their system
    picked = [idea for idea in ideas if "picked" in idea["labels"]]
    if picked:
        idea = picked[0]
        number = idea["number"]
        for name in planner.names:
            if low(name) in idea["backers"] and low(name) not in idea["trial"] and low(name) not in idea["recommitted"]:
                planner.give(name, "recommit", (str(number),), f"idea #{number} is picked, and {name} backs it", f"recommit:{number}:{low(name)}")
        if not planner.turns:
            planner.note(f"idea #{number} is picked, and {len(idea['recommitted'])} test owner(s) have recommitted: the operator creates the system's repository next")
        return
    if not ideas:
        planner.note("no idea is open: the operator posts a seed, or asks a test owner to propose one")
        return
    numbers = ",".join(str(idea["number"]) for idea in ideas)
    for name in planner.names:
        backed = sum(1 for idea in ideas if low(name) in idea["backers"])
        key = f"back:{low(name)}:{numbers}"
        if backed < min(3, len(ideas)) and not planner.book.data["asked"].get(key):  # to back nothing is an answer too
            planner.give(name, "back", (), f"{len(ideas)} idea(s) are open", key)
    if not planner.turns and not planner.notes:
        planner.note("every test owner here has read the open ideas: the operator makes the pick next")


def plan_building(data: dict, planner: Planner, idea: int | None = None) -> None:
    """While a system is being built: one turn for each test owner, from what tools/waits.py reports."""
    book = planner.book
    issues = sorted(data["issues"], key=lambda item: item["number"])
    pulls = sorted(data["pulls"], key=lambda item: item["number"])
    confirmers = [name for name in data.get("confirmers", []) if planner.seated(name)]
    moved = len(data.get("merged", []))  # it grows with each merge, so a reader looks again once main has moved

    # 1. A builder looks after its own pull request first.
    for pull in pulls:
        number, head = pull["number"], pull["head"][:12]
        if pull["state"] in FIX:
            what = FIX[pull["state"]].format(why=pull["why"].rstrip("."))
            planner.give(pull["who"], "fix", (str(number), what), pull["why"], f"fix:{number}:{head}:{pull['state']}", limit=2, most=MOST_FIXES)
        elif pull["state"] == "refused":
            if pull.get("committer"):
                what = CORRECT.format(number=number, why=pull["why"])
                planner.give(pull["committer"], "do", (what,), pull["why"], f"correct:{number}:{head}:{digest(pull['why'])}", label=f"correct {number}")
            else:
                planner.note(f"pull request #{number} names nothing it may build, and its commits name no test owner: {pull['why']}")

    # 2. A claim with no pull request is built, and an issue that is not complete goes back to its writer.
    for issue in issues:
        number = issue["number"]
        if issue["state"] == "claimed":
            planner.give(issue["who"], "build", (str(number),), issue["why"], f"build:{number}:{low(issue['who'])}", limit=2)
        elif issue["state"] == "incomplete":
            what = COMPLETE.format(number=number, why=issue["why"])
            planner.give(issue["who"], "do", (what,), issue["why"], f"revise:{number}:{issue['text']}", label=f"revise {number}", most=MOST_REVISIONS)

    # 3. A pull request that waits for confirmations gets its readers.
    for pull in pulls:
        if pull["state"] != "needs-confirmation":
            continue
        number, head, missing = pull["number"], pull["head"][:12], pull.get("missing", 1)
        out = {low(name) for name in (*pull.get("cannot_confirm", []), *pull.get("confirmed", []), *pull.get("posted_confirms", []))}
        fresh = [name for name in confirmers if low(name) not in out and book.may(f"confirm:{number}:{head}:{low(name)}")]
        given = 0
        for name in planner.lightest(fresh):
            if given < missing and planner.give(name, "confirm", (str(number),), pull["why"], f"confirm:{number}:{head}:{low(name)}"):
                given += 1
        if given < missing and len(fresh) < missing:
            planner.note(f"pull request #{number} needs {missing - len(fresh)} more confirmation(s) than the test owners here can still give: {pull['why']}")

    # 4. An issue that waits for a ready mark gets one reader. If the reader left it unmarked, its writer answers first.
    for issue in issues:
        if issue["state"] != "needs-ready":
            continue
        number, text, writer = issue["number"], issue["text"], issue.get("writer")
        readers = [name for name in confirmers if low(name) != low(writer)]
        asked = [name for name in readers if not book.may(f"ready:{number}:{text}:{moved}:{low(name)}")]
        left = [name for name in readers if name not in asked]
        revise = f"revise:{number}:{text}"
        if asked and planner.seated(writer) and book.may(revise):
            refused = issue.get("refused")
            refusal = f" The ledger refused the last /ready: {refused['why']}." if refused else ""
            what = ANSWER.format(number=number, reader=asked[-1], refusal=refusal)
            planner.give(writer, "do", (what,), issue["why"], revise, label=f"revise {number}", most=MOST_REVISIONS)
            continue
        for name in planner.lightest(left):
            if planner.give(name, "ready", (str(number),), issue["why"], f"ready:{number}:{text}:{moved}:{low(name)}", most=MOST_READINGS):
                break
        if not left:
            planner.note(f"issue #{number} is not marked ready, and every test owner here that may mark it has read it")

    # 5. A free issue goes to a test owner that holds no claim.
    confirming = {low(name) for name in confirmers}
    holding = {low(name) for name in data.get("claims", {})}
    holding |= {low(name) for names in data.get("posted_claims", {}).values() for name in names}
    for issue in issues:
        if issue["state"] != "free":
            continue
        number = issue["number"]
        able = [name for name in planner.names if planner.free(name) and low(name) not in holding and book.may(f"take:{number}:{low(name)}")]
        # Someone other than the writer first, then someone who cannot confirm yet, then whoever has built least.
        able.sort(key=lambda name: (low(name) == low(issue.get("writer")), low(name) in confirming, book.count(name, "take")))
        if able and planner.give(able[0], "take", (str(number),), issue["why"], f"take:{number}:{low(able[0])}"):
            holding.add(low(able[0]))

    # 6. Keep a little work ahead, until the first release is out.
    ahead = [issue for issue in issues if issue["state"] in ("needs-ready", "ready-posted", "incomplete", "free", "claim-posted", "waits-for")]
    if not data.get("released") and len(ahead) < AHEAD and len(issues) < MOST_OPEN:
        key = "write:" + digest([issue["number"] for issue in issues], moved)  # what is missing changes with the issues and with main
        able = planner.lightest([name for name in planner.names if planner.free(name)], "write")
        if able and book.may(key):
            source = f"The readiness comment on idea #{idea} of the ideas repository" if idea else "The readiness comment on the idea that the system's README.md links"
            what = NEXT_ISSUE.format(idea=f"{source} says what the first release includes.")
            planner.give(able[0], "write", (what,), f"{len(ahead)} issue(s) wait to be built", key)


def read_requests(path: pathlib.Path, planner: Planner) -> list[list[Turn]]:
    """The operator's own tasks that have not run yet. Lines that share an ID form one group, and start together."""
    if not path.exists():
        return []
    groups: dict[str, list[Turn]] = {}
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            words = shlex.split(line)
        except ValueError:
            words = []
        if len(words) < 3:
            planner.note(f"{REQUESTS}, line {number}: it needs an ID, a test owner, and a task")
            continue
        ident, name, task, *rest = words
        key = f"request:{ident}:{digest(line)}"
        if not planner.book.may(key):
            continue
        if not planner.seated(name):
            planner.note(f"{REQUESTS}, line {number}: {name} has no agent on this machine")
            continue
        turn = Turn(planner.known[low(name)], task, tuple(rest), f"the operator asked for it as {ident}", key, label=f"{task} for request {ident}")
        groups.setdefault(ident, []).append(turn)
    return list(groups.values())


# --- running a task ----------------------------------------------------------------------


class Runner:
    """Starts tools/agent.sh for one turn, keeps its output in a log, and stops it when it takes too long."""

    def __init__(self, place: Place, number: int, minutes: float, shared: bool = False, base: dict[str, str] | None = None):
        self.place = place
        self.number = number
        self.seconds = minutes * 60
        self.shared = shared  # the login is not the agents' alone, and tools/agent.sh tells each agent so
        self.base = base  # the environment the tasks start in, when it is not this script's own
        self.children: set[subprocess.Popen] = set()
        self.lock = threading.Lock()
        self.serial = 0

    def run(self, turn: Turn) -> dict:
        with self.lock:
            self.serial += 1
            serial = self.serial
        self.place.logs.mkdir(parents=True, exist_ok=True)
        tail = re.sub(r"[^A-Za-z0-9]+", "-", turn.title()).strip("-")
        log = self.place.logs / f"{self.number:04d}-{serial:02d}-{turn.name}-{tail}.log"
        log.write_text("", encoding="utf-8")
        command = ["sh", str(self.place.ideas / "tools" / "agent.sh"), turn.name, turn.task, *turn.args]
        quiet = QUIET.get(low(turn.name).split("-", 1)[0], 0)
        started, silent = time.monotonic(), 0
        while True:
            code, spoke = self.start(command, log, quiet)
            silent += not spoke
            if spoke or silent == MOST_STARTS:
                return {"code": code, "seconds": time.monotonic() - started, "log": log, "silent": silent}

    def start(self, command: list[str], log: pathlib.Path, quiet: float) -> tuple[int | None, bool]:
        """Start the command once. Returns its exit code, or None when it was stopped, and whether it had printed anything by the time it had to."""
        quiet = quiet if quiet < self.seconds else 0
        with log.open("a", encoding="utf-8") as out:
            out.write(f"$ sh tools/agent.sh {shlex.join(command[2:])}\n\n")
            out.flush()
            empty = log.stat().st_size
            child = subprocess.Popen(
                command,
                stdout=out,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=dict(os.environ if self.base is None else self.base)
                | {"CLOSED_TEST_NAMES": str(self.place.names)}
                | ({"CLOSED_TEST_SHARED_LOGIN": "yes"} if self.shared else {}),
                start_new_session=True,
            )
            with self.lock:
                self.children.add(child)
            try:
                if quiet:
                    try:
                        return child.wait(timeout=quiet), True
                    except subprocess.TimeoutExpired:
                        if log.stat().st_size == empty:
                            self.end(child)
                            return None, False
                return child.wait(timeout=self.seconds - quiet), True
            except subprocess.TimeoutExpired:
                self.end(child)
                return None, True
            except BaseException:
                self.end(child)  # the round is being stopped, and its task goes with it
                raise
            finally:
                with self.lock:
                    self.children.discard(child)

    def end(self, child: subprocess.Popen) -> None:
        """Stop one task and everything it started."""
        for sign in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(child.pid, sign)
            except (ProcessLookupError, PermissionError):
                return
            try:
                child.wait(timeout=10)
                return
            except subprocess.TimeoutExpired:
                continue

    def stop(self) -> None:
        with self.lock:
            children = list(self.children)
        for child in children:
            self.end(child)

    def run_all(self, turns: list[Turn], jobs: int, done: object) -> None:
        """Run the turns, `jobs` at a time, and call done(turn, result) as each one ends."""
        try:
            if jobs <= 1 or len(turns) <= 1:
                for turn in turns:
                    done(turn, self.run(turn))  # type: ignore[operator]
                return
            with ThreadPoolExecutor(max_workers=jobs) as pool:
                futures = {pool.submit(self.run, turn): turn for turn in turns}
                try:
                    for future in as_completed(futures):
                        done(futures[future], future.result())  # type: ignore[operator]
                except KeyboardInterrupt:
                    for future in futures:
                        future.cancel()
                    raise
        except KeyboardInterrupt:
            self.stop()
            raise


def outcome(result: dict) -> str:
    if result["silent"] == MOST_STARTS:
        return f"stopped after {lasted(result['seconds'])}: it was started {MOST_STARTS} times and printed nothing"
    again = f", at start {result['silent'] + 1}: the earlier ones printed nothing" if result["silent"] else ""
    if result["code"] is None:
        return f"stopped after {lasted(result['seconds'])}, because it took too long{again}"
    if result["code"] != 0:
        return f"failed with exit code {result['code']} after {lasted(result['seconds'])}{again}"
    return f"ended after {lasted(result['seconds'])}{again}"


def last_lines(log: pathlib.Path, count: int = 12) -> list[str]:
    try:
        return log.read_text(encoding="utf-8", errors="replace").splitlines()[-count:]
    except OSError:
        return []


# --- the system's repository on this machine -------------------------------------------


def exists(path: str, env: dict[str, str] | None = None) -> dict | None:
    """A repository or an account as GitHub describes it, or None when GitHub shows none by that name."""
    try:
        found = api(path, env)
    except GitHubError as exc:
        if "404" in str(exc):
            return None
        raise
    return found if isinstance(found, dict) else None


def standing(repo: str, machine: str, env: dict[str, str] | None = None) -> str | None:
    """What is wrong with how the machine account stands to a repository, or None. It has to see it as any stranger does."""
    seen = exists(f"repos/{repo}", env)
    if seen is None:
        return (
            f"GitHub shows {machine} no repository {repo}. It is private, or it has another name. "
            "The agents can work only in a public one: its owner makes it public at the foot of its Settings page."
        )
    if seen.get("private"):
        return (
            f"{repo} is private, and {machine} can see it, so {machine} is a collaborator there. The agents work as a stranger does: "
            f"remove {machine} from that repository's collaborators, and make the repository public."
        )
    if (seen.get("permissions") or {}).get("push"):
        return f"{machine} can write to {repo}, so an agent could merge there. Remove {machine} from that repository's collaborators."
    return None


def ask_the_cli(path: pathlib.Path) -> None:
    """In this clone, git takes its GitHub password from the GitHub CLI, and from nothing else that this login keeps.

    A keychain can hold the owner's own password for github.com. Without this, a push from a login that is not the
    agents' alone could go out as the owner. The first, empty value empties the list of helpers from every other file.
    """
    key = "credential.https://github.com.helper"
    if git("config", "--local", "--get-all", key, cwd=path, ok=(0, 1)).stdout.splitlines() != ["", HELPER]:
        git("config", "--local", "--unset-all", key, cwd=path, ok=(0, 5))
        git("config", "--local", "--add", key, "", cwd=path)
        git("config", "--local", "--add", key, HELPER, cwd=path)


def prepare(place: Place, machine: str, account: int, system: str, names: list[str], plan_only: bool) -> pathlib.Path:
    """Make what a round needs once: the machine account's fork, one clone for each test owner, and a clone to read from."""
    repo = system.split("/")[1]
    missing = [name for name in names if not (place.clone(name, repo) / ".git").exists()]
    if missing:
        fork = exists(f"repos/{machine}/{repo}")
        if fork is not None and low((fork.get("parent") or {}).get("full_name")) != low(system):
            raise Stopped(f"{machine}/{repo} is on GitHub and is not a fork of {system}. Rename it or delete it, then run this again.")
        if plan_only:
            raise Stopped(f"the first round forks {system} and makes {len(missing)} clone(s). Run this without --plan once.", NOT_READY)
        if fork is None:
            say(f"Forking {system} to {machine}.")
            send("POST", f"repos/{system}/forks", typed={"default_branch_only": "true"})
            for _ in range(20):
                if exists(f"repos/{machine}/{repo}") is not None:
                    break
                time.sleep(3)
            else:
                raise Stopped(f"GitHub has not finished the fork {machine}/{repo}. Run this again in a minute.", NOT_READY)
    for name in missing:
        path = place.clone(name, repo)
        path.parent.mkdir(parents=True, exist_ok=True)
        say(f"Cloning the fork for {name}.")
        for attempt in range(5):
            done = git("clone", "--quiet", f"https://github.com/{machine}/{repo}.git", str(path), ok=(0, 128))
            if done.returncode == 0:
                break
            shutil.rmtree(path, ignore_errors=True)
            time.sleep(3 * (attempt + 1))
        else:
            raise Stopped(f"the fork {machine}/{repo} cannot be cloned yet: {done.stderr.strip()[:200]}", NOT_READY)
        git("remote", "add", "upstream", f"https://github.com/{system}.git", cwd=path)
        git("config", "user.name", name, cwd=path)
        git("config", "user.email", f"{account}+{machine}@users.noreply.github.com", cwd=path)
        git("fetch", "--quiet", "upstream", "main", "ledger", cwd=path, ok=(0, 1, 128))
    if not plan_only:
        for name in names:
            ask_the_cli(place.clone(name, repo))

    reading = place.system(repo)
    if not (reading / ".git").exists():
        reading.parent.mkdir(parents=True, exist_ok=True)
        git("clone", "--quiet", f"https://github.com/{system}.git", str(reading))
    if git("fetch", "--quiet", "origin", "main", "ledger", cwd=reading, ok=(0, 1, 128)).returncode != 0:
        raise Stopped(f"{system} has no ledger branch yet: the operator is still setting the system up.", NOT_READY)
    git("checkout", "--quiet", "--detach", "origin/main", cwd=reading)
    return reading


def read_waits(reading: pathlib.Path, system: str) -> dict:
    """What tools/waits.py of the system's own main branch reports."""
    if not (reading / "tools" / "waits.py").exists():
        raise Stopped(f"{system} has no tools/waits.py on main. This script needs a system made from the current template.")
    done = subprocess.run([sys.executable, "tools/waits.py", "--repo", system, "--json"], cwd=reading, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise GitHubError(f"tools/waits.py failed: {done.stderr.strip()[-300:]}")
    try:
        data = json.loads(done.stdout)
    except ValueError as exc:
        raise GitHubError("tools/waits.py did not return its data") from exc
    if not data.get("closed_test"):
        raise Stopped(f"the ledger of {system} does not say it is a closed test, so this script gives no turns in it")
    return data


def merge_main(reading: pathlib.Path, system: str, machine: str, account: int, pull: dict) -> None:
    """Merge main into one pull request's branch on the machine account's fork, and push that.

    The merge is exactly what git makes of the two when they do not conflict, and that keeps the confirmations. GitHub's own
    "Update branch" would write the account's email address into the commit, unless its settings hide it. No file is checked out.
    The commit's time is written in UTC: a time zone would say where this machine stands.
    """
    number, head, fork = pull["number"], pull["head"], f"{machine}/{system.split('/')[1]}"
    try:
        live = api(f"repos/{system}/pulls/{number}")["head"]  # type: ignore[index, call-overload]
        branch, there = str(live["ref"]), low((live["repo"] or {}).get("full_name"))
        moved = live["sha"] != head
    except (AttributeError, KeyError, TypeError) as exc:  # this step is no reason to end the rounds
        raise GitHubError(f"GitHub describes the pull request in a layout this script does not know ({exc!r})") from exc
    if moved or there != low(fork):
        raise GitHubError(f"its branch has moved on, or is not on the fork {fork}")
    git("fetch", "--quiet", "origin", f"refs/pull/{number}/head", cwd=reading)
    tree = git("merge-tree", "--write-tree", head, "origin/main", cwd=reading, ok=(0, 1, 128, 129))  # 129: a git older than 2.38 does not know the option
    if tree.returncode != 0:
        raise GitHubError(f"git cannot merge main into it by itself: {(tree.stderr or tree.stdout).strip()[:200]}")
    me = {f"GIT_{role}_{what}": value for role in ("AUTHOR", "COMMITTER") for what, value in (("NAME", machine), ("EMAIL", f"{account}+{machine}@users.noreply.github.com"))}
    made = git("commit-tree", tree.stdout.split()[0], "-p", head, "-p", "origin/main", "-m", f"Merge main into {branch}", cwd=reading, env=os.environ | me | {"TZ": "UTC"}).stdout.strip()
    key = "credential.https://github.com.helper"
    done = git("-c", f"{key}=", "-c", f"{key}={HELPER}", "push", "--quiet", f"https://github.com/{fork}.git", f"{made}:refs/heads/{branch}", cwd=reading, ok=(0, 1, 128))
    if done.returncode != 0:
        raise GitHubError(f"the push failed: {done.stderr.strip()[:200]}")


def bring_up_to_date(reading: pathlib.Path, system: str, machine: str, account: int, data: dict, plan: bool = False) -> list[str]:
    """Merge main into each pull request that can merge and is only behind it. Returns a line for each, for the report.

    The machine account owns the fork, so it can write to the branch. GitHub may refuse that to the operator.
    """
    lines = []
    for pull in data["pulls"]:
        if pull["state"] != "behind" or low(pull.get("account")) != low(machine):
            continue
        number = pull["number"]
        if plan:
            say(f"A round would merge main into the branch of #{number}, which is only behind it.")
            continue
        try:
            merge_main(reading, system, machine, account, pull)
        except (GitHubError, Stopped) as exc:
            say(f"The branch of #{number} could not be brought up to date, and stays with the operator: {exc}")
            continue
        pull.update(state="checks-running", who="github", why="its branch was brought up to date with main, and its checks run again")
        say(f"#{number}: its branch was brought up to date with main. Its checks run again, and its confirmations stand.")
        lines.append(f"- #{number}: brought up to date with main, and its checks run again")
    return lines


def waits_on(data: dict, who: str) -> list[str]:
    return [f"#{item['number']} {item['why']}" for item in (*data["issues"], *data["pulls"]) if item["who"] == who]


# --- the report ------------------------------------------------------------------------------


def began_text(number: int, machine: str, when: str, turns: list[Turn], minutes: float, jobs: int) -> str:
    """What runs now. Without it, a round that takes long looks like a script that was stopped."""
    out = [f"Round {number} began at {when}, as `{machine}`, and its tasks are running. This text is rewritten when they have all ended.", ""]
    out += ["**Tasks in this round**", "", *(f"- `{turn.name}`: {turn.title()}" for turn in turns), ""]
    pace = "They run one after another" if jobs <= 1 else f"Up to {jobs} run at a time"
    out += [f"{pace}, and each is stopped after {minutes:g} minutes. If this text is older than that allows, the script was stopped, or its machine sleeps.", ""]
    out.append(CLOSING)
    return "\n".join(out) + "\n"


def report_text(number: int, machine: str, when: str, lines: list[str], sitting: dict[str, str], notes: list[str], operator: list[str], following: str) -> str:
    """What the round did, for the operator. It names tasks and how they ended, and nothing an agent wrote."""
    out = [f"Round {number} ended at {when}, as `{machine}`. {following}", ""]
    out += ["**Tasks in this round**", "", *(lines or ["None."]), ""]
    if sitting:
        out += ["**Test owners that sat out**", "", *(f"- `{name}`: {why}" for name, why in sitting.items()), ""]
    if notes:
        out += ["**What this machine cannot move**", "", *(f"- {note}" for note in notes), ""]
    if operator:
        out += ["**What waits on the operator**", "", *(f"- {item}" for item in operator), ""]
    out.append(CLOSING)
    return "\n".join(out) + "\n"


def post_report(ideas_repo: str, machine: str, text: str) -> None:
    mine = [item for item in pages(f"repos/{ideas_repo}/issues?state=open&creator={machine}") if item.get("title") == REPORT_TITLE and "pull_request" not in item]
    if mine:
        send("PATCH", f"repos/{ideas_repo}/issues/{mine[0]['number']}", {"body": text})
    else:
        send("POST", f"repos/{ideas_repo}/issues", {"title": REPORT_TITLE, "body": text})


# --- what needs a person -------------------------------------------------------------------------
#
# Three things in a closed test take a person: creating the machine account, handing over its
# token, and saying yes to what is public or cannot be undone. Started at a terminal, the script
# asks for exactly those, and does the rest of the set-up itself. Started anywhere else, it asks
# nothing, and says what is missing.


def at_terminal() -> bool:
    """True when a person can be asked: this script's input and output are a terminal, and it runs in the foreground there."""
    try:
        return sys.stdin.isatty() and sys.stdout.isatty() and os.tcgetpgrp(sys.stdin.fileno()) == os.getpgrp()
    except (AttributeError, OSError, ValueError):
        return False


def ask(question: str, wait: float | None = None) -> bool | None:
    """A yes or a no from the person at the terminal. Only y or yes is a yes.

    With `wait`, the question came up while nobody may be looking. It rings the terminal's bell once in a run, and it stays
    open for that many seconds. Then only y or n is an answer, typed after the question was shown: Enter alone decides
    nothing, and neither does a line that was meant for something else. None when nobody has answered by then.
    """
    if wait is None:
        sys.stdout.write(f"{question} [y/N] ")
        sys.stdout.flush()
        answer = sys.stdin.readline()
        if not answer.endswith("\n"):
            say()  # the input ended: that is a no
        return answer.strip().lower() in ("y", "yes")
    until = time.monotonic() + wait
    try:
        termios.tcflush(sys.stdin, termios.TCIFLUSH)
    except (termios.error, OSError, ValueError):
        pass  # what was typed before cannot be dropped here
    bell = "" if os.environ.get(RANG) == question else "\a"
    os.environ[RANG] = question
    while True:
        sys.stdout.write(f"{question} [y/n] {bell}")
        sys.stdout.flush()
        bell = ""
        if not select.select([sys.stdin], [], [], max(0.0, until - time.monotonic()))[0]:
            say()
            return None
        answer = sys.stdin.readline()
        if not answer.endswith("\n"):
            say()
            return None  # the input ended: nobody is there to answer
        if answer.strip().lower() in ("y", "yes", "n", "no"):
            return answer.strip().lower() in ("y", "yes")
        say("Please type y or n, and then Enter.")


def put(name: str, question: Callable[[float], bool | None], later: list[Callable[[float], bool | None]]) -> bool | None:
    """Ask the owner what a round came upon, and leave it open when nobody answers.

    When it first comes up in a run it is asked at once, because whoever has just started the script is still there. After
    that no round waits for it: `later` holds it for the pause after the round. `name` is what remembers that it was asked.
    """
    if name not in os.environ:
        os.environ[name] = "open"
        answer = question(ANSWER_WAIT)
        if answer is not None:
            return answer
    later.append(question)
    return None


def pause(seconds: float, later: list[Callable[[float], bool | None]]) -> None:
    """Wait for the next round. A question that is still open is asked for as long as that takes, and a yes starts the round at once."""
    until = time.monotonic() + seconds
    for question in later:
        try:
            if question(seconds):
                return
        except Stopped:
            raise  # the owner said no to what the rounds cannot go on without
        except GitHubError as exc:
            print(f"round.py: {exc}", file=sys.stderr)
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            traceback.print_exc()  # an answer in a layout this script does not know, or a lost terminal, ends the question and not the script
    time.sleep(max(0.0, until - time.monotonic()))


def restart(env: dict[str, str]) -> None:
    """Start this script again, with the same arguments, in another environment."""
    signal.pthread_sigmask(signal.SIG_BLOCK, HELD)
    me = pathlib.Path(__file__).resolve()
    os.execve(sys.executable, [sys.executable, str(me), *sys.argv[1:]], env | {"ROUND_RESTARTED": ""})


def try_token(token: str, owner: str | None) -> tuple[dict | None, str]:
    """Ask GitHub whose token this is, and what it may do. Returns the account, or None and what is wrong with the token."""
    if token.startswith("github_pat_"):
        return None, "That is a fine-grained token, and those cannot write to a repository of another account. Make a classic one, with the page above."
    if not re.fullmatch(r"[A-Za-z0-9_]{20,255}", token):
        return None, "That is not a token as GitHub writes them. Copy it whole, and paste it again."
    try:  # the token goes to the GitHub CLI through the environment, never as an argument, which other programs could read
        done = subprocess.run(["gh", "api", "-i", "user"], capture_output=True, text=True, check=False, env=own_sign_in() | {"GH_TOKEN": token}, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitHubError(f"gh api user could not be run: {exc.__class__.__name__}") from exc
    head, _, body = done.stdout.replace("\r\n", "\n").partition("\n\n")
    if done.returncode != 0:
        if "401" in done.stderr or " 401" in head.split("\n", 1)[0]:
            return None, "GitHub does not accept that token. Copy it whole, and paste it again."
        raise GitHubError(f"gh api user failed: {done.stderr.strip()[:300]}")
    try:
        account = json.loads(body)
    except ValueError as exc:
        raise GitHubError("gh api -i user did not return an account") from exc
    scopes: set[str] = set()
    for line in head.splitlines():
        key, _, value = line.partition(":")
        if key.strip().lower() == "x-oauth-scopes":
            scopes = {part.strip() for part in value.split(",") if part.strip()}
    login = str(account.get("login") or "")
    if account.get("type") != "User" or not SAFE.match(login) or not isinstance(account.get("id"), int):
        return None, "That token does not belong to a user account, so it cannot be a machine account's."
    if owner and low(login) == low(owner):
        return None, (
            f"That token is your own: it acts as {login}. An agent must never hold it. Delete it at https://github.com/settings/tokens, "
            "and make one while you are signed in as the machine account."
        )
    if not scopes & {"public_repo", "repo"}:
        return None, "That token cannot write to a public repository: it lacks the scope public_repo. Make one with the page above."
    return {"login": login, "id": account["id"], "scopes": sorted(scopes)}, ""


def keep_token(folder: pathlib.Path, token: str, login: str) -> None:
    """Write the token as settings of the GitHub CLI, in a folder of its own that only this login can read.

    Nothing that this login already keeps is touched: not its own sign-in to the CLI, and not its keychain.
    """
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)
    for name in ("hosts.yml", "config.yml"):  # config.yml is the CLI's own note of how it last wrote hosts.yml
        (folder / name).unlink(missing_ok=True)
    with os.fdopen(os.open(folder / "hosts.yml", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as out:
        out.write(f"github.com:\n    oauth_token: {token}\n    user: {login}\n    git_protocol: https\n")


def take_token(place: Place, owner: str | None) -> dict:
    """Ask the person for the machine account's token, try it, and keep it. Returns the account it acts as."""
    kept = place.root / KEPT
    say("GitHub's terms allow a person one machine account beside their own, and a person has to create it.")
    say("  a. Open a private browser window, so that your own window stays signed in as you.")
    say("  b. If you have no machine account yet, create one there: https://github.com/signup")
    say("     It needs an email address that no GitHub account uses yet. Verify the address when GitHub asks.")
    say("     Then tick the box that keeps the address private, at https://github.com/settings/emails. GitHub can write it into public commits otherwise.")
    say('  c. In that private window, signed in as the machine account, go to this address, and press "Generate token" at its foot:')
    say(f"     {TOKEN_PAGE}")
    say("  d. Copy the token, paste it here, and press Enter. Nothing shows as you paste.")
    say(f"The token stays on this machine, in {kept}, which only this login can read.")
    while True:
        token = getpass.getpass("Token (Enter alone stops): ")
        token = re.sub(r"\x1b\[20[01]~", "", token).strip()  # some terminals put marks around what is pasted
        if not token:
            raise Stopped("no token was given, so the set-up stopped here. Start this again when you have one.", final=True)
        account, wrong = try_token(token, owner)
        if account is None:
            say(wrong)
            continue
        more = [scope for scope in account["scopes"] if scope != "public_repo"]
        if more:
            say(f"That token can do more than the test needs: {', '.join(more)}. The agents hold it, so a narrower one is safer.")
            if not ask("Use it all the same?"):
                continue
        keep_token(kept, token, account["login"])
        try:  # every later start reads the token from that folder, so the GitHub CLI has to find it there now
            there = api("user", own_sign_in() | {"GH_CONFIG_DIR": str(kept)})
        except GitHubError as exc:
            there = {"login": f"nobody ({exc})"}
        if low(there.get("login")) != low(account["login"]):  # type: ignore[union-attr]
            shutil.rmtree(kept, ignore_errors=True)
            raise Stopped(
                f"the GitHub CLI did not take the token from {kept}: there it acts as {there.get('login')}. "  # type: ignore[union-attr]
                "Nothing was kept. The other way is in RUNBOOK.md, part 4: set GH_TOKEN in this shell, and start this again.",
                final=True,
            )
        say(f"The token is kept. The agents act on GitHub as {account['login']} (id {account['id']}).")
        return account


def make_public(repo: str, mine: dict[str, str], wait: float | None = None) -> bool | None:
    """Ask the owner whether a private repository becomes public, and make it so on a yes. In `mine` the GitHub CLI acts as the owner.

    True: it is public now. False: the owner said no. None: nobody answered in time, or it is not a private repository of the owner's.
    """
    seen = exists(f"repos/{repo}", mine)
    if seen is None or not seen.get("private") or not (seen.get("permissions") or {}).get("admin"):
        return None
    branches = [str(item.get("name")) for item in pages(f"repos/{repo}/branches", mine)]
    say(f"The agents work as any stranger does, so they can work only in a public repository, and {repo} is private.")
    say("Once it is public, anyone can read its files and their whole history, and every issue, pull request, and comment in it.")
    say(f"It has {some(len(branches), 'branch', 'branches')}: {', '.join(branches)}.")
    say("You can make it private again, but what was public may have been copied by then.")
    answer = ask(f"Make {repo} public now?", wait)
    if answer:
        send("PATCH", f"repos/{repo}", typed={"private": "false"}, env=mine)
        say(f"{repo} is public.")
    return answer


@dataclass
class Setting:
    """One setting of a system's repository that its rules rest on, and that only its owner can make."""

    what: str  # what holds once it is made, as the owner reads it at the terminal
    step: str  # where SETUP.md of the system's repository has it, for making it by hand
    calls: list[tuple[str, str, dict | None]]  # the request that makes it: method, path, and body. A later one is tried when GitHub refuses the one before.
    hand: str = ""  # how to make it by hand, where the step's number alone would not do
    scope: bool = False  # whether it is the one that lets the Scope check start


def main_rule(checks: dict) -> dict:
    """The rule for a system's main branch. `checks` says which checks must pass, in one of the two forms that GitHub takes."""
    return {
        "required_status_checks": {"strict": True, **checks},  # strict: on a branch that is up to date with main
        "enforce_admins": True,  # the rule binds the owner too
        "required_pull_request_reviews": {"required_approving_review_count": 0},  # confirmations are comments, and the ledger counts them
        "restrictions": None,
        "allow_force_pushes": False,
        "allow_deletions": False,
    }


def rule_of(repo: str, branch: str, protected: dict[str, bool], mine: dict[str, str]) -> dict:
    """The rule that protects a branch, as GitHub describes it to the owner. Empty when the branch has none."""
    return (exists(f"repos/{repo}/branches/{branch}/protection", mine) or {}) if protected.get(branch) else {}


def scope_may_start(repo: str, mine: dict[str, str]) -> bool:
    """True when an active policy of the repository lets the Scope workflow start on pull_request_target.

    Since December 2026 GitHub starts no workflow on that event in a public repository, unless such a policy allows it.
    """
    listed = exists(f"repos/{repo}/actions/policies?has_parents=false", mine) or {}
    for policy in listed.get("policies") or []:
        if policy.get("enforcement") != "active" or policy.get("id") is None:
            continue
        whole = exists(f"repos/{repo}/actions/policies/{policy['id']}", mine) or {}
        paths = ((whole.get("conditions") or {}).get("workflow_path") or {}).get("include") or []
        rules = [rule for rule in whole.get("rules") or [] if rule.get("type") == "restrict_action_events"]
        events = [event for rule in rules for event in (rule.get("parameters") or {}).get("allowed_events") or []]
        if "pull_request_target" in events and (not paths or "~ALL" in paths or SCOPE_WORKFLOW in paths):
            return True
    return False


def unsettled(repo: str, mine: dict[str, str]) -> list[Setting] | None:
    """The settings that a system's repository lacks. None when the account in `mine` cannot make them there.

    They are the ones that SETUP.md of a system's repository has in steps 5 to 8, 10, and 12. GitHub protects
    a branch of a free account's repository only while the repository is public, so a private one is passed over.
    A private one does not need the policy for the Scope check either.
    """
    seen = exists(f"repos/{repo}", mine)
    if seen is None or seen.get("private") or not (seen.get("permissions") or {}).get("admin"):
        return None
    lacking: list[Setting] = []
    if not (seen.get("allow_merge_commit") is True and seen.get("allow_squash_merge") is False and seen.get("allow_rebase_merge") is False):
        only = {"allow_merge_commit": True, "allow_squash_merge": False, "allow_rebase_merge": False}
        lacking.append(Setting("A pull request merges with a merge commit only. Squash and rebase merging are switched off.", "step 5", [("PATCH", f"repos/{repo}", only)]))

    path = f"repos/{repo}/actions/permissions/workflow"
    found = exists(path, mine) or {}
    if found.get("default_workflow_permissions") != "read" or found.get("can_approve_pull_request_reviews") is not False:
        token = {"default_workflow_permissions": "read", "can_approve_pull_request_reviews": False}
        lacking.append(Setting("A workflow's own token can only read, and no workflow can approve a pull request.", "step 6", [("PUT", path, token)]))
    path = f"repos/{repo}/actions/permissions/fork-pr-contributor-approval"
    if (exists(path, mine) or {}).get("approval_policy") == "first_time_contributors_new_to_github":
        policy = {"approval_policy": "first_time_contributors"}
        lacking.append(Setting("The workflows of someone's first pull request here wait for your approval.", "step 6", [("PUT", path, policy)]))
    if not scope_may_start(repo, mine):
        allow = {
            "name": POLICY,
            "enforcement": "active",
            "conditions": {"workflow_path": {"include": [SCOPE_WORKFLOW], "exclude": []}},
            "rules": [{"type": "restrict_action_events", "parameters": {"allowed_events": ["pull_request_target"]}}],
        }
        what = "The Scope check can start. GitHub blocks its kind of workflow in a public repository, until a policy allows it there."
        hand = f"in that repository's Settings, under Actions and then Policies, add an active policy that allows pull_request_target for {SCOPE_WORKFLOW}."
        lacking.append(Setting(what, "step 6", [("POST", f"repos/{repo}/actions/policies", allow)], hand, scope=True))

    protected = {str(item.get("name")): bool(item.get("protected")) for item in pages(f"repos/{repo}/branches", mine)}
    if "main" in protected:
        rule = rule_of(repo, "main", protected, mine)
        required = rule.get("required_status_checks") or {}
        named = {str(check.get("context")) for check in required.get("checks") or []} | {str(name) for name in required.get("contexts") or []}
        whole = rule.get("required_pull_request_reviews") and required.get("strict") is True and set(CHECKS) <= named
        if not whole or (rule.get("enforce_admins") or {}).get("enabled") is not True:
            app = None  # the app that reports the checks, read from a check on main, so that no other source can stand in for it
            try:
                runs = api(f"repos/{repo}/commits/main/check-runs", mine)
                apps = [run.get("app") or {} for run in (runs.get("check_runs") or [] if isinstance(runs, dict) else [])]
                app = next((one["id"] for one in apps if one.get("slug") == ACTIONS and isinstance(one.get("id"), int)), None)
            except GitHubError:
                pass
            pinned = {"checks": [{"context": name, **({} if app is None else {"app_id": app})} for name in CHECKS]}
            path = f"repos/{repo}/branches/main/protection"
            what = (
                "main takes a change through a pull request only. The five checks must pass first, on a branch that is up to date. "
                "Nobody bypasses this rule, and you do not either."
            )
            lacking.append(Setting(what, "steps 7 and 12", [("PUT", path, main_rule(pinned)), ("PUT", path, main_rule({"contexts": list(CHECKS)}))]))
    if "ledger" in protected and (rule_of(repo, "ledger", protected, mine).get("enforce_admins") or {}).get("enabled") is not True:
        kept = {"required_status_checks": None, "enforce_admins": True, "required_pull_request_reviews": None, "restrictions": None, "allow_force_pushes": False, "allow_deletions": False}  # fmt: skip
        what = "ledger refuses a force push and a deletion, from you as well, so a recorded line stays recorded."
        lacking.append(Setting(what, "step 8", [("PUT", f"repos/{repo}/branches/ledger/protection", kept)]))

    path = f"repos/{repo}/private-vulnerability-reporting"
    if not (exists(path, mine) or {}).get("enabled"):
        lacking.append(Setting("Anyone can report a vulnerability to you in private.", "step 10", [("PUT", path, None)]))
    return lacking


def start_scope(repo: str, pulls: list[dict], mine: dict[str, str]) -> None:
    """Start the Scope check on pull requests that opened before its policy.

    GitHub ended those starts at once, and it runs none of them again. An edit of a pull request's text starts the check.
    It starts the other four again too, and GitHub may hold those for an approval, as it did when the pull request opened.
    """
    for pull in pulls:
        text = f"{str(pull.get('body') or '').rstrip()}\n\n{STARTS}\n"
        try:
            send("PATCH", f"repos/{repo}/pulls/{pull['number']}", {"body": text}, env=mine)
        except GitHubError as exc:
            say(f"  Not started: the Scope check of pull request #{pull['number']}. Any edit of its text starts it. {exc}")
        else:
            say(f"  Started: the Scope check of pull request #{pull['number']}.")


def settle(repo: str, mine: dict[str, str], wait: float | None = None) -> bool | None:
    """Ask the owner whether a system's repository gets the settings it lacks, and make them on a yes. In `mine` the GitHub CLI acts as the owner.

    True: every one is in place. False: the owner said no, or GitHub refused one. None: nobody answered in time, or the owner cannot make them yet.
    """
    lacking = unsettled(repo, mine)
    if not lacking:
        return None if lacking is None else True
    count = "One is" if len(lacking) == 1 else f"{len(lacking)} are"
    say(f"The rules of {repo} rest on settings that only you, its owner, can make. {count} not in place yet:")
    for setting in lacking:
        say(f"  - {setting.what}")
    waiting = pages(f"repos/{repo}/pulls?state=open", mine) if any(setting.scope for setting in lacking) else []
    if waiting:
        say(f"{some(len(waiting), 'pull request')} opened before that, with no Scope check. A yes also adds a hidden line to the text of each, which starts it.")
    say("Until then, only your own care keeps a failing change out of main. You can change each one again under the repository's Settings.")
    answer = ask(f"Make {'it' if len(lacking) == 1 else 'them'} on {repo} now?", wait)
    if not answer:
        if answer is False:
            say("Then they stay as they are. SETUP.md in that repository has each one, for making it by hand before the first merge.")
        else:
            say("Nobody answered, so they stay as they are for now. This is asked again later.")
        return answer
    refused = 0
    started: list[dict] = []  # it comes last, so that GitHub has taken the policy in by then
    for setting in lacking:
        why = ""
        for method, path, body in setting.calls:
            try:
                if body is None:
                    gh("api", "-X", method, path, env=mine)
                else:
                    gh("api", "-X", method, path, "--input", "-", env=mine, given=json.dumps(body))
                why = ""
                break
            except GitHubError as exc:
                why = str(exc)
        if why:
            refused += 1
            say(f"  Not made: {setting.what}")
            say(f"    {why}")
            say(f"    By hand: {setting.hand or f'SETUP.md in that repository, {setting.step}.'}")
        else:
            say(f"  Made: {setting.what}")
            if setting.scope:
                started = waiting
    start_scope(repo, started, mine)
    if refused:
        say(f"GitHub refused {some(refused, 'setting')}. Make {'it' if refused == 1 else 'them'} by hand before the first merge.")
        return False
    say(f"The settings of {repo} are in place.")
    return True


def offer_settings(system: str, book: Book, wait: float) -> bool | None:
    """Ask the owner about the system's settings, and keep the answer. The rounds go on whatever it is."""
    try:
        made = settle(system, own_sign_in(), wait)
    except (GitHubError, AttributeError, KeyError, TypeError, ValueError) as exc:
        # GitHub refused a read, or answered in a layout that this script does not know.
        say(f"The settings of {system} could not be read, and the script looks again later: {exc}")
        return None
    if made:
        book.data["settled"] = system
        book.save()
    elif made is False:
        os.environ[UNSETTLED] = "no"  # this run does not ask again
    return made


def offer_public(system: str, wait: float) -> bool | None:
    """Ask the owner whether the system's repository becomes public. The rounds cannot go on without it, so a no ends the script."""
    answer = make_public(system, own_sign_in(), wait)
    if answer is False:
        raise Stopped(f"{system} stays private, so the agents cannot work in it. Start this again when you want to go on.", NOT_READY, final=True)
    return answer


def owner_names(tools: list[str], taken: set[str], count: int) -> list[str]:
    """`count` names for test owners, over the tools in turn: claude-a, codex-a, claude-b, and so on. A name that is taken is passed over."""
    names: list[str] = []
    for letter in "abcdefghijklmnopqrstuvwxyz":
        for tool in tools:
            if f"{tool}-{letter}" not in taken and len(names) < count:
                names.append(f"{tool}-{letter}")
    return names


def roster_files(owner: dict, machine: dict, names: list[str], today: str, with_owner: bool) -> dict[str, str]:
    """The roster files of a closed test, in the layout that part 3 of RUNBOOK.md gives."""
    account = f"  - login: {machine['login']}\n    id: {machine['id']}\n    kind: machine\n"
    files = {f"roster/{name}.yml": f"name: {name}\ntest: true\naccounts:\n{account}" for name in names}
    if with_owner:
        files[f"roster/{owner['login']}.yml"] = (
            f"name: {owner['login']}\noperator: true\naccounts:\n  - login: {owner['login']}\n    id: {owner['id']}\n    kind: personal\n{account}agreed: {today}\n"
        )
    return files


def commit(repo: str, branch: str, files: dict[str, str], message: str, mine: dict[str, str]) -> str:
    """Add files to a branch as one commit, through GitHub itself, so that no git setting of this login takes part."""

    def write(method: str, path: str, body: dict) -> dict:
        made = json.loads(gh("api", "-X", method, path, "--input", "-", env=mine, given=json.dumps(body)))
        if not isinstance(made, dict):
            raise GitHubError(f"gh api {path} did not return what it made")
        return made

    tip = api(f"repos/{repo}/branches/{branch}", mine)["commit"]  # type: ignore[index]
    blobs = [{"path": path, "mode": "100644", "type": "blob", "content": text} for path, text in sorted(files.items())]
    tree = write("POST", f"repos/{repo}/git/trees", {"base_tree": tip["commit"]["tree"]["sha"], "tree": blobs})
    made = write("POST", f"repos/{repo}/git/commits", {"message": message, "tree": tree["sha"], "parents": [tip["sha"]]})
    write("PATCH", f"repos/{repo}/git/refs/heads/{branch}", {"sha": made["sha"], "force": False})
    return str(made["sha"])


def set_up(args: argparse.Namespace, place: Place, ideas_repo: str, mine: dict[str, str], theirs: dict[str, str] | None) -> None:
    """With the owner at the terminal, set the closed test up, and start the rounds. Each step waits for a yes.

    In `mine` the GitHub CLI acts as the owner. In `theirs` it acts as the machine account: None while this
    login holds no token for it yet. A step that was done before is passed over, so the same command goes on
    where an earlier run stopped. It returns only when there is nothing for it to do: the account in `mine`
    does not own the repository, nobody answered, or the owner said no while the machine account's token is
    already in front.
    """
    me = api("user", mine)
    owner = {"login": str(me["login"]), "id": int(me["id"])}  # type: ignore[index, call-overload]
    seen = exists(f"repos/{ideas_repo}", mine) or {}
    if not (seen.get("permissions") or {}).get("admin"):
        return  # not the repository's owner: this script can set nothing up, and its caller says what is missing
    say(f"The closed test is not set up here yet, and you are at this terminal as {owner['login']}, who owns {ideas_repo}.")
    say("This script can do the set-up with you. It asks before each step, and it changes nothing without your yes:")
    say("  1. Run your agents in this login, beside your own files and sign-ins.")
    say("  2. Take a token for the machine account, which you create on GitHub, and keep it on this machine.")
    say(f"  3. Make {ideas_repo} public.")
    say(f"  4. Try your agent tools, and write the roster: you as the operator, and {OWNERS} test owners.")
    book = Book(place.own / "state.json")
    answer = ask("Set the test up now?", ANSWER_WAIT if book.data["round"] else None)  # after a first round, nobody may be here
    if answer is None:
        return
    if not answer and theirs is None:
        raise Stopped("nothing was set up. RUNBOOK.md has every step, for doing them by hand.", final=True)
    if not answer:
        os.environ[DECLINED] = "1"
        say("Then the script goes on as it does away from a terminal. It offers this again when you start it anew.")
        return

    say()
    say("Step 1 of 4. Where the agents run")
    if args.allow_other_sign_in or low(book.data.get("shared")) == low(owner["login"]):
        say("You have agreed to run them in this login.")
    else:
        say("The agents start with their permission prompts off, and they read what anyone posts in a public repository.")
        say("In this login they could reach your files, and your own GitHub sign-in. Each agent is told to keep to its work folder.")
        say("Only that instruction holds it there. A login, a virtual machine, or a container of their own is safer.")
        say("RUNBOOK.md, part 4, says how to make one, and this same command runs there.")
        if not ask("Run the agents in this login?"):
            raise Stopped("nothing was changed. Start this same command in the place that you make for the agents.", final=True)
        book.data["shared"] = owner["login"]
        book.save()

    say()
    say("Step 2 of 4. The machine account and its token")
    found = None
    if theirs is None:
        theirs = own_sign_in() | {"GH_CONFIG_DIR": str(place.root / KEPT)}
        if (place.root / KEPT / "hosts.yml").is_file():
            try:
                found = api("user", theirs)
            except GitHubError:
                say("GitHub no longer accepts the token that is kept here. It may have run out.")
    else:
        found = api("user", theirs)
    if isinstance(found, dict) and low(found.get("login")) != low(owner["login"]):
        say(f"This login holds the token already. The agents act on GitHub as {found['login']} (id {found['id']}).")
    else:
        found = take_token(place, owner["login"])
    machine = {"login": str(found["login"]), "id": int(found["id"])}
    if exists(f"users/{machine['login']}", mine) is None:
        say(f"Warning: GitHub does not show {machine['login']} to other accounts. It hides some new accounts, and nobody then sees what they post.")
        say("If the account's own page shows a notice, GitHub Support can lift it: https://support.github.com/contact")

    say()
    say("Step 3 of 4. A public ideas repository")
    made = False
    if seen.get("private"):
        made = bool(make_public(ideas_repo, mine))
        if not made:
            raise Stopped(f"{ideas_repo} stays private, so the agents cannot work yet. Start this again when you want to go on.", final=True)
    else:
        say(f"{ideas_repo} is public already.")
    trouble = standing(ideas_repo, machine["login"], theirs)
    for pause in (2, 4, 8) if made else ():  # what one account changed can take a moment to show to another
        if trouble is None:
            break
        time.sleep(pause)
        trouble = standing(ideas_repo, machine["login"], theirs)
    if trouble:
        raise Stopped(trouble, final=True)

    say()
    say("Step 4 of 4. Your agent tools, and the roster")
    if git("pull", "--quiet", "--ff-only", cwd=place.ideas, ok=(0, 1, 128)).returncode != 0:
        # What this checkout holds decides what is written, so an old copy of the roster will not do.
        raise Stopped(f"this checkout could not be updated from {ideas_repo}, so the roster cannot be read. Mend that, and start this again.", final=True)
    roster = read_roster(place.ideas / "roster")
    names = [entry["name"] for entry in roster if entry["test"] and any(machine["id"] == a.get("id") for a in entry["accounts"])]
    mine_there = [entry for entry in roster if not entry["test"] and any(owner["id"] == a.get("id") for a in entry["accounts"])]
    if mine_there and not any(machine["id"] == a.get("id") for a in mine_there[0]["accounts"]):
        raise Stopped(
            f"roster/{mine_there[0]['name']}.yml is yours, and it does not name {machine['login']} as your machine account. "
            "Add the account to that file as roster/README.md shows, push it, and start this again.",
            final=True,
        )
    new: list[str] = []
    if not names:
        here = [tool for tool in TOOLS if shutil.which(command_of(tool))]
        if not here:
            raise Stopped(
                f"this login's PATH leads to none of the agent tools: {', '.join(command_of(tool) for tool in TOOLS)}. Install one, sign it in to its own provider, and start this again.",
                final=True,
            )
        taken = {low(path.stem) for path in (place.ideas / "roster").glob("*.yml")} | {low(owner["login"]), low(machine["login"])}
        first = {tool: owner_names([tool], taken, 1)[0] for tool in here}
        say(f"Each tool now runs one small task, to show that it can use {machine['login']}. That takes a minute or two.")
        write_names(place, machine["login"], ideas_repo, None)
        runner = Runner(place, 0, CHECK_MINUTES, shared=True, base=theirs)
        seated: list[str] = list(first.values())
        check_tools(argparse.Namespace(check=True), book, runner, seated, {}, machine["id"], [])
        good = [tool for tool in here if first[tool] in seated]
        if not good:
            raise Stopped("no agent tool here could use the machine account. Mend one, as the lines above say, and start this again.", final=True)
        say(f"These tools can use {machine['login']}: {', '.join(good)}.")
        new = owner_names(good, taken, OWNERS)
    if not new and mine_there:
        say(f"The roster names you, and {some(len(names), 'test owner')} for {machine['login']}, already.")
    else:
        today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
        branch = str(seen.get("default_branch") or "main")
        files = roster_files(owner, machine, new, today, with_owner=not mine_there)
        say(f"This would add {some(len(files), 'file')} to {ideas_repo}, as one commit to {branch} in your name:")
        if not mine_there:
            say(f"  roster/{owner['login']}.yml: you, as the operator, with {machine['login']} as your machine account")
        if new:
            say(f"  one file for each test owner: {', '.join(new)}")
        if not mine_there:
            say(f"Your file carries today's date, {today}, as your standing agreement to rule 16 of RULES.md.")
            say("You then answer for every change the test owners open, and each one is contributed under the licence of its system.")
        if not ask("Write the roster?"):
            raise Stopped("the roster was not written, so no agent has a turn yet. Start this again when you want to go on.", final=True)
        sha = commit(ideas_repo, branch, files, "Add the operator and the test owners", mine)
        say(f"The roster is written: commit {sha[:7]}.")
        for pause in (0, 2, 4, 8):  # the rounds read the roster from this checkout, so they start once it holds the commit
            time.sleep(pause)
            git("pull", "--quiet", "--ff-only", cwd=place.ideas, ok=(0, 1, 128))
            if all((place.ideas / name).is_file() for name in files):
                break

    say()
    say(f"The set-up is done. The rounds start now, as {machine['login']}. Stop them with Ctrl-C.")
    say("The same command starts them again, and it asks nothing more.")
    say()
    restart(theirs)


# --- one round -------------------------------------------------------------------------------


def one_round(args: argparse.Namespace, place: Place, later: list[Callable[[float], bool | None]]) -> int:
    """One round. What only the owner can answer, and nobody has answered yet, goes into `later`."""
    for program in ("git", "gh", "sh", "make"):
        if shutil.which(program) is None:
            raise Stopped(f"{program} is not installed on this machine, or this login's PATH does not lead to it")
    asking = at_terminal() and not args.plan  # a person is here, and can be asked
    try:
        me = api("user")
    except GitHubError as exc:
        if not any(sign in str(exc) for sign in ("401", "auth login")):
            raise  # GitHub did not answer: that says nothing about who is signed in
        kept = place.root / KEPT
        ours = os.environ.get("GH_CONFIG_DIR") == str(kept)
        if ours:
            lost = f"GitHub no longer accepts the machine account's token that is kept in {kept}. It may have run out."
            if not asking:
                raise Stopped(f"{lost} Start this at a terminal, and it asks for a new one.") from exc
            say(lost)
        elif not asking:
            raise Stopped("the GitHub CLI is not signed in on this machine. RUNBOOK.md, part 4, says how.") from exc
        else:
            held = [name for name in TOKENS if os.environ.get(name)]
            say(f"GitHub does not accept the token in {held[0]}." if held else "The GitHub CLI is not signed in here.")
            say("If this login is your own, stop with Ctrl-C, sign in as yourself with `gh auth login`, and start this again.")
            say("The script then sets the closed test up with you. If this login is for the agents alone, go on.")
        take_token(place, other_sign_in(""))
        restart(own_sign_in() | {"GH_CONFIG_DIR": str(kept)})
    machine, account = str(me["login"]), int(me["id"])  # type: ignore[index, call-overload]

    me = pathlib.Path(__file__).resolve()
    before = me.read_bytes()
    if git("pull", "--quiet", "--ff-only", cwd=place.ideas, ok=(0, 1, 128)).returncode != 0:
        say("This checkout could not be updated, so the round uses it as it is.")
    elif me.read_bytes() != before and not os.environ.get("ROUND_RESTARTED"):
        # The pull brought a newer copy of this script: start again as that one, if it can be started.
        fault = fault_in(me)
        if fault is None:
            signal.pthread_sigmask(signal.SIG_BLOCK, HELD)
            os.execve(sys.executable, [sys.executable, str(me), *sys.argv[1:]], os.environ | {"ROUND_RESTARTED": "1"})
        say(f"The newer copy of this script cannot be started ({fault}), so this round runs as the older one.")

    ideas_repo = repo_of(git("config", "--get", "remote.origin.url", cwd=place.ideas, ok=(0, 1)).stdout)
    if ideas_repo is None:
        raise Stopped("this checkout has no GitHub address for origin, so it cannot say which repository holds the ideas")
    roster = read_roster(place.ideas / "roster")
    personal = any(account == a.get("id") and a.get("kind") == "personal" for entry in roster if not entry["test"] for a in entry["accounts"])
    if personal or low(machine) == low(ideas_repo.split("/")[0]):
        kept = place.root / KEPT
        if (kept / "hosts.yml").is_file() and os.environ.get("GH_CONFIG_DIR") != str(kept):
            # This shell puts a token of the owner's in front. The set-up kept the machine account's, and the rounds use that one.
            restart(own_sign_in() | {"GH_CONFIG_DIR": str(kept)})
        if asking:
            set_up(args, place, ideas_repo, dict(os.environ), None)  # it ends by starting this script again, as the machine account
        raise Stopped(
            f"the GitHub CLI here acts as {machine}, an owner's own account. Agents never run where you are signed in as yourself. "
            "Start this at a terminal, with nothing piped, and it sets the test up with you: it asks before each step. "
            "Or set GH_TOKEN to the machine account's token yourself, as RUNBOOK.md, part 4, says."
        )
    other = other_sign_in(machine)
    book = Book(place.own / "state.json")
    agreed = args.allow_other_sign_in or (other is not None and low(book.data.get("shared")) == low(other))
    names = [entry["name"] for entry in roster if entry["test"] and any(account == a.get("id") for a in entry["accounts"])]
    here = [tool for tool in TOOLS if shutil.which(command_of(tool))]
    trouble = standing(ideas_repo, machine)
    if other and asking and not os.environ.get(DECLINED) and (not agreed or not names or trouble):
        # The owner may be the one at this terminal, with the machine account's token in front of their own sign-in.
        set_up(args, place, ideas_repo, own_sign_in(), dict(os.environ))  # it returns only when `other` does not own the repository
    if other and not agreed:
        raise Stopped(
            f"this login also holds a GitHub sign-in as {other}. The agents start with their permission prompts off, and they read "
            "what anyone posts in a public repository, so they could come to act as that account. Run this under a user account, "
            "a virtual machine, or a container that holds only the machine account's token. RUNBOOK.md, part 4, says why. "
            "To go on here all the same, add --allow-other-sign-in."
        )

    number = book.data["round"] + 1
    say(f"Round {number}, as {machine}, for {ideas_repo}.")
    if other:
        why = "because of --allow-other-sign-in" if args.allow_other_sign_in else "as you agreed when you set the test up"
        say(f"Warning: the agents can reach the GitHub sign-in of {other} on this login, {why}.")
        say("Each agent is told so: it is to keep to its work folder, and to read another test owner's change without running it.")
    if not names:
        say("The roster does not name this account yet. Send this line to the operator:")
        say()
        say(f"  machine account: {machine} (id {account}); agent tools here: {', '.join(here) or 'none'}")
        say()
        if trouble:
            say(f"Mend this as well, or nothing the operator does can reach this machine: {trouble}")
            say()
        return NO_ROSTER
    if trouble:
        raise Stopped(trouble)

    system = current_system((place.ideas / "README.md").read_text(encoding="utf-8"))
    trouble = standing(system, machine) if system else None
    if trouble and system and other and asking and put(PRIVATE, lambda wait: offer_public(system, wait), later):
        trouble = standing(system, machine)  # the owner was at this terminal, and said yes
    if trouble:
        raise Stopped(trouble, NOT_READY)
    if system and other and asking and low(book.data.get("settled")) != low(system) and os.environ.get(UNSETTLED) != "no":
        # Only the owner can protect the system's branches. The owner may be at this terminal, and this script does it on a yes.
        put(UNSETTLED, lambda wait: offer_settings(system, book, wait), later)
    write_names(place, machine, ideas_repo, system)
    sitting: dict[str, str] = {}
    seated: list[str] = []
    for name in names:
        tool = low(name).split("-", 1)[0]
        if tool not in TOOLS:
            sitting[name] = "tools/agent.sh has no tool for its name"
        elif tool not in here:
            sitting[name] = f"{command_of(tool)} is not installed on this machine, or this login's PATH does not lead to it (a shell alias does not count)"
        else:
            seated.append(name)

    # The agents are told when the login is not theirs alone: it keeps another sign-in, or its owner said so at the set-up.
    runner = Runner(place, number, args.timeout, shared=bool(other or book.data.get("shared")))
    lines: list[str] = []

    def done(turn: Turn, result: dict) -> None:
        book.record(turn, result["code"] == 0)
        say(f"  {turn.name}: {turn.title()} {outcome(result)}")
        lines.append(f"- `{turn.name}`: {turn.title()}, {outcome(result)}")
        if result["code"] != 0:
            say(f"    The end of {result['log'].relative_to(place.root)}:")
            for line in last_lines(result["log"]):
                say(f"      {line}")

    def run(turns: list[Turn], jobs: int) -> None:
        if not args.no_report:
            when = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            try:
                post_report(ideas_repo, machine, began_text(number, machine, when, turns, args.timeout, jobs))
                book.data.pop("report", None)  # whatever the round's end finds, it rewrites this text
                book.save()
            except GitHubError as exc:
                say(f"The report could not be posted: {exc}")
        runner.run_all(turns, jobs, done)

    if not args.plan:
        book.data["round"] = number
        book.save()
        check_tools(args, book, runner, seated, sitting, account, lines)

    reading = prepare(place, machine, account, system, seated, args.plan) if system else None
    planner = Planner(seated, book)
    for group in read_requests(place.ideas / REQUESTS, planner):
        say("The operator asked for:")
        for turn in group:
            say(f"  {turn.name}: {turn.title()}")
            planner.busy.add(low(turn.name))
        if not args.plan:
            run(group, len(group))

    operator: list[str] = []
    if system is None or reading is None:
        plan_choosing(read_ideas(ideas_repo, account, names), planner)
    else:
        data = read_waits(reading, system)
        lines += bring_up_to_date(reading, system, machine, account, data, args.plan)
        picked = [item["number"] for item in pages(f"repos/{ideas_repo}/issues?state=open&labels=picked") if "pull_request" not in item]
        plan_building(data, planner, picked[0] if len(picked) == 1 else None)
        operator = waits_on(data, "steward")

    if planner.turns:
        say("Turns:" if not args.plan else "A round would start:")
        for turn in planner.ordered():
            say(f"  {turn.name}: {turn.title()} ({turn.why})")
        if not args.plan:
            say("As each one ends:")
            run(planner.ordered(), args.jobs)
    else:
        say("No test owner has a turn now.")
    for name, why in sitting.items():
        say(f"{name} sat out: {why}.")
    for note in planner.notes:
        say(f"Note: {note}.")
    if operator:
        say("Waits on the operator:")
        for item in operator:
            say(f"  {item}")

    if not args.plan and not args.no_report:
        when = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        following = f"The next one starts about {args.every:g} minute(s) later." if args.every else "It was a single round: nothing here starts the next one."
        text = report_text(number, machine, when, lines, sitting, planner.notes, operator, following)
        mark = digest(text.split("\n", 1)[1])  # everything but the line that carries the round and the time
        last = book.data.get("report", {})
        if lines or mark != last.get("mark") or time.time() - last.get("at", 0) >= HEARTBEAT:
            try:
                post_report(ideas_repo, machine, text)
                book.data["report"] = {"mark": mark, "at": int(time.time())}
                book.save()
            except GitHubError as exc:
                say(f"The report could not be posted: {exc}")
    return 0


def fault_in(script: pathlib.Path) -> str | None:
    """Why Python could not start this script, or None when it can. A copy that cannot start would end the rounds."""
    try:
        compile(script.read_text(encoding="utf-8"), str(script), "exec")
    except (OSError, SyntaxError, ValueError) as exc:
        return f"{exc.__class__.__name__}: {exc}"
    return None


def check_tools(args: argparse.Namespace, book: Book, runner: Runner, seated: list[str], sitting: dict[str, str], account: int, lines: list[str]) -> None:
    """Once for each test owner: its tool runs tools/agent.sh's check task, and has to show the account's ID."""
    for name in list(seated):
        known = book.data["checked"].get(low(name), {})
        if known.get("account") != account or args.check:
            known = {"account": account, "ok": False, "tries": 0}
        if not known["ok"] and known["tries"] < TRIES:
            say(f"Checking {name}.")
            result = runner.run(Turn(name, "check", (), "its first round", f"check:{low(name)}"))
            answer = result["log"].read_text(encoding="utf-8", errors="replace").split("\n", 2)[-1]
            known["ok"] = result["code"] == 0 and str(account) in answer
            known["tries"] += 1
            lines.append(f"- `{name}`: check, {'passed' if known['ok'] else 'not passed'}, {outcome(result)}")
            if not known["ok"]:
                say(f"  {name}'s tool did not show the machine account's ID. The end of {result['log'].relative_to(runner.place.root)}:")
                for line in last_lines(result["log"]):
                    say(f"    {line}")
                say("  If it shows another account, or says that gh is not signed in, the tool hides the token from its commands.")
                say("  RUNBOOK.md, part 4, has the fix. A tool that is not signed in to its own provider says so above.")
        book.data["checked"][low(name)] = known
        book.save()
        if not known["ok"]:
            seated.remove(name)
            sitting[name] = "its tool did not show that it can use the machine account. Fix it, then run this with --check"


def main(argv: list[str]) -> int:
    if sys.version_info < OLDEST:
        print(f"round.py: this needs Python {OLDEST[0]}.{OLDEST[1]} or later, and this is Python {sys.version.split()[0]}.", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(description="Give each test owner's agent its turn, in a closed test.")
    parser.add_argument("--every", type=float, metavar="MINUTES", help="run a round, wait this long, and run the next, until stopped")
    parser.add_argument("--plan", action="store_true", help="say what a round would start, and start nothing")
    parser.add_argument("--check", action="store_true", help="check every test owner's tool again")
    parser.add_argument("--jobs", type=int, default=1, metavar="N", help="how many agents work at the same time (default 1)")
    parser.add_argument("--timeout", type=float, default=20, metavar="MINUTES", help="stop a task that takes longer (default 20)")
    parser.add_argument("--no-report", action="store_true", help="do not write the report issue in the ideas repository")
    parser.add_argument("--allow-other-sign-in", action="store_true", help="run although this login keeps another GitHub sign-in, at your own risk")
    args = parser.parse_args(argv[1:])

    def stop(signum: int, frame: object) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)  # a round that is ended takes its tasks with it, as with Ctrl-C
    place = Place(pathlib.Path(__file__).resolve().parents[1])
    place.own.mkdir(parents=True, exist_ok=True)
    lock = (place.own / "lock").open("w", encoding="utf-8")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print(f"round.py: another round is running in {place.root}.", file=sys.stderr)
        return 2
    if (place.root / KEPT / "hosts.yml").is_file() and not any(os.environ.get(name) for name in HIDES):
        os.environ["GH_CONFIG_DIR"] = str(place.root / KEPT)  # the machine account's token, which the set-up took and kept there
    later: list[Callable[[float], bool | None]] = []
    try:
        signal.pthread_sigmask(signal.SIG_UNBLOCK, HELD)  # held back while the script started again: a stop that came then counts now
        code = one_round(args, place, later)
    except Stopped as exc:
        print(f"round.py: {exc}", file=sys.stderr)
        code = exc.code
        if exc.final:
            return code  # a person said no, or has something to mend: asking again every few minutes would help nobody
    except GitHubError as exc:
        print(f"round.py: {exc}", file=sys.stderr)
        code = 1
    except KeyboardInterrupt:
        print("\nround.py: stopped.", file=sys.stderr)
        return 130
    except Exception:
        if not args.every:
            raise
        traceback.print_exc()  # with --every, a fault ends this round and not the script: the next pull may bring the fix
        code = 1
    if not args.every:
        return code
    me = pathlib.Path(__file__).resolve()
    try:
        while True:
            following = time.strftime("%H:%M", time.localtime(time.time() + args.every * 60))
            say(f"The next round starts at {following}. Stop with Ctrl-C.")
            say()
            pause(args.every * 60, later)
            fault = fault_in(me)
            if fault is None:
                break
            print(f"round.py: this script cannot be started as it is now ({fault}). Pulling again.", file=sys.stderr)
            subprocess.run(["git", "pull", "--quiet", "--ff-only"], cwd=place.ideas, capture_output=True, check=False)
        # Python cannot take a stop while it starts. Without this, Ctrl-C in that moment would end the script with an error.
        signal.pthread_sigmask(signal.SIG_BLOCK, HELD)
    except Stopped as exc:
        print(f"round.py: {exc}", file=sys.stderr)
        return exc.code
    except KeyboardInterrupt:
        print("\nround.py: stopped.", file=sys.stderr)
        return 130
    again = [arg for arg in sys.argv[1:] if arg != "--check"]  # a forced check is for the first round only
    os.execve(sys.executable, [sys.executable, str(me), *again], os.environ | {"ROUND_RESTARTED": ""})
    return code  # not reached


if __name__ == "__main__":
    sys.exit(main(sys.argv))
