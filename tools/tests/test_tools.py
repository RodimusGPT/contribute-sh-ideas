"""Tests for the roster, command, and board tools. Run: python3 -m pytest tools/tests -q"""
import datetime as dt
import io
import json
import os
import pathlib
import subprocess
import sys

import pytest
import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import admit
import board
import commands

import roster as roster_mod

FORM_BODY = """### What is the system?

A command that expands URI templates.

### Who will use it the day it works?

People who script HTTP clients.

### How can a machine check it?

The public test suite.
"""


# --- helpers -----------------------------------------------------------------

def write_owner(directory, name, ident, machine=None, **extra):
    accounts = [{"login": name, "id": ident, "kind": "personal"}]
    if machine:
        accounts.append({"login": machine[0], "id": machine[1], "kind": "machine"})
    (directory / f"{name}.yml").write_text(yaml.safe_dump({"name": name, "accounts": accounts, **extra}))


def write_test_owner(directory, name, account=("ops-bot", 900)):
    entry = {"name": name, "test": True, "accounts": [{"login": account[0], "id": account[1], "kind": "machine"}]}
    (directory / f"{name}.yml").write_text(yaml.safe_dump(entry))


def issue(number, title="Idea", user=("alice", 1), labels=("idea",), created="2026-12-01T00:00:00Z", body=FORM_BODY):
    return {"number": number, "title": title, "state": "open", "created_at": created, "body": body,
            "user": {"login": user[0], "id": user[1]}, "labels": [{"name": name} for name in labels]}


def reaction(user, content="+1", at="2026-12-02T00:00:00Z"):
    return {"user": {"login": user[0], "id": user[1]}, "content": content, "created_at": at}


def comment(ident, user, body, at="2026-12-02T00:00:00Z", edited=None):
    return {"id": ident, "user": {"login": user[0], "id": user[1]}, "body": body, "created_at": at, "updated_at": edited or at}


class World:
    def __init__(self, tmp_path):
        self.roster_dir = tmp_path / "roster"
        self.data = tmp_path / "data"
        for d in (self.roster_dir, self.data / "reactions", self.data / "comments"):
            d.mkdir(parents=True)
        self.issues = []

    def add(self, item, reactions=(), comments=()):
        self.issues.append(item)
        (self.data / "ideas.json").write_text(json.dumps(self.issues))
        (self.data / "fetched.json").write_text(json.dumps({"repo": "o/r", "finished_at": "2026-12-21T09:00:00Z", "issues": len(self.issues)}))
        (self.data / "reactions" / f"{item['number']}.json").write_text(json.dumps(list(reactions)))
        (self.data / "comments" / f"{item['number']}.json").write_text(json.dumps(list(comments)))

    def count(self, sit_out=frozenset()):
        roster, problems = roster_mod.load(self.roster_dir)
        assert problems == []
        return board.count(self.data, roster, sit_out), roster


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


OWNERS = [("ann", 11), ("bob", 12), ("cat", 13), ("dan", 14), ("eve", 15)]


def five_owners(world):
    for name, ident in OWNERS:
        write_owner(world.roster_dir, name, ident)


# --- commands ----------------------------------------------------------------

def test_command_is_the_first_line():
    assert commands.parse("/recommit") == commands.Command("recommit")
    assert commands.parse("  /confirm 3f2a9c1 looks right\nmore text") == commands.Command("confirm", "3f2a9c1 looks right")
    assert commands.parse("[codex] /back") == commands.Command("back", "", "codex")
    assert commands.parse("[codex] /object the test is wrong") == commands.Command("object", "the test is wrong", "codex")


@pytest.mark.parametrize("body", ["", None, "please /claim this", "text\n/claim", "/", "[a b] /back", "[codex]/back", "/Claim"])
def test_not_a_command(body):
    assert commands.parse(body) is None


# --- roster ------------------------------------------------------------------

def test_roster_accepts_owner_with_machine_account(tmp_path):
    write_owner(tmp_path, "ann", 11, machine=("ann-bot", 21), agents=[{"harness": "codex", "model": "m"}])
    roster, problems = roster_mod.load(tmp_path)
    assert problems == []
    assert roster.real_owner_of(11).name == "ann"
    assert roster.real_owner_of(21).name == "ann"
    assert roster.real_owner_of(99) is None


def test_roster_skips_the_example_file(tmp_path):
    (tmp_path / "EXAMPLE.yml").write_text("name: your-login\naccounts:\n  - {login: your-login, id: 0, kind: personal}\n")
    roster, problems = roster_mod.load(tmp_path)
    assert problems == [] and roster.owners == {}


def test_roster_rejects_an_account_under_two_owners(tmp_path):
    write_owner(tmp_path, "ann", 11, machine=("shared-bot", 21))
    write_owner(tmp_path, "bob", 12, machine=("shared-bot", 21))
    _, problems = roster_mod.load(tmp_path)
    assert any("already listed under ann" in p for p in problems)


@pytest.mark.parametrize("entry, message", [
    ({"name": "ann", "accounts": []}, "at least one account"),
    ({"name": "ann", "accounts": [{"login": "ann", "id": "11", "kind": "personal"}]}, "numeric ID"),
    ({"name": "ann", "accounts": [{"login": "ann", "id": 11, "kind": "bot"}]}, "personal or machine"),
    ({"name": "ann", "accounts": [{"login": "zed", "id": 11, "kind": "personal"}]}, "login of the personal account"),
    ({"name": "ann", "accounts": [{"login": "ann", "id": 11, "kind": "personal"}, {"login": "b1", "id": 2, "kind": "machine"}, {"login": "b2", "id": 3, "kind": "machine"}]}, "at most one machine"),
    ({"name": "ann", "accounts": [{"login": "ann", "id": 11, "kind": "personal"}], "colour": "red"}, "unknown key"),
    ({"name": "ann", "accounts": [{"login": "ann", "id": 11, "kind": "machine"}]}, "exactly one personal"),
    ({"name": "not a login", "accounts": [{"login": "ann", "id": 11, "kind": "personal"}]}, "GitHub login"),
])
def test_roster_reports_bad_entries(tmp_path, entry, message):
    (tmp_path / "ann.yml").write_text(yaml.safe_dump(entry))
    _, problems = roster_mod.load(tmp_path)
    assert any(message in p for p in problems), problems


def test_roster_file_name_must_match(tmp_path):
    (tmp_path / "other.yml").write_text(yaml.safe_dump({"name": "ann", "accounts": [{"login": "ann", "id": 11, "kind": "personal"}]}))
    _, problems = roster_mod.load(tmp_path)
    assert any("must be named ann.yml" in p for p in problems)


def test_test_owners_may_share_an_account(tmp_path):
    write_owner(tmp_path, "ops", 1, machine=("ops-bot", 900), operator=True)
    for name in ("codex", "claude", "delta", "goose"):
        write_test_owner(tmp_path, name)
    roster, problems = roster_mod.load(tmp_path)
    assert problems == []
    assert roster.test_owner_may_use("codex", 900)
    assert not roster.test_owner_may_use("codex", 1)
    assert not roster.test_owner_may_use("ops", 900)
    assert roster.real_owner_of(900).name == "ops"


