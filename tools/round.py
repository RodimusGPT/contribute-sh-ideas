#!/usr/bin/env python3
"""Give each test owner's agent its turn, in a closed test.

Usage:
  python3 tools/round.py               one round, then stop
  python3 tools/round.py --every 10    a round every ten minutes, until you stop it
  python3 tools/round.py --plan        say what a round would start, and start nothing
  python3 tools/round.py --check       check every test owner's tool again, then go on

Run it on the agents' machine, from a clone of the ideas repository, with the
GitHub CLI signed in as the machine account. It needs no file of names. It
asks GitHub which account it acts as, and reads everything else from this
repository: the test owners from roster/, and the system from README.md.

It does not run where the GitHub CLI acts as an owner. It does not run either
where the CLI keeps another sign-in behind the token, unless you add
--allow-other-sign-in: the agents start with their prompts off, and could use it.
And it gives no turn in a repository that the machine account cannot see, or
can write to: the agents work in public repositories, as any stranger does.

One round does this:
  1. Pulls this repository.
  2. Finds the test owners whose roster files name the account it acts as.
     If there are none, it prints one line to send to the operator.
  3. Checks, once, that each test owner's tool can use that account.
  4. Starts what the operator asked for in closed-test/requests.txt.
  5. Reads what waits, and on whom. While no system is being built, the test
     owners back ideas and recommit. After that, tools/waits.py in the
     system's repository says what waits.
  6. Gives each test owner at most one task, through tools/agent.sh.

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
is in work/, where tools/agent.sh expects it.

After each round it writes what it did into one issue of its own in the
ideas repository, so that the operator can follow from their desk. The issue
names the tasks and how each ended. It holds no output of an agent, and no
path on this machine. --no-report leaves the issue alone.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
import pathlib
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import commands

TOOLS = ("claude", "codex", "gemini", "opencode")  # a test owner's name starts with its tool, as in agent.sh
SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
REQUESTS = "closed-test/requests.txt"
REPORT_TITLE = "Closed test: the agents' machine"
AHEAD = 2  # a new issue is asked for while fewer than this many wait to be built
MOST_OPEN = 6  # and never while this many are open
TRIES = 2  # how often a task that did not run to its end is started again
MOST_FIXES = 6  # how often one pull request is sent back to its builder, over all its commits
MOST_READINGS = 6  # how often one issue is read for a ready mark, over all its texts
MOST_REVISIONS = 4  # how often one issue goes back to its writer
HEARTBEAT = 3600  # the report is rewritten when it changes, and at least this often, in seconds
NO_ROSTER, NOT_READY = 3, 4  # exit codes: the roster does not name this account; the system is not set up yet
OLDEST = (3, 9)  # the Python a Mac brings with its developer tools, and the oldest one the tests run on
TOKENS = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")  # what the GitHub CLI reads before its own sign-in
HIDES = (*TOKENS, "GH_CONFIG_DIR")  # and what can stand in front of the sign-in this login keeps: a token, or settings kept elsewhere
HELD = (signal.SIGINT, signal.SIGTERM)  # a stop that arrives while the script starts again waits for the new copy to take it

FIX = {
    "checks-failed": "{why}. Read what each failed check says on the pull request's page, and fix what it names.",
    "sent-back": "{why}. Fix what the objection names.",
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
    """The round cannot go on. `code` is the exit code."""

    def __init__(self, message: str, code: int = 2):
        super().__init__(message)
        self.code = code


class GitHubError(RuntimeError):
    """GitHub, or the GitHub CLI, did not answer."""


def say(text: str = "") -> None:
    print(text, flush=True)


def low(name: object) -> str:
    return str(name or "").lower()


def digest(*parts: object) -> str:
    return hashlib.sha256("\n".join(str(part) for part in parts).encode("utf-8")).hexdigest()[:12]


def lasted(seconds: float) -> str:
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"


# --- GitHub and git ------------------------------------------------------------------


def gh(*args: str) -> str:
    try:
        done = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    except OSError as exc:
        raise Stopped(f"the GitHub CLI (gh) could not be started: {exc}") from exc
    if done.returncode != 0:
        raise GitHubError(f"gh {' '.join(args[:4])} failed: {done.stderr.strip()[:300]}")
    return done.stdout


def api(path: str) -> object:
    """One GET request. `path` is a REST path such as repos/OWNER/NAME/issues/3."""
    text = gh("api", path)
    try:
        return json.loads(text)
    except ValueError as exc:
        raise GitHubError(f"gh api {path} did not return JSON") from exc


def pages(path: str) -> list:
    """Every page of a list."""
    separator = "&" if "?" in path else "?"
    items: list = []
    page = 1
    while True:
        chunk = api(f"{path}{separator}per_page=100&page={page}")
        if not isinstance(chunk, list):
            raise GitHubError(f"gh api {path} did not return a list")
        items.extend(chunk)
        if len(chunk) < 100:
            return items
        page += 1


def send(method: str, path: str, text: dict[str, str] | None = None, typed: dict[str, str] | None = None) -> None:
    """One write to GitHub. This script makes two kinds: the machine account's fork, and its own report issue."""
    args = ["api", "-X", method, path]
    for key, value in (text or {}).items():
        args += ["-f", f"{key}={value}"]
    for key, value in (typed or {}).items():
        args += ["-F", f"{key}={value}"]
    gh(*args)


