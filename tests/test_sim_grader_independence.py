"""AMENDMENT A1 wired (2026-07-25, panel finding ENG#3): the sim's grader
must run on a DIFFERENT model family than the parser, or it blesses the
parser's own blind spots. Before this, grader model == config.claude.model
== the parser's model."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_grader_model_differs_from_parser_model_by_default():
    src = open(os.path.join(os.path.dirname(__file__), '..',
                            'sim_september.py')).read()
    # The grader resolves its own model (Opus-class default, config
    # overridable) and grade_batch is called with grader_model, never the
    # parser's `model`.
    assert "sim_grader_model" in src
    assert "claude-opus-4-8" in src
    assert "grade_batch(chunk, grader_model)" in src
    assert "grade_batch(chunk, model)" not in src
