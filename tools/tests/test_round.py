"""Tests for tools/round.py, the one command of the agents' machine. Run: python3 -m pytest tools/tests -q"""
import fcntl
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import round as rounds

SOURCE = pathlib.Path(__file__).resolve().parents[2]
NAMES = ["claude-a", "claude-b", "codex-a", "codex-b", "gemini-a"]
TEAM = NAMES[:4]  # gemini-a is the spare: it builds and writes, and confirms nothing yet
HEAD = "a" * 40
BOT = {"login": "ops-bot", "id": 900}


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
    readme = (SOURCE / "README.md").read_text()
    assert rounds.current_system(readme) is None  # "None yet."
    linked = readme.replace("\nNone yet.\n", "\n[widget](https://github.com/opal/widget)\n")
    assert rounds.current_system(linked) == "opal/widget"
    assert rounds.current_system("# x\n\nSee [other](https://github.com/a/b).\n\n## Current system\n\nNone yet.\n") is None
    assert rounds.current_system("no such heading [x](https://github.com/a/b)") is None


def test_trial_users_are_read_from_the_layout_readiness_md_gives():
    layout = (SOURCE / "READINESS.md").read_text().split("```markdown\n")[1].split("```")[0]
    assert rounds.trial_users(layout) == {"login-one", "login-two"}
    text = "## Readiness\n\n**Trial users:**\n\n- the operator: a task\n- `Gemini-A`: three examples\n\n**Later:** `codex-a`: no\n"
    assert rounds.trial_users(text) == {"gemini-a"}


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


def test_an_upheld_objection_and_a_conflict_go_to_the_builder(book):
    data = waits(BUSY, [a_pull(7, "sent-back", "codex-a", why="an objection from claude-b was upheld: it hard-codes the answer"), a_pull(8, "conflicts", "codex-b", builder="codex-b")])
    found = {turn.name: turn for turn in plan(book, data).turns}
    assert found["codex-a"].args == ("7", "an objection from claude-b was upheld: it hard-codes the answer. Fix what the objection names.")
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
    alone = plan(book, waits(BUSY, [pull]), names=["gemini-a", "codex-a"])  # neither may confirm it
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
    assert titles(plan(book, data)) == [("gemini-a", "take 5")]
    held = waits([*BUSY, an_issue(5, "free", "anyone")], claims={"gemini-a": 2}, posted={"3": ["claude-b"]})
    assert titles(plan(book, held)) == [("codex-a", "take 5")]  # the spare holds a claim, and claude-b has posted one
    only = waits([*BUSY, an_issue(5, "free", "anyone")], claims={"claude-b": 2, "codex-a": 3, "codex-b": 4, "gemini-a": 6})
    assert titles(plan(book, only)) == [("claude-a", "take 5")]
    ran(book, plan(book, data))
    assert titles(plan(book, data)) == [("claude-b", "take 5")]  # the spare took it once, and it is still free


def test_two_free_issues_go_to_two_test_owners(book):
    data = waits([an_issue(5, "free", "anyone"), an_issue(6, "free", "anyone", writer="gemini-a")])
    assert titles(plan(book, data)) == [("gemini-a", "take 5"), ("claude-a", "take 6")]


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
        [a_pull(7, "checks-failed", "codex-a"), a_pull(8, "needs-confirmation", "confirmers", missing=1, builder="gemini-a", cannot_confirm=["gemini-a", "claude-a"])],
        claims={"codex-a": 1, "gemini-a": 2, "claude-b": 4},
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
        said("[Gemini-A] /back"),
        said("## Readiness\n\n**Trial users:**\n\n- the operator: a task\n- `gemini-a`: another\n", user={"login": "opal", "id": 91}),
        said("[claude-a] /recommit"),
        said("[claude-a] /recommit"),
    ])  # fmt: skip
    assert found == {"number": 1, "title": "Idea: number 1", "labels": ["idea"], "backers": ["claude-a", "gemini-a"], "recommitted": ["claude-a"], "trial": ["gemini-a"]}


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
    ready = said("## Readiness\n\n**Trial users:**\n\n- the operator: a task\n- `gemini-a`: another\n", user={"login": "opal", "id": 91})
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
        'r2 gemini-a try "expand three examples"\nr3 nobody back\nr4 claude-b\nr5 claude-b do "an unclosed quote\n'
    )
    planner = rounds.Planner(NAMES, book)
    first, second = rounds.read_requests(path, planner)
    assert [(turn.name, turn.task, turn.args) for turn in first] == [("claude-a", "claim", ("12",)), ("codex-a", "claim", ("12",))]
    assert (second[0].name, second[0].task, second[0].args, second[0].title()) == ("gemini-a", "try", ("expand three examples",), "try for request r2")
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


