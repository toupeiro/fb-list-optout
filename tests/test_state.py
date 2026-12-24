"""Unit tests for atomic checkpoint state persistence."""

from pathlib import Path

from fb_list_optout.state import OptOutState


def test_upsert_deduplicates_and_preserves_progress(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    state = OptOutState()
    added = state.upsert_discovered(["LeafFilter Gutter Protection", "Acme Corp", "  Acme   Corp  "])
    assert added == 2
    state.mark("LeafFilter Gutter Protection", "already_off", "disabled")
    state.save(state_path)

    reloaded = OptOutState.load(state_path)
    assert reloaded.advertisers["LeafFilter Gutter Protection"].status == "already_off"
    added_again = reloaded.upsert_discovered(["LeafFilter Gutter Protection", "New Brand"])
    assert added_again == 1
    assert reloaded.advertisers["LeafFilter Gutter Protection"].status == "already_off"
    assert reloaded.advertisers["New Brand"].status == "pending"


def test_reset_errors_and_counts(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    state = OptOutState()
    state.upsert_discovered(["A", "B", "C"])
    state.mark("A", "done", "ok")
    state.mark("B", "error", "timeout")
    state.save(state_path)

    assert state.counts() == {
        "pending": 1,
        "done": 1,
        "already_off": 0,
        "skipped": 0,
        "error": 1,
        "total": 3,
    }
    assert state.reset_errors() == 1
    assert len(state.pending()) == 2
    assert len(state.pending(name_filter="b")) == 1