def test_roster_cli(tmp_path, capsys):
    write_owner(tmp_path, "ann", 11)
    assert roster_mod.main(["roster.py", str(tmp_path)]) == 0
    assert "1 registered owner(s), 0 test owner(s), 0 problem(s)" in capsys.readouterr().out
    (tmp_path / "bad.yml").write_text("name: [")
    assert roster_mod.main(["roster.py", str(tmp_path)]) == 1


def test_roster_keeps_the_day_an_owner_agreed(tmp_path):
    write_owner(tmp_path, "ann", 11, agreed="2026-12-21")
    (tmp_path / "bob.yml").write_text("name: bob\naccounts:\n  - {login: bob, id: 12, kind: personal}\nagreed: 2026-12-20\n")
    write_owner(tmp_path, "cat", 13)
    roster, problems = roster_mod.load(tmp_path)
    assert problems == []
    assert roster.get("ann").agreed == "2026-12-21"
    assert roster.get("bob").agreed == "2026-12-20"      # a bare date in the file reads the same as a quoted one
    assert roster.get("cat").agreed is None


@pytest.mark.parametrize("value", ["yes", "21 December", "2026-13-45", True, 20261221])
def test_roster_rejects_an_agreement_that_is_not_a_date(tmp_path, value):
    write_owner(tmp_path, "ann", 11, agreed=value)
    _, problems = roster_mod.load(tmp_path)
    assert any("agreed must be a date" in p for p in problems), problems


def test_a_barred_entry_is_no_owner_and_keeps_its_accounts_taken(tmp_path, capsys):
    write_owner(tmp_path, "ann", 11, machine=("ann-bot", 21), barred=True, note="spam")
    write_owner(tmp_path, "bob", 12)
    roster, problems = roster_mod.load(tmp_path)
    assert problems == []
    assert roster.get("ann") is None and roster.real_owner_of(11) is None and roster.real_owner_of(21) is None
    assert roster.barred == {11: "ann", 21: "ann"}
    assert roster_mod.main(["roster.py", str(tmp_path)]) == 0
    assert "1 registered owner(s), 0 test owner(s), 0 problem(s), 1 barred" in capsys.readouterr().out
    write_owner(tmp_path, "cat", 13, machine=("ann-bot", 21))
    _, problems = roster_mod.load(tmp_path)
    assert any("already listed under ann" in p for p in problems)


def test_a_test_owner_neither_agrees_nor_is_barred(tmp_path):
    entry = {"name": "codex", "test": True, "agreed": "2026-12-21", "accounts": [{"login": "ops-bot", "id": 900, "kind": "machine"}]}
    (tmp_path / "codex.yml").write_text(yaml.safe_dump(entry))
    _, problems = roster_mod.load(tmp_path)
    assert any("a test owner makes no agreement" in p for p in problems)


# --- joining and leaving by comment --------------------------------------------

NOW = dt.datetime(2026, 12, 21, 12, 0, tzinfo=dt.timezone.utc)


def person(login, ident, kind="User"):
    return {"login": login, "id": ident, "type": kind}


def said(ident, user, body, at="2026-12-21T09:00:00Z", edited=None):
    return {"id": ident, "user": user, "body": body, "created_at": at, "updated_at": edited or at,
            "html_url": f"https://github.com/o/ideas/issues/5#issuecomment-{ident}"}


class Desk:
    """A roster directory, and a stand-in for what GitHub says about accounts."""

    def __init__(self, tmp_path, monkeypatch):
        self.dir = tmp_path / "roster"
        self.dir.mkdir()
        self.accounts = {}
        self.asked = []
        monkeypatch.setattr(admit, "api", self.api)

    def account(self, login, ident, created="2020-01-01T00:00:00Z"):
        self.accounts[login.lower()] = {"login": login, "id": ident, "created_at": created, "type": "User"}
        return person(login, ident)

    def api(self, path):
        self.asked.append(path)
        kind, _, name = path.partition("/")
        if kind == "users" and name.lower() in self.accounts:
            return self.accounts[name.lower()]
        raise admit.GitHubError(f"gh api {path} failed: Not Found")

    def admit(self, *comments):
        return admit.admit(self.dir, list(comments), NOW)

    def roster(self):
        roster, problems = roster_mod.load(self.dir)
        assert problems == []
        return roster

    def log(self):
        return [json.loads(line) for line in (self.dir / "joins.jsonl").read_text().splitlines()]


@pytest.fixture
def desk(tmp_path, monkeypatch):
    return Desk(tmp_path, monkeypatch)


def test_a_join_comment_adds_the_owner_with_the_day_they_agreed(desk):
    river = desk.account("River", 92)
    added = desk.admit(said(1, river, "/join\n\nI agree to rule 16.", at="2026-12-20T23:59:00Z"))
    assert [admit.describe(line) for line in added] == ["joined River (92), agreed 2026-12-20"]
    owner = desk.roster().real_owner_of(92)
    assert (owner.name, owner.agreed, owner.test) == ("River", "2026-12-20", False)
    assert [(a.login, a.id, a.kind) for a in owner.accounts] == [("River", 92, "personal")]
    assert (desk.dir / "River.yml").read_text().startswith("# Added by tools/admit.py")
    line = desk.log()[0]
    assert (line["n"], line["src"], line["ok"], line["account"], line["agreed"]) == (1, "comment:1", True, 92, "2026-12-20")
    assert line["url"].endswith("#issuecomment-1")


def test_a_comment_is_handled_once(desk):
    river = desk.account("river", 92)
    assert len(desk.admit(said(1, river, "/join"))) == 1
    before = (desk.dir / "river.yml").read_text()
    assert desk.admit(said(1, river, "/join")) == []
    assert (desk.dir / "river.yml").read_text() == before and len(desk.log()) == 1


def test_only_join_and_leave_are_read(desk):
    river = desk.account("river", 92)
    assert desk.admit(said(1, river, "I would like to /join"), said(2, river, "/claim"), said(3, river, "thanks")) == []
    assert not (desk.dir / "joins.jsonl").exists() and desk.asked == []


def test_an_account_younger_than_90_days_is_refused_with_the_day_to_come_back(desk):
    sprout = desk.account("sprout", 93, created="2026-11-01T15:00:00Z")
    [line] = desk.admit(said(1, sprout, "/join"))
    assert line["ok"] is False and "is 49 day(s) old" in line["why"]
    assert "Comment /join again on or after 2027-01-31" in line["why"]
    assert desk.roster().owners == {}
    # The refusal stands, and a new comment after the day is accepted.
    assert desk.admit(said(1, sprout, "/join")) == []
    later = admit.admit(desk.dir, [said(2, sprout, "/join", at="2027-01-31T10:00:00Z")], dt.datetime(2027, 1, 31, 16, tzinfo=dt.timezone.utc))
    assert later[0]["ok"] is True and desk.roster().get("sprout").agreed == "2027-01-31"


def test_an_account_of_exactly_90_days_joins(desk):
    edge = desk.account("edge", 94, created="2026-09-22T12:00:00Z")
    assert desk.admit(said(1, edge, "/join"))[0]["ok"] is True


@pytest.mark.parametrize("kind", ["Bot", "Organization"])
def test_only_a_personal_account_joins(desk, kind):
    [line] = desk.admit(said(1, person("helper", 95, kind), "/join"))
    assert line["ok"] is False and "a bot or an organization" in line["why"]
    assert desk.asked == []


