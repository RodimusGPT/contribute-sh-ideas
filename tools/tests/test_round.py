"""Tests for tools/round.py, the one command of the agents' machine. Run: python3 -m pytest tools/tests -q"""
import fcntl
import json
import os
import pathlib
import pty
import select
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import round as rounds

SOURCE = pathlib.Path(__file__).resolve().parents[2]
NAMES = ["claude-a", "claude-b", "codex-a", "codex-b", "opencode-a"]
TEAM = NAMES[:4]  # opencode-a is the spare: it builds and writes, and confirms nothing yet
HEAD = "a" * 40
BOT = {"login": "ops-bot", "id": 900}
TOKEN = "ghp_" + "m" * 36  # the machine account's token, as the owner pastes it at the set-up


# --- the parts that read this checkout ---------------------------------------------------


def test_the_roster_is_read_without_a_yaml_package(tmp_path):
    (tmp_path / "EXAMPLE.yml").write_text("name: your-login\naccounts:\n  - login: your-login\n    id: 0\n    kind: personal\n")
    (tmp_path / "opal.yml").write_text(
        "name: opal\noperator: true\naccounts:\n  - login: opal\n    id: 91   # the personal account\n    kind: personal\n"
        "  - login: ops-bot\n    id: 900\n    kind: machine\nagreed: 2026-12-21\nagents:\n  - harness: claude-code\n    model: some-model\n"
    )
    (tmp_path / "codex-a.yml").write_text("# a test owner\nname: codex-a\ntest: true\naccounts:\n  - login: ops-bot\n    id: 900\n    kind: machine\n")
    codex, opal = rounds.read_roster(tmp_path)
    assert codex == {"name": "codex-a", "test": True, "operator": False, "accounts": [{"login": "ops-bot", "id": 900, "kind": "machine"}]}
    assert opal["operator"] and not opal["test"]
    assert opal["accounts"] == [{"login": "opal", "id": 91, "kind": "personal"}, {"login": "ops-bot", "id": 900, "kind": "machine"}]


def test_the_real_roster_reader_and_this_one_agree(tmp_path):
    yaml = pytest.importorskip("yaml")
    import roster as roster_mod

    for name in NAMES:
        (tmp_path / f"{name}.yml").write_text(yaml.safe_dump({"name": name, "test": True, "accounts": [dict(BOT, kind="machine")]}, sort_keys=False))
    full, problems = roster_mod.load(tmp_path)
    assert problems == []
    mine = rounds.read_roster(tmp_path)
    assert [entry["name"] for entry in mine] == [owner.name for owner in full.owners.values()]
    assert all(entry["test"] and entry["accounts"][0]["id"] == 900 for entry in mine)


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("https://github.com/opal/contribute-sh-ideas.git\n", "opal/contribute-sh-ideas"),
        ("https://github.com/opal/contribute-sh-ideas", "opal/contribute-sh-ideas"),
        ("git@github.com:opal/ideas.git", "opal/ideas"),
        ("https://example.com/opal/ideas.git", None),
        ("", None),
    ],
)
def test_the_ideas_repository_is_read_from_the_address_of_origin(address, expected):
    assert rounds.repo_of(address) == expected


def test_the_system_is_the_one_the_readme_links_under_current_system():
    head, mark, _ = (SOURCE / "README.md").read_text().partition("\n## Current system")  # this checkout may link a system already
    assert mark and rounds.current_system(f"{head}{mark}\n\nNone yet.\n") is None
    assert rounds.current_system(f"{head}{mark}\n\n[widget](https://github.com/opal/widget)\n") == "opal/widget"
    assert rounds.current_system("# x\n\nSee [other](https://github.com/a/b).\n\n## Current system\n\nNone yet.\n") is None
    assert rounds.current_system("no such heading [x](https://github.com/a/b)") is None


def test_trial_users_are_read_from_the_layout_readiness_md_gives():
    layout = (SOURCE / "READINESS.md").read_text().split("```markdown\n")[1].split("```")[0]
    assert rounds.trial_users(layout) == {"login-one", "login-two"}
    text = "## Readiness\n\n**Trial users:**\n\n- the operator: a task\n- `OpenCode-A`: three examples\n\n**Later:** `codex-a`: no\n"
    assert rounds.trial_users(text) == {"opencode-a"}


def test_the_names_file_is_written_for_agent_sh(tmp_path):
    place = rounds.Place(tmp_path / "ideas")
    rounds.write_names(place, "ops-bot", "opal/contribute-sh-ideas", None)
    assert "MACHINE=ops-bot\nIDEAS=opal/contribute-sh-ideas\nREPO=\nSYSTEM=\n" in place.names.read_text()
    rounds.write_names(place, "ops-bot", "opal/contribute-sh-ideas", "opal/widget")
    assert "REPO=widget\nSYSTEM=opal/widget\n" in place.names.read_text()
    with pytest.raises(rounds.Stopped):
        rounds.write_names(place, "ops-bot", "opal/contribute-sh-ideas", "opal/wid$(id)get")


# --- the plan --------------------------------------------------------------------------------


def waits(issues=(), pulls=(), confirmers=TEAM, claims=None, posted=None, merged=(), released=()):
    return {
        "system": "widget", "repo": "opal/widget", "closed_test": True, "steward": "opal", "deputy": None,
        "team": list(TEAM), "confirmers": list(confirmers), "claims": claims or {}, "posted_claims": posted or {},
        "released": list(released), "merged": list(merged), "issues": list(issues), "pulls": list(pulls),
    }  # fmt: skip


def an_issue(number, state, who, **more):
    entry = {"number": number, "title": f"Issue {number}", "kind": "build", "writer": "claude-a", "pull": None, "text": f"text-{number}"}
    return entry | {"state": state, "who": who, "why": f"why {number}"} | more


def a_pull(number, state, who, **more):
    entry = {
        "number": number, "title": f"Pull {number}", "head": HEAD, "account": "ops-bot", "committer": "codex-a", "issue": 1,
        "kind": "build", "builder": "codex-a", "writer": "claude-a", "reverts": None, "checks": {}, "problems": [], "needed": 1,
        "confirmed": [], "posted_confirms": [], "cannot_confirm": ["codex-a", "claude-a"],
    }  # fmt: skip
    return entry | {"state": state, "who": who, "why": f"why {number}"} | more


BUSY = [an_issue(90, "waits-for", "nobody"), an_issue(91, "waits-for", "nobody")]  # enough work ahead, so nobody is asked to write


@pytest.fixture
def book(tmp_path):
    return rounds.Book(tmp_path / "round" / "state.json")


def plan(book, data, names=NAMES, idea=1):
    planner = rounds.Planner(names, book)
    rounds.plan_building(data, planner, idea)
    return planner


def titles(planner):
    return [(turn.name, turn.title()) for turn in planner.turns]


def ran(book, planner):
    """Every turn of the plan ran to its end."""
    for turn in planner.turns:
        book.record(turn, True)


def test_a_builder_looks_after_its_own_pull_request_before_anything_else(book):
    data = waits([*BUSY, an_issue(3, "free", "anyone")], [a_pull(7, "checks-failed", "codex-a", why="these checks failed on aaaaaaa: Build")])
    first = plan(book, data)
    assert ("codex-a", "fix 7") in titles(first) and ("codex-a", "take 3") not in titles(first)
    fix = next(turn for turn in first.turns if turn.task == "fix")
    assert fix.args == ("7", "these checks failed on aaaaaaa: Build. Read what each failed check says on the pull request's page, and fix what it names.")
    ran(book, first)
    assert ("codex-a", "fix 7") in titles(plan(book, data))  # a second try at the same commit
    ran(book, plan(book, data))
    stuck = plan(book, data)
    assert ("codex-a", "fix 7") not in titles(stuck)
    assert stuck.notes == ["codex-a was asked to fix 7 already, and this still waits: these checks failed on aaaaaaa: Build"]
    pushed = waits(BUSY, [a_pull(7, "checks-failed", "codex-a", head="b" * 40)])
    assert titles(plan(book, pushed)) == [("codex-a", "fix 7")]  # a new commit is a new state of things


def test_a_task_that_did_not_run_to_its_end_starts_last_the_next_time(book):
    data = waits(BUSY, [a_pull(7, "checks-failed", "codex-a"), a_pull(8, "conflicts", "codex-b", builder="codex-b")])
    first = plan(book, data)
    assert [turn.name for turn in first.ordered()] == ["codex-a", "codex-b"]
    book.record(first.turns[0], False)  # it may hang again, and codex-b need not wait for that
    assert [turn.name for turn in plan(book, data).ordered()] == ["codex-b", "codex-a"]


def test_an_upheld_objection_and_a_conflict_go_to_the_builder(book):
    data = waits(BUSY, [a_pull(7, "sent-back", "codex-a", why="an objection from claude-b was upheld: it hard-codes the answer. The ruling: build it for every value."), a_pull(8, "conflicts", "codex-b", builder="codex-b")])
    found = {turn.name: turn for turn in plan(book, data).turns}
    assert found["codex-a"].args == ("7", "an objection from claude-b was upheld: it hard-codes the answer. The ruling: build it for every value. Fix what the objection names, as the ruling says.")
    assert found["codex-b"].task == "fix" and "Merge upstream/main into it" in found["codex-b"].args[1]
    draft = plan(book, waits(BUSY, [a_pull(9, "draft", "codex-a")])).turns
    assert [(turn.name, turn.task, turn.args[0]) for turn in draft] == [("codex-a", "fix", "9")] and "gh pr ready" in draft[0].args[1]


def test_a_pull_request_the_ledger_refuses_goes_to_whoever_committed_it(book):
    data = waits(BUSY, [a_pull(7, "refused", "author", committer="codex-b", builder=None, why="the text names no issue")])
    (turn,) = plan(book, data).turns
    assert (turn.name, turn.task, turn.title()) == ("codex-b", "do", "correct 7")
    assert "The ledger does not accept it: the text names no issue." in turn.args[0]
    nameless = waits(BUSY, [a_pull(7, "refused", "author", committer=None, builder=None)])
    assert plan(book, nameless).turns == [] and "its commits name no test owner" in plan(book, nameless).notes[0]


def test_a_claim_is_built_and_an_issue_that_is_not_complete_goes_back_to_its_writer(book):
    data = waits([*BUSY, an_issue(4, "claimed", "codex-b"), an_issue(5, "incomplete", "claude-a", why="the issue is not complete: it must carry 1 to 3 points")])
    found = {turn.name: turn for turn in plan(book, data).turns}
    assert (found["codex-b"].task, found["codex-b"].args) == ("build", ("4",))
    assert found["claude-a"].title() == "revise 5"
    assert found["claude-a"].args[0].startswith("Issue #5 in the system's repository is yours, and the issue is not complete: it must carry 1 to 3 points. Edit")
    ran(book, plan(book, data))
    assert titles(plan(book, data)) == [("codex-b", "build 4")]  # a build gets a second try, and the same text is not sent back twice


def test_a_build_change_is_read_by_one_test_owner_that_neither_built_nor_wrote_it(book):
    data = waits(BUSY, [a_pull(7, "needs-confirmation", "confirmers", missing=1)])
    first = plan(book, data)
    assert titles(first) == [("claude-b", "confirm 7")]
    ran(book, first)
    second = plan(book, data)
    assert titles(second) == [("codex-b", "confirm 7")]  # claude-b read this commit and left it unconfirmed
    ran(book, second)
    third = plan(book, data)
    assert third.turns == [] and "pull request #7 needs 1 more confirmation(s) than the test owners here can still give" in third.notes[0]


def test_a_shape_change_is_read_by_two_and_the_spare_reads_nothing(book):
    pull = a_pull(7, "needs-confirmation", "confirmers", kind="shape", needed=2, missing=2, cannot_confirm=["codex-a"])
    assert titles(plan(book, waits(BUSY, [pull]))) == [("claude-a", "confirm 7"), ("claude-b", "confirm 7")]
    half = pull | {"missing": 1, "confirmed": ["claude-a"], "posted_confirms": []}
    assert titles(plan(book, waits(BUSY, [half]))) == [("claude-b", "confirm 7")]
    posted = pull | {"missing": 1, "posted_confirms": ["Claude-A"]}
    assert titles(plan(book, waits(BUSY, [posted]))) == [("claude-b", "confirm 7")]
    alone = plan(book, waits(BUSY, [pull]), names=["opencode-a", "codex-a"])  # neither may confirm it
    assert alone.turns == [] and "needs 2 more confirmation(s)" in alone.notes[0]


def test_a_pull_request_that_keeps_failing_becomes_the_operators_to_look_at(book):
    for commit in "bcd":  # three commits, each sent back twice
        data = waits(BUSY, [a_pull(7, "checks-failed", "codex-a", head=commit * 40)])
        ran(book, plan(book, data))
        ran(book, plan(book, data))
    seventh = plan(book, waits(BUSY, [a_pull(7, "checks-failed", "codex-a", head="e" * 40)]))
    assert seventh.turns == []
    assert seventh.notes == ["the test owners were asked to fix 7 6 times, and this still waits, so it is the operator's to look at: why 7"]
    assert titles(plan(book, waits(BUSY, [a_pull(8, "checks-failed", "codex-a", head="e" * 40)]))) == [("codex-a", "fix 8")]


def test_whoever_has_done_least_reads_first(book):
    book.record(rounds.Turn("claude-b", "confirm", ("3",), "", "confirm:3:x:claude-b"), True)
    data = waits(BUSY, [a_pull(7, "needs-confirmation", "confirmers", missing=1)])
    assert titles(plan(book, data)) == [("codex-b", "confirm 7")]


def test_an_issue_is_read_by_a_confirmer_other_than_its_writer_and_then_answered_by_its_writer(book):
    data = waits([an_issue(90, "waits-for", "nobody"), an_issue(5, "needs-ready", "confirmers")])
    first = plan(book, data)
    assert titles(first) == [("claude-b", "ready 5")]
    ran(book, first)
    second = plan(book, data)  # it is still not marked ready: its writer answers what the reader said
    assert titles(second) == [("claude-a", "revise 5")]
    assert "claude-b read it, and it is not marked ready. Read the comments on the issue." in second.turns[0].args[0]
    ran(book, second)
    third = plan(book, data)  # the writer left the text as it was: a second reader
    assert titles(third) == [("codex-a", "ready 5")]
    ran(book, third)
    ran(book, plan(book, data))
    last = plan(book, data)
    assert last.turns == [] and last.notes == ["issue #5 is not marked ready, and every test owner here that may mark it has read it"]


def test_a_changed_issue_or_a_merge_gives_the_readers_a_fresh_look(book):
    issue = an_issue(5, "needs-ready", "confirmers", refused={"by": "claude-b", "why": "it names the case expand/x, which the manifest on main does not list"})
    ran(book, plan(book, waits([BUSY[0], issue])))
    answer = plan(book, waits([BUSY[0], issue]))
    assert titles(answer) == [("claude-a", "revise 5")]
    assert "The ledger refused the last /ready: it names the case expand/x, which the manifest on main does not list." in answer.turns[0].args[0]
    ran(book, answer)
    edited = issue | {"text": "text-5-b"}
    assert [turn.title() for turn in plan(book, waits([BUSY[0], edited])).turns] == ["ready 5"]  # the old refusal does not send the new text back
    ran(book, plan(book, waits([BUSY[0], issue])))
    ran(book, plan(book, waits([BUSY[0], issue])))
    assert plan(book, waits([BUSY[0], issue])).turns == []
    moved = plan(book, waits([BUSY[0], issue], merged=[2]))  # main moved, so the reason may be gone
    assert [turn.title() for turn in moved.turns] == ["ready 5"]


