"""
The plugin skill's references/components.md (authoring) and references/scoring.md (scoring)
copy the server's prompts so Claude can explain and steer them. These tests fail when the copy and the code drift apart.

Both directions are checked, with whitespace normalised (the reference wraps lines differently):
- every fixed piece of text in a server prompt appears in the reference;
- every fixed prompt line in the reference's code blocks appears in a server prompt.
Placeholders ({...} in the reference, f-string fields in the code) are not compared.
"""

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
REFERENCE_DIR = (
    ROOT / "plugin/skillwell-conversational-simulations/skills/skillwell-conversational-simulations/references"
)
REFERENCES = [REFERENCE_DIR / "components.md", REFERENCE_DIR / "scoring.md"]


def _reference_text() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in REFERENCES)

# Where the prompts live: file -> (variables assigned prompt text, functions whose return value is prompt text)
PROMPT_SOURCES = {
    "simulation_builder.py": ({"prompt", "_lang_briefing", "hint_line", "goal_line"}, {"_write_in", "speak_rule"}),
    "analysis.py": ({"prompt"}, {"_reply_in"}),
    "service.py": (set(), {"heygen_prompt"}),
}

FIELD = "\x00"  # stands in for an f-string field


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _strings(node: ast.AST) -> list[str]:
    """Literal text of every string in an expression, f-string fields replaced by FIELD."""
    found = []
    for child in ast.walk(node):
        if isinstance(child, ast.JoinedStr):
            found.append(
                "".join(v.value if isinstance(v, ast.Constant) else FIELD for v in child.values)
            )
        elif isinstance(child, ast.Constant) and isinstance(child.value, str):
            found.append(child.value)
    return found


def _source_prompts() -> list[str]:
    prompts = []
    for filename, (variables, functions) in PROMPT_SOURCES.items():
        tree = ast.parse((ROOT / filename).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id in variables for t in node.targets
            ):
                prompts += _strings(node.value)
            elif isinstance(node, ast.FunctionDef) and node.name in functions:
                for ret in ast.walk(node):
                    if isinstance(ret, ast.Return) and ret.value is not None:
                        prompts += _strings(ret.value)
    return [p for p in prompts if p.strip()]


def _source_fragments() -> list[str]:
    """Fixed text between f-string fields, split per line; trivial bits (quotes, punctuation) skipped."""
    fragments = set()
    for prompt in _source_prompts():
        for piece in prompt.split(FIELD):
            for line in piece.splitlines():
                if len(_norm(line)) >= 4:
                    fragments.add(_norm(line))
    return sorted(fragments)


def _reference_prompt_lines() -> list[str]:
    """Lines of the reference's code blocks that are copied verbatim: no placeholders, no [conditional notes]."""
    text = _reference_text()
    lines = []
    for block in re.findall(r"```\n(.*?)```", text, re.S):
        in_note = False
        for line in block.splitlines():
            stripped = line.strip()
            if stripped.startswith("["):
                in_note = True
            if not in_note and stripped and "{" not in stripped and stripped != "...":
                lines.append(_norm(stripped))
            if stripped.endswith("]"):
                in_note = False
    return lines


def test_prompt_sources_found():
    # Guards the test itself: if prompts move or are renamed, update PROMPT_SOURCES.
    assert len(_source_prompts()) >= 10
    assert len(_reference_prompt_lines()) >= 50


@pytest.mark.parametrize("fragment", _source_fragments())
def test_server_prompt_text_is_in_plugin_reference(fragment):
    reference = _norm(_reference_text())
    assert fragment in reference, (
        "A server prompt has text the plugin reference doesn't. Update "
        "plugin/.../references/ (components.md or scoring.md) to match the code."
    )


@pytest.mark.parametrize("line", _reference_prompt_lines())
def test_plugin_reference_line_is_in_a_server_prompt(line):
    corpus = _norm(" ".join(p.replace(FIELD, " ") for p in _source_prompts()))
    assert line in corpus, (
        "The plugin reference quotes prompt text the server no longer has. Update "
        "plugin/.../references/ (components.md or scoring.md) to match the code."
    )