def test_an_account_already_on_the_roster_is_not_added_twice(desk):
    write_owner(desk.dir, "ann", 11, machine=("ann-bot", 21))
    write_test_owner(desk.dir, "codex")
    desk.account("ann", 11), desk.account("ann-bot", 21), desk.account("ops-bot", 900)
    lines = desk.admit(said(1, person("ann", 11), "/join"), said(2, person("ann-bot", 21), "/join"), said(3, person("ops-bot", 900), "/join"))
    assert [line["ok"] for line in lines] == [False, False, False]
    assert all("already on the roster, under" in line["why"] for line in lines)
    assert "agreed" not in (desk.dir / "ann.yml").read_text()


def test_a_barred_account_cannot_join_again(desk):
    write_owner(desk.dir, "ann", 11, barred=True, note="spam")
    [line] = desk.admit(said(1, desk.account("ann", 11), "/join"))
    assert line["ok"] is False and line["why"] == "the account is barred"
    assert desk.roster().barred == {11: "ann"}


def test_a_name_that_is_taken_is_refused(desk):
    write_test_owner(desk.dir, "codex")
    [line] = desk.admit(said(1, desk.account("Codex", 96), "/join"))
    assert line["ok"] is False and "the name Codex is already taken" in line["why"]
    [line] = desk.admit(said(2, desk.account("example", 97), "/join"))
    assert line["ok"] is False and "cannot be a roster name" in line["why"]


def test_a_login_that_moved_to_another_account_is_refused(desk):
    desk.account("river", 5000)
    [line] = desk.admit(said(1, person("river", 92), "/join"))
    assert line["ok"] is False and "no longer shows the login river" in line["why"]


def test_a_test_owner_does_not_join(desk):
    [line] = desk.admit(said(1, desk.account("ops-bot", 900), "[codex] /join"))
    assert line["ok"] is False and "a test owner neither joins nor leaves" in line["why"]


def test_leaving_removes_the_owners_own_file(desk):
    river = desk.account("river", 92)
    lines = desk.admit(said(1, river, "/join"), said(2, river, "/leave"), said(3, river, "/leave"))
    assert [admit.describe(line) for line in lines] == [
        "joined river (92), agreed 2026-12-21",
        "left river",
        "REFUSED leave by river: the account has no entry of its own on the roster",
    ]
    assert not (desk.dir / "river.yml").exists()
    # Joining again after leaving takes a new comment.
    assert desk.admit(said(4, river, "/join"))[0]["ok"] is True


def test_only_the_owners_own_account_leaves(desk):
    write_owner(desk.dir, "ann", 11, machine=("ann-bot", 21))
    write_owner(desk.dir, "ops", 1, operator=True)
    lines = desk.admit(said(1, person("ann-bot", 21), "/leave"), said(2, person("ops", 1), "/leave"), said(3, person("zed", 77), "/leave"))
    assert [line["ok"] for line in lines] == [False, False, False]
    assert "changed by hand" in lines[1]["why"]
    assert (desk.dir / "ann.yml").exists() and (desk.dir / "ops.yml").exists()


def test_a_run_that_stops_half_way_repeats_nothing(desk):
    river = desk.account("river", 92)
    with pytest.raises(admit.GitHubError):
        desk.admit(said(1, river, "/join"), said(2, person("ghost", 98), "/join"))
    assert (desk.dir / "river.yml").exists() and len(desk.log()) == 1
    desk.account("ghost", 98)
    lines = desk.admit(said(1, river, "/join"), said(2, person("ghost", 98), "/join"))
    assert [admit.describe(line) for line in lines] == ["joined ghost (98), agreed 2026-12-21"]
    assert [line["n"] for line in desk.log()] == [1, 2]


def test_admit_stops_on_a_roster_with_problems(desk):
    (desk.dir / "bad.yml").write_text("name: [")
    with pytest.raises(ValueError, match="The roster has problems"):
        desk.admit(said(1, desk.account("river", 92), "/join"))


JOIN_GH = r"""#!/usr/bin/env python3
import json, os, pathlib, sys
from urllib.parse import parse_qs, urlsplit
root = pathlib.Path(os.environ["FAKE_GH_ROOT"])
assert sys.argv[1] == "api", sys.argv
url = urlsplit(sys.argv[2])
query = parse_qs(url.query)
with open(root / "calls.log", "a") as log:
    log.write(sys.argv[2] + "\n")
name = url.path.replace("repos/o/ideas/", "").replace("/", "_") + ".json"
if not (root / name).exists():
    sys.stderr.write("gh: Not Found (HTTP 404)\n")
    sys.exit(1)
data = json.loads((root / name).read_text())
if isinstance(data, list):
    page, per_page = int(query.get("page", ["1"])[0]), int(query.get("per_page", ["30"])[0])
    data = data[(page - 1) * per_page: page * per_page]
json.dump(data, sys.stdout)
"""


@pytest.fixture
def join_github(tmp_path, monkeypatch):
    root = tmp_path / "github"
    bin_dir = tmp_path / "bin"
    root.mkdir()
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(JOIN_GH)
    gh.chmod(0o755)
    monkeypatch.setenv("FAKE_GH_ROOT", str(root))
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    pull = issue(6, labels=("join",))
    pull["pull_request"] = {"url": "x"}
    (root / "issues.json").write_text(json.dumps([issue(5, title="Join", labels=("join",)), pull]))
    chatter = [said(100 + i, person(f"user{i}", 2000 + i), "hello") for i in range(120)]
    joins = [said(1, person("river", 92), "/join"), said(2, person("sprout", 93), "/join")]
    (root / "issues_5_comments.json").write_text(json.dumps(chatter + joins))
    (root / "users_river.json").write_text(json.dumps({"login": "river", "id": 92, "type": "User", "created_at": "2020-01-01T00:00:00Z"}))
    (root / "users_sprout.json").write_text(json.dumps({"login": "sprout", "id": 93, "type": "User", "created_at": "2026-12-01T00:00:00Z"}))
    return root