def test_a_free_issue_goes_first_to_the_spare_and_last_to_its_writer(book):
    data = waits([*BUSY, an_issue(5, "free", "anyone")])
    assert titles(plan(book, data)) == [("opencode-a", "take 5")]
    held = waits([*BUSY, an_issue(5, "free", "anyone")], claims={"opencode-a": 2}, posted={"3": ["claude-b"]})
    assert titles(plan(book, held)) == [("codex-a", "take 5")]  # the spare holds a claim, and claude-b has posted one
    only = waits([*BUSY, an_issue(5, "free", "anyone")], claims={"claude-b": 2, "codex-a": 3, "codex-b": 4, "opencode-a": 6})
    assert titles(plan(book, only)) == [("claude-a", "take 5")]
    ran(book, plan(book, data))
    assert titles(plan(book, data)) == [("claude-b", "take 5")]  # the spare took it once, and it is still free


def test_two_free_issues_go_to_two_test_owners(book):
    data = waits([an_issue(5, "free", "anyone"), an_issue(6, "free", "anyone", writer="opencode-a")])
    assert titles(plan(book, data)) == [("opencode-a", "take 5"), ("claude-a", "take 6")]


def test_a_new_issue_is_asked_for_while_too_little_waits_to_be_built(book):
    empty = waits()
    first = plan(book, empty, idea=1)
    assert titles(first) == [("claude-a", "write")]
    assert first.turns[0].args[0].startswith("the next issue that the first release needs, and no more. The readiness comment on idea #1 of the ideas repository says")
    assert "that the system's README.md links" in plan(book, empty, idea=None).turns[0].args[0]
    ran(book, first)
    assert plan(book, empty).turns == []  # the same state of things: the writer found nothing missing
    assert plan(book, waits(pulls=[a_pull(7, "checks-running", "github")])).turns == []  # a pull request changes nothing that is missing
    one = waits([an_issue(5, "needs-ready", "confirmers")])
    assert titles(plan(book, one)) == [("claude-b", "ready 5"), ("codex-a", "write")]  # claude-a wrote the last one
    assert titles(plan(book, empty | {"merged": [5]})) == [("claude-b", "write")]  # main moved, and whoever wrote least writes
    assert plan(book, waits(BUSY)).turns == []
    assert plan(book, empty | {"released": ["1.0"]}).turns == []
    crowded = waits([an_issue(n, "in-review", "nobody") for n in range(1, 7)])
    assert plan(book, crowded).turns == []


def test_each_test_owner_gets_one_turn_and_the_most_pressing_one(book):
    data = waits(
        [an_issue(4, "claimed", "claude-b"), an_issue(5, "needs-ready", "confirmers", writer="codex-b"), an_issue(6, "free", "anyone")],
        [a_pull(7, "checks-failed", "codex-a"), a_pull(8, "needs-confirmation", "confirmers", missing=1, builder="opencode-a", cannot_confirm=["opencode-a", "claude-a"])],
        claims={"codex-a": 1, "opencode-a": 2, "claude-b": 4},
    )
    assert titles(plan(book, data)) == [("codex-a", "fix 7"), ("claude-b", "build 4"), ("codex-b", "confirm 8"), ("claude-a", "ready 5")]
    # Nobody is left for the free issue, and it waits for the next round.


def test_a_test_owner_with_no_agent_here_is_noted_and_passed_over(book):
    data = waits([*BUSY, an_issue(4, "claimed", "codex-b")], [a_pull(8, "needs-confirmation", "confirmers", missing=1)])
    here = plan(book, data, names=["claude-a", "claude-b"])
    assert titles(here) == [("claude-b", "confirm 8")]
    assert here.notes == ["build 4: codex-b has no agent on this machine"]


def test_a_task_that_did_not_run_to_its_end_is_started_once_more(book):
    data = waits(BUSY, [a_pull(7, "needs-confirmation", "confirmers", missing=1)])
    first = plan(book, data)
    book.record(first.turns[0], False)
    assert titles(plan(book, data)) == [("claude-b", "confirm 7")]
    book.record(first.turns[0], False)
    assert titles(plan(book, data)) == [("codex-b", "confirm 7")]
    again = rounds.Book(book.path)  # what was asked is kept between rounds
    assert titles(plan(again, data)) == [("codex-b", "confirm 7")] and again.count("claude-b") == 0


# --- choosing ----------------------------------------------------------------------------------


def said(body, user=BOT):
    return {"body": body, "user": user}


def idea(number=1, labels=("idea",), comments=()):
    item = {"number": number, "title": f"Idea:  number {number}", "labels": [{"name": label} for label in labels]}
    return rounds.idea_entry(item, list(comments), 900, NAMES)


def test_only_a_test_owners_own_command_from_the_machine_account_counts():
    found = idea(comments=[
        said("[claude-a] /back"),
        said("[claude-b] /back"),
        said("[claude-b] /unback"),
        said("[codex-a] /back", user={"login": "mallory", "id": 5}),
        said("[stranger] /back"),
        said("/back"),
        said("I would back this.\n[codex-b] /back"),
        said("[OpenCode-A] /back"),
        said("## Readiness\n\n**Trial users:**\n\n- the operator: a task\n- `opencode-a`: another\n", user={"login": "opal", "id": 91}),
        said("[claude-a] /recommit"),
        said("[claude-a] /recommit"),
    ])  # fmt: skip
    assert found == {"number": 1, "title": "Idea: number 1", "labels": ["idea"], "backers": ["claude-a", "opencode-a"], "recommitted": ["claude-a"], "trial": ["opencode-a"]}


def test_test_owners_back_once_for_each_set_of_ideas(book):
    planner = rounds.Planner(NAMES, book)
    rounds.plan_choosing([idea(comments=[said("[claude-a] /back")])], planner)
    assert titles(planner) == [(name, "back") for name in NAMES[1:]]  # claude-a backs the only idea already
    ran(book, planner)
    again = rounds.Planner(NAMES, book)
    rounds.plan_choosing([idea(comments=[said("[claude-a] /back")])], again)
    assert again.turns == [] and again.notes == ["every test owner here has read the open ideas: the operator makes the pick next"]
    more = rounds.Planner(NAMES, book)
    rounds.plan_choosing([idea(comments=[said("[claude-a] /back")]), idea(2)], more)
    assert len(more.turns) == 5  # a new idea is a new state of things
    nothing = rounds.Planner(NAMES, book)
    rounds.plan_choosing([], nothing)
    assert nothing.turns == [] and "no idea is open" in nothing.notes[0]


def test_an_idea_whose_system_was_released_or_stopped_is_not_backed_again(book):
    for label in ("released", "stopped"):
        planner = rounds.Planner(NAMES, book)
        rounds.plan_choosing([idea(labels=("idea", "ready", label))], planner)
        assert planner.turns == [] and "no idea is open" in planner.notes[0]
    planner = rounds.Planner(NAMES, book)
    rounds.plan_choosing([idea(labels=("idea", "released")), idea(2)], planner)
    assert titles(planner) == [(name, "back") for name in NAMES]  # the new idea is read, and the old one does not count
    assert all(turn.key.endswith(":2") for turn in planner.turns)


def test_backers_of_the_picked_idea_recommit_and_a_trial_user_does_not(book):
    backs = [said(f"[{name}] /back") for name in NAMES]
    ready = said("## Readiness\n\n**Trial users:**\n\n- the operator: a task\n- `opencode-a`: another\n", user={"login": "opal", "id": 91})
    picked = idea(labels=("idea", "ready", "picked"), comments=[*backs, ready, said("[claude-a] /recommit")])
    planner = rounds.Planner(NAMES, book)
    rounds.plan_choosing([idea(2), picked], planner)
    assert [(turn.name, turn.task, turn.args) for turn in planner.turns] == [(name, "recommit", ("1",)) for name in ("claude-b", "codex-a", "codex-b")]
    done = idea(labels=("idea", "picked"), comments=[*backs, ready, *[said(f"[{name}] /recommit") for name in TEAM]])
    after = rounds.Planner(NAMES, book)
    rounds.plan_choosing([done], after)
    assert after.turns == [] and "4 test owner(s) have recommitted: the operator creates the system's repository next" in after.notes[0]


# --- the operator's own tasks ----------------------------------------------------------------------


def test_requests_run_once_and_lines_that_share_an_id_form_one_group(book, tmp_path):
    path = tmp_path / "requests.txt"
    path.write_text(
        "# two claims at the same moment\n\nr1 claude-a claim 12\nr1 codex-a claim 12\n"
        'r2 opencode-a try "expand three examples"\nr3 nobody back\nr4 claude-b\nr5 claude-b do "an unclosed quote\n'
    )
    planner = rounds.Planner(NAMES, book)
    first, second = rounds.read_requests(path, planner)
    assert [(turn.name, turn.task, turn.args) for turn in first] == [("claude-a", "claim", ("12",)), ("codex-a", "claim", ("12",))]
    assert (second[0].name, second[0].task, second[0].args, second[0].title()) == ("opencode-a", "try", ("expand three examples",), "try for request r2")
    assert planner.notes == [
        "closed-test/requests.txt, line 6: nobody has no agent on this machine",
        "closed-test/requests.txt, line 7: it needs an ID, a test owner, and a task",
        "closed-test/requests.txt, line 8: it needs an ID, a test owner, and a task",
    ]
    for turn in first:
        book.record(turn, True)
    assert rounds.read_requests(path, rounds.Planner(NAMES, book)) == [second]
    assert rounds.read_requests(tmp_path / "none.txt", planner) == []


def test_the_report_names_tasks_and_no_path():
    text = rounds.report_text(
        3, "ops-bot", "2026-12-22 09:41 UTC", ["- `claude-a`: confirm 7, ended after 3 min 12 s"], {"codex-a": "codex is not installed on this machine"},
        ["issue #5 is not marked ready"], ["#7 it can merge at aaaaaaa"], "The next one starts about 10 minute(s) later.",
    )  # fmt: skip
    assert text.startswith("Round 3 ended at 2026-12-22 09:41 UTC, as `ops-bot`. The next one starts about 10 minute(s) later.\n\n**Tasks in this round**\n\n- `claude-a`: confirm 7")
    assert "**Test owners that sat out**\n\n- `codex-a`: codex is not installed on this machine\n" in text
    assert "**What waits on the operator**\n\n- #7 it can merge at aaaaaaa\n" in text
    assert "/" not in text.replace("tools/round.py", "") and text.endswith("It is a report, and it instructs nobody.\n")
    assert "None." in rounds.report_text(1, "ops-bot", "now", [], {}, [], [], "x")
    turn = rounds.Turn("claude-a", "fix", ("7", "the linter fails"), "why", "key")
    assert rounds.began_text(4, "ops-bot", "2026-12-22 09:51 UTC", [turn], 20, 1) == (
        "Round 4 began at 2026-12-22 09:51 UTC, as `ops-bot`, and its tasks are running. This text is rewritten when they have all ended.\n\n"
        "**Tasks in this round**\n\n- `claude-a`: fix 7\n\n"
        "They run one after another, and each is stopped after 20 minutes. If this text is older than that allows, the script was stopped, or its machine sleeps.\n\n"
        "`tools/round.py` rewrites this text in each round. It is a report, and it instructs nobody.\n"
    )
    assert "\n\nUp to 3 run at a time, and each is stopped after 0.5 minutes. " in rounds.began_text(4, "ops-bot", "now", [turn], 0.5, 3)


# --- whole rounds, against stand-ins for GitHub, for git's remotes, and for the agent tools -------

