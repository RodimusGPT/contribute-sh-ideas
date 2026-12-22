#!/usr/bin/env python3
"""Count backings and build the board.

Usage:
  python3 tools/board.py board    --data data/ --roster roster/ [--sit-out NAME,NAME] [--skip N,N]
  python3 tools/board.py recommit --data data/ --roster roster/ --idea N --since TIME [--now TIME]
  python3 tools/board.py answers  < issue-body.md

`board` prints the ideas ranked by backers and says which one can be picked.
  While an idea is labelled `picked`, no other can be. One labelled `released` or
  `stopped` is left out, and its backings use up nobody's three.
  --sit-out names owners whose backings do not count in this pick (rule 5.6).
  --skip names ideas whose backers did not recommit in this pick (rule 5.5).
`recommit` says which backers of a picked idea have recommitted, and by when they must.
`answers` checks that an idea's text answers the form's three questions.

The data directory holds what GitHub's REST API returns (tools/fetch.sh fills it):
  data/ideas.json            the open issues labelled idea
  data/reactions/<n>.json    the reactions on issue n
  data/comments/<n>.json     the comments on issue n
  data/fetched.json          written last, so a fetch that stopped half way is never counted

Times are ISO 8601 in UTC, such as 2026-12-21T09:00:00Z.
The rules this implements are in RULES.md, sections 1 to 5.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import sys
from dataclasses import dataclass, field

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import commands

import roster as roster_mod

QUESTIONS = (
    "What is the system?",
    "Who will use it the day it works?",
    "How can a machine check it?",
)
BACKINGS_PER_OWNER = 3
MIN_BACKERS = 4
MAX_OPEN_IDEAS = 2
RECOMMIT_DAYS = 7
ENDED = {"released", "stopped"}  # the labels of an idea that has had its system
NO_RESPONSE = "_No response_"


def parse_time(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(dt.timezone.utc)


def show_time(when: dt.datetime) -> str:
    return when.strftime("%Y-%m-%d %H:%M UTC")


# --- the three answers -------------------------------------------------------

_HEADING = re.compile(r"^\s{0,3}(?:#{1,6}\s+(?P<a>.+?)\s*#*|\*\*(?P<b>.+?)\*\*:?)\s*$")


def missing_answers(body: str | None) -> list[str]:
    """The form's questions that the text leaves unanswered.

    GitHub writes a form's answers into the issue as one heading per question.
    An issue opened through the API can skip the form, so the text is read again here.
    """
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in (body or "").splitlines():
        match = _HEADING.match(line)
        title = (match["a"] or match["b"]).strip() if match else None
        if title is not None and title in QUESTIONS:
            current = title
            sections.setdefault(current, [])
        elif title is not None and match["a"]:
            current = None  # some other heading ends the answer
        elif current is not None:
            sections[current].append(line)
    missing = []
    for question in QUESTIONS:
        text = "\n".join(sections.get(question, [])).strip()
        if not text or text == NO_RESPONSE:
            missing.append(question)
    return missing


# --- reading the data --------------------------------------------------------

@dataclass
class Idea:
    number: int
    title: str
    created: dt.datetime
    proposer: str
    proposer_id: int
    labels: set[str]
    missing: list[str]
    backers: dict[str, dt.datetime] = field(default_factory=dict)  # owner -> when
    hearts: int = 0

    @property
    def seed(self) -> bool:
        return "seed" in self.labels

    @property
    def ready(self) -> bool:
        return "ready" in self.labels


class Incomplete(Exception):
    """The data directory does not hold one whole fetch. Nothing may be counted from it."""


def _load_json(path: pathlib.Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Incomplete(f"{path.name} is missing") from None
    except json.JSONDecodeError:
        raise Incomplete(f"{path.name} is cut short or is not JSON") from None


def fetched_at(data: pathlib.Path) -> dt.datetime:
    """When the fetch finished. Raises Incomplete if it did not finish or does not match the data."""
    marker = _load_json(data / "fetched.json")
    issues = _load_json(data / "ideas.json")
    if not isinstance(marker, dict) or marker.get("issues") != len(issues):
        raise Incomplete("fetched.json does not match ideas.json")
    return parse_time(marker["finished_at"])


def load_ideas(data: pathlib.Path) -> list[Idea]:
    fetched_at(data)
    ideas = []
    for issue in _load_json(data / "ideas.json"):
        if "pull_request" in issue or issue.get("state", "open") != "open":
            continue
        labels = {label["name"] for label in issue.get("labels", [])}
        if "idea" not in labels or labels & ENDED:
            continue
        ideas.append(Idea(
            number=issue["number"],
            title=issue["title"],
            created=parse_time(issue["created_at"]),
            proposer=issue["user"]["login"],
            proposer_id=issue["user"]["id"],
            labels=labels,
            missing=missing_answers(issue.get("body")),
        ))
    return ideas


@dataclass
class Count:
    ideas: list[Idea]
    notes: list[str]


def count(data: pathlib.Path, roster: roster_mod.Roster, sit_out: set[str] = frozenset()) -> Count:
    """Apply rules 3.1 to 3.3 and 5.6 to the data and return the ideas with their backers."""
    ideas = load_ideas(data)
    notes: list[str] = []
    sit_out = {name.lower() for name in sit_out}
    pledges: dict[str, dict[int, dt.datetime]] = {}  # owner -> idea number -> when
    unregistered = 0
    from_operator = 0

    for idea in ideas:
        for reaction in _load_json(data / "reactions" / f"{idea.number}.json"):
            content = reaction.get("content")
            if content == "heart":
                idea.hearts += 1
            if content != "+1":
                continue
            owner = roster.real_owner_of(reaction["user"]["id"])
            if owner is None:
                unregistered += 1
                continue
            if owner.operator:
                from_operator += 1
                continue
            when = parse_time(reaction["created_at"])
            mine = pledges.setdefault(owner.name, {})
            mine[idea.number] = min(when, mine.get(idea.number, when))

        # Test owners share accounts, and one account can leave only one thumbs-up,
        # so a test owner backs with a comment: `[name] /back`, and `[name] /unback`.
        comments = sorted(_load_json(data / "comments" / f"{idea.number}.json"), key=lambda c: (c["created_at"], c["id"]))
        for comment in comments:
            command = commands.parse(comment.get("body"))
            if command is None or command.name not in ("back", "unback"):
                continue
            if comment.get("updated_at", comment["created_at"]) != comment["created_at"]:
                notes.append(f"Comment {comment['id']} on #{idea.number} was edited after it was posted. Read it before you rely on it.")
            if command.actor is None:
                notes.append(f"Comment {comment['id']} on #{idea.number} names no test owner, so it was not counted. Registered owners back with a thumbs-up.")
                continue
            if not roster.test_owner_may_use(command.actor, comment["user"]["id"]):
                notes.append(f"Comment {comment['id']} on #{idea.number} speaks for {command.actor}, which is not a test owner on that account. It was not counted.")
                continue
            name = roster.get(command.actor).name
            mine = pledges.setdefault(name, {})
            if command.name == "back":
                mine.setdefault(idea.number, parse_time(comment["created_at"]))
            else:
                mine.pop(idea.number, None)

    by_number = {idea.number: idea for idea in ideas}
    for owner, mine in sorted(pledges.items()):
        if owner.lower() in sit_out:
            if mine:
                notes.append(f"{owner} sits out this pick, so their {len(mine)} backing(s) do not count (rule 5.6).")
            continue
        newest_first = sorted(mine.items(), key=lambda item: (item[1], item[0]), reverse=True)
        for number, when in newest_first[:BACKINGS_PER_OWNER]:
            by_number[number].backers[owner] = when
        dropped = [f"#{number}" for number, _ in newest_first[BACKINGS_PER_OWNER:]]
        if dropped:
            notes.append(f"{owner} backs {len(mine)} ideas. Only the three most recent count, so these do not: {', '.join(sorted(dropped))} (rule 3.2).")

    if unregistered:
        notes.append(f"{unregistered} thumbs-up from accounts that are not on the roster were not counted (rule 3.1).")
    if from_operator:
        notes.append(f"{from_operator} thumbs-up from the operator were not counted (rule 13.2).")

    for idea in ideas:
        for question in idea.missing:
            notes.append(f"#{idea.number} does not answer: {question} It cannot be picked (rule 1.2).")

    # Seeds do not count toward the limit of two open ideas. Neither do ideas opened
    # through an account that test owners share, because one account then speaks for many.
    shared = {a.id for o in roster.owners.values() if o.test for a in o.accounts}
    open_by_account: dict[int, list[Idea]] = {}
    for idea in ideas:
        if not idea.seed and idea.proposer_id not in shared:
            open_by_account.setdefault(idea.proposer_id, []).append(idea)
    for mine in open_by_account.values():
        if len(mine) > MAX_OPEN_IDEAS:
            numbers = ", ".join(f"#{idea.number}" for idea in sorted(mine, key=lambda i: i.number))
            notes.append(f"{mine[0].proposer} has {len(mine)} open ideas ({numbers}). An account holds at most two (rule 1.3).")

    ideas.sort(key=lambda idea: (-len(idea.backers), idea.created, idea.number))
    return Count(ideas, notes)


def being_built(ideas: list[Idea], skip: frozenset[int] = frozenset()) -> Idea | None:
    """The idea that is picked now. One in `skip` was passed over since."""
    return next((idea for idea in ideas if "picked" in idea.labels and idea.number not in skip), None)


def pick(ideas: list[Idea], skip: frozenset[int] = frozenset()) -> Idea | None:
    """The idea rule 5.2 picks: ready, complete, most backers, at least four, the older one on a tie.

    `skip` holds the ideas already picked in this round whose backers did not recommit (rule 5.5).
    """
    if being_built(ideas, skip):  # rule 5.1
        return None
    for idea in ideas:  # already ranked by backers, then age
        if idea.number in skip:
            continue
        if idea.ready and not idea.missing and len(idea.backers) >= MIN_BACKERS:
            return idea
    return None


# --- output ------------------------------------------------------------------

def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_board(result: Count, roster: roster_mod.Roster, fetched: dt.datetime, skip: frozenset[int] = frozenset()) -> str:
    real = sum(1 for o in roster.owners.values() if not o.test)
    test = sum(1 for o in roster.owners.values() if o.test)
    lines = [
        "# Board",
        "",
        f"Built from data fetched {show_time(fetched)}: {len(result.ideas)} open idea(s), {real} registered owner(s), and {test} test owner(s).",
        "",
    ]
    if result.ideas:
        lines += ["| Rank | Idea | Backers | Would use it | Ready | Proposed by |", "| --- | --- | --- | --- | --- | --- |"]
        for rank, idea in enumerate(result.ideas, 1):
            names = ", ".join(sorted(idea.backers, key=str.lower))
            backers = f"{len(idea.backers)}: {names}" if names else "0"
            title = f"#{idea.number} {_cell(idea.title)}" + (" (seed)" if idea.seed else "")
            lines.append(f"| {rank} | {title} | {_cell(backers)} | {idea.hearts} | {'yes' if idea.ready else 'no'} | {_cell(idea.proposer)} |")
        lines.append("")
    current, chosen = being_built(result.ideas, skip), pick(result.ideas, skip)
    if current:
        lines.append(f"**Pick:** no idea can be picked now. #{current.number} is picked, and one system is built at a time (rule 5.1).")
    elif chosen:
        lines.append(f"**Pick:** #{chosen.number} can be picked. It is ready and has {len(chosen.backers)} backers.")
    else:
        lines.append(f"**Pick:** no idea can be picked yet. An idea needs the `ready` label, all three answers, and at least {MIN_BACKERS} backers.")
    if skip:
        lines.append("")
        lines.append("Passed over in this pick, because fewer than four backers recommitted: " + ", ".join(f"#{n}" for n in sorted(skip)) + ".")
    if result.notes:
        lines += ["", "## Notes", ""] + [f"- {note}" for note in result.notes]
    return "\n".join(lines) + "\n"


def recommit_report(data: pathlib.Path, roster: roster_mod.Roster, result: Count, number: int, since: dt.datetime, now: dt.datetime) -> tuple[str, bool]:
    idea = next((i for i in result.ideas if i.number == number), None)
    if idea is None:
        return f"#{number} is not an open idea.\n", False
    deadline = since + dt.timedelta(days=RECOMMIT_DAYS)
    done: dict[str, dt.datetime] = {}
    for comment in sorted(_load_json(data / "comments" / f"{number}.json"), key=lambda c: (c["created_at"], c["id"])):
        command = commands.parse(comment.get("body"))
        if command is None or command.name != "recommit":
            continue
        when = parse_time(comment["created_at"])
        if not since <= when <= deadline:
            continue
        if command.actor is not None:
            if not roster.test_owner_may_use(command.actor, comment["user"]["id"]):
                continue
            name = roster.get(command.actor).name
        else:
            owner = roster.real_owner_of(comment["user"]["id"])
            if owner is None:
                continue
            name = owner.name
        if name in idea.backers:
            done.setdefault(name, when)
    waiting = sorted(set(idea.backers) - set(done), key=str.lower)
    enough = len(done) >= MIN_BACKERS
    lines = [
        f"# Recommit for #{idea.number} {idea.title}",
        "",
        f"Picked {show_time(since)}. Backers have until {show_time(deadline)} to recommit (rule 5.3).",
        "",
        f"Recommitted ({len(done)}): {', '.join(sorted(done, key=str.lower)) or 'nobody yet'}",
        f"Not yet ({len(waiting)}): {', '.join(waiting) or 'nobody'}",
        "",
    ]
    if enough:
        lines.append(f"**Result:** {len(done)} backers have recommitted. They are the team once they have named a steward and a deputy (rule 5.4).")
    elif now > deadline:
        lines.append(f"**Result:** only {len(done)} recommitted in time. The pick passes to the next ready idea (rule 5.5).")
    else:
        lines.append(f"**Result:** {len(done)} of the {MIN_BACKERS} needed so far.")
    return "\n".join(lines) + "\n", enough


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Count backings and build the board.")
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("board", "recommit"):
        p = sub.add_parser(name)
        p.add_argument("--data", required=True, type=pathlib.Path)
        p.add_argument("--roster", required=True, type=pathlib.Path)
        p.add_argument("--sit-out", default="", help="owners whose backings do not count in this pick, separated by commas")
        if name == "board":
            p.add_argument("--skip", default="", help="ideas passed over in this pick, as issue numbers separated by commas")
        if name == "recommit":
            p.add_argument("--idea", required=True, type=int)
            p.add_argument("--since", required=True, help="when the pick was made")
            p.add_argument("--now", default=None, help="the time to judge the deadline by; the default is the time now")
    sub.add_parser("answers")
    args = parser.parse_args(argv[1:])

    if args.action == "answers":
        missing = missing_answers(sys.stdin.read())
        for question in missing:
            print(f"Not answered: {question}")
        print("All three questions are answered." if not missing else f"{len(missing)} of 3 questions are not answered.")
        return 1 if missing else 0

    roster, problems = roster_mod.load(args.roster)
    if problems:
        for line in problems:
            print(line, file=sys.stderr)
        print("Fix the roster first: python3 tools/roster.py roster/", file=sys.stderr)
        return 2
    now = parse_time(args.now) if getattr(args, "now", None) else dt.datetime.now(dt.timezone.utc)
    sit_out = {name.strip() for name in args.sit_out.split(",") if name.strip()}
    try:
        fetched = fetched_at(args.data)
        result = count(args.data, roster, sit_out)
    except Incomplete as problem:
        print(f"The data is not one whole fetch: {problem}. Nothing was counted. Run tools/fetch.sh again.", file=sys.stderr)
        return 2
    if args.action == "board":
        skip = frozenset(int(n.strip().lstrip("#")) for n in args.skip.split(",") if n.strip())
        sys.stdout.write(render_board(result, roster, fetched, skip))
        return 0
    text, _ = recommit_report(args.data, roster, result, args.idea, parse_time(args.since), now)
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