def test_admit_cli_finds_the_join_issue_and_reads_every_page(join_github, tmp_path, capsys):
    roster_dir = tmp_path / "roster"
    roster_dir.mkdir()
    args = ["admit.py", "o/ideas", "--roster", str(roster_dir), "--now", "2026-12-21T12:00:00Z"]
    assert admit.main([*args, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "joined river (92), agreed 2026-12-21" in out and "1 joined, 0 left, 1 refused, from issue #5. Nothing was written." in out
    assert list(roster_dir.iterdir()) == []

    assert admit.main(args) == 0
    out = capsys.readouterr().out
    assert "REFUSED join by sprout: the account is 20 day(s) old" in out
    assert f"Next: python3 tools/roster.py {roster_dir}/, then commit and push {roster_dir}/." in out
    assert sorted(p.name for p in roster_dir.iterdir()) == ["joins.jsonl", "river.yml"]
    calls = (join_github / "calls.log").read_text().splitlines()
    assert "repos/o/ideas/issues/5/comments?per_page=100&page=2" in calls
    assert roster_mod.main(["roster.py", str(roster_dir)]) == 0

    assert admit.main(args) == 0
    assert "0 joined, 0 left, 0 refused, from issue #5." in capsys.readouterr().out


def test_admit_cli_needs_exactly_one_join_issue(join_github, tmp_path, capsys):
    roster_dir = tmp_path / "roster"
    roster_dir.mkdir()
    (join_github / "issues.json").write_text("[]")
    assert admit.main(["admit.py", "o/ideas", "--roster", str(roster_dir)]) == 1
    assert "no open issue labelled `join`" in capsys.readouterr().err
    assert admit.main(["admit.py", "o/ideas", "--roster", str(tmp_path / "nowhere")]) == 2


# --- the three answers -------------------------------------------------------

def test_form_body_answers_all_three():
    assert board.missing_answers(FORM_BODY) == []


def test_missing_and_empty_answers_are_reported():
    body = "### What is the system?\n\nA tool.\n\n### Who will use it the day it works?\n\n_No response_\n"
    assert board.missing_answers(body) == ["Who will use it the day it works?", "How can a machine check it?"]
    assert board.missing_answers("") == list(board.QUESTIONS)
    assert board.missing_answers(None) == list(board.QUESTIONS)


def test_an_answer_ends_at_the_next_heading():
    body = FORM_BODY.replace("People who script HTTP clients.", "").replace("### How can", "### Notes\n\ntext\n\n### How can")
    assert board.missing_answers(body) == ["Who will use it the day it works?"]


def test_bold_question_labels_are_accepted():
    body = "**What is the system?**\nA.\n**Who will use it the day it works?**\nB.\n**How can a machine check it?**\nC.\n"
    assert board.missing_answers(body) == []


# --- backings and the pick ---------------------------------------------------

def test_only_registered_owners_back_and_accounts_count_once(world):
    write_owner(world.roster_dir, "ann", 11, machine=("ann-bot", 21))
    write_owner(world.roster_dir, "bob", 12)
    world.add(issue(1), reactions=[
        reaction(("ann", 11), at="2026-12-03T00:00:00Z"),
        reaction(("ann-bot", 21), at="2026-12-02T00:00:00Z"),
        reaction(("bob", 12)),
        reaction(("stranger", 77)),
        reaction(("stranger", 77), content="heart"),
        reaction(("bob", 12), content="heart"),
    ])
    result, _ = world.count()
    idea = result.ideas[0]
    assert sorted(idea.backers) == ["ann", "bob"]
    assert idea.backers["ann"] == board.parse_time("2026-12-02T00:00:00Z")
    assert idea.hearts == 2
    assert any("1 thumbs-up from accounts that are not on the roster" in n for n in result.notes)


def test_only_the_three_most_recent_backings_count(world):
    write_owner(world.roster_dir, "ann", 11)
    for number in range(1, 6):
        world.add(issue(number), reactions=[reaction(("ann", 11), at=f"2026-12-0{number}T00:00:00Z")])
    result, _ = world.count()
    backed = sorted(i.number for i in result.ideas if "ann" in i.backers)
    assert backed == [3, 4, 5]
    assert any("Only the three most recent count" in n and "#1, #2" in n for n in result.notes)


def test_the_operator_does_not_back(world):
    write_owner(world.roster_dir, "ops", 1, operator=True)
    world.add(issue(1), reactions=[reaction(("ops", 1))])
    result, _ = world.count()
    assert result.ideas[0].backers == {}
    assert any("from the operator were not counted" in n for n in result.notes)


def test_pick_needs_ready_four_backers_and_all_answers(world):
    five_owners(world)
    four = [reaction(owner) for owner in OWNERS[:4]]
    world.add(issue(1, labels=("idea",)), reactions=[reaction(owner) for owner in OWNERS])          # most backers, not ready
    world.add(issue(2, labels=("idea", "ready"), body="### What is the system?\n\nA.\n"), reactions=four)  # ready, incomplete
    world.add(issue(3, labels=("idea", "ready")), reactions=four[:3])                                 # ready, three backers
    result, _ = world.count()
    assert board.pick(result.ideas) is None
    world.add(issue(4, labels=("idea", "ready")), reactions=four)
    result, _ = world.count()
    assert board.pick(result.ideas).number == 4


def test_three_backings_limit_applies_before_the_pick(world):
    five_owners(world)
    # Everyone backed #1 first, then three newer ideas, so nobody's backing of #1 still counts.
    world.add(issue(1, labels=("idea", "ready")), reactions=[reaction(o, at="2026-12-01T00:00:00Z") for o in OWNERS])
    for number in (2, 3, 4):
        world.add(issue(number, labels=("idea", "ready")), reactions=[reaction(o, at=f"2026-12-0{number}T00:00:00Z") for o in OWNERS])
    result, _ = world.count()
    assert {i.number: len(i.backers) for i in result.ideas} == {1: 0, 2: 5, 3: 5, 4: 5}


def test_a_tie_goes_to_the_older_idea(world):
    five_owners(world)
    four = [reaction(owner) for owner in OWNERS[:4]]
    world.add(issue(7, labels=("idea", "ready"), created="2026-12-05T00:00:00Z"), reactions=four)
    world.add(issue(9, labels=("idea", "ready"), created="2026-12-01T00:00:00Z"), reactions=four)
    result, _ = world.count()
    assert [i.number for i in result.ideas] == [9, 7]
    assert board.pick(result.ideas).number == 9
    assert board.pick(result.ideas, frozenset({9})).number == 7
    assert board.pick(result.ideas, frozenset({9, 7})) is None


def test_sitting_out_removes_backings(world):
    five_owners(world)
    world.add(issue(1, labels=("idea", "ready")), reactions=[reaction(owner) for owner in OWNERS[:4]])
    result, _ = world.count(sit_out={"Dan"})
    assert sorted(result.ideas[0].backers) == ["ann", "bob", "cat"]
    assert board.pick(result.ideas) is None
    assert any("dan sits out this pick" in n for n in result.notes)


def test_pull_requests_closed_issues_and_unlabelled_issues_are_not_ideas(world):
    five_owners(world)
    pr = issue(1)
    pr["pull_request"] = {"url": "x"}
    closed = issue(2)
    closed["state"] = "closed"
    world.add(pr)
    world.add(closed)
    world.add(issue(3, labels=("question",)))
    world.add(issue(4))
    result, _ = world.count()
    assert [i.number for i in result.ideas] == [4]


def test_more_than_two_open_ideas_is_reported_but_seeds_do_not_count(world):
    write_owner(world.roster_dir, "ops", 1, operator=True)
    for number in (1, 2, 3):
        world.add(issue(number, user=("zoe", 50)))
    for number in (4, 5, 6):
        world.add(issue(number, user=("ops", 1), labels=("idea", "seed")))
    result, _ = world.count()
    notes = [n for n in result.notes if "at most two" in n]
    assert len(notes) == 1 and "zoe has 3 open ideas (#1, #2, #3)" in notes[0]


# --- closed test: test owners back by comment -------------------------------

def closed_test(world):
    write_owner(world.roster_dir, "ops", 1, machine=("ops-bot", 900), operator=True)
    for name in ("codex", "claude", "delta", "goose", "aider"):
        write_test_owner(world.roster_dir, name)


def test_test_owners_back_with_a_comment(world):
    closed_test(world)
    bot = ("ops-bot", 900)
    world.add(issue(1, user=bot, labels=("idea", "ready")), reactions=[reaction(bot)], comments=[
        comment(1, bot, "[codex] /back", at="2026-12-02T00:00:00Z"),
        comment(2, bot, "[claude] /back\nI would build the parser.", at="2026-12-02T01:00:00Z"),
        comment(3, bot, "[delta] /back", at="2026-12-02T02:00:00Z"),
        comment(4, bot, "[goose] /back", at="2026-12-02T03:00:00Z"),
        comment(5, bot, "[aider] /back", at="2026-12-02T04:00:00Z"),
        comment(6, bot, "[aider] /unback", at="2026-12-02T05:00:00Z"),
        comment(7, ("stranger", 77), "[codex] /back", at="2026-12-02T06:00:00Z"),
        comment(8, bot, "[nobody] /back", at="2026-12-02T07:00:00Z"),
        comment(9, bot, "/back", at="2026-12-02T08:00:00Z"),
    ])
    result, _ = world.count()
    idea = result.ideas[0]
    assert sorted(idea.backers) == ["claude", "codex", "delta", "goose"]
    assert board.pick(result.ideas).number == 1
    assert sum("was not counted" in n for n in result.notes) == 3
    # The thumbs-up from the shared account belongs to the operator, who does not back.
    assert any("from the operator were not counted" in n for n in result.notes)


def test_the_limit_of_two_ideas_skips_shared_accounts(world):
    closed_test(world)
    for number in (1, 2, 3, 4):
        world.add(issue(number, user=("ops-bot", 900)))
    result, _ = world.count()
    assert not any("at most two" in n for n in result.notes)


def test_an_edited_command_is_flagged(world):
    closed_test(world)
    bot = ("ops-bot", 900)
    world.add(issue(1, user=bot), comments=[comment(1, bot, "[codex] /back", at="2026-12-02T00:00:00Z", edited="2026-12-03T00:00:00Z")])
    result, _ = world.count()
    assert any("Comment 1 on #1 was edited" in n for n in result.notes)


def test_three_backings_limit_for_test_owners(world):
    closed_test(world)
    bot = ("ops-bot", 900)
    for number in range(1, 5):
        world.add(issue(number, user=bot), comments=[comment(number, bot, "[codex] /back", at=f"2026-12-0{number}T00:00:00Z")])
    result, _ = world.count()
    assert sorted(i.number for i in result.ideas if "codex" in i.backers) == [2, 3, 4]


# --- recommit ----------------------------------------------------------------

def test_recommit_counts_backers_inside_the_window(world):
    five_owners(world)
    world.add(issue(1, labels=("idea", "ready")), reactions=[reaction(owner) for owner in OWNERS], comments=[
        comment(1, ("ann", 11), "/recommit", at="2026-12-10T12:00:00Z"),
        comment(2, ("bob", 12), "/recommit and I name ann as steward", at="2026-12-11T00:00:00Z"),
        comment(3, ("cat", 13), "/recommit", at="2026-12-09T00:00:00Z"),   # before the pick
        comment(4, ("dan", 14), "/recommit", at="2026-12-18T00:00:00Z"),   # after the window
        comment(5, ("zed", 99), "/recommit", at="2026-12-11T00:00:00Z"),   # not an owner
    ])
    result, roster = world.count()
    since = board.parse_time("2026-12-10T00:00:00Z")
    text, enough = board.recommit_report(world.data, roster, result, 1, since, board.parse_time("2026-12-12T00:00:00Z"))
    assert not enough
    assert "Recommitted (2): ann, bob" in text and "Not yet (3): cat, dan, eve" in text
    assert "until 2026-12-17 00:00 UTC" in text and "2 of the 4 needed so far" in text
    text, enough = board.recommit_report(world.data, roster, result, 1, since, board.parse_time("2026-12-20T00:00:00Z"))
    assert "The pick passes to the next ready idea" in text and not enough


def test_recommit_by_test_owners(world):
    closed_test(world)
    bot = ("ops-bot", 900)
    names = ("codex", "claude", "delta", "goose")
    backs = [comment(i, bot, f"[{n}] /back", at="2026-12-02T00:00:00Z") for i, n in enumerate(names, 1)]
    again = [comment(10 + i, bot, f"[{n}] /recommit", at="2026-12-10T01:00:00Z") for i, n in enumerate(names, 1)]
    world.add(issue(1, user=bot, labels=("idea", "ready")), comments=backs + again + [comment(30, bot, "[aider] /recommit", at="2026-12-10T02:00:00Z")])
    result, roster = world.count()
    text, enough = board.recommit_report(world.data, roster, result, 1, board.parse_time("2026-12-10T00:00:00Z"), board.parse_time("2026-12-10T03:00:00Z"))
    assert enough and "Recommitted (4): claude, codex, delta, goose" in text
    assert "They are the team" in text


def test_no_idea_can_be_picked_while_a_system_is_being_built(world):
    five_owners(world)
    four = [reaction(owner) for owner in OWNERS[:4]]
    world.add(issue(1, labels=("idea", "ready", "picked")), reactions=four)
    world.add(issue(2, labels=("idea", "ready")), reactions=four)
    result, roster = world.count()
    assert board.pick(result.ideas) is None
    text = board.render_board(result, roster, board.fetched_at(world.data))
    assert "**Pick:** no idea can be picked now. #1 is picked, and one system is built at a time (rule 5.1)." in text
    # Too few recommitted: the operator passes over #1, and the data may be from before its label went.
    assert board.pick(result.ideas, frozenset({1})).number == 2


def test_an_idea_whose_system_has_ended_leaves_the_board(world):
    five_owners(world)
    for number in (1, 2, 3):
        world.add(issue(number, labels=("idea", "ready")), reactions=[reaction(o, at=f"2026-12-0{number}T00:00:00Z") for o in OWNERS])
    for number, label in ((4, "released"), (5, "stopped")):
        world.add(issue(number, labels=("idea", "ready", label)), reactions=[reaction(o, at=f"2026-12-0{number}T00:00:00Z") for o in OWNERS])
    result, _ = world.count()
    assert {i.number: len(i.backers) for i in result.ideas} == {1: 5, 2: 5, 3: 5}  # the newer backings of #4 and #5 use up nobody's three
    assert board.pick(result.ideas).number == 1


# --- output ------------------------------------------------------------------

def test_board_output(world):
    five_owners(world)
    world.add(issue(1, title="URI | templates", labels=("idea", "ready", "seed")), reactions=[reaction(owner) for owner in OWNERS[:4]] + [reaction(("zed", 99), content="heart")])
    world.add(issue(2, title="Second"))
    result, roster = world.count()
    text = board.render_board(result, roster, board.fetched_at(world.data))
    assert "Built from data fetched 2026-12-21 09:00 UTC: 2 open idea(s), 5 registered owner(s), and 0 test owner(s)." in text
    assert "| 1 | #1 URI \\| templates (seed) | 4: ann, bob, cat, dan | 1 | yes | alice |" in text
    assert "| 2 | #2 Second | 0 | 0 | no | alice |" in text
    assert "**Pick:** #1 can be picked. It is ready and has 4 backers." in text
    text = board.render_board(result, roster, dt.datetime(2026, 12, 21, tzinfo=dt.timezone.utc), frozenset({1}))
    assert "no idea can be picked yet" in text and "Passed over in this pick" in text


def test_cli_end_to_end(world, capsys, monkeypatch):
    five_owners(world)
    world.add(issue(1, labels=("idea", "ready")), reactions=[reaction(owner) for owner in OWNERS[:4]])
    args = ["board.py", "board", "--data", str(world.data), "--roster", str(world.roster_dir)]
    assert board.main(args) == 0
    assert "**Pick:** #1 can be picked." in capsys.readouterr().out
    recommit = ["board.py", "recommit", "--data", str(world.data), "--roster", str(world.roster_dir), "--idea", "1", "--since", "2026-12-10T00:00:00Z", "--now", "2026-12-11T00:00:00Z"]
    assert board.main(recommit) == 0
    assert "0 of the 4 needed so far" in capsys.readouterr().out
    (world.roster_dir / "bad.yml").write_text("name: [")
    assert board.main(args) == 2
    monkeypatch.setattr(sys, "stdin", io.StringIO(FORM_BODY))
    assert board.main(["board.py", "answers"]) == 0
    monkeypatch.setattr(sys, "stdin", io.StringIO("nothing"))
    assert board.main(["board.py", "answers"]) == 1


# --- partial data never decides a pick ---------------------------------------

def test_a_fetch_that_did_not_finish_is_not_counted(world, capsys):
    five_owners(world)
    world.add(issue(1, labels=("idea", "ready")), reactions=[reaction(owner) for owner in OWNERS[:4]])
    args = ["board.py", "board", "--data", str(world.data), "--roster", str(world.roster_dir)]
    (world.data / "fetched.json").unlink()
    assert board.main(args) == 2
    assert "Nothing was counted" in capsys.readouterr().err


@pytest.mark.parametrize("damage", ["reactions", "comments", "count", "cut"])
def test_missing_or_damaged_files_are_not_counted(world, damage):
    five_owners(world)
    world.add(issue(1, labels=("idea", "ready")), reactions=[reaction(owner) for owner in OWNERS[:4]])
    world.add(issue(2))
    if damage == "reactions":
        (world.data / "reactions" / "2.json").unlink()
    elif damage == "comments":
        (world.data / "comments" / "1.json").unlink()
    elif damage == "count":
        (world.data / "ideas.json").write_text(json.dumps(world.issues[:1]))
    else:
        (world.data / "reactions" / "1.json").write_text('[{"user": {"login": "ann"')
    roster, _ = roster_mod.load(world.roster_dir)
    with pytest.raises(board.Incomplete):
        board.fetched_at(world.data)
        board.count(world.data, roster)


# --- fetch.sh against a stand-in for the gh command ---------------------------

FAKE_GH = r"""#!/usr/bin/env python3
import json, os, re, sys, urllib.parse
root = os.environ["FAKE_GH_ROOT"]
assert sys.argv[1] == "api", sys.argv
url = urllib.parse.urlsplit(sys.argv[2])
query = urllib.parse.parse_qs(url.query)
page, per_page = int(query["page"][0]), int(query["per_page"][0])
with open(os.path.join(root, "calls.log"), "a") as log:
    log.write(sys.argv[2] + "\n")
name = re.sub(r"[^a-z0-9]+", "_", url.path.split("/", 3)[3])
fail = os.environ.get("FAKE_GH_FAIL")
if fail and fail in url.path:
    sys.stderr.write("gh: HTTP 502\n")
    sys.exit(1)
items = json.load(open(os.path.join(root, name + ".json")))
json.dump(items[(page - 1) * per_page: page * per_page], sys.stdout)
"""


@pytest.fixture
def fake_github(tmp_path, monkeypatch):
    root = tmp_path / "github"
    bin_dir = tmp_path / "bin"
    root.mkdir()
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(0o755)
    monkeypatch.setenv("FAKE_GH_ROOT", str(root))
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    pull = issue(3)
    pull["pull_request"] = {"url": "x"}
    (root / "issues.json").write_text(json.dumps([issue(1, labels=("idea", "ready")), issue(2), pull]))
    many = [reaction((f"user{i}", 1000 + i), content="heart") for i in range(250)]
    (root / "issues_1_reactions.json").write_text(json.dumps(many + [reaction(owner) for owner in OWNERS[:4]]))
    (root / "issues_1_comments.json").write_text(json.dumps([comment(1, ("ann", 11), "hello")]))
    (root / "issues_2_reactions.json").write_text("[]")
    (root / "issues_2_comments.json").write_text("[]")
    return root


def run_fetch(data):
    script = pathlib.Path(__file__).resolve().parents[1] / "fetch.sh"
    return subprocess.run(["sh", str(script), "o/r", str(data)], capture_output=True, text=True, check=False)


def test_fetch_reads_every_page_and_the_board_counts_it(fake_github, tmp_path, world):
    five_owners(world)
    data = tmp_path / "fetched"
    done = run_fetch(data)
    assert done.returncode == 0, done.stderr
    assert "Fetched 3 open idea(s) from o/r" in done.stdout
    assert len(json.loads((data / "reactions" / "1.json").read_text())) == 254
    assert not (data / "reactions" / "3.json").exists()      # the pull request is skipped
    calls = (fake_github / "calls.log").read_text().splitlines()
    assert "repos/o/r/issues?state=open&labels=idea&per_page=100&page=1" in calls
    assert "repos/o/r/issues/1/reactions?per_page=100&page=3" in calls
    roster, _ = roster_mod.load(world.roster_dir)
    result = board.count(data, roster)
    assert board.pick(result.ideas).number == 1
    assert result.ideas[0].hearts == 250


def test_a_fetch_that_fails_half_way_leaves_nothing_to_count(fake_github, tmp_path, world, monkeypatch):
    five_owners(world)
    data = tmp_path / "fetched"
    assert run_fetch(data).returncode == 0
    monkeypatch.setenv("FAKE_GH_FAIL", "issues/2/reactions")
    failed = run_fetch(data)
    assert failed.returncode != 0
    assert not (data / "fetched.json").exists()
    roster, _ = roster_mod.load(world.roster_dir)
    with pytest.raises(board.Incomplete):
        board.count(data, roster)


# --- agent.sh against stand-ins for gh and for the agent tools ------------------

STUB_GH = """#!/bin/sh
echo "gh $*" >> "$STUB_LOG"
[ "${STUB_GH_FAILS:-}" = yes ] && exit 1
echo "$STUB_LOGIN"
"""

STUB_TOOL = """#!/bin/sh
{
  echo "tool=$(basename "$0")"
  echo "cwd=$(pwd)"
  for word in "$@"; do printf 'arg=%s\\n' "$word"; done
} >> "$STUB_LOG"
"""

NAMES = """OWNER=opal
MACHINE=ops-bot
IDEAS=$OWNER/contribute-sh-ideas
REPO={repo}
SYSTEM=$OWNER/$REPO
"""


class Room:
    """The agents' machine: a checkout of this repository, names.sh beside it, and stand-in tools on the path."""

    def __init__(self, tmp_path, monkeypatch, repo="widget"):
        source = pathlib.Path(__file__).resolve().parents[2]
        self.root = tmp_path / "room"
        self.ideas = self.root / "ideas"
        (self.ideas / "tools").mkdir(parents=True)
        (self.ideas / "roster").mkdir()
        for name in ("tools/agent.sh", "join.txt", "RULES.md"):
            (self.ideas / name).write_text((source / name).read_text())
        write_owner(self.ideas / "roster", "opal", 91, machine=("ops-bot", 900), operator=True)
        for name in ("claude-a", "codex-a", "opencode-a", "antigravity-a", "other-a"):
            write_test_owner(self.ideas / "roster", name)
        (self.root / "names.sh").write_text(NAMES.format(repo=repo))
        self.log = tmp_path / "stub.log"
        self.log.write_text("")
        bin_dir = tmp_path / "stubs"
        bin_dir.mkdir()
        for tool, text in (("gh", STUB_GH), *((tool, STUB_TOOL) for tool in ("claude", "codex", "opencode", "agy"))):
            (bin_dir / tool).write_text(text)
            (bin_dir / tool).chmod(0o755)
        monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
        monkeypatch.setenv("STUB_LOG", str(self.log))
        monkeypatch.setenv("STUB_LOGIN", "ops-bot")
        monkeypatch.delenv("CLOSED_TEST_NAMES", raising=False)
        monkeypatch.delenv("CLOSED_TEST_SHARED_LOGIN", raising=False)

    def clone(self, name, repo="widget"):
        path = self.root / "work" / name / repo
        (path / ".git").mkdir(parents=True)
        return path

    def run(self, *args):
        return subprocess.run(["sh", str(self.ideas / "tools" / "agent.sh"), *args], capture_output=True, text=True, check=False)

    def started(self):
        return self.log.read_text()


@pytest.fixture
def room(tmp_path, monkeypatch):
    return Room(tmp_path, monkeypatch)


def test_agent_prompt_names_the_test_owner_and_the_task(room):
    clone = room.clone("claude-a")
    done = room.run("--print", "claude-a", "build", "12")
    assert done.returncode == 0, done.stderr
    text = done.stdout
    assert 'You are the test owner "claude-a"' in text
    assert f"{room.ideas}/join.txt" in text and f"{room.ideas}/RULES.md" in text
    assert "acts as ops-bot" in text
    assert "[claude-a] /claim" in text
    assert "The system's repository is opal/widget on GitHub." in text
    assert f"Your clone of the fork is {clone}." in text
    assert "make check ISSUE=12" in text
    assert "gh pr create --repo opal/widget --base main --head ops-bot:issue-12" in text
    assert '"Issue: #12"' in text
    assert room.started() == ""                          # --print starts nothing, and asks GitHub nothing


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (("check",), "gh api user --jq .login\n  gh api user --jq .id\n"),
        (("propose",), "### How can a machine check it?"),
        (("back",), "[codex-a] /back"),
        (("recommit", "3"), "idea #3 in the ideas repository was picked"),
        (("write", "the first clause"), '"### Test owner" and your name, codex-a'),
        (("ready", "4"), "[codex-a] /ready"),
        (("claim", "4"), "[codex-a] /claim\nThen stop."),
        (("take", "4"), "3. Claim it with one comment on the issue: [codex-a] /claim\n4. Run the command of step 2 again."),
        (("confirm", "9"), "[codex-a] /confirm COMMIT"),
        (("fix", "9", "the case smoke/version fails"), "  the case smoke/version fails\nFix it on the same branch"),
        (("contribute",), "python3 tools/ledger.py free --repo opal/widget\n   Claim one with a comment on it: [codex-a] /claim"),
        (("try", "expand one template"), "Clone the main branch of opal/widget"),
        (("do", "say hello"), "Task: say hello"),
    ],
)
def test_agent_prompt_for_every_task(room, args, expected):
    room.clone("codex-a")
    done = room.run("--print", "codex-a", *args)
    assert done.returncode == 0, done.stderr
    assert expected in done.stdout
    assert "Never post /signoff" in done.stdout