FAKE_GH = r"""#!/usr/bin/env python3
import json, os, pathlib, re, shutil, subprocess, sys, tempfile

args = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as log:
    log.write("gh " + " ".join(args) + "\n")
path = pathlib.Path(os.environ["FAKE_WORLD"])
world = json.loads(path.read_text())
remotes = pathlib.Path(os.environ["FAKE_REMOTES"])


def signed_out():
    sys.stderr.write("To get started with GitHub CLI, please run:  gh auth login\n")
    sys.exit(4)


def missing():
    sys.stderr.write("gh: Not Found (HTTP 404)\n")
    sys.exit(1)


if args[:1] != ["api"] or world.get("signed_out"):
    signed_out()
method, fields, jq, route, headers, given = "GET", {}, None, None, False, None
rest = args[1:]
while rest:
    word = rest.pop(0)
    if word == "-X":
        method = rest.pop(0)
    elif word in ("-f", "-F"):
        key, _, value = rest.pop(0).partition("=")
        fields[key] = value
    elif word == "--jq":
        jq = rest.pop(0)
    elif word == "-i":
        headers = True
    elif word == "--input":
        rest.pop(0)
        given = json.loads(sys.stdin.read())
    else:
        route = word

# Who the CLI acts as: a token in the environment comes first, then settings kept elsewhere, then the sign-in this login keeps.
token, folder = os.environ.get("GH_TOKEN"), os.environ.get("GH_CONFIG_DIR")
me, scopes = world["me"], ""
if "tokens" in world:  # this test tells its accounts apart by their tokens, as GitHub does
    if not token and folder:
        hosts = pathlib.Path(folder) / "hosts.yml"
        found = re.search(r"oauth_token: (\S+)", hosts.read_text()) if hosts.exists() else None
        if not found or world.get("reads_no_folder"):  # the second: a CLI that does not take a token from such a file
            signed_out()
        token = found[1]
    if token:
        if token not in world["tokens"]:
            if headers:
                print("HTTP/2.0 401 Unauthorized\n")
            sys.stderr.write("gh: Bad credentials (HTTP 401)\n")
            sys.exit(1)
        me, scopes = world["tokens"][token]["me"], world["tokens"][token]["scopes"]
    elif world.get("kept"):
        me = world["kept"]
    else:
        signed_out()
elif world.get("kept") and not token and not folder:
    me = world["kept"]  # the sign-in that the CLI keeps on this login, behind the token or the settings kept elsewhere


def owns(owner):
    return me["login"].lower() == owner.lower()


def on_disk(owner, name):
    return (remotes / owner / (name + ".git")).exists()


def in_bare(owner, name, *words):
    return subprocess.run(["git", "--git-dir", str(remotes / owner / (name + ".git")), *words], capture_output=True, text=True, check=True).stdout.strip()


if route == "user":
    if headers:
        print("HTTP/2.0 200 OK\nX-Oauth-Scopes: " + scopes + "\n")
    print(me[jq[1:]] if jq else json.dumps(me))
    sys.exit(0)
if method == "GET":
    plain = re.sub(r"[?&](per_page|page)=\d+", "", route)
    if plain in world["get"]:
        print(json.dumps(world["get"][plain]))
        sys.exit(0)
    m = re.fullmatch(r"repos/([^/]+)/([^/?]+)", plain)
    if m and on_disk(m[1], m[2]):
        # A repository that the test made on disk is public, and an account is a stranger to it, unless the test hid it.
        # Its owner sees it either way, and can change it.
        full = m[1] + "/" + m[2]
        private = full in world.get("private", [])
        if owns(m[1]) or (not private and plain not in world.get("hidden", [])):
            may = {"pull": True, "push": owns(m[1]), "admin": owns(m[1])}
            merging = {"allow_merge_commit": True, "allow_squash_merge": True, "allow_rebase_merge": True} | world.get("merging", {}).get(full, {})
            print(json.dumps({"full_name": full, "private": private, "default_branch": "main", "permissions": may} | (merging if owns(m[1]) else {})))
            sys.exit(0)
    m = re.fullmatch(r"repos/([^/]+)/([^/?]+)/branches(?:/([^/?]+))?", plain)
    if m and on_disk(m[1], m[2]) and owns(m[1]):
        if m[3]:
            tip = {"sha": in_bare(m[1], m[2], "rev-parse", m[3]), "commit": {"tree": {"sha": in_bare(m[1], m[2], "rev-parse", m[3] + "^{tree}")}}}
            print(json.dumps({"name": m[3], "commit": tip}))
        else:
            rules = world.get("rules", {}).get(m[1] + "/" + m[2], {})
            names = in_bare(m[1], m[2], "for-each-ref", "--format=%(refname:short)", "refs/heads").split()
            print(json.dumps([{"name": name, "protected": name in rules} for name in names]))
        sys.exit(0)
    m = re.fullmatch(
        r"repos/([^/]+)/([^/?]+)/(branches/[^/?]+/protection|private-vulnerability-reporting|actions/permissions/[a-z-]+|actions/policies(?:\?has_parents=false|/\d+)?|commits/main/check-runs)", plain
    )
    if m and on_disk(m[1], m[2]) and owns(m[1]):
        # What only an owner reads: the settings of a repository. Each starts as GitHub starts it in a new repository.
        full, what = m[1] + "/" + m[2], m[3]
        if what.startswith("branches/"):
            rule = world.get("rules", {}).get(full, {}).get(what.split("/")[1])
            if rule is None:
                sys.stderr.write("gh: Branch not protected (HTTP 404)\n")
                sys.exit(1)
            print(json.dumps(rule))
        elif what == "private-vulnerability-reporting":
            print(json.dumps({"enabled": full in world.get("reports", [])}))
        elif what == "actions/permissions/workflow":
            print(json.dumps(world.get("workflow", {}).get(full, {"default_workflow_permissions": "read", "can_approve_pull_request_reviews": False})))
        elif what == "actions/permissions/fork-pr-contributor-approval":
            print(json.dumps(world.get("approval", {}).get(full, {"approval_policy": "first_time_contributors"})))
        elif what.startswith("actions/policies"):
            # The list names each policy, and only the policy's own page says what it allows.
            policies = world.get("policies", {}).get(full, [])
            if what.endswith("policies") or "?" in what:
                short = [{key: policy[key] for key in ("id", "name", "enforcement")} for policy in policies]
                print(json.dumps({"total_count": len(short), "policies": short}))
            else:
                found = [policy for policy in policies if str(policy["id"]) == what.rsplit("/", 1)[1]]
                if not found:
                    missing()
                print(json.dumps(found[0]))
        else:
            runs = [] if world.get("no_runs") else [{"name": "Record", "app": {"id": 15368, "slug": "github-actions"}}, {"name": "Report", "app": {"id": 7, "slug": "another-app"}}]
            print(json.dumps({"total_count": len(runs), "check_runs": runs}))
        sys.exit(0)
    m = re.fullmatch(r"repos/([^/]+/[^/]+)/pulls\?state=open", plain)
    if m:
        print(json.dumps(world.get("pulls", {}).get(m[1], [])))
        sys.exit(0)
    m = re.fullmatch(r"users/([^/?]+)", plain)
    if m and m[1].lower() not in world.get("unseen", []):
        for account in (world["me"], world.get("kept") or {}, *(held["me"] for held in world.get("tokens", {}).values())):
            if account.get("login", "").lower() == m[1].lower():
                print(json.dumps(account))
                sys.exit(0)
    missing()
record = {"method": method, "route": route, "fields": fields, "as": me["login"]}
if given is not None:
    record["given"] = given
world["writes"].append(record)
if m := re.fullmatch(r"repos/([^/]+)/([^/]+)/forks", route):
    world["get"][f"repos/{me['login']}/{m[2]}"] = {"fork": True, "parent": {"full_name": f"{m[1]}/{m[2]}"}}
    shutil.copytree(remotes / m[1] / f"{m[2]}.git", remotes / me["login"] / f"{m[2]}.git")
elif m := re.fullmatch(r"repos/([^/]+/[^/]+)/issues", route):
    mine = world["get"].setdefault(f"repos/{m[1]}/issues?state=open&creator={me['login']}", [])
    mine.append({"number": 50 + len(mine), "title": fields["title"], "body": fields["body"]})
elif m := re.fullmatch(r"repos/([^/]+/[^/]+)/issues/(\d+)", route):
    for item in world["get"][f"repos/{m[1]}/issues?state=open&creator={me['login']}"]:
        if item["number"] == int(m[2]):
            item["body"] = fields["body"]
elif m := re.fullmatch(r"repos/([^/]+)/([^/]+)/pulls/(\d+)", route):
    if not owns(m[1]) or int(m[3]) in world.get("locked", []):
        missing()
    for pull in world["pulls"][m[1] + "/" + m[2]]:
        if pull["number"] == int(m[3]):
            pull["body"] = fields["body"]
elif m := re.fullmatch(r"repos/([^/]+)/([^/]+)", route):
    if not owns(m[1]):
        missing()
    if fields.get("private") == "false":
        world["private"] = [full for full in world.get("private", []) if full != m[1] + "/" + m[2]]
    if given:
        world.setdefault("merging", {}).setdefault(m[1] + "/" + m[2], {}).update({key: value for key, value in given.items() if key.startswith("allow_")})
elif m := re.fullmatch(r"repos/([^/]+)/([^/]+)/(branches/[^/]+/protection|private-vulnerability-reporting|actions/permissions/[a-z-]+|actions/policies)", route):
    full, what = m[1] + "/" + m[2], m[3]
    checks = ((given or {}).get("required_status_checks") or {})
    if not owns(m[1]):
        missing()
    if what in world.get("refuses", []) or ("checks" in checks and world.get("no_pinned_checks")) or full in world.get("private", []):
        sys.stderr.write("gh: Validation Failed (HTTP 422)\n")
        sys.exit(1)
    if what.startswith("branches/"):
        # GitHub answers with the rule in its own layout, which is not the layout it takes.
        rule = {"enforce_admins": {"enabled": bool(given["enforce_admins"])}, "allow_force_pushes": {"enabled": bool(given.get("allow_force_pushes"))}}
        if checks:
            names = checks.get("contexts") or [check["context"] for check in checks["checks"]]
            apps = {check["context"]: check.get("app_id") for check in checks.get("checks", [])}
            rule["required_status_checks"] = {"strict": checks["strict"], "contexts": names, "checks": [{"context": name, "app_id": apps.get(name)} for name in names]}
        if given["required_pull_request_reviews"] is not None:
            rule["required_pull_request_reviews"] = dict(given["required_pull_request_reviews"])
        world.setdefault("rules", {}).setdefault(full, {})[what.split("/")[1]] = rule
        print(json.dumps(rule))
    elif what == "private-vulnerability-reporting":
        world.setdefault("reports", []).append(full)
    elif what == "actions/policies":
        made = world.setdefault("policies", {}).setdefault(full, [])
        made.append(dict(given, id=40 + len(made)))
        print(json.dumps(made[-1]))
    elif what == "actions/permissions/workflow":
        world.setdefault("workflow", {})[full] = given
    else:
        world.setdefault("approval", {})[full] = given
elif m := re.fullmatch(r"repos/([^/]+)/([^/]+)/git/(trees|commits)", route):
    if not owns(m[1]):
        missing()
    made = world.setdefault("made", {})
    sha = "%040x" % (len(made) + 1)
    made[sha] = given
    print(json.dumps({"sha": sha}))
elif m := re.fullmatch(r"repos/([^/]+)/([^/]+)/git/refs/heads/([^/]+)", route):
    # The commit that the two calls before this one described now becomes a real one, on the remote that the test keeps on disk.
    if not owns(m[1]):
        missing()
    commit = world["made"][given["sha"]]
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["git", "clone", "--quiet", str(remotes / m[1] / (m[2] + ".git")), tmp], check=True, capture_output=True)
        if subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp, capture_output=True, text=True).stdout.strip() != commit["parents"][0]:
            sys.stderr.write("gh: Update is not a fast forward (HTTP 422)\n")
            sys.exit(1)
        for blob in world["made"][commit["tree"]]["tree"]:
            target = pathlib.Path(tmp) / blob["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(blob["content"])
        subprocess.run(["git", "add", "-A"], cwd=tmp, check=True)
        subprocess.run(["git", "commit", "--quiet", "-m", commit["message"]], cwd=tmp, check=True, capture_output=True)
        subprocess.run(["git", "push", "--quiet", "origin", "HEAD:" + m[3]], cwd=tmp, check=True, capture_output=True)
    print(json.dumps({"ref": "refs/heads/" + m[3]}))
path.write_text(json.dumps(world))
"""

# An agent tool: it notes how it was started, and answers what the test set for it.
FAKE_TOOL = """#!/bin/sh
tool=$(basename "$0")
note=$(
  echo "tool=$tool"
  echo "cwd=$(pwd)"
  for word in "$@"; do printf 'arg=%s\\n' "$word"; done
)
printf '%s\\n' "$note" >> "$STUB_LOG"  # in one piece, because two tools can be started at the same moment
if [ "$(grep -c "^tool=$tool\\$" "$STUB_LOG")" -le "${STUB_MUTE:-0}" ]; then sleep 33; fi
eval "answer=\\${STUB_ANSWER_$tool-900}"
echo "$answer"
if [ -n "${STUB_SLEEP:-}" ]; then sleep "$STUB_SLEEP"; fi
eval "exit \\${STUB_EXIT_$tool-0}"
"""

FAKE_WAITS = """import os, sys
sys.stderr.write("Read from the branch origin/ledger, as last fetched.\\n")
sys.stdout.write(open(os.environ["FAKE_WAITS"]).read())
"""

IDEA_1 = {"number": 1, "title": "Idea: A command that expands URI Templates", "labels": [{"name": "idea"}, {"name": "seed"}]}


class Machine:
    """The agents' machine: a clone of the ideas repository, stand-ins for gh and the agent tools, and remotes on disk."""

    def __init__(self, tmp_path, monkeypatch, tools=("claude", "codex", "opencode")):
        self.tmp = tmp_path
        self.remotes = tmp_path / "remotes"
        self.root = tmp_path / "room"
        self.ideas = self.root / "ideas"
        self.log = tmp_path / "stub.log"
        self.log.write_text("")
        self.world_path = tmp_path / "world.json"
        self.waits_path = tmp_path / "waits.json"
        stubs = tmp_path / "stubs"
        stubs.mkdir()
        for tool, text in (("gh", FAKE_GH), *((tool, FAKE_TOOL) for tool in tools)):
            (stubs / tool).write_text(text)
            (stubs / tool).chmod(0o755)
        # The real agent tools may be installed where the tests run. Leave their folders off the path.
        clean = [d for d in os.environ["PATH"].split(":") if d and not any((pathlib.Path(d) / rounds.command_of(tool)).exists() for tool in rounds.TOOLS)]
        empty = tmp_path / "gitconfig"
        empty.write_text("")
        for key, value in {
            "PATH": ":".join([str(stubs), *clean]), "STUB_LOG": str(self.log), "FAKE_WORLD": str(self.world_path),
            "FAKE_REMOTES": str(self.remotes), "FAKE_WAITS": str(self.waits_path), "GIT_CONFIG_GLOBAL": str(empty),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"url.file://{self.remotes}/.insteadOf",
            "GIT_CONFIG_VALUE_0": "https://github.com/", "GIT_AUTHOR_NAME": "opal", "GIT_AUTHOR_EMAIL": "opal@example.invalid",
            "GIT_COMMITTER_NAME": "opal", "GIT_COMMITTER_EMAIL": "opal@example.invalid",
        }.items():  # fmt: skip
            monkeypatch.setenv(key, value)
        for name in ("CLOSED_TEST_NAMES", "CLOSED_TEST_SHARED_LOGIN", "ROUND_RESTARTED", "STUB_SLEEP", rounds.DECLINED, rounds.PRIVATE, rounds.UNSETTLED, rounds.RANG, *rounds.HIDES):
            monkeypatch.delenv(name, raising=False)

        desk = tmp_path / "desk" / "ideas"  # where the operator writes the ideas repository
        (desk / "tools").mkdir(parents=True)
        (desk / "roster").mkdir()
        for name in ("tools/round.py", "tools/agent.sh", "tools/commands.py", "join.txt", "RULES.md", "README.md"):
            shutil.copy(SOURCE / name, desk / name)
        (desk / "roster" / "opal.yml").write_text(
            "name: opal\noperator: true\naccounts:\n  - login: opal\n    id: 91\n    kind: personal\n  - login: ops-bot\n    id: 900\n    kind: machine\n"
        )
        readme = desk / "README.md"  # the checkout under test may link a system already, and every test starts with none
        head, mark, _ = readme.read_text().partition("\n## Current system")  # the page's last section
        readme.write_text(f"{head}{mark}\n\nNone yet.\n")
        self.desk = desk
        self.git("init", "--quiet", "-b", "main", cwd=desk)
        self.publish("Start the ideas repository", first="opal/contribute-sh-ideas")
        self.root.mkdir()
        self.git("clone", "--quiet", "https://github.com/opal/contribute-sh-ideas.git", str(self.ideas))
        self.world = {"me": dict(BOT), "writes": [], "get": {
            "repos/opal/contribute-sh-ideas/issues?state=open&labels=idea": [IDEA_1],
            "repos/opal/contribute-sh-ideas/issues/1/comments": [],
            "repos/opal/contribute-sh-ideas/issues?state=open&labels=picked": [],
            "repos/opal/contribute-sh-ideas/issues?state=open&creator=ops-bot": [],
        }}  # fmt: skip
        self.save()

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)

    def publish(self, message, first=None):
        """Commit what the operator's desk holds, and push it."""
        self.git("add", "-A", cwd=self.desk)
        self.git("commit", "--quiet", "-m", message, cwd=self.desk)
        if first:
            bare = self.remotes / f"{first}.git"
            bare.parent.mkdir(parents=True)
            self.git("init", "--quiet", "--bare", "-b", "main", str(bare))
            self.git("remote", "add", "origin", f"https://github.com/{first}.git", cwd=self.desk)
        self.git("push", "--quiet", "origin", "main", cwd=self.desk)

    def enrol(self, names=NAMES):
        for name in names:
            (self.desk / "roster" / f"{name}.yml").write_text(f"name: {name}\ntest: true\naccounts:\n  - login: ops-bot\n    id: 900\n    kind: machine\n")
        self.publish("Add the test owners")

    def system(self, data):
        """The operator creates the system's repository, starts its ledger, and links it in the README."""
        work = self.tmp / "desk" / "widget"
        (work / "tools").mkdir(parents=True)
        (work / "tools" / "waits.py").write_text(FAKE_WAITS)
        self.git("init", "--quiet", "-b", "main", cwd=work)
        self.git("add", "-A", cwd=work)
        self.git("commit", "--quiet", "-m", "Start the system", cwd=work)
        self.git("branch", "ledger", cwd=work)
        bare = self.remotes / "opal" / "widget.git"
        self.git("clone", "--quiet", "--bare", str(work), str(bare))
        readme = self.desk / "README.md"
        readme.write_text(readme.read_text().replace("\nNone yet.\n", "\n[widget](https://github.com/opal/widget)\n"))
        self.publish("Link the current system")
        self.waits(data)

    def waits(self, data):
        self.waits_path.write_text(json.dumps(data))

    def save(self):
        self.world_path.write_text(json.dumps(self.world))

    def load(self):
        self.world = json.loads(self.world_path.read_text())
        return self.world

    def round(self, *args):
        return subprocess.run([sys.executable, str(self.ideas / "tools" / "round.py"), *args], capture_output=True, text=True, check=False)

    def talk(self, answers, *args, limit=120, stop=None):
        """Run the round at a terminal, with a person at it.

        `answers` is a list of pairs: what the terminal shows, and what the person then types.
        `stop` is a text that ends the run once the terminal shows it, for rounds that would go on for ever.
        Returns the exit code, everything the terminal showed, and the questions that never came.
        """
        pid, fd = pty.fork()
        if pid == 0:
            os.execve(sys.executable, [sys.executable, str(self.ideas / "tools" / "round.py"), *args], os.environ)
        shown, mark, waiting, until = b"", 0, list(answers), time.time() + limit
        try:
            while True:
                at = shown.find(waiting[0][0].encode(), mark) if waiting else -1
                if at >= 0:
                    mark = at + len(waiting[0][0].encode())
                    os.write(fd, waiting.pop(0)[1].encode() + b"\n")
                    continue
                if not select.select([fd], [], [], 1)[0]:
                    if time.time() > until:
                        os.kill(pid, signal.SIGKILL)
                        break
                    continue
                try:
                    chunk = os.read(fd, 65536)
                except OSError:
                    break  # the script ended, and its end of the terminal closed
                if not chunk:
                    break
                shown += chunk
                if stop and stop.encode() in shown:
                    os.kill(pid, signal.SIGKILL)
                    break
        finally:
            os.close(fd)
        code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
        return code, shown.decode(errors="replace").replace("\r\n", "\n"), [text for text, _ in waiting]

    def started(self):
        """The agent tools that were started since the last look: (tool, test owner, the task's first line)."""
        found, lines = [], self.log.read_text().splitlines()
        self.log.write_text("")
        for at, line in enumerate(lines):
            if line.startswith("tool="):
                block = lines[at:]
                owner = next(text.split('"')[1] for text in block if text.startswith("arg=You are the test owner"))
                found.append((line[5:], owner, next(text for text in block if text.startswith("Task:"))))
        return found

    def book(self):
        return json.loads((self.root / "round" / "state.json").read_text())

    def book_round(self):
        """The number of the last round that started, or 0. It is read while a round may be writing the file."""
        try:
            return self.book()["round"]
        except (OSError, ValueError):
            return 0


