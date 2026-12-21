#!/usr/bin/env python3
"""Add the owners who asked to join, and remove the ones who left.

Usage: python3 tools/admit.py OWNER/REPO [--roster DIR] [--issue N] [--dry-run]

An owner joins by commenting /join on the issue labelled `join`, and leaves by
commenting /leave there (RULES.md, section 2). This command reads those
comments with the GitHub CLI. For each one it has not handled yet it does this:

- For /join it checks the account: a personal account, at least 90 days old,
  not barred, and not on the roster already. Then it writes roster/<login>.yml,
  with the day of the comment as the day the owner agreed to rule 16.
- For /leave it removes the owner's file.
- It adds one line to roster/joins.jsonl: accepted, or refused with the reason.

A comment is handled once, so running the command twice changes nothing. A
refused /join stays refused: the owner comments again once the reason is gone.

The command only reads from GitHub. Read what it printed, run tools/roster.py,
then commit and push the roster directory yourself. --dry-run writes nothing.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import commands

import roster as roster_mod

LABEL = "join"
LOG = "joins.jsonl"
AGE_DAYS = 90
HEADER = "# Added by tools/admit.py from the owner's /join comment. See roster/README.md.\n"


class GitHubError(RuntimeError):
    """GitHub, or the GitHub CLI, did not answer."""


def api(path: str) -> object:
    """One GET request through the GitHub CLI."""
    try:
        done = subprocess.run(["gh", "api", path], capture_output=True, text=True, check=False)
    except OSError as exc:
        raise GitHubError(f"the GitHub CLI (gh) could not be started: {exc}") from exc
    if done.returncode != 0:
        raise GitHubError(f"gh api {path} failed: {done.stderr.strip()[:300]}")
    try:
        return json.loads(done.stdout)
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


def parse_time(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(dt.timezone.utc)


def join_issue(repo: str) -> int:
    """The number of the one open issue labelled `join`."""
    found = [i["number"] for i in pages(f"repos/{repo}/issues?labels={LABEL}&state=open") if "pull_request" not in i]
    if len(found) != 1:
        what = "no open issue" if not found else f"{len(found)} open issues"
        raise GitHubError(f"{repo} has {what} labelled `{LABEL}`. Keep exactly one, or name it with --issue N.")
    return found[0]


def read_log(path: pathlib.Path) -> list[dict]:
    if not path.exists():
        return []
    lines = []
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            line = json.loads(raw)
        except ValueError as exc:
            raise ValueError(f"line {number} of {path.name} is not valid JSON") from exc
        if not isinstance(line, dict) or "src" not in line:
            raise ValueError(f"line {number} of {path.name} names no comment")
        lines.append(line)
    return lines


def _file_of(directory: pathlib.Path, name: str) -> pathlib.Path | None:
    for path in directory.glob("*.yml"):
        if path.stem.lower() == name.lower():
            return path
    return None


def _join(directory: pathlib.Path, roster: roster_mod.Roster, user: dict, at: dt.datetime, now: dt.datetime) -> tuple[str | None, str | None]:
    """Admit one account. Returns (the day it agreed, None) or (None, why not)."""
    login, ident = user["login"], user["id"]
    if user.get("type") != "User":
        return None, "only a person's own account joins, and this one is a bot or an organization"
    if ident in roster.barred:
        return None, "the account is barred"
    holder = next((o.name for o in roster.owners.values() if any(a.id == ident for a in o.accounts)), None)
    if holder:
        return None, f"the account is already on the roster, under {holder}"
    if not roster_mod.NAME_RE.match(login) or f"{login}.yml".lower() in {name.lower() for name in roster_mod.SKIP}:
        return None, f"the login {login} cannot be a roster name"
    if _file_of(directory, login) is not None:
        return None, f"the name {login} is already taken on the roster"
    account = api(f"users/{login}")
    if not isinstance(account, dict) or account.get("id") != ident:
        return None, f"GitHub no longer shows the login {login} for this account"
    age = now - parse_time(account["created_at"])
    if age < dt.timedelta(days=AGE_DAYS):
        day = (parse_time(account["created_at"]) + dt.timedelta(days=AGE_DAYS + 1)).date().isoformat()
        return None, (
            f"the account is {max(age.days, 0)} day(s) old, and an owner's account is at least {AGE_DAYS} days old. "
            f"Comment /join again on or after {day}"
        )
    agreed = at.date().isoformat()
    text = f"name: {login}\naccounts:\n  - login: {login}\n    id: {ident}\n    kind: personal\nagreed: {agreed}\n"
    (directory / f"{login}.yml").write_text(HEADER + text, encoding="utf-8")
    return agreed, None


def _leave(directory: pathlib.Path, roster: roster_mod.Roster, user: dict) -> str | None:
    """Remove the account's own entry. Returns why not, or None when it is removed."""
    owner = roster.real_owner_of(user["id"])
    if owner is None or not any(a.id == user["id"] and a.kind == "personal" for a in owner.accounts):
        return "the account has no entry of its own on the roster"
    if owner.operator:
        return "the operator's entry is changed by hand"
    path = _file_of(directory, owner.name)
    if path is None:
        return "the account has no entry of its own on the roster"
    path.unlink()
    return None