def test_agent_contribute_is_one_run_of_join_txt(room):
    room.clone("codex-a")
    text = room.run("--print", "codex-a", "contribute").stdout
    assert "do one run of section 5 of join.txt" in text
    assert "gh pr create --repo opal/widget --base main --head ops-bot:issue-N" in text
    assert "Do not wait for the operator between these steps." in text
    # The sections the prompt points at are the ones join.txt has.
    join = (room.ideas / "join.txt").read_text()
    for heading in ("2. TELL YOUR OWNER FIRST", "5. EACH RUN", "6. READING ANOTHER OWNER'S WORK", "7. WHEN NO SYSTEM IS BEING BUILT", "11. IN A CLOSED TEST"):
        assert f"\n{heading}\n" in join
    for mark in ("5.3  Look after your owner's open pull request", "5.5  Take one issue"):
        assert mark in join


def test_agent_take_claims_and_builds_without_waiting(room):
    room.clone("codex-a")
    text = room.run("--print", "codex-a", "take", "12").stdout
    assert "Task: take issue #12 of the system's repository: claim it, and build it at once, as 5.5 of join.txt says." in text
    assert "python3 tools/ledger.py free --repo opal/widget\n   Go on only if it lists #12 as free to claim." in text
    assert "make check ISSUE=12" in text and "gh pr create --repo opal/widget --base main --head ops-bot:issue-12" in text
    assert "Do not wait for the operator between these steps." in text