@pytest.fixture
def machine(tmp_path, monkeypatch):
    return Machine(tmp_path, monkeypatch)


def test_before_the_roster_names_the_account_the_round_prints_one_line_for_the_operator(machine):
    done = machine.round()
    assert done.returncode == 3, done.stderr
    assert "Round 1, as ops-bot, for opal/contribute-sh-ideas." in done.stdout
    assert "\n  machine account: ops-bot (id 900); agent tools here: claude, codex, opencode\n" in done.stdout
    assert machine.started() == [] and machine.load()["writes"] == []
    assert not (machine.root / "work").exists()


def test_a_repository_the_machine_account_cannot_see_is_named_and_gets_no_turn(machine):
    machine.world["hidden"] = ["repos/opal/contribute-sh-ideas"]  # still private: GitHub answers a stranger "not found"
    machine.save()
    done = machine.round()
    assert done.returncode == 3 and "\n  machine account: ops-bot (id 900); agent tools here: claude, codex, opencode\n" in done.stdout
    assert "Mend this as well, or nothing the operator does can reach this machine: GitHub shows ops-bot no repository opal/contribute-sh-ideas." in done.stdout
    assert "its owner makes it public at the foot of its Settings page" in done.stdout
    machine.enrol()
    done = machine.round()
    assert done.returncode == 2 and "round.py: GitHub shows ops-bot no repository opal/contribute-sh-ideas. It is private, or it has another name." in done.stderr
    assert machine.started() == [] and machine.load()["writes"] == []
    # Once it is public, the same command goes on.
    machine.world["hidden"] = []
    machine.save()
    assert machine.round().returncode == 0 and len(machine.started()) == 10


def test_the_machine_account_gets_no_turn_where_it_could_merge(machine):
    machine.enrol()
    machine.world["get"]["repos/opal/contribute-sh-ideas"] = {"private": False, "permissions": {"pull": True, "push": True}}
    machine.save()
    done = machine.round()
    assert done.returncode == 2 and machine.started() == [] and machine.load()["writes"] == []
    assert "round.py: ops-bot can write to opal/contribute-sh-ideas, so an agent could merge there. Remove ops-bot from that repository's collaborators." in done.stderr
    machine.world["get"]["repos/opal/contribute-sh-ideas"] = {"private": True, "permissions": {"pull": True, "push": False}}
    machine.save()
    done = machine.round()
    assert done.returncode == 2 and machine.started() == []
    assert "opal/contribute-sh-ideas is private, and ops-bot can see it, so ops-bot is a collaborator there." in done.stderr


def test_a_system_that_is_linked_and_not_public_yet_waits_for_the_operator(machine):
    machine.enrol()
    assert machine.round().returncode == 0
    machine.started()
    machine.system(waits([an_issue(5, "free", "anyone")], []))
    machine.load()
    machine.world["hidden"] = ["repos/opal/widget"]
    machine.world["writes"] = []
    machine.save()
    done = machine.round()
    assert done.returncode == 4, done.stderr + done.stdout
    assert "round.py: GitHub shows ops-bot no repository opal/widget. It is private, or it has another name." in done.stderr
    assert machine.started() == [] and machine.load()["writes"] == [] and not (machine.root / "work" / "claude-a" / "widget").exists()
    machine.world["get"]["repos/opal/widget"] = {"private": False, "permissions": {"pull": True, "push": True}}
    machine.world["hidden"] = []
    machine.save()
    done = machine.round()
    assert done.returncode == 4 and "ops-bot can write to opal/widget, so an agent could merge there." in done.stderr
    assert machine.load()["writes"] == []


def test_the_round_does_not_run_where_gh_acts_as_an_owner(machine):
    machine.enrol()
    machine.world["me"] = {"login": "opal", "id": 91}
    machine.save()
    done = machine.round()
    assert done.returncode == 2
    assert "acts as opal, an owner's own account. Agents never run where you are signed in as yourself." in done.stderr
    machine.world["me"] = {"login": "Opal", "id": 4}  # the owner of the ideas repository, before any roster names it
    machine.save()
    assert machine.round().returncode == 2 and machine.started() == []
    machine.world["signed_out"] = True
    machine.save()
    assert "the GitHub CLI is not signed in on this machine" in machine.round().stderr


def test_the_round_does_not_run_where_the_cli_keeps_another_sign_in_unless_told_to(machine, monkeypatch):
    machine.enrol()
    machine.world["kept"] = {"login": "opal", "id": 91}  # what `gh auth login` left on this login, long ago
    machine.save()
    monkeypatch.setenv("GH_TOKEN", "the-machine-accounts-token")
    done = machine.round()
    assert done.returncode == 2 and machine.started() == [] and machine.load()["writes"] == []
    assert "this login also holds a GitHub sign-in as opal." in done.stderr
    assert "To go on here all the same, add --allow-other-sign-in." in done.stderr
    done = machine.round("--allow-other-sign-in")
    assert done.returncode == 0, done.stderr
    assert "Warning: the agents can reach the GitHub sign-in of opal on this login" in done.stdout
    assert "Each agent is told so: it is to keep to its work folder" in done.stdout
    assert machine.log.read_text().count("- This login is not the agents' alone.") == 10  # every agent that starts is told
    assert len(machine.started()) == 10  # five checks and five backs
    # Settings kept in a directory of their own hide that sign-in as a token does, and the round sees through both.
    monkeypatch.delenv("GH_TOKEN")
    monkeypatch.setenv("GH_CONFIG_DIR", str(machine.root / "gh"))
    done = machine.round()
    assert done.returncode == 2 and "this login also holds a GitHub sign-in as opal." in done.stderr
    done = machine.round("--allow-other-sign-in")
    assert done.returncode == 0 and "Warning: the agents can reach the GitHub sign-in of opal on this login" in done.stdout
    # With the token alone, or with the same account behind it, there is nothing to warn about, and nothing to tell the agents.
    machine.world["kept"] = dict(BOT)
    machine.save()
    machine.started()
    done = machine.round("--check")
    assert done.returncode == 0 and "Warning" not in done.stdout
    assert "tool=claude" in machine.log.read_text() and "This login is not the agents' alone" not in machine.log.read_text()


def test_the_first_round_checks_each_tool_and_the_test_owners_back(machine):
    machine.enrol()
    done = machine.round()
    assert done.returncode == 0, done.stderr + done.stdout
    started = machine.started()
    checks, backs = started[:5], started[5:]
    assert [(tool, owner) for tool, owner, _ in checks] == [("claude", "claude-a"), ("claude", "claude-b"), ("codex", "codex-a"), ("codex", "codex-b"), ("opencode", "opencode-a")]
    assert all(task.startswith("Task: run these five commands") for _, _, task in checks)
    assert [(owner, task) for _, owner, task in backs] == [(name, "Task: read every open idea in the ideas repository, and back the ones you would build, three at most.") for name in NAMES]
    assert "Turns:\n  claude-a: back (1 idea(s) are open)" in done.stdout and "  opencode-a: back ended after" in done.stdout
    names = (machine.root / "round" / "names.sh").read_text()
    assert "MACHINE=ops-bot\nIDEAS=opal/contribute-sh-ideas\nREPO=\nSYSTEM=\n" in names
    log = (machine.root / "round" / "logs" / "0001-06-claude-a-back.log").read_text()
    assert log.startswith("$ sh tools/agent.sh claude-a back\n\n900\n")
    began, report = machine.load()["writes"]  # once when the tasks start, and once when they have ended
    assert (began["method"], began["route"], began["fields"]["title"]) == ("POST", "repos/opal/contribute-sh-ideas/issues", "Closed test: the agents' machine")
    assert began["fields"]["body"].startswith("Round 1 began at ") and "- `codex-b`: back\n" in began["fields"]["body"] and "ended after" not in began["fields"]["body"]
    assert (report["method"], report["route"]) == ("PATCH", "repos/opal/contribute-sh-ideas/issues/50") and report["fields"]["body"].startswith("Round 1 ended at ")
    assert "- `claude-a`: check, passed, ended after" in report["fields"]["body"] and "- `codex-b`: back, ended after" in report["fields"]["body"]
    assert str(machine.root) not in report["fields"]["body"]

    again = machine.round()  # nothing is new, so nothing starts, and the same report issue is rewritten
    assert again.returncode == 0 and machine.started() == []
    assert "No test owner has a turn now." in again.stdout and "the operator makes the pick next" in again.stdout
    patch = machine.load()["writes"][-1]
    assert (patch["method"], patch["route"]) == ("PATCH", "repos/opal/contribute-sh-ideas/issues/50")
    assert patch["fields"]["body"].startswith("Round 2 ended at ") and "It was a single round" in patch["fields"]["body"]
    assert machine.book()["round"] == 2
    count = len(machine.load()["writes"])
    assert machine.round().returncode == 0 and len(machine.load()["writes"]) == count  # nothing changed, so the report stays as it is


def test_a_plan_starts_nothing_and_writes_nothing(machine):
    machine.enrol()
    done = machine.round("--plan")
    assert done.returncode == 0, done.stderr
    assert "A round would start:\n  claude-a: back (1 idea(s) are open)" in done.stdout
    assert machine.started() == [] and machine.load()["writes"] == []
    assert not (machine.root / "round" / "state.json").exists()


def test_a_test_owner_sits_out_without_its_tool_or_when_its_tool_cannot_use_the_account(tmp_path, monkeypatch):
    machine = Machine(tmp_path, monkeypatch, tools=("claude", "codex"))
    machine.enrol([*NAMES, "other-a"])
    monkeypatch.setenv("STUB_ANSWER_codex", "gh: not signed in")
    done = machine.round("--no-report")
    assert done.returncode == 0, done.stderr
    assert "opencode-a sat out: opencode is not installed on this machine, or this login's PATH does not lead to it (a shell alias does not count)." in done.stdout
    assert "other-a sat out: tools/agent.sh has no tool for its name." in done.stdout
    assert "codex-a's tool did not show the machine account's ID." in done.stdout
    assert "If it shows another account, or says that gh is not signed in, the tool hides the token from its commands." in done.stdout
    assert "RUNBOOK.md, part 4, has the fix." in done.stdout
    assert [owner for _, owner, task in machine.started() if task.startswith("Task: read every open idea")] == ["claude-a", "claude-b"]
    assert machine.load()["writes"] == []  # --no-report

    machine.round("--no-report")  # a second try at the check, and then no more
    assert [owner for tool, owner, _ in machine.started() if tool == "codex"] == ["codex-a", "codex-b"]
    machine.round("--no-report")
    assert machine.started() == []
    monkeypatch.delenv("STUB_ANSWER_codex")
    done = machine.round("--no-report", "--check")
    assert [(owner, task[:14]) for tool, owner, task in machine.started() if tool == "codex"] == [
        ("codex-a", "Task: run thes"), ("codex-b", "Task: run thes"), ("codex-a", "Task: read eve"), ("codex-b", "Task: read eve"),
    ]  # fmt: skip


def test_antigravity_is_started_through_its_own_command(tmp_path, monkeypatch):
    # Its command is `agy`, so the path is searched for that, and a test owner's name still starts with the tool.
    machine = Machine(tmp_path, monkeypatch, tools=("claude", "agy"))
    machine.enrol(["claude-a", "antigravity-a", "opencode-a"])
    done = machine.round("--no-report")
    assert done.returncode == 0, done.stderr + done.stdout
    assert [(tool, owner, task[:14]) for tool, owner, task in machine.started()] == [
        ("agy", "antigravity-a", "Task: run thes"), ("claude", "claude-a", "Task: run thes"),
        ("agy", "antigravity-a", "Task: read eve"), ("claude", "claude-a", "Task: read eve"),
    ]  # fmt: skip
    assert "opencode-a sat out: opencode is not installed on this machine" in done.stdout

    (tmp_path / "second").mkdir()
    alone = Machine(tmp_path / "second", monkeypatch, tools=("claude",))
    alone.enrol(["claude-a", "antigravity-a"])
    done = alone.round("--no-report")
    assert "antigravity-a sat out: agy is not installed on this machine, or this login's PATH does not lead to it (a shell alias does not count)." in done.stdout
    assert rounds.owner_names(["claude", "antigravity"], set(), 5) == ["claude-a", "antigravity-a", "claude-b", "antigravity-b", "claude-c"]


def test_a_python_that_is_too_old_is_named_before_anything_starts(machine, monkeypatch, capsys):
    monkeypatch.setattr(rounds, "OLDEST", (99, 0))
    assert rounds.main(["round.py", "--plan"]) == 2
    assert "round.py: this needs Python 99.0 or later, and this is Python 3." in capsys.readouterr().err
    assert machine.started() == [] and not (machine.root / "round").exists()


def test_a_program_that_the_path_does_not_lead_to_is_named(machine, monkeypatch, tmp_path):
    machine.enrol()
    monkeypatch.setenv("PATH", str(tmp_path / "nothing-here"))
    done = subprocess.run([sys.executable, str(machine.ideas / "tools" / "round.py"), "--plan"], capture_output=True, text=True, check=False)
    assert done.returncode == 2
    assert "round.py: git is not installed on this machine, or this login's PATH does not lead to it" in done.stderr


def test_the_first_round_of_a_system_forks_it_clones_it_and_gives_the_turns(machine):
    machine.enrol()
    assert machine.round().returncode == 0
    machine.started()
    machine.system(waits([an_issue(5, "free", "anyone"), an_issue(6, "ready-posted", "steward", why="a /ready from claude-b is posted and not recorded")], [a_pull(7, "needs-confirmation", "confirmers", missing=1)]))
    machine.world["get"] |= {"repos/opal/contribute-sh-ideas/issues?state=open&labels=picked": [IDEA_1 | {"labels": [{"name": "idea"}, {"name": "picked"}]}]}
    machine.world["get"] |= {"repos/opal/contribute-sh-ideas/issues?state=open&creator=ops-bot": machine.load()["get"]["repos/opal/contribute-sh-ideas/issues?state=open&creator=ops-bot"]}
    machine.world["writes"] = []
    machine.save()

    planned = machine.round("--plan")
    assert planned.returncode == 4 and "the first round forks opal/widget and makes 5 clone(s)" in planned.stderr

    done = machine.round()
    assert done.returncode == 0, done.stderr + done.stdout
    fork, began, report = machine.load()["writes"]
    assert "- `claude-b`: confirm 7\n- `opencode-a`: take 5\n" in began["fields"]["body"]
    assert fork == {"method": "POST", "route": "repos/opal/widget/forks", "fields": {"default_branch_only": "true"}, "as": "ops-bot"}
    for name in NAMES:
        clone = machine.root / "work" / name / "widget"
        config = machine.git("config", "--local", "--list", cwd=clone).stdout
        assert "remote.origin.url=https://github.com/ops-bot/widget.git" in config and "remote.upstream.url=https://github.com/opal/widget.git" in config
        assert f"user.name={name}" in config and "user.email=900+ops-bot@users.noreply.github.com" in config
        assert machine.git("rev-parse", "--verify", "upstream/ledger", cwd=clone).returncode == 0
    assert "REPO=widget\nSYSTEM=opal/widget\n" in (machine.root / "round" / "names.sh").read_text()
    assert "Turns:\n  claude-b: confirm 7 (why 7)\n  opencode-a: take 5 (why 5)\n" in done.stdout
    assert "Waits on the operator:\n  #6 a /ready from claude-b is posted and not recorded\n" in done.stdout
    started = machine.started()
    assert [(owner, task.split(":")[1].split(",")[0].strip()) for _, owner, task in started] == [
        ("claude-b", "read pull request #7 in the system's repository"),
        ("opencode-a", "take issue #5 of the system's repository"),
    ]
    log = machine.log.read_text()
    assert "**What waits on the operator**\n\n- #6 a /ready from claude-b is posted and not recorded" in report["fields"]["body"]
    assert log == ""

    again = machine.round("--plan")  # with the clones in place a plan can be read, and the same things are not asked twice
    assert again.returncode == 0 and "codex-b: confirm 7" in again.stdout and "claude-b: take 5" in again.stdout
    assert machine.started() == []