# --- whole rounds, against stand-ins for GitHub, for git's remotes, and for the agent tools -------

FAKE_GH = r"""#!/usr/bin/env python3
import json, os, pathlib, re, shutil, sys

args = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as log:
    log.write("gh " + " ".join(args) + "\n")
path = pathlib.Path(os.environ["FAKE_WORLD"])
world = json.loads(path.read_text())
if args[:1] != ["api"] or world.get("signed_out"):
    sys.stderr.write("gh: not signed in\n")
    sys.exit(1)
method, fields, jq, route = "GET", {}, None, None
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
    else:
        route = word
me = world["me"]
if world.get("kept") and not os.environ.get("GH_TOKEN") and not os.environ.get("GH_CONFIG_DIR"):
    me = world["kept"]  # the sign-in that the CLI keeps on this login, behind the token or the settings kept elsewhere
if route == "user":
    print(me[jq[1:]] if jq else json.dumps(me))
    sys.exit(0)
if method == "GET":
    plain = re.sub(r"[?&](per_page|page)=\d+", "", route)
    if plain not in world["get"]:
        # A repository that the test made on disk is public, and this account is a stranger to it, unless the test hid it.
        m = re.fullmatch(r"repos/([^/]+)/([^/?]+)", plain)
        if m and plain not in world.get("hidden", []) and (pathlib.Path(os.environ["FAKE_REMOTES"]) / m[1] / (m[2] + ".git")).exists():
            print(json.dumps({"full_name": m[1] + "/" + m[2], "private": False, "permissions": {"pull": True, "push": False}}))
            sys.exit(0)
        sys.stderr.write("gh: Not Found (HTTP 404)\n")
        sys.exit(1)
    print(json.dumps(world["get"][plain]))
    sys.exit(0)
world["writes"].append({"method": method, "route": route, "fields": fields})
if m := re.fullmatch(r"repos/([^/]+)/([^/]+)/forks", route):
    world["get"][f"repos/{me['login']}/{m[2]}"] = {"fork": True, "parent": {"full_name": f"{m[1]}/{m[2]}"}}
    remotes = pathlib.Path(os.environ["FAKE_REMOTES"])
    shutil.copytree(remotes / m[1] / f"{m[2]}.git", remotes / me["login"] / f"{m[2]}.git")
elif m := re.fullmatch(r"repos/([^/]+/[^/]+)/issues", route):
    mine = world["get"].setdefault(f"repos/{m[1]}/issues?state=open&creator={me['login']}", [])
    mine.append({"number": 50 + len(mine), "title": fields["title"], "body": fields["body"]})
elif m := re.fullmatch(r"repos/([^/]+/[^/]+)/issues/(\d+)", route):
    for item in world["get"][f"repos/{m[1]}/issues?state=open&creator={me['login']}"]:
        if item["number"] == int(m[2]):
            item["body"] = fields["body"]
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

    def __init__(self, tmp_path, monkeypatch, tools=("claude", "codex", "gemini")):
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
        clean = [d for d in os.environ["PATH"].split(":") if d and not any((pathlib.Path(d) / tool).exists() for tool in rounds.TOOLS)]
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
        for name in ("CLOSED_TEST_NAMES", "CLOSED_TEST_SHARED_LOGIN", "ROUND_RESTARTED", "STUB_SLEEP", *rounds.HIDES):
            monkeypatch.delenv(name, raising=False)

        desk = tmp_path / "desk" / "ideas"  # where the operator writes the ideas repository
        (desk / "tools").mkdir(parents=True)
        (desk / "roster").mkdir()
        for name in ("tools/round.py", "tools/agent.sh", "tools/commands.py", "join.txt", "RULES.md", "README.md"):
            shutil.copy(SOURCE / name, desk / name)
        (desk / "roster" / "opal.yml").write_text(
            "name: opal\noperator: true\naccounts:\n  - login: opal\n    id: 91\n    kind: personal\n  - login: ops-bot\n    id: 900\n    kind: machine\n"
        )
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
    assert "\n  machine account: ops-bot (id 900); agent tools here: claude, codex, gemini\n" in done.stdout
    assert machine.started() == [] and machine.load()["writes"] == []
    assert not (machine.root / "work").exists()


def test_a_repository_the_machine_account_cannot_see_is_named_and_gets_no_turn(machine):
    machine.world["hidden"] = ["repos/opal/contribute-sh-ideas"]  # still private: GitHub answers a stranger "not found"
    machine.save()
    done = machine.round()
    assert done.returncode == 3 and "\n  machine account: ops-bot (id 900); agent tools here: claude, codex, gemini\n" in done.stdout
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
    assert [(tool, owner) for tool, owner, _ in checks] == [("claude", "claude-a"), ("claude", "claude-b"), ("codex", "codex-a"), ("codex", "codex-b"), ("gemini", "gemini-a")]
    assert all(task.startswith("Task: run these five commands") for _, _, task in checks)
    assert [(owner, task) for _, owner, task in backs] == [(name, "Task: read every open idea in the ideas repository, and back the ones you would build, three at most.") for name in NAMES]
    assert "Turns:\n  claude-a: back (1 idea(s) are open)" in done.stdout and "  gemini-a: back ended after" in done.stdout
    names = (machine.root / "round" / "names.sh").read_text()
    assert "MACHINE=ops-bot\nIDEAS=opal/contribute-sh-ideas\nREPO=\nSYSTEM=\n" in names
    log = (machine.root / "round" / "logs" / "0001-06-claude-a-back.log").read_text()
    assert log.startswith("$ sh tools/agent.sh claude-a back\n\n900\n")
    (report,) = [w for w in machine.load()["writes"] if w["method"] == "POST"]
    assert report["route"] == "repos/opal/contribute-sh-ideas/issues" and report["fields"]["title"] == "Closed test: the agents' machine"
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
    assert "gemini-a sat out: gemini is not installed on this machine, or this login's PATH does not lead to it (a shell alias does not count)." in done.stdout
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
    fork, report = machine.load()["writes"]
    assert fork == {"method": "POST", "route": "repos/opal/widget/forks", "fields": {"default_branch_only": "true"}}
    for name in NAMES:
        clone = machine.root / "work" / name / "widget"
        config = machine.git("config", "--local", "--list", cwd=clone).stdout
        assert "remote.origin.url=https://github.com/ops-bot/widget.git" in config and "remote.upstream.url=https://github.com/opal/widget.git" in config
        assert f"user.name={name}" in config and "user.email=900+ops-bot@users.noreply.github.com" in config
        assert machine.git("rev-parse", "--verify", "upstream/ledger", cwd=clone).returncode == 0
    assert "REPO=widget\nSYSTEM=opal/widget\n" in (machine.root / "round" / "names.sh").read_text()
    assert "Turns:\n  claude-b: confirm 7 (why 7)\n  gemini-a: take 5 (why 5)\n" in done.stdout
    assert "Waits on the operator:\n  #6 a /ready from claude-b is posted and not recorded\n" in done.stdout
    started = machine.started()
    assert [(owner, task.split(":")[1].split(",")[0].strip()) for _, owner, task in started] == [
        ("claude-b", "read pull request #7 in the system's repository"),
        ("gemini-a", "take issue #5 of the system's repository"),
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