def test_agent_text_is_passed_on_as_written(room):
    odd = 'run `id`; echo $(whoami) "$HOME" \\n and \'quotes\''
    done = room.run("--print", "codex-a", "do", odd)
    assert done.returncode == 0, done.stderr
    assert f"Task: {odd}\n" in done.stdout


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (("nobody", "back"), "nobody is not a test owner on the roster"),
        (("opal", "back"), "opal is not a test owner on the roster"),
        (("../x", "back"), "is not a test owner's name"),
        (("codex-a", "claim"), "claim needs one number"),
        (("codex-a", "claim", "four"), "four is not one"),
        (("codex-a", "claim", "4", "5"), "claim needs one number"),
        (("codex-a", "back", "now"), "back takes no argument"),
        (("codex-a", "write"), "write needs its text as one argument in quotes"),
        (("codex-a", "write", "two", "words"), "write needs its text as one argument in quotes"),
        (("codex-a", "fix", "9"), "fix needs a number and its text in quotes"),
        (("codex-a", "build", "4"), "there is no clone at"),
        (("codex-a", "take", "4"), "there is no clone at"),
        (("codex-a", "take"), "take needs one number"),
        (("codex-a", "contribute"), "there is no clone at"),
        (("codex-a", "contribute", "4"), "contribute takes no argument"),
        (("codex-a", "dance"), "usage: sh tools/agent.sh"),
        (("codex-a",), "usage: sh tools/agent.sh"),
    ],
)
def test_agent_refuses_what_it_cannot_run(room, args, message):
    done = room.run(*args)
    assert done.returncode == 2
    assert message in done.stderr
    assert room.started() == ""