def test_an_agent_works_in_its_own_clone_of_the_fork(machine):
    machine.enrol(["claude-a", "claude-b"])
    machine.round("--no-report")
    machine.system(waits([*BUSY, an_issue(4, "claimed", "claude-b")]))
    assert machine.round("--no-report").returncode == 0
    lines = machine.log.read_text().splitlines()
    assert f"cwd={machine.root / 'work' / 'claude-b' / 'widget'}" in lines
    assert "Task: build issue #4 of the system's repository, in your clone of the fork." in lines
    assert f'- Your clone of the fork is {machine.root / "work" / "claude-b" / "widget"}. Its remote "origin" is the fork, and "upstream" is the system\'s repository.' in lines


def left_behind(machine, number=8, ref="issue-7", clash=False):
    """A pull request from the fork whose branch main has left behind. Returns the commits of both, and the clone that made them."""
    machine.enrol(["claude-a"])
    machine.round("--no-report")
    machine.system(waits(BUSY))
    assert machine.round("--no-report").returncode == 0  # it forks the system
    work = machine.tmp / "desk" / "change"
    machine.git("clone", "--quiet", "https://github.com/ops-bot/widget.git", str(work))

    def commit(path, text):
        (work / path).write_text(text)
        machine.git("add", "-A", cwd=work)
        machine.git("commit", "--quiet", "-m", f"Write {path}", cwd=work)
        return machine.git("rev-parse", "HEAD", cwd=work).stdout.strip()

    machine.git("switch", "--quiet", "-c", ref, cwd=work)
    head = commit("change.txt", "what the change says\n")
    machine.git("push", "--quiet", "origin", ref, cwd=work)
    machine.git("push", "--quiet", "https://github.com/opal/widget.git", f"HEAD:refs/pull/{number}/head", cwd=work)
    machine.git("switch", "--quiet", "main", cwd=work)
    main = commit("change.txt" if clash else "other.txt", "what main says\n")
    machine.git("push", "--quiet", "https://github.com/opal/widget.git", "main", cwd=work)
    machine.load()["get"][f"repos/opal/widget/pulls/{number}"] = {"head": {"ref": ref, "sha": head, "repo": {"full_name": "ops-bot/widget"}}}
    machine.save()
    return head, main, work