def other_sign_in(machine: str) -> str | None:
    """Another account the GitHub CLI can act as from this login: the sign-in it keeps, behind what the environment puts in front."""
    bare = {key: value for key, value in os.environ.items() if key not in HIDES}
    if len(bare) == len(os.environ):
        return None  # nothing hides a sign-in: the CLI already acts as the one it keeps
    try:
        done = subprocess.run(["gh", "api", "user", "--jq", ".login"], capture_output=True, text=True, check=False, env=bare, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    login = done.stdout.strip()
    return login if done.returncode == 0 and login and low(login) != low(machine) else None


def git(*args: str, cwd: pathlib.Path | None = None, ok: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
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
            what = FIX[pull["state"]].format(why=pull["why"])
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

    def __init__(self, place: Place, number: int, minutes: float, shared: bool = False):
        self.place = place
        self.number = number
        self.seconds = minutes * 60
        self.shared = shared  # the login is not the agents' alone, and tools/agent.sh tells each agent so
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
        command = ["sh", str(self.place.ideas / "tools" / "agent.sh"), turn.name, turn.task, *turn.args]
        started = time.monotonic()
        with log.open("w", encoding="utf-8") as out:
            out.write(f"$ sh tools/agent.sh {shlex.join(command[2:])}\n\n")
            out.flush()
            child = subprocess.Popen(
                command,
                stdout=out,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=os.environ | {"CLOSED_TEST_NAMES": str(self.place.names)} | ({"CLOSED_TEST_SHARED_LOGIN": "yes"} if self.shared else {}),
                start_new_session=True,
            )
            with self.lock:
                self.children.add(child)
            try:
                code: int | None = child.wait(timeout=self.seconds)
            except subprocess.TimeoutExpired:
                self.end(child)
                code = None
            except BaseException:
                self.end(child)  # the round is being stopped, and its task goes with it
                raise
            finally:
                with self.lock:
                    self.children.discard(child)
        return {"code": code, "seconds": time.monotonic() - started, "log": log}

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
    if result["code"] is None:
        return f"stopped after {lasted(result['seconds'])}, because it took too long"
    if result["code"] != 0:
        return f"failed with exit code {result['code']} after {lasted(result['seconds'])}"
    return f"ended after {lasted(result['seconds'])}"


def last_lines(log: pathlib.Path, count: int = 12) -> list[str]:
    try:
        return log.read_text(encoding="utf-8", errors="replace").splitlines()[-count:]
    except OSError:
        return []


# --- the system's repository on this machine -------------------------------------------


def exists(path: str) -> dict | None:
    """A repository as GitHub describes it, or None when GitHub has none by that name."""
    try:
        found = api(path)
    except GitHubError as exc:
        if "404" in str(exc):
            return None
        raise
    return found if isinstance(found, dict) else None


def standing(repo: str, machine: str) -> str | None:
    """What is wrong with how the machine account stands to a repository, or None. It has to see it as any stranger does."""
    seen = exists(f"repos/{repo}")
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


def waits_on(data: dict, who: str) -> list[str]:
    return [f"#{item['number']} {item['why']}" for item in (*data["issues"], *data["pulls"]) if item["who"] == who]


# --- the report ------------------------------------------------------------------------------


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
    out.append("`tools/round.py` rewrites this text after each round. It is a report, and it instructs nobody.")
    return "\n".join(out) + "\n"


def post_report(ideas_repo: str, machine: str, text: str) -> None:
    mine = [item for item in pages(f"repos/{ideas_repo}/issues?state=open&creator={machine}") if item.get("title") == REPORT_TITLE and "pull_request" not in item]
    if mine:
        send("PATCH", f"repos/{ideas_repo}/issues/{mine[0]['number']}", {"body": text})
    else:
        send("POST", f"repos/{ideas_repo}/issues", {"title": REPORT_TITLE, "body": text})


# --- one round -------------------------------------------------------------------------------


def one_round(args: argparse.Namespace, place: Place) -> int:
    for program in ("git", "gh", "sh", "make"):
        if shutil.which(program) is None:
            raise Stopped(f"{program} is not installed on this machine, or this login's PATH does not lead to it")
    try:
        me = api("user")
    except GitHubError as exc:
        raise Stopped("the GitHub CLI is not signed in on this machine. RUNBOOK.md, part 4, says how.") from exc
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
        raise Stopped(
            f"the GitHub CLI here acts as {machine}, an owner's own account. Agents never run where you are signed in as yourself. "
            "Stop this, set GH_TOKEN to the machine account's token, and start it again. RUNBOOK.md, part 4, says how."
        )
    other = other_sign_in(machine)
    if other and not args.allow_other_sign_in:
        raise Stopped(
            f"this login also holds a GitHub sign-in as {other}. The agents start with their permission prompts off, and they read "
            "what anyone posts in a public repository, so they could come to act as that account. Run this under a user account, "
            "a virtual machine, or a container that holds only the machine account's token. RUNBOOK.md, part 4, says why. "
            "To go on here all the same, add --allow-other-sign-in."
        )
    names = [entry["name"] for entry in roster if entry["test"] and any(account == a.get("id") for a in entry["accounts"])]
    here = [tool for tool in TOOLS if shutil.which(tool)]
    trouble = standing(ideas_repo, machine)

    book = Book(place.own / "state.json")
    number = book.data["round"] + 1
    say(f"Round {number}, as {machine}, for {ideas_repo}.")
    if other:
        say(f"Warning: the agents can reach the GitHub sign-in of {other} on this login, because of --allow-other-sign-in.")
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
    if trouble:
        raise Stopped(trouble, NOT_READY)
    write_names(place, machine, ideas_repo, system)
    sitting: dict[str, str] = {}
    seated: list[str] = []
    for name in names:
        tool = low(name).split("-", 1)[0]
        if tool not in TOOLS:
            sitting[name] = "tools/agent.sh has no tool for its name"
        elif tool not in here:
            sitting[name] = f"{tool} is not installed on this machine, or this login's PATH does not lead to it (a shell alias does not count)"
        else:
            seated.append(name)

    runner = Runner(place, number, args.timeout, shared=bool(other))
    lines: list[str] = []

    def done(turn: Turn, result: dict) -> None:
        book.record(turn, result["code"] == 0)
        say(f"  {turn.name}: {turn.title()} {outcome(result)}")
        lines.append(f"- `{turn.name}`: {turn.title()}, {outcome(result)}")
        if result["code"] != 0:
            say(f"    The end of {result['log'].relative_to(place.root)}:")
            for line in last_lines(result["log"]):
                say(f"      {line}")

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
            runner.run_all(group, len(group), done)

    operator: list[str] = []
    if system is None or reading is None:
        plan_choosing(read_ideas(ideas_repo, account, names), planner)
    else:
        data = read_waits(reading, system)
        picked = [item["number"] for item in pages(f"repos/{ideas_repo}/issues?state=open&labels=picked") if "pull_request" not in item]
        plan_building(data, planner, picked[0] if len(picked) == 1 else None)
        operator = waits_on(data, "steward")

    if planner.turns:
        say("Turns:" if not args.plan else "A round would start:")
        for turn in planner.turns:
            say(f"  {turn.name}: {turn.title()} ({turn.why})")
        if not args.plan:
            say("As each one ends:")
            runner.run_all(planner.turns, args.jobs, done)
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
    parser.add_argument("--timeout", type=float, default=45, metavar="MINUTES", help="stop a task that takes longer (default 45)")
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
    try:
        signal.pthread_sigmask(signal.SIG_UNBLOCK, HELD)  # held back while the script started again: a stop that came then counts now
        code = one_round(args, place)
    except Stopped as exc:
        print(f"round.py: {exc}", file=sys.stderr)
        code = exc.code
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
            time.sleep(args.every * 60)
            fault = fault_in(me)
            if fault is None:
                break
            print(f"round.py: this script cannot be started as it is now ({fault}). Pulling again.", file=sys.stderr)
            subprocess.run(["git", "pull", "--quiet", "--ff-only"], cwd=place.ideas, capture_output=True, check=False)
        # Python cannot take a stop while it starts. Without this, Ctrl-C in that moment would end the script with an error.
        signal.pthread_sigmask(signal.SIG_BLOCK, HELD)
    except KeyboardInterrupt:
        print("\nround.py: stopped.", file=sys.stderr)
        return 130
    again = [arg for arg in sys.argv[1:] if arg != "--check"]  # a forced check is for the first round only
    os.execve(sys.executable, [sys.executable, str(me), *again], os.environ | {"ROUND_RESTARTED": ""})
    return code  # not reached


if __name__ == "__main__":
    sys.exit(main(sys.argv))