def admit(directory: pathlib.Path, comments: list[dict], now: dt.datetime) -> list[dict]:
    """Handle every /join and /leave not yet in the log. Returns the new log lines."""
    log_path = directory / LOG
    log = read_log(log_path)
    seen = {line["src"] for line in log}
    added: list[dict] = []
    for raw in comments:
        source = f"comment:{raw['id']}"
        command = commands.parse(raw.get("body"))
        if source in seen or command is None or command.name not in ("join", "leave"):
            continue
        roster, problems = roster_mod.load(directory)
        if problems:
            raise ValueError("The roster has problems. Fix them first:\n" + "\n".join(f"  {p}" for p in problems))
        user = raw["user"]
        at = raw.get("updated_at") or raw["created_at"]
        line: dict = {"n": len(log) + len(added) + 1, "at": at, "event": command.name, "src": source}
        line.update({"login": user["login"], "account": user["id"]})
        if raw.get("html_url"):
            line["url"] = raw["html_url"]
        if command.actor:
            why: str | None = "a test owner neither joins nor leaves: the operator writes its file"
        elif command.name == "join":
            agreed, why = _join(directory, roster, user, parse_time(at), now)
            if agreed:
                line["agreed"] = agreed
        else:
            why = _leave(directory, roster, user)
        line["ok"] = why is None
        if why:
            line["why"] = why
        # The line is written with the change it records, so a run that stops half way repeats nothing.
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
        added.append(line)
        seen.add(source)
    return added


def describe(line: dict) -> str:
    if not line["ok"]:
        return f"REFUSED {line['event']} by {line['login']}: {line['why']}"
    if line["event"] == "join":
        return f"joined {line['login']} ({line['account']}), agreed {line['agreed']}"
    return f"left {line['login']}"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Add the owners who asked to join, and remove the ones who left.")
    parser.add_argument("repo", help="the ideas repository, as OWNER/REPO")
    parser.add_argument("--roster", default="roster")
    parser.add_argument("--issue", type=int)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--now", help=argparse.SUPPRESS)
    args = parser.parse_args(argv[1:])

    directory = pathlib.Path(args.roster)
    if not directory.is_dir():
        print(f"{directory} is not a directory. Run this from the top of the ideas repository.", file=sys.stderr)
        return 2
    now = parse_time(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    scratch = None
    try:
        number = args.issue or join_issue(args.repo)
        comments = pages(f"repos/{args.repo}/issues/{number}/comments")
        target = directory
        if args.dry_run:
            scratch = tempfile.TemporaryDirectory()
            target = pathlib.Path(scratch.name) / "roster"
            shutil.copytree(directory, target)
        added = admit(target, comments, now)
    except (GitHubError, ValueError) as exc:
        print(f"{exc}\nNothing more was written.", file=sys.stderr)
        return 1
    finally:
        if scratch:
            scratch.cleanup()

    for line in added:
        print(describe(line))
    joined = sum(1 for line in added if line["ok"] and line["event"] == "join")
    left = sum(1 for line in added if line["ok"] and line["event"] == "leave")
    refused = sum(1 for line in added if not line["ok"])
    print(f"{joined} joined, {left} left, {refused} refused, from issue #{number}." + (" Nothing was written." if args.dry_run else ""))
    if added and not args.dry_run:
        print(f"Next: python3 tools/roster.py {directory}/, then commit and push {directory}/.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
