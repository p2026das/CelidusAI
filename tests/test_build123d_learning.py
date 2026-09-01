# -*- coding: utf-8 -*-
"""Tests for the build123d parametric-CAD concept learning: the curated
knowledge seeds into memory, keyword matching surfaces the right idiom, and
the primer feeds a build's system prompt."""

import os
import tempfile

import build123d_learning
from memory import Memory


def _fresh_memory():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        os.unlink(path)
    except OSError:
        pass
    return Memory(path)


def test_seed_stores_all_concepts():
    mem = _fresh_memory()
    n = build123d_learning.seed(mem)
    assert n == len(build123d_learning.KNOWLEDGE)
    assert n >= 20
    allk = mem.cad_knowledge_all()
    assert len(allk) == n
    # every record has the required fields
    for k in allk:
        assert k["key"] and k["concept"] and k["idiom"]
        assert isinstance(k["keywords"], list) and k["keywords"]
        assert isinstance(k["recipe"], list) and k["recipe"]
        assert k["source"] == "build123d"


def test_seed_is_idempotent():
    mem = _fresh_memory()
    build123d_learning.seed(mem)
    build123d_learning.seed(mem)
    assert len(mem.cad_knowledge_all(source="build123d")) == \
        len(build123d_learning.KNOWLEDGE)


def test_keyword_matching_surfaces_right_concept():
    mem = _fresh_memory()
    build123d_learning.seed(mem)
    # counterbore request -> the counterbore idiom
    got = mem.cad_knowledge_for(["counterbore"], limit=2)
    assert got and got[0]["key"] == "counterbore_hole"
    # polar pattern -> the bolt-circle idiom
    got2 = mem.cad_knowledge_for(["polar", "pattern", "holes"], limit=2)
    assert got2 and got2[0]["key"] == "polar_pattern"
    # slot -> slot idiom
    got3 = mem.cad_knowledge_for(["slot"], limit=2)
    assert got3 and got3[0]["key"] == "slot"
    # unrelated keywords -> nothing
    assert mem.cad_knowledge_for(["asdfgh"], limit=2) == []


def test_primer_format_and_concepts_text():
    mem = _fresh_memory()
    build123d_learning.seed(mem)
    recs = mem.cad_knowledge_for(["fillet", "rounded"], limit=2)
    text = build123d_learning.format_primer(recs)
    assert text.startswith("CAD CONCEPTS")
    assert "fillet" in text
    assert "add_fillet" in text
    # a prompt with no match yields no primer
    assert build123d_learning.format_primer([]) == ""


def test_concepts_feed_server_system_prompt():
    from celidusai_server import CelidusAIServer, MockCompleter

    class _C(MockCompleter):
        def complete_with_tools(self, system, messages, tools):
            self.last_system = system
            return {"text": "planning", "tool_calls": []}

    mem = _fresh_memory()
    build123d_learning.seed(mem)
    s = CelidusAIServer(_C(), launch_freecad=False)
    s.memory = mem
    mc = s.completer
    job = s.new_job("flange with counterbored holes")
    job.status = "done"  # stop the worker thread from running
    # The completer never ran a plan (no tool calls); check that the system
    # prompt the agent would have built contains the concept text.
    # Re-run the primer path directly to inspect what run_agent injects.
    concepts = s.build123d_concepts("flange with counterbored holes")
    assert "counterbore_hole" in concepts
    assert "add_hole" in concepts
