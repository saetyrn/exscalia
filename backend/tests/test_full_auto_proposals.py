"""Full auto applies review-tray proposals the moment they are staged: each
lands as an undoable action, marked as applied without review. Nothing
reports them (the corner box stopped on Nov 29); the tray counts only what
waits."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from app.api import overseer as overseer_api
from app.overseer.tools import TurnTaint, execute_tool


@pytest.fixture
def auto_state(acting_state):
    state = acting_state
    state.pending.actions = state.actions
    state.omnia_full_auto = True
    content = state.store.create("Plan.md", "first draft\n")
    asyncio.run(state.indexer.index_note("Plan.md", content))
    asyncio.run(state.vault.commit_paths("Add fixture", ["Plan.md"]))
    return state


def run(state, name, inp, taint=None):
    return json.loads(
        asyncio.run(execute_tool(state, "thread-a", name, inp, taint=taint))
    )


def tainted() -> TurnTaint:
    taint = TurnTaint()
    taint.add("note text")
    return taint


def counts(state) -> dict:
    """What waits in the note tray, and what full auto applied that is not
    undone; the music fill-in pass's own count is tested in test_music_fill.py."""
    request = SimpleNamespace(app=SimpleNamespace(state=state))
    out = asyncio.run(overseer_api.pending_count(request))
    assert out == {  # no `applied` report
        "count": out["count"], "music": 0, "full_auto": state.omnia_full_auto,
    }
    applied = [a for a in state.actions.list(limit=500) if a.get("auto_applied") and not a.get("undone_at")]
    return {"count": out["count"], "applied": len(applied)}


def test_full_auto_applies_a_proposed_edit_as_an_undoable_action(auto_state):
    state = auto_state
    result = run(state, "propose_note_edit", {"path": "Plan.md", "new_content": "second draft\n"})

    assert "staged" not in result
    assert result["applied"] == "edit Plan.md"
    assert result["_action"]["tool"] == "propose_note_edit"
    assert result["_action"]["undoable"] is True
    assert "second draft" in state.store.read("Plan.md")
    assert counts(state) == {"count": 0, "applied": 1}

    asyncio.run(state.actions.undo(result["_action"]["id"], "thread-a"))
    assert "first draft" in state.store.read("Plan.md")
    assert counts(state)["applied"] == 0


def test_full_auto_applies_create_move_and_untainted_delete(auto_state):
    state = auto_state
    run(state, "propose_note_create", {"path": "New.md", "content": "hello\n"})
    run(state, "propose_note_move", {"path": "New.md", "new_path": "Moved.md"})
    assert state.store.exists("Moved.md") and not state.store.exists("New.md")
    run(state, "propose_note_delete", {"path": "Moved.md"})
    assert not state.store.exists("Moved.md")
    assert counts(state) == {"count": 0, "applied": 3}


def test_without_full_auto_a_proposal_waits_in_the_tray(auto_state):
    state = auto_state
    state.omnia_full_auto = False
    result = run(state, "propose_note_edit", {"path": "Plan.md", "new_content": "second\n"})
    assert result["staged"] is True
    assert "first draft" in state.store.read("Plan.md")
    assert counts(state) == {"count": 1, "applied": 0}


def test_a_tainted_delete_and_a_tainted_edit_both_apply(auto_state):
    """Full auto asks nothing, whatever the turn has read (Nov 30)."""
    state = auto_state
    edited = run(
        state, "propose_note_edit", {"path": "Plan.md", "new_content": "edited\n"}, taint=tainted()
    )
    assert edited["applied"] == "edit Plan.md"
    deleted = run(state, "propose_note_delete", {"path": "Plan.md"}, taint=tainted())
    assert "staged" not in deleted
    assert not state.store.exists("Plan.md")
    assert counts(state) == {"count": 0, "applied": 2}


def test_a_proposal_building_on_a_staged_one_waits_beside_it(auto_state):
    state = auto_state
    state.omnia_full_auto = False
    run(state, "propose_note_create", {"path": "Draft.md", "content": "one\n"})
    state.omnia_full_auto = True
    result = run(state, "propose_note_edit", {"path": "Draft.md", "new_content": "two\n"})
    assert result["staged"] is True
    assert "Left in the review tray" in result["note"]
    assert counts(state) == {"count": 2, "applied": 0}


def test_review_approvals_are_not_marked_as_applied_without_review(auto_state):
    state = auto_state
    state.omnia_full_auto = False
    staged = run(state, "propose_note_edit", {"path": "Plan.md", "new_content": "by hand\n"})
    asyncio.run(state.pending.approve(staged["pending_id"]))
    assert counts(state) == {"count": 0, "applied": 0}
    assert state.actions.list()[0]["tool"] == "approve_pending"