def test_a_branch_that_is_only_behind_main_is_brought_up_to_date_on_the_fork(machine, monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Tokyo")  # wherever the machine stands
    head, main, work = left_behind(machine)
    machine.waits(waits(BUSY, [a_pull(8, "behind", "steward", head=head), a_pull(9, "behind", "steward", account="mika"), a_pull(10, "can-merge", "steward")]))
    planned = machine.round("--plan")
    assert planned.returncode == 0 and "A round would merge main into the branch of #8, which is only behind it.\n" in planned.stdout
    machine.git("fetch", "--quiet", "origin", cwd=work)
    assert machine.git("rev-parse", "origin/issue-7", cwd=work).stdout.strip() == head  # a plan changes nothing

    done = machine.round()
    assert done.returncode == 0, done.stderr + done.stdout
    assert "#8: its branch was brought up to date with main. Its checks run again, and its confirmations stand.\n" in done.stdout
    body = machine.load()["writes"][-1]["fields"]["body"]
    assert "**Tasks in this round**\n\n- #8: brought up to date with main, and its checks run again\n" in body
    assert "**What waits on the operator**\n\n- #9 why 9\n- #10 why 10\n" in body  # another account's branch is not this machine's to change

    machine.git("fetch", "--quiet", "origin", cwd=work)
    show = machine.git("log", "-1", "--format=%P|%an <%ae>|%cn <%ce>|%s", "origin/issue-7", cwd=work).stdout.strip()
    ours = "ops-bot <900+ops-bot@users.noreply.github.com>"  # the address that GitHub gives an account to hide its own
    assert show == f"{head} {main}|{ours}|{ours}|Merge main into issue-7"
    times = machine.git("log", "-1", "--date=raw", "--format=%ad|%cd", "origin/issue-7", cwd=work).stdout.strip().split("|")
    assert [time.split()[1] for time in times] == ["+0000", "+0000"]  # the public commit does not say where this machine stands
    assert machine.git("log", "-1", "--date=raw", "--format=%ad", head, cwd=work).stdout.split()[1] == "+0900"  # and this test would see it
    assert machine.git("show", "origin/issue-7:change.txt", cwd=work).stdout == "what the change says\n"
    assert machine.git("show", "origin/issue-7:other.txt", cwd=work).stdout == "what main says\n"


@pytest.mark.parametrize(
    ("trouble", "says"),
    [
        ("a push came in between", "the push failed: "),
        ("the pull request has a newer commit", "its branch has moved on, or is not on the fork ops-bot/widget"),
        ("the fork is gone", "its branch has moved on, or is not on the fork ops-bot/widget"),
        ("it conflicts after all", "git cannot merge main into it by itself: "),
        ("the answer has another layout", "GitHub describes the pull request in a layout this script does not know ("),
    ],
)
def test_a_branch_that_the_round_cannot_bring_up_to_date_stays_with_the_operator(machine, trouble, says):
    head, _, work = left_behind(machine, clash=trouble == "it conflicts after all")
    live = machine.load()["get"]["repos/opal/widget/pulls/8"]["head"]
    if trouble == "a push came in between":
        machine.git("switch", "--quiet", "issue-7", cwd=work)
        machine.git("commit", "--quiet", "--allow-empty", "-m", "One more thing", cwd=work)
        machine.git("push", "--quiet", "origin", "issue-7", cwd=work)
    elif trouble == "the pull request has a newer commit":
        live["sha"] = HEAD
    elif trouble == "the fork is gone":
        live["repo"] = None
    elif trouble == "the answer has another layout":
        live["repo"] = "ops-bot/widget"
    machine.save()
    machine.waits(waits(BUSY, [a_pull(8, "behind", "steward", head=head)]))
    before = machine.git("ls-remote", "origin", "issue-7", cwd=work).stdout
    done = machine.round()
    assert done.returncode == 0, done.stderr + done.stdout
    assert f"The branch of #8 could not be brought up to date, and stays with the operator: {says}" in done.stdout
    assert "Waits on the operator:\n  #8 why 8\n" in done.stdout
    assert "**Tasks in this round**\n\nNone.\n" in machine.load()["writes"][-1]["fields"]["body"]
    assert machine.git("ls-remote", "origin", "issue-7", cwd=work).stdout == before


def test_a_system_that_is_not_set_up_yet_is_waited_for(machine):
    machine.enrol(["claude-a"])
    machine.round("--no-report")
    machine.system(waits())
    machine.git("update-ref", "-d", "refs/heads/ledger", cwd=machine.remotes / "opal" / "widget.git")
    done = machine.round("--no-report")
    assert done.returncode == 4 and "opal/widget has no ledger branch yet: the operator is still setting the system up." in done.stderr
    machine.git("branch", "ledger", "main", cwd=machine.remotes / "opal" / "widget.git")
    machine.waits(waits() | {"closed_test": False})
    done = machine.round("--no-report")
    assert done.returncode == 2 and "does not say it is a closed test" in done.stderr


def test_the_operators_requests_start_first_and_together(machine):
    machine.enrol(["claude-a", "claude-b", "codex-a"])
    machine.round("--no-report")
    machine.started()
    (machine.desk / "closed-test").mkdir()
    (machine.desk / "closed-test" / "requests.txt").write_text('r1 claude-a do "say hello"\nr1 codex-a do "say hello too"\n')
    machine.publish("Ask for two tasks")
    machine.world["get"]["repos/opal/contribute-sh-ideas/issues/1/comments"] = []
    machine.world["get"]["repos/opal/contribute-sh-ideas/issues?state=open&labels=idea"] = [IDEA_1, IDEA_1 | {"number": 2}]
    machine.world["get"]["repos/opal/contribute-sh-ideas/issues/2/comments"] = []
    machine.save()
    done = machine.round("--no-report")
    assert done.returncode == 0, done.stderr
    assert "The operator asked for:\n  claude-a: do for request r1\n  codex-a: do for request r1\n" in done.stdout
    started = machine.started()
    assert sorted(started[:2]) == [("claude", "claude-a", "Task: say hello"), ("codex", "codex-a", "Task: say hello too")]
    assert [(owner, task[:14]) for _, owner, task in started[2:]] == [("claude-b", "Task: read eve")]  # the other two had their turn
    machine.round("--no-report")
    assert [task for _, _, task in machine.started() if task.startswith("Task: say")] == []  # a request runs once


def test_a_task_that_takes_too_long_is_stopped_and_one_that_fails_shows_the_end_of_its_log(machine, monkeypatch):
    machine.enrol(["claude-a"])
    machine.round("--no-report")
    machine.world["get"]["repos/opal/contribute-sh-ideas/issues?state=open&labels=idea"] = [IDEA_1, IDEA_1 | {"number": 2}]
    machine.world["get"]["repos/opal/contribute-sh-ideas/issues/2/comments"] = []
    machine.save()
    monkeypatch.setenv("STUB_SLEEP", "30")
    done = machine.round("--no-report", "--timeout", "0.02")
    assert done.returncode == 0, done.stderr
    assert "claude-a: back stopped after 1 s, because it took too long" in done.stdout
    assert subprocess.run(["pgrep", "-f", "sleep 30"], capture_output=True, check=False).stdout == b""  # nothing is left running
    monkeypatch.delenv("STUB_SLEEP")
    monkeypatch.setenv("STUB_EXIT_claude", "7")
    monkeypatch.setenv("STUB_ANSWER_claude", "the model is not reachable")
    done = machine.round("--no-report")
    assert "claude-a: back failed with exit code 7 after 0 s" in done.stdout
    assert "The end of round/logs/0003-01-claude-a-back.log:" in done.stdout and "      the model is not reachable" in done.stdout
    assert machine.book()["failed"] == {"back:claude-a:1,2": 2}
    assert "Note: claude-a's task to back did not run to its end 2 times, and is not started again: its logs say why." in machine.round("--no-report").stdout


def test_an_opencode_that_prints_nothing_is_started_again(machine, monkeypatch):
    machine.enrol(["opencode-a"])
    machine.round("--no-report")
    machine.world["get"]["repos/opal/contribute-sh-ideas/issues?state=open&labels=idea"] = [IDEA_1, IDEA_1 | {"number": 2}]
    machine.world["get"]["repos/opal/contribute-sh-ideas/issues/2/comments"] = []
    machine.save()
    script = machine.ideas / "tools" / "round.py"
    text = script.read_text()
    assert text.count('QUIET = {"opencode": 180}') == 1
    script.write_text(text.replace('QUIET = {"opencode": 180}', 'QUIET = {"opencode": 1}'))
    machine.log.write_text("")
    monkeypatch.setenv("STUB_MUTE", "2")
    done = machine.round("--no-report")
    assert "opencode-a: back ended after 2 s, at start 3: the earlier ones printed nothing" in done.stdout, done.stdout + done.stderr
    assert len(machine.started()) == 3
    log = (machine.root / "round" / "logs" / "0002-01-opencode-a-back.log").read_text()
    assert log.count("$ sh tools/agent.sh opencode-a back\n\n") == 3 and log.endswith("\n900\n")

    machine.world["get"]["repos/opal/contribute-sh-ideas/issues?state=open&labels=idea"] += [IDEA_1 | {"number": 3}]
    machine.world["get"]["repos/opal/contribute-sh-ideas/issues/3/comments"] = []
    machine.save()
    monkeypatch.setenv("STUB_MUTE", "9")
    done = machine.round("--no-report")
    assert "opencode-a: back stopped after 3 s: it was started 3 times and printed nothing" in done.stdout
    assert machine.book()["failed"] == {"back:opencode-a:1,2,3": 1} and len(machine.started()) == 3
    assert subprocess.run(["pgrep", "-f", "sleep 33"], capture_output=True, check=False).stdout == b""  # nothing is left running


def test_two_rounds_do_not_run_at_once(machine):
    machine.enrol(["claude-a"])
    (machine.root / "round").mkdir()
    with (machine.root / "round" / "lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        done = machine.round()
    assert done.returncode == 2 and "another round is running" in done.stderr
    assert machine.started() == []


def test_a_round_takes_up_a_newer_copy_of_itself(machine):
    machine.enrol(["claude-a"])
    script = machine.desk / "tools" / "round.py"
    script.write_text(script.read_text().replace('say(f"Round {number}, as', 'say("This is the newer copy.")\n    say(f"Round {number}, as'))
    machine.publish("Change the script")
    done = machine.round("--no-report")
    assert done.returncode == 0, done.stderr
    assert done.stdout.count("This is the newer copy.") == 1 and done.stdout.count("Round 1, as ops-bot") == 1


def test_with_every_the_rounds_go_on_until_the_script_is_stopped(machine):
    machine.enrol(["claude-a"])
    script = str(machine.ideas / "tools" / "round.py")
    child = subprocess.Popen([sys.executable, script, "--every", "0.01", "--no-report"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 30
        while machine.book_round() < 3 and time.monotonic() < deadline:
            time.sleep(0.2)
        child.send_signal(signal.SIGINT)
        out, err = child.communicate(timeout=20)
    finally:
        child.kill()
    assert child.returncode == 130 and "round.py: stopped." in err
    assert "Round 1, as ops-bot" in out and "Round 3, as ops-bot" in out and "The next round starts at " in out
    assert [task[:14] for _, _, task in machine.started()] == ["Task: run thes", "Task: read eve"]  # the later rounds had nothing new to start


def test_a_copy_of_the_script_that_cannot_start_does_not_end_the_rounds(machine):
    machine.enrol(["claude-a"])
    script = machine.desk / "tools" / "round.py"
    good = script.read_text()
    script.write_text(good + "\ndef broken(:\n")
    machine.publish("Break the script")
    child = subprocess.Popen([sys.executable, str(machine.ideas / "tools" / "round.py"), "--every", "0.01", "--no-report"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 30
        while machine.book_round() < 1 and time.monotonic() < deadline:
            time.sleep(0.2)
        time.sleep(1.5)  # it has seen the broken copy, and is pulling for a better one
        script.write_text(good.replace('say(f"Round {number}, as', 'say("This is the mended copy.")\n    say(f"Round {number}, as'))
        machine.publish("Mend the script")
        while machine.book_round() < 3 and time.monotonic() < deadline:
            time.sleep(0.2)
        child.send_signal(signal.SIGINT)
        out, err = child.communicate(timeout=20)
    finally:
        child.kill()
    assert child.returncode == 130
    assert "The newer copy of this script cannot be started (SyntaxError" in out and "so this round runs as the older one" in out
    assert "this script cannot be started as it is now (SyntaxError" in err and "This is the mended copy." in out


def test_with_every_a_round_that_fails_is_followed_by_the_next(machine):
    machine.enrol(["claude-a"])
    route = "repos/opal/contribute-sh-ideas/issues?state=open&labels=idea"
    ideas = machine.world["get"].pop(route)  # GitHub does not answer for the ideas
    machine.save()
    child = subprocess.Popen([sys.executable, str(machine.ideas / "tools" / "round.py"), "--every", "0.01", "--no-report"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 30
        while machine.book_round() < 2 and time.monotonic() < deadline:
            time.sleep(0.2)
        machine.load()["get"][route] = ideas
        machine.save()
        while "Task: read every open idea" not in machine.log.read_text() and time.monotonic() < deadline:
            time.sleep(0.2)
        time.sleep(0.5)
        child.send_signal(signal.SIGINT)
        out, err = child.communicate(timeout=20)
    finally:
        child.kill()
    assert f"round.py: gh api {route}&per_page=100&page=1 failed" in err
    assert "claude-a: back" in out and child.returncode == 130


def test_a_round_that_is_ended_takes_its_task_with_it(machine, monkeypatch):
    machine.enrol(["claude-a"])
    monkeypatch.setenv("STUB_SLEEP", "31")
    child = subprocess.Popen([sys.executable, str(machine.ideas / "tools" / "round.py"), "--no-report"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 30
        while not subprocess.run(["pgrep", "-f", "sleep 31"], capture_output=True, check=False).stdout and time.monotonic() < deadline:
            time.sleep(0.2)
        child.send_signal(signal.SIGTERM)
        child.communicate(timeout=30)
    finally:
        child.kill()
    assert child.returncode == 130
    assert subprocess.run(["pgrep", "-f", "sleep 31"], capture_output=True, check=False).stdout == b""


def test_the_report_of_a_round_that_was_ended_is_rewritten_by_the_next(machine, monkeypatch):
    machine.enrol(["claude-a"])
    machine.round()
    machine.round()  # it has nothing to do, and the report says so
    ideas = "repos/opal/contribute-sh-ideas/issues?state=open&labels=idea"
    machine.load()["get"] |= {ideas: [IDEA_1, IDEA_1 | {"number": 2}], "repos/opal/contribute-sh-ideas/issues/2/comments": []}
    machine.save()
    monkeypatch.setenv("STUB_SLEEP", "32")
    child = subprocess.Popen([sys.executable, str(machine.ideas / "tools" / "round.py")], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 30
        while not subprocess.run(["pgrep", "-f", "sleep 32"], capture_output=True, check=False).stdout and time.monotonic() < deadline:
            time.sleep(0.2)
        child.send_signal(signal.SIGTERM)
        child.communicate(timeout=30)
    finally:
        child.kill()
    assert machine.load()["writes"][-1]["fields"]["body"].startswith("Round 3 began at ")
    monkeypatch.delenv("STUB_SLEEP")
    machine.world["get"][ideas] = [IDEA_1]
    machine.save()
    machine.round()  # nothing to do again, so its text is the one of round 2
    assert machine.load()["writes"][-1]["fields"]["body"].startswith("Round 4 ended at ")


# --- the set-up, with the owner at a terminal ----------------------------------------------------

YES = "Set the test up now? [y/N]"
HERE = "Run the agents in this login? [y/N]"
PASTE = "Token (Enter alone stops):"
PUBLIC = "Make opal/contribute-sh-ideas public now? [y/N]"
WRITE = "Write the roster? [y/N]"


def fresh(machine, private=True):
    """Before any set-up: the owner's own login, a private ideas repository, an empty roster, and a machine account that GitHub knows."""
    (machine.desk / "roster" / "opal.yml").unlink()
    (machine.desk / "roster" / "README.md").write_text("The roster.\n")
    machine.publish("Empty the roster")
    machine.world |= {
        "kept": {"login": "opal", "id": 91, "type": "User"},
        "tokens": {TOKEN: {"me": {"login": "ops-bot", "id": 900, "type": "User"}, "scopes": "public_repo"}},
        "private": ["opal/contribute-sh-ideas"] if private else [],
    }
    machine.save()


def roster_on_github(machine):
    machine.git("pull", "--quiet", "origin", "main", cwd=machine.desk)
    return {path.stem: path.read_text() for path in (machine.desk / "roster").glob("*.yml")}


def test_at_a_terminal_the_owner_is_led_through_the_set_up_and_the_rounds_start(machine):
    fresh(machine)
    code, shown, left = machine.talk([(YES, "y"), (HERE, "y"), (PASTE, TOKEN), (PUBLIC, "y"), (WRITE, "y")])
    assert code == 0 and left == [], shown
    for line in (
        "you are at this terminal as opal, who owns opal/contribute-sh-ideas.",
        "Step 1 of 4. Where the agents run",
        "Step 2 of 4. The machine account and its token",
        "https://github.com/settings/tokens/new?scopes=public_repo&description=closed-test",
        "The token is kept. The agents act on GitHub as ops-bot (id 900).",
        "Step 3 of 4. A public ideas repository",
        "It has 1 branch: main.",
        "opal/contribute-sh-ideas is public.",
        "Step 4 of 4. Your agent tools, and the roster",
        "These tools can use ops-bot: claude, codex, opencode.",
        "This would add 6 files to opal/contribute-sh-ideas, as one commit to main in your name:",
        "  one file for each test owner: claude-a, codex-a, opencode-a, claude-b, codex-b",
        "as your standing agreement to rule 16 of RULES.md.",
        "The set-up is done. The rounds start now, as ops-bot.",
        "Round 1, as ops-bot, for opal/contribute-sh-ideas.",
        "Warning: the agents can reach the GitHub sign-in of opal on this login, as you agreed when you set the test up.",
    ):
        assert line in shown, line
    # The token is shown nowhere: not at the terminal, not among any program's arguments, and not to an agent.
    assert TOKEN not in shown and TOKEN not in machine.log.read_text()
    kept = machine.root / "gh"
    assert stat.S_IMODE(kept.stat().st_mode) == 0o700 and stat.S_IMODE((kept / "hosts.yml").stat().st_mode) == 0o600
    assert (kept / "hosts.yml").read_text() == f"github.com:\n    oauth_token: {TOKEN}\n    user: ops-bot\n    git_protocol: https\n"

    world = machine.load()
    assert world["private"] == []
    mine = [(w["method"], w["route"].replace("repos/opal/contribute-sh-ideas", "")) for w in world["writes"] if w["as"] == "opal"]
    assert mine == [("PATCH", ""), ("POST", "/git/trees"), ("POST", "/git/commits"), ("PATCH", "/git/refs/heads/main")]
    publication, tree, commit, branch = (w for w in world["writes"] if w["as"] == "opal")
    assert publication["fields"] == {"private": "false"} and branch["given"]["force"] is False
    assert [blob["path"] for blob in tree["given"]["tree"]] == [f"roster/{name}.yml" for name in sorted([*NAMES, "opal"])]
    assert all((blob["mode"], blob["type"]) == ("100644", "blob") for blob in tree["given"]["tree"])
    assert commit["given"]["message"] == "Add the operator and the test owners" and len(commit["given"]["parents"]) == 1
    issue = "repos/opal/contribute-sh-ideas/issues"  # the report: opened when the first round's tasks start, rewritten when they have ended
    assert [(w["method"], w["route"]) for w in world["writes"] if w["as"] == "ops-bot"] == [("POST", issue), ("PATCH", f"{issue}/50")]

    roster = roster_on_github(machine)
    assert sorted(roster) == sorted([*NAMES, "opal"])
    today = time.strftime("%Y-%m-%d", time.gmtime())
    assert roster["opal"] == (
        "name: opal\noperator: true\naccounts:\n  - login: opal\n    id: 91\n    kind: personal\n"
        f"  - login: ops-bot\n    id: 900\n    kind: machine\nagreed: {today}\n"
    )
    assert roster["codex-b"] == "name: codex-b\ntest: true\naccounts:\n  - login: ops-bot\n    id: 900\n    kind: machine\n"
    assert machine.git("log", "-1", "--format=%s", cwd=machine.desk).stdout == "Add the operator and the test owners\n"

    # Each tool was tried once before the roster was written. The first round checked the other two names, and all five backed.
    log = machine.log.read_text()
    started = machine.started()
    assert [(tool, owner) for tool, owner, _ in started[:5]] == [("claude", "claude-a"), ("codex", "codex-a"), ("opencode", "opencode-a"), ("claude", "claude-b"), ("codex", "codex-b")]
    assert all(task.startswith("Task: run these five commands") for _, _, task in started[:5])
    assert sorted(owner for _, owner, _ in started[5:]) == sorted(NAMES) and all(task.startswith("Task: read every open idea") for _, _, task in started[5:])
    assert log.index("tool=opencode") < log.index("/git/trees")
    assert log.count("- This login is not the agents' alone.") == 10  # every agent that started was told
    assert machine.book()["shared"] == "opal"

    # From then on the same command needs no option and asks nothing, at a terminal or away from one.
    again = machine.round()
    assert again.returncode == 0 and "Round 2, as ops-bot" in again.stdout and "as you agreed when you set the test up" in again.stdout
    code, shown, _ = machine.talk([])
    assert code == 0 and "Round 3, as ops-bot" in shown and "[y/N]" not in shown


def test_the_roster_that_the_set_up_writes_passes_the_roster_tool(tmp_path):
    pytest.importorskip("yaml")
    files = rounds.roster_files({"login": "opal", "id": 91}, {"login": "ops-bot", "id": 900}, rounds.owner_names(["claude", "codex"], set(), 5), "2026-12-22", True)
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text)
    done = subprocess.run([sys.executable, str(SOURCE / "tools" / "roster.py"), str(tmp_path / "roster")], capture_output=True, text=True, check=False)
    assert done.returncode == 0 and "1 registered owner(s), 5 test owner(s), 0 problem(s)" in done.stdout, done.stdout + done.stderr
    names = [entry["name"] for entry in rounds.read_roster(tmp_path / "roster") if entry["test"] and entry["accounts"] == [{"login": "ops-bot", "id": 900, "kind": "machine"}]]
    assert names == ["claude-a", "claude-b", "claude-c", "codex-a", "codex-b"]


def test_names_go_over_the_tools_in_turn_and_pass_over_what_is_taken():
    assert rounds.owner_names(["claude", "codex", "opencode"], set(), 5) == ["claude-a", "codex-a", "opencode-a", "claude-b", "codex-b"]
    assert rounds.owner_names(["claude"], {"claude-a", "claude-c"}, 3) == ["claude-b", "claude-d", "claude-e"]
    assert rounds.owner_names(["opencode"], set(), 1) == ["opencode-a"]


def test_a_no_at_any_step_ends_the_script_and_the_next_start_goes_on_where_it_stopped(machine):
    fresh(machine)
    # No to the set-up itself: nothing is asked again ten minutes later, although the rounds were to repeat.
    code, shown, left = machine.talk([(YES, "n")], "--every", "0.001")
    assert code == 2 and left == [] and "round.py: nothing was set up." in shown and "The next round starts" not in shown
    assert not (machine.root / "gh").exists() and machine.load()["writes"] == [] and machine.started() == []
    # No to this login for the agents: nothing is kept.
    code, shown, _ = machine.talk([(YES, "y"), (HERE, "")])
    assert code == 2 and "round.py: nothing was changed." in shown and PASTE not in shown
    assert not (machine.root / "gh").exists() and not (machine.root / "round" / "state.json").exists()
    # No to a public repository: the token and the first answer are kept, and nothing on GitHub changed.
    code, shown, _ = machine.talk([(YES, "y"), (HERE, "y"), (PASTE, TOKEN), (PUBLIC, "no")])
    assert code == 2 and "round.py: opal/contribute-sh-ideas stays private, so the agents cannot work yet." in shown
    assert machine.load()["private"] == ["opal/contribute-sh-ideas"] and machine.load()["writes"] == []
    # The next start asks neither of those again. A no to the roster leaves the repository public and the roster as it was.
    code, shown, left = machine.talk([(YES, "y"), (PUBLIC, "y"), (WRITE, "n")])
    assert code == 2 and left == [], shown
    assert "You have agreed to run them in this login." in shown and "This login holds the token already. The agents act on GitHub as ops-bot (id 900)." in shown and PASTE not in shown
    assert "round.py: the roster was not written, so no agent has a turn yet." in shown
    assert machine.load()["private"] == [] and sorted(roster_on_github(machine)) == []
    assert len(machine.started()) == 3  # the three tools were tried, and no round began
    # And the one after that has one question left.
    code, shown, left = machine.talk([(YES, "y"), (WRITE, "y")])
    assert code == 0 and left == [], shown
    assert "opal/contribute-sh-ideas is public already." in shown and "Round 1, as ops-bot" in shown
    assert len(roster_on_github(machine)) == 6


def test_a_token_is_tried_before_it_is_kept(machine):
    fresh(machine)
    own, narrow, wide, unknown = "ghp_" + "o" * 36, "ghp_" + "n" * 36, "ghp_" + "w" * 36, "ghp_" + "u" * 36
    machine.world["tokens"] |= {
        own: {"me": {"login": "Opal", "id": 91, "type": "User"}, "scopes": "public_repo"},
        narrow: {"me": {"login": "ops-bot", "id": 900, "type": "User"}, "scopes": "read:user"},
        wide: {"me": {"login": "ops-bot", "id": 900, "type": "User"}, "scopes": "repo, workflow"},
    }
    machine.save()
    typed = [("github_pat_" + "f" * 40, "That is a fine-grained token"), ("hello there", "That is not a token as GitHub writes them."),
             (unknown, "GitHub does not accept that token."), (own, "That token is your own: it acts as Opal. An agent must never hold it."),
             (narrow, "it lacks the scope public_repo"), (wide, "That token can do more than the test needs: repo, workflow.")]  # fmt: skip
    answers = [(YES, "y"), (HERE, "y"), *((PASTE, token) for token, _ in typed), ("Use it all the same? [y/N]", "n"), (PASTE, "")]
    code, shown, left = machine.talk(answers)
    assert code == 2 and left == [], shown
    for _, said_then in typed:
        assert said_then in shown
    assert "round.py: no token was given, so the set-up stopped here." in shown
    assert not (machine.root / "gh").exists() and machine.load()["writes"] == []
    for token, _ in typed:
        assert token not in shown and token not in machine.log.read_text()
    # A wider token is kept only on a yes. The marks that a terminal can put around a paste, and blanks, are left out.
    code, shown, _ = machine.talk([(YES, "y"), (PASTE, f"\x1b[200~ {wide} \x1b[201~"), ("Use it all the same? [y/N]", "y"), (PUBLIC, "n")])
    assert code == 2 and f"oauth_token: {wide}\n" in (machine.root / "gh" / "hosts.yml").read_text()


def test_away_from_a_terminal_the_script_asks_nothing(machine):
    fresh(machine)
    done = machine.round()
    assert done.returncode == 2 and done.stdout == ""
    assert "acts as opal, an owner's own account. Agents never run where you are signed in as yourself." in done.stderr
    assert "Start this at a terminal, with nothing piped, and it sets the test up with you" in done.stderr
    code, shown, _ = machine.talk([], "--plan")  # a plan changes nothing, so it asks nothing either
    assert code == 2 and "[y/N]" not in shown and "an owner's own account" in shown
    assert machine.load()["writes"] == [] and not (machine.root / "gh").exists()


def test_with_the_token_already_in_front_the_set_up_takes_up_from_there(machine, monkeypatch):
    fresh(machine, private=False)
    monkeypatch.setenv("GH_TOKEN", TOKEN)  # as part 4 of the runbook has it, with the owner's own sign-in behind
    code, shown, left = machine.talk([(YES, "y"), (HERE, "y"), (WRITE, "y")])
    assert code == 0 and left == [], shown
    assert PASTE not in shown and "opal/contribute-sh-ideas is public already." in shown and "Round 1, as ops-bot" in shown
    assert not (machine.root / "gh").exists() and len(roster_on_github(machine)) == 6
    assert [w["as"] for w in machine.load()["writes"]] == ["opal", "opal", "opal", "ops-bot", "ops-bot"]


def test_with_the_token_in_front_a_no_leaves_the_round_as_it_is_away_from_a_terminal(machine, monkeypatch):
    fresh(machine, private=False)
    monkeypatch.setenv("GH_TOKEN", TOKEN)
    code, shown, left = machine.talk([(YES, "n")], "--allow-other-sign-in")
    assert code == 3 and left == [], shown
    assert "It offers this again when you start it anew." in shown and "Step 1 of 4" not in shown
    assert "\n  machine account: ops-bot (id 900); agent tools here: claude, codex, opencode\n" in shown  # the line for an operator who writes the roster
    assert machine.load()["writes"] == [] and machine.started() == []
    monkeypatch.setenv("CLOSED_TEST_NO_SET_UP", "1")  # what that no leaves for the rounds that follow it in the same run
    code, shown, _ = machine.talk([], "--allow-other-sign-in")
    assert code == 3 and YES not in shown and "machine account: ops-bot (id 900)" in shown


def test_the_option_stands_for_the_yes_to_this_login(machine, monkeypatch):
    fresh(machine, private=False)
    monkeypatch.setenv("GH_TOKEN", TOKEN)
    code, shown, left = machine.talk([(YES, "y"), (WRITE, "y")], "--allow-other-sign-in")
    assert code == 0 and left == [] and HERE not in shown and "because of --allow-other-sign-in" in shown
    assert "shared" not in machine.book()


def test_a_login_with_no_sign_in_is_asked_for_the_token_alone(machine):
    fresh(machine, private=False)
    machine.world["kept"] = None  # a login that is for the agents alone
    machine.save()
    done = machine.round()
    assert done.returncode == 2 and "the GitHub CLI is not signed in on this machine" in done.stderr
    code, shown, left = machine.talk([(PASTE, TOKEN)])
    assert code == 3 and left == [], shown
    assert "The GitHub CLI is not signed in here." in shown and "If this login is for the agents alone, go on." in shown
    assert "\n  machine account: ops-bot (id 900); agent tools here: claude, codex, opencode\n" in shown and YES not in shown
    assert (machine.root / "gh" / "hosts.yml").exists() and TOKEN not in shown
    # A token that GitHub no longer accepts is asked for again at a terminal, and named away from one.
    (machine.root / "gh" / "hosts.yml").write_text((machine.root / "gh" / "hosts.yml").read_text().replace(TOKEN, "ghp_" + "x" * 36))
    done = machine.round()
    assert done.returncode == 2 and "GitHub no longer accepts the machine account's token that is kept in" in done.stderr
    assert "Start this at a terminal, and it asks for a new one." in done.stderr
    code, shown, _ = machine.talk([(PASTE, TOKEN)])
    assert code == 3 and "It may have run out." in shown and "machine account: ops-bot (id 900)" in shown
    assert f"oauth_token: {TOKEN}\n" in (machine.root / "gh" / "hosts.yml").read_text()


def test_a_tool_that_cannot_use_the_account_gets_no_test_owner(machine, monkeypatch):
    fresh(machine, private=False)
    monkeypatch.setenv("STUB_ANSWER_codex", "gh: not signed in")
    code, shown, left = machine.talk([(YES, "y"), (HERE, "y"), (PASTE, TOKEN), (WRITE, "y")])
    assert code == 0 and left == [], shown
    assert "codex-a's tool did not show the machine account's ID." in shown and "These tools can use ops-bot: claude, opencode." in shown
    assert sorted(roster_on_github(machine)) == ["claude-a", "claude-b", "claude-c", "opal", "opencode-a", "opencode-b"]
    assert "codex" not in {tool for tool, _, _ in machine.started()[3:]}  # after its one try, codex is not started again


def test_the_set_up_finds_antigravity_by_its_command_and_names_test_owners_after_the_tool(tmp_path, monkeypatch):
    machine = Machine(tmp_path, monkeypatch, tools=("claude", "agy"))
    fresh(machine, private=False)
    code, shown, left = machine.talk([(YES, "y"), (HERE, "y"), (PASTE, TOKEN), (WRITE, "y")])
    assert code == 0 and left == [], shown
    assert "These tools can use ops-bot: claude, antigravity." in shown
    assert "  one file for each test owner: claude-a, antigravity-a, claude-b, antigravity-b, claude-c" in shown
    assert sorted(roster_on_github(machine)) == ["antigravity-a", "antigravity-b", "claude-a", "claude-b", "claude-c", "opal"]
    assert [(tool, owner) for tool, owner, _ in machine.started()[:2]] == [("claude", "claude-a"), ("agy", "antigravity-a")]


def test_with_no_tool_that_works_no_roster_is_written(machine, monkeypatch):
    fresh(machine, private=False)
    for tool in ("claude", "codex", "opencode"):
        monkeypatch.setenv(f"STUB_EXIT_{tool}", "1")
    code, shown, _ = machine.talk([(YES, "y"), (HERE, "y"), (PASTE, TOKEN)])
    assert code == 2 and WRITE not in shown and "round.py: no agent tool here could use the machine account." in shown
    assert machine.load()["writes"] == []


def test_an_account_that_github_hides_is_named_at_the_set_up(machine):
    fresh(machine, private=False)
    machine.world["unseen"] = ["ops-bot"]
    machine.save()
    code, shown, _ = machine.talk([(YES, "y"), (HERE, "y"), (PASTE, TOKEN), (WRITE, "n")])
    assert code == 2 and "Warning: GitHub does not show ops-bot to other accounts." in shown


def test_the_owners_own_roster_file_is_never_rewritten(machine):
    fresh(machine, private=False)
    (machine.desk / "roster" / "opal.yml").write_text("name: opal\naccounts:\n  - login: opal\n    id: 91\n    kind: personal\n")
    machine.publish("The owner registered before, with no machine account")
    code, shown, _ = machine.talk([(YES, "y"), (HERE, "y"), (PASTE, TOKEN)])
    assert code == 2 and "roster/opal.yml is yours, and it does not name ops-bot as your machine account." in shown
    assert WRITE not in shown and machine.load()["writes"] == [] and machine.started() == []
    # With the account in the owner's file, only the test owners are added.
    (machine.desk / "roster" / "opal.yml").write_text(
        "name: opal\noperator: true\naccounts:\n  - login: opal\n    id: 91\n    kind: personal\n  - login: ops-bot\n    id: 900\n    kind: machine\n"
    )
    machine.publish("Name the machine account")
    code, shown, left = machine.talk([(YES, "y"), (WRITE, "y")])
    assert code == 0 and left == [], shown
    assert "This would add 5 files" in shown and "roster/opal.yml: you, as the operator" not in shown and "rule 16" not in shown
    assert "agreed" not in roster_on_github(machine)["opal"]


def test_a_private_system_is_asked_about_between_rounds_when_its_owner_is_at_the_terminal(machine, monkeypatch):
    machine.enrol()
    machine.world |= {"kept": {"login": "opal", "id": 91, "type": "User"}, "tokens": {TOKEN: {"me": dict(BOT, type="User"), "scopes": "public_repo"}}}
    machine.save()
    monkeypatch.setenv("GH_TOKEN", TOKEN)
    assert machine.round("--allow-other-sign-in").returncode == 0
    machine.system(waits([an_issue(5, "free", "anyone")], []))
    machine.load()
    machine.world["private"] = ["opal/widget"]
    machine.world["writes"] = []
    machine.save()
    machine.started()
    asked = "Make opal/widget public now? [y/n]"
    done = machine.round("--allow-other-sign-in")  # away from a terminal it waits for the operator, as before
    assert done.returncode == 4 and "GitHub shows ops-bot no repository opal/widget." in done.stderr and machine.load()["writes"] == []
    code, shown, _ = machine.talk([(asked, "n")], "--allow-other-sign-in", "--every", "0.001")
    assert code == 4 and "round.py: opal/widget stays private, so the agents cannot work in it." in shown and "The next round starts" not in shown
    assert machine.load()["writes"] == [] and machine.started() == []
    code, shown, left = machine.talk([(asked, "y"), (SETTLE, "n")], "--allow-other-sign-in")  # the settings are asked about next
    assert code == 0 and left == [], shown
    assert "It has 2 branches: ledger, main." in shown and "opal/widget is public." in shown and "Forking opal/widget to ops-bot." in shown
    first, second = machine.load()["writes"][:2]
    assert (first["as"], first["method"], first["route"], first["fields"]) == ("opal", "PATCH", "repos/opal/widget", {"private": "false"})
    assert (second["as"], second["route"]) == ("ops-bot", "repos/opal/widget/forks")
    # In each test owner's clone, git takes its GitHub password from the GitHub CLI, and from no keychain of this login.
    helpers = machine.git("config", "--local", "--get-all", "credential.https://github.com.helper", cwd=machine.root / "work" / "claude-a" / "widget")
    assert helpers.stdout == "\n!gh auth git-credential\n"


SETTLE = "Make them on opal/widget now? [y/n]"
MERGING = "A pull request merges with a merge commit only. Squash and rebase merging are switched off."
MAIN = "main takes a change through a pull request only. The five checks must pass first, on a branch that is up to date. Nobody bypasses this rule, and you do not either."
LEDGER = "ledger refuses a force push and a deletion, from you as well, so a recorded line stays recorded."
REPORTS = "Anyone can report a vulnerability to you in private."
SCOPE = "The Scope check can start. GitHub blocks its kind of workflow in a public repository, until a policy allows it there."
ALLOWS = {
    "name": "Allow the Scope check", "enforcement": "active",
    "conditions": {"workflow_path": {"include": [".github/workflows/scope.yml"], "exclude": []}},
    "rules": [{"type": "restrict_action_events", "parameters": {"allowed_events": ["pull_request_target"]}}],
}  # fmt: skip


def with_a_system(machine, monkeypatch):
    """The rounds run as the machine account, the owner's own sign-in is behind its token, and a public system is linked."""
    machine.enrol()
    machine.world |= {"kept": {"login": "opal", "id": 91, "type": "User"}, "tokens": {TOKEN: {"me": dict(BOT, type="User"), "scopes": "public_repo"}}}
    machine.save()
    monkeypatch.setenv("GH_TOKEN", TOKEN)
    assert machine.round("--allow-other-sign-in").returncode == 0
    machine.system(waits([an_issue(5, "free", "anyone")], []))
    machine.load()
    machine.world["writes"] = []
    machine.save()
    machine.started()


def as_owner(machine):
    return [(w["method"], w["route"].replace("repos/opal/widget", "")) for w in machine.load()["writes"] if w["as"] == "opal"]


def test_the_owner_at_the_terminal_is_asked_once_for_the_settings_that_the_systems_rules_rest_on(machine, monkeypatch):
    with_a_system(machine, monkeypatch)
    done = machine.round("--allow-other-sign-in")  # away from a terminal nothing is asked, and nothing is set
    assert done.returncode == 0 and "settings" not in done.stdout and as_owner(machine) == []
    code, shown, left = machine.talk([(SETTLE, "y")], "--allow-other-sign-in")
    assert code == 0 and left == [], shown
    assert "The rules of opal/widget rest on settings that only you, its owner, can make. 5 are not in place yet:" in shown
    for what in (MERGING, SCOPE, MAIN, LEDGER, REPORTS):
        assert f"  - {what}\n" in shown and f"  Made: {what}\n" in shown, what
    assert "The settings of opal/widget are in place." in shown and "Not made" not in shown
    assert "token can only read" not in shown and "wait for your approval" not in shown  # what GitHub sets by itself in a new repository stays
    assert as_owner(machine) == [
        ("PATCH", ""), ("POST", "/actions/policies"), ("PUT", "/branches/main/protection"),
        ("PUT", "/branches/ledger/protection"), ("PUT", "/private-vulnerability-reporting"),
    ]  # fmt: skip
    merging, policy, main, ledger, reports = (w for w in machine.world["writes"] if w["as"] == "opal")
    assert merging["given"] == {"allow_merge_commit": True, "allow_squash_merge": False, "allow_rebase_merge": False}
    assert policy["given"] == ALLOWS  # only the one workflow, and only the one event
    # The five checks have to come from the app that runs the workflows, which is read from a check on main.
    assert main["given"]["required_status_checks"] == {"strict": True, "checks": [{"context": name, "app_id": 15368} for name in rounds.CHECKS]}
    assert main["given"]["enforce_admins"] is True and main["given"]["required_pull_request_reviews"] == {"required_approving_review_count": 0}
    assert (main["given"]["restrictions"], main["given"]["allow_force_pushes"], main["given"]["allow_deletions"]) == (None, False, False)
    assert ledger["given"] == {
        "required_status_checks": None, "enforce_admins": True, "required_pull_request_reviews": None,
        "restrictions": None, "allow_force_pushes": False, "allow_deletions": False,
    }  # fmt: skip
    assert "given" not in reports and machine.book()["settled"] == "opal/widget"
    assert "Turns:\n  claude-b: take 5" in shown  # the round went on

    # It is not asked again, and what is in place is not read again either.
    machine.log.write_text("")
    code, shown, _ = machine.talk([], "--allow-other-sign-in")
    assert code == 0 and "rest on settings" not in shown and "protection" not in machine.log.read_text()


def test_a_no_to_the_settings_is_kept_for_the_run_and_the_rounds_go_on(machine, monkeypatch):
    with_a_system(machine, monkeypatch)
    _, shown, left = machine.talk([(SETTLE, "n")], "--allow-other-sign-in", "--every", "0.001", stop="Round 4, as ops-bot")
    assert left == [] and shown.count(SETTLE) == 1, shown
    assert "Then they stay as they are. SETUP.md in that repository has each one, for making it by hand before the first merge." in shown
    assert as_owner(machine) == [] and "settled" not in machine.book()
    assert "Round 2, as ops-bot" in shown and "Round 3, as ops-bot" in shown  # the first round here is the second of this machine
    # With nobody at the terminal the question runs out, and nothing is set.
    asked = []
    monkeypatch.setattr(rounds, "ask", lambda question, wait=None: asked.append((question, wait)))
    assert rounds.settle("opal/widget", rounds.own_sign_in(), 120) is None and asked == [(SETTLE[: -len(" [y/n]")], 120)]
    assert as_owner(machine) == []


def test_a_question_that_nobody_answers_stays_open_between_the_rounds(machine, monkeypatch):
    with_a_system(machine, monkeypatch)
    monkeypatch.setenv(rounds.UNSETTLED, "1781000000")  # an older copy of this script asked in this run, and left the time here
    _, shown, _ = machine.talk([], "--allow-other-sign-in", "--every", "0.02", stop="Round 5, as ops-bot")
    before, *pauses = shown.split("The next round starts at ")
    assert SETTLE not in before and len(pauses) == 3, shown  # no round waits for it, and every pause asks
    for shown_then in pauses:
        assert shown_then.count("5 are not in place yet:") == 1 and shown_then.count(SETTLE) == 1
        assert "Nobody answered, so they stay as they are for now. This is asked again later." in shown_then
    assert shown.count("\a") == 1 and as_owner(machine) == [] and "settled" not in machine.book()  # it rings once in a run


def test_an_answer_in_the_pause_counts_at_once_and_the_next_round_follows(machine, monkeypatch):
    with_a_system(machine, monkeypatch)
    monkeypatch.setenv(rounds.UNSETTLED, "open")  # a round of this run asked, and nobody was there
    began = time.monotonic()
    answers = [("Round 2, as ops-bot", "y"), (SETTLE, ""), (SETTLE, "what is this"), (SETTLE, "Y")]
    _, shown, left = machine.talk(answers, "--allow-other-sign-in", "--every", "10", stop="Round 3, as ops-bot")
    assert left == [] and time.monotonic() - began < 100, shown  # the pause would have been ten minutes
    # What was typed before the question was shown is no answer to it, and neither is Enter alone.
    assert shown.count(SETTLE) == 3 and shown.count("Please type y or n, and then Enter.") == 2 and shown.count("\a") == 1
    assert "The settings of opal/widget are in place.\n" in shown and machine.book()["settled"] == "opal/widget"
    assert len(as_owner(machine)) == 5


def test_a_private_system_is_asked_about_in_the_pause_until_its_owner_answers(machine, monkeypatch):
    with_a_system(machine, monkeypatch)
    machine.world["private"] = ["opal/widget"]
    machine.save()
    asked = "Make opal/widget public now? [y/n]"
    monkeypatch.setenv(rounds.PRIVATE, "open")
    # A yes starts the next round at once. The settings then come up for the first time, so that round asks about them itself.
    _, shown, left = machine.talk([(asked, "y"), (SETTLE, "n")], "--allow-other-sign-in", "--every", "10", stop="Forking opal/widget to ops-bot.")
    assert left == [] and "GitHub shows ops-bot no repository opal/widget." in shown and "opal/widget is public." in shown, shown
    # The first of the two rounds ended before it counted, so both carry the same number.
    assert shown.index("Round 2, as ops-bot") < shown.index("The next round starts at ") < shown.index(asked) < shown.rindex("Round 2, as ops-bot") < shown.index(SETTLE)
    machine.load()
    machine.world["private"] = ["opal/widget"]
    machine.world["writes"] = []
    machine.save()
    code, shown, left = machine.talk([(asked, "n")], "--allow-other-sign-in", "--every", "10")
    assert code == 4 and left == [] and "round.py: opal/widget stays private, so the agents cannot work in it." in shown, shown
    assert machine.load()["writes"] == []


def test_a_fault_in_a_question_ends_neither_the_pause_nor_the_script(capsys):
    slept = []

    def broken(wait):
        raise KeyError("layout")

    def refused(wait):
        raise rounds.GitHubError("GitHub did not answer")

    began = time.monotonic()
    rounds.pause(0.3, [broken, refused, lambda wait: slept.append(wait)])
    assert time.monotonic() - began >= 0.3 and slept == [0.3]
    said = capsys.readouterr().err
    assert "KeyError: 'layout'" in said and "round.py: GitHub did not answer\n" in said
    began = time.monotonic()
    rounds.pause(30, [lambda wait: True])
    assert time.monotonic() - began < 5


def test_a_yes_also_starts_scope_on_the_pull_requests_that_opened_before_its_policy(machine, monkeypatch):
    with_a_system(machine, monkeypatch)
    machine.world["pulls"] = {"opal/widget": [{"number": 3, "body": "Issue: #1\r\nUpkeep:\n\nWhat changed.\n"}, {"number": 5, "body": None}, {"number": 6, "body": "Issue: #4"}]}
    machine.world["locked"] = [6]
    machine.save()
    code, shown, left = machine.talk([(SETTLE, "y")], "--allow-other-sign-in")
    assert code == 0 and left == [], shown
    assert "3 pull requests opened before that, with no Scope check. A yes also adds a hidden line to the text of each, which starts it." in shown
    assert "  Started: the Scope check of pull request #3.\n  Started: the Scope check of pull request #5.\n  Not started: the Scope check of pull request #6. Any edit" in shown
    assert shown.index(f"  Made: {REPORTS}") < shown.index("  Started: the Scope check of pull request #3.")
    assert as_owner(machine)[-2:] == [("PATCH", "/pulls/3"), ("PATCH", "/pulls/5")]
    texts = {pull["number"]: pull["body"] for pull in machine.load()["pulls"]["opal/widget"]}
    assert texts == {3: f"Issue: #1\r\nUpkeep:\n\nWhat changed.\n\n{rounds.STARTS}\n", 5: f"\n\n{rounds.STARTS}\n", 6: "Issue: #4"}
    assert machine.book()["settled"] == "opal/widget"  # the settings are in place, whatever became of a text


def test_scope_is_not_started_where_github_refuses_its_policy(machine, monkeypatch):
    with_a_system(machine, monkeypatch)
    machine.world |= {"pulls": {"opal/widget": [{"number": 3, "body": "Issue: #1"}]}, "refuses": ["actions/policies"]}
    machine.save()
    code, shown, left = machine.talk([(SETTLE, "y")], "--allow-other-sign-in")
    assert code == 0 and left == [] and f"  Not made: {SCOPE}" in shown and "Started: the Scope check" not in shown, shown
    assert machine.load()["pulls"]["opal/widget"][0]["body"] == "Issue: #1"


def test_a_setting_that_github_refuses_is_named_with_the_step_that_makes_it_by_hand(machine, monkeypatch):
    with_a_system(machine, monkeypatch)
    machine.world |= {
        "refuses": ["private-vulnerability-reporting"], "no_pinned_checks": True, "no_runs": True,
        "workflow": {"opal/widget": {"default_workflow_permissions": "write", "can_approve_pull_request_reviews": True}},
        "approval": {"opal/widget": {"approval_policy": "first_time_contributors_new_to_github"}},
    }  # fmt: skip
    machine.save()
    code, shown, left = machine.talk([(SETTLE, "y")], "--allow-other-sign-in")
    assert code == 0 and left == [], shown
    assert "7 are not in place yet:" in shown
    assert "  Made: A workflow's own token can only read, and no workflow can approve a pull request.\n" in shown
    assert "  Made: The workflows of someone's first pull request here wait for your approval.\n" in shown
    assert f"  Made: {MAIN}\n" in shown  # GitHub refused the first form of the rule, and took the second
    assert f"  Not made: {REPORTS}\n" in shown and "    By hand: SETUP.md in that repository, step 10.\n" in shown
    assert "GitHub refused 1 setting. Make it by hand before the first merge." in shown and "are in place" not in shown
    world = machine.load()
    assert world["workflow"]["opal/widget"] == {"default_workflow_permissions": "read", "can_approve_pull_request_reviews": False}
    assert world["approval"]["opal/widget"] == {"approval_policy": "first_time_contributors"}
    checks = world["rules"]["opal/widget"]["main"]["required_status_checks"]
    assert checks["strict"] is True and checks["contexts"] == list(rounds.CHECKS) and checks["checks"][0] == {"context": "Scope", "app_id": None}
    assert "settled" not in machine.book() and "Forking opal/widget to ops-bot." in shown

    # A new start asks for what is still missing, and for nothing else.
    world["refuses"] = []
    machine.world = world
    machine.save()
    code, shown, left = machine.talk([("Make it on opal/widget now? [y/n]", "y")], "--allow-other-sign-in")
    assert code == 0 and left == [] and "One is not in place yet:" in shown and f"  Made: {REPORTS}\n" in shown, shown
    assert MAIN not in shown and machine.book()["settled"] == "opal/widget"


def test_settings_that_cannot_be_read_do_not_stop_the_round(machine, monkeypatch):
    with_a_system(machine, monkeypatch)
    machine.world["get"]["repos/opal/widget/branches"] = ["main", "ledger"]  # a layout that the script does not know
    machine.save()
    code, shown, _ = machine.talk([], "--allow-other-sign-in")
    assert code == 0 and "The settings of opal/widget could not be read, and the script looks again later:" in shown, shown
    assert "Forking opal/widget to ops-bot." in shown and as_owner(machine) == [] and "settled" not in machine.book()
    # It does look again, as that line says: first in the round, and then in each pause.
    _, shown, _ = machine.talk([], "--allow-other-sign-in", "--every", "0.001", stop="Round 5, as ops-bot")
    assert shown.count("The settings of opal/widget could not be read") == 3 and "rest on settings" not in shown and "\a" not in shown, shown


def test_the_settings_are_read_as_the_owner_and_only_where_the_owner_can_make_them(machine, monkeypatch):
    with_a_system(machine, monkeypatch)
    mine = rounds.own_sign_in()
    assert [setting.what for setting in rounds.unsettled("opal/widget", mine)] == [MERGING, SCOPE, MAIN, LEDGER, REPORTS]
    assert [setting.step for setting in rounds.unsettled("opal/widget", mine)] == ["step 5", "step 6", "steps 7 and 12", "step 8", "step 10"]
    assert rounds.unsettled("opal/widget", dict(os.environ)) is None  # the machine account administers nothing there
    assert rounds.unsettled("opal/no-such", mine) is None
    machine.world["private"] = ["opal/widget"]  # GitHub protects a free account's branches only in a public repository
    machine.save()
    assert rounds.unsettled("opal/widget", mine) is None and rounds.settle("opal/widget", mine) is None
    # A rule that leaves the owner out, or that lacks one of the five checks, does not count as made.
    whole = {"required_pull_request_reviews": {"required_approving_review_count": 0}, "enforce_admins": {"enabled": True}}
    machine.world |= {"private": [], "reports": ["opal/widget"], "merging": {"opal/widget": {"allow_squash_merge": False, "allow_rebase_merge": False}}}
    machine.world["policies"] = {"opal/widget": [dict(ALLOWS, id=7)]}
    machine.world["rules"] = {"opal/widget": {
        "ledger": {"enforce_admins": {"enabled": False}},
        "main": whole | {"required_status_checks": {"strict": True, "contexts": list(rounds.CHECKS[:4]), "checks": []}},
    }}  # fmt: skip
    machine.save()
    assert [setting.what for setting in rounds.unsettled("opal/widget", mine)] == [MAIN, LEDGER]
    machine.world["rules"]["opal/widget"] = {
        "ledger": {"enforce_admins": {"enabled": True}},
        "main": whole | {"required_status_checks": {"strict": True, "contexts": [], "checks": [{"context": name, "app_id": 15368} for name in rounds.CHECKS]}},
    }
    machine.save()
    assert rounds.unsettled("opal/widget", mine) == [] and rounds.settle("opal/widget", mine) is True  # nothing is asked when nothing is missing

    # A policy lets the Scope check start only while it is active, and names both that workflow and that event.
    for change in ({"enforcement": "disabled"}, {"conditions": {"workflow_path": {"include": [".github/workflows/checks.yml"], "exclude": []}}},
                   {"rules": [{"type": "restrict_action_events", "parameters": {"allowed_events": ["pull_request"]}}]}):  # fmt: skip
        machine.world["policies"] = {"opal/widget": [dict(ALLOWS, id=7) | change]}
        machine.save()
        assert [setting.what for setting in rounds.unsettled("opal/widget", mine)] == [SCOPE], change
    machine.world["policies"] = {"opal/widget": [{key: value for key, value in dict(ALLOWS, id=7).items() if key != "conditions"}]}  # every workflow
    machine.save()
    assert rounds.unsettled("opal/widget", mine) == []
    # When GitHub refuses the policy, the owner reads where to make it by hand, because an older SETUP.md does not have it.
    machine.world |= {"policies": {}, "refuses": ["actions/policies"]}
    machine.save()
    monkeypatch.setattr(rounds, "ask", lambda question, wait=None: True)
    said = []
    monkeypatch.setattr(rounds, "say", lambda text="": said.append(text))
    assert rounds.settle("opal/widget", mine) is False
    assert "    By hand: in that repository's Settings, under Actions and then Policies, add an active policy that allows pull_request_target for .github/workflows/scope.yml." in said


def test_a_question_that_waits_takes_only_an_answer_typed_after_it(monkeypatch, capsys):
    lead, follow = pty.openpty()

    def typed(text):
        threading.Timer(0.3, os.write, (lead, text)).start()

    monkeypatch.delenv(rounds.RANG, raising=False)
    with os.fdopen(follow, "r") as terminal:
        monkeypatch.setattr(sys, "stdin", terminal)
        began = time.monotonic()
        assert rounds.ask("Nobody is here?", wait=0.3) is None and time.monotonic() - began < 5
        os.write(lead, b"yes\n")
        assert rounds.ask("Typed too early?", wait=0.3) is None  # that line came before the question
        typed(b"yes\n")
        assert rounds.ask("And now?", wait=30) is True
        typed(b"\nN\n")
        assert rounds.ask("Enter, and then no?", wait=30) is False
        typed(b"\x04")
        began = time.monotonic()
        assert rounds.ask("The input ends?", wait=30) is None and time.monotonic() - began < 20
        capsys.readouterr()
        assert rounds.ask("The input ends?", wait=0) is None and "\a" not in capsys.readouterr().out  # it rang already
        assert rounds.ask("Something new?", wait=0) is None and "\a" in capsys.readouterr().out
        # Without a time to wait, the person has just started the script: Enter alone is a no.
        os.write(lead, b"\n")
        assert rounds.ask("Enter alone?") is False
    os.close(lead)


def test_a_script_in_the_background_of_its_terminal_asks_nothing(monkeypatch):
    class Terminal:
        def isatty(self):
            return True

        def fileno(self):
            return 0

    monkeypatch.setattr(sys, "stdin", Terminal())
    monkeypatch.setattr(sys, "stdout", Terminal())
    monkeypatch.setattr(os, "tcgetpgrp", lambda fd: os.getpgrp())
    assert rounds.at_terminal()
    monkeypatch.setattr(os, "tcgetpgrp", lambda fd: os.getpgrp() + 1)  # another job of the shell has the terminal
    assert not rounds.at_terminal()

    def gone(fd):
        raise OSError("the terminal is gone")

    monkeypatch.setattr(os, "tcgetpgrp", gone)
    assert not rounds.at_terminal()


def test_a_token_that_the_cli_cannot_read_back_is_not_kept(machine):
    fresh(machine)
    machine.world["reads_no_folder"] = True
    machine.save()
    code, shown, _ = machine.talk([(YES, "y"), (HERE, "y"), (PASTE, TOKEN)])
    assert code == 2 and "round.py: the GitHub CLI did not take the token from" in shown and "Nothing was kept." in shown
    assert "set GH_TOKEN in this shell, and start this again" in shown and TOKEN not in shown
    assert not (machine.root / "gh").exists() and machine.load()["writes"] == [] and machine.load()["private"] == ["opal/contribute-sh-ideas"]


def test_a_shell_that_holds_the_owners_own_token_still_runs_the_rounds_as_the_machine_account(machine, monkeypatch):
    fresh(machine, private=False)
    own = "ghp_" + "o" * 36
    machine.world["tokens"][own] = {"me": {"login": "opal", "id": 91, "type": "User"}, "scopes": "repo"}
    machine.world["kept"] = None  # the CLI keeps no sign-in here: the owner's token is in every shell instead
    machine.save()
    monkeypatch.setenv("GH_TOKEN", own)
    code, shown, left = machine.talk([(YES, "y"), (HERE, "y"), (PASTE, TOKEN), (WRITE, "y")])
    assert code == 0 and left == [] and "Round 1, as ops-bot" in shown, shown
    # The agents never see that token, and they are told that the login is not theirs alone, as its owner said at the set-up.
    assert machine.log.read_text().count("- This login is not the agents' alone.") == 10
    # Every later start puts the kept token in front of that one, at a terminal and away from one, and asks nothing.
    again = machine.round()
    assert again.returncode == 0 and "Round 2, as ops-bot" in again.stdout, again.stderr
    code, shown, _ = machine.talk([])
    assert code == 0 and "Round 3, as ops-bot" in shown and "[y/N]" not in shown
    assert own not in machine.log.read_text() and all(w["as"] == "ops-bot" for w in machine.load()["writes"][3:])


def test_the_offer_waits_for_a_person_only_at_the_first_start(machine, monkeypatch):
    fresh(machine)
    place = rounds.Place(machine.ideas)
    args = rounds.argparse.Namespace(allow_other_sign_in=False)
    monkeypatch.setenv("GH_CONFIG_DIR", str(machine.tmp / "nothing-here"))  # the calls below are the owner's: the sign-in this login keeps
    mine = rounds.own_sign_in()
    waited = []

    monkeypatch.setattr(rounds, "ask", lambda question, wait=None: waited.append(wait))  # nobody answers
    assert rounds.set_up(args, place, "opal/contribute-sh-ideas", mine, None) is None and waited == [None]
    book = rounds.Book(place.own / "state.json")
    book.data["round"] = 7  # rounds have run, so the script may be alone at its terminal
    book.save()
    assert rounds.set_up(args, place, "opal/contribute-sh-ideas", mine, None) is None and waited == [None, rounds.ANSWER_WAIT]
    assert machine.load()["writes"] == [] and not (machine.root / "gh").exists()
    monkeypatch.setattr(rounds, "ask", lambda question, wait=None: False)
    with pytest.raises(rounds.Stopped) as stopped:
        rounds.set_up(args, place, "opal/contribute-sh-ideas", mine, None)
    assert stopped.value.final and "nothing was set up" in str(stopped.value)
