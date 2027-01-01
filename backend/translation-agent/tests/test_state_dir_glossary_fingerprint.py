from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

REPO_SCRIPTS_ROOT = Path(__file__).resolve().parents[2] / "scripts"
if str(REPO_SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_SCRIPTS_ROOT))

from retainpdf_translation_agent import BlockInput
from retainpdf_translation_agent import PageInput
from retainpdf_translation_agent_engine.agent_flow import STATE_FINGERPRINT
from retainpdf_translation_agent_engine.agent_flow import _prepare_state_dir


def _sample_pages() -> list[PageInput]:
    return [
        PageInput(
            page_label="1",
            blocks=[BlockInput(id="p001-b001", cls="paragraph", text="Hartree-Fock method converges.", translate=True)],
        )
    ]


def test_prepare_state_dir_invalidates_checkpoint_when_glossary_entries_change(tmp_path: Path) -> None:
    state_dir = tmp_path / "agent-state"
    pages = _sample_pages()
    g1 = [SimpleNamespace(source="Hartree-Fock", target="哈特里-福克", level="canonical", action="translate", match_mode="exact", context="")]
    g2 = [SimpleNamespace(source="Hartree-Fock", target="Hartree-Fock", level="preserve", action="preserve", match_mode="exact", context="")]

    _prepare_state_dir(state_dir, pages, "model-a", glossary_entries=g1)
    marker = state_dir / "checkpoint.txt"
    marker.write_text("saved-progress", encoding="utf-8")

    # Identical glossary preserves checkpoint
    _prepare_state_dir(state_dir, pages, "model-a", glossary_entries=list(g1))
    assert marker.exists()
    assert (state_dir / STATE_FINGERPRINT).is_file()

    # Changed glossary invalidates and resets state_dir
    _prepare_state_dir(state_dir, pages, "model-a", glossary_entries=g2)
    assert not marker.exists()
    assert (state_dir / STATE_FINGERPRINT).is_file()