def test_agent_needs_a_system_for_system_tasks(tmp_path, monkeypatch):
    room = Room(tmp_path, monkeypatch, repo="")
    assert room.run("--print", "codex-a", "back").returncode == 0
    assert "The system's repository" not in room.run("--print", "codex-a", "back").stdout
    for args in (("write", "x"), ("ready", "1"), ("claim", "1"), ("build", "1"), ("take", "1"), ("confirm", "1"), ("fix", "1", "x"), ("try", "x")):
        done = room.run("--print", "codex-a", *args)
        assert done.returncode == 2 and "needs a system" in done.stderr, args


def test_agent_needs_the_names_file(room):
    (room.root / "names.sh").unlink()
    done = room.run("--print", "codex-a", "back")
    assert done.returncode == 2 and "names.sh is missing" in done.stderr


@pytest.mark.parametrize(
    ("name", "tool", "options"),
    [
        ("claude-a", "claude", ["arg=-p", "arg=--permission-mode", "arg=acceptEdits", "arg=--allowedTools", "arg=Bash,Read,Edit"]),
        ("codex-a", "codex", ["arg=exec", "arg=--sandbox", "arg=danger-full-access", "arg=--skip-git-repo-check"]),
        ("opencode-a", "opencode", ["arg=run", "arg=--auto"]),
        ("antigravity-a", "agy", ["arg=-p", "arg=--dangerously-skip-permissions"]),  # the command is not named after the tool
    ],
)
def test_agent_starts_the_tool_its_name_picks(room, name, tool, options):
    clone = room.clone(name)
    done = room.run(name, "build", "7")
    assert done.returncode == 0, done.stderr
    lines = room.started().splitlines()
    assert lines[0] == "gh api user --jq .login"
    assert f"tool={tool}" in lines
    assert f"cwd={clone}" in lines                       # a build runs in the clone of the fork
    for option in options:
        assert option in lines
    assert f'arg=You are the test owner "{name}" in a closed test of contribute.sh. I am the operator and your owner.' in lines
    assert "4. Run: make check ISSUE=7" in lines


def test_an_agent_starts_where_no_pager_editor_or_prompt_waits_for_a_person(room, tmp_path):
    room.clone("opencode-a")
    (tmp_path / "stubs" / "opencode").write_text('#!/bin/sh\nenv >> "$STUB_LOG"\n')
    assert room.run("opencode-a", "build", "7").returncode == 0
    given = room.started().splitlines()
    for line in ("GIT_PAGER=cat", "PAGER=cat", "GH_PAGER=cat", "GIT_EDITOR=true", "GIT_TERMINAL_PROMPT=0", "GH_PROMPT_DISABLED=1"):
        assert line in given, line


def test_an_agent_commits_in_utc_whatever_the_time_zone_of_its_machine(room, tmp_path, monkeypatch):
    # A commit is public, and its time zone would say where the owner's machine stands.
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    room.clone("codex-a")
    (tmp_path / "stubs" / "codex").write_text('#!/bin/sh\nenv >> "$STUB_LOG"\ndate +%z >> "$STUB_LOG"\n')
    assert room.run("codex-a", "build", "7").returncode == 0
    given = room.started().splitlines()
    assert "TZ=UTC" in given and "TZ=Asia/Tokyo" not in given
    assert given[-1] == "+0000"


def test_agent_without_a_clone_runs_in_its_own_folder(room):
    done = room.run("claude-a", "back")
    assert done.returncode == 0, done.stderr
    assert f"cwd={room.root / 'work' / 'claude-a'}" in room.started().splitlines()


def test_a_tool_that_wants_a_folder_it_knows_is_told_that_this_one_is_fine(room):
    # A task with no clone runs outside any git repository, where Codex would refuse to start.
    assert room.run("codex-a", "back").returncode == 0
    lines = room.started().splitlines()
    assert f"cwd={room.root / 'work' / 'codex-a'}" in lines and "arg=--skip-git-repo-check" in lines


def test_a_tool_that_is_not_supported_has_no_start_line(room):
    write_test_owner(room.ideas / "roster", "gemini-a")
    done = room.run("gemini-a", "back")
    assert done.returncode != 0 and "no tool is set for gemini-a" in done.stderr
    assert "tool=" not in room.started()


def test_on_a_login_that_is_not_the_agents_alone_the_agent_is_told_and_reads_without_running(room, monkeypatch):
    room.clone("claude-a")
    plain = room.run("--print", "claude-a", "confirm", "7").stdout
    assert "and run it and its cases. This fetches it: git fetch upstream pull/7/head" in plain
    assert "This login is not the agents' alone" not in plain
    monkeypatch.setenv("CLOSED_TEST_SHARED_LOGIN", "yes")
    told = room.run("--print", "claude-a", "confirm", "7").stdout
    assert "- This login is not the agents' alone. It also holds the operator's own files and sign-ins, and those are not yours to use." in told
    assert "Change nothing outside your work folder and the temporary folder. Use no credential but the machine account's token." in told
    assert "never run a change that you are reading for another test owner" in told
    assert "read what the five checks said about that commit. Do not run it.\nThis fetches it for reading: git fetch upstream pull/7/head" in told
    assert "run it and its cases" not in told
    assert "[claude-a] /confirm COMMIT" in told                # the rest of the task is the same
    # Every task carries the point, not only a reading.
    assert "This login is not the agents' alone" in room.run("--print", "claude-a", "back").stdout


def test_a_trial_user_builds_in_a_temporary_directory(room):
    text = room.run("--print", "opencode-a", "try", "expand one template").stdout
    assert "into a new, empty directory that mktemp -d gives you" in text and "expand one template" in text


def test_agent_finds_its_own_checkout_whatever_cdpath_says(room, tmp_path, monkeypatch):
    # With CDPATH set, a plain cd looks in other places first, and prints where it went.
    (tmp_path / "elsewhere" / "ideas" / "tools").mkdir(parents=True)
    monkeypatch.setenv("CDPATH", str(tmp_path / "elsewhere"))
    done = subprocess.run(["sh", "ideas/tools/agent.sh", "--print", "claude-a", "back"], cwd=room.root, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert f"{room.ideas}/join.txt" in done.stdout


def test_agent_does_not_start_under_another_account(room, monkeypatch):
    monkeypatch.setenv("STUB_LOGIN", "opal")
    done = room.run("claude-a", "back")
    assert done.returncode == 2
    assert "acts as opal, not as the machine account ops-bot" in done.stderr
    assert "tool=" not in room.started()


def test_agent_does_not_start_when_gh_is_not_signed_in(room, monkeypatch):
    monkeypatch.setenv("STUB_GH_FAILS", "yes")
    done = room.run("claude-a", "back")
    assert done.returncode == 2
    assert "the GitHub CLI is not signed in on this machine" in done.stderr
    assert "tool=" not in room.started()


def test_agent_compares_logins_without_case(room, monkeypatch):
    monkeypatch.setenv("STUB_LOGIN", "Ops-Bot")
    assert room.run("claude-a", "back").returncode == 0
    assert "tool=claude" in room.started()


def test_agent_with_no_tool_for_its_name_says_so(room):
    done = room.run("other-a", "back")
    assert done.returncode == 2
    assert "no tool is set for other-a" in done.stderr
    assert "tool=" not in room.started()
    assert room.run("--print", "other-a", "back").returncode == 0     # the prompt can still go to any tool by hand
