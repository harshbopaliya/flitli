"""flitli eval (#22): real tasks, checked in the folder afterwards. Offline:
the dry run replays each task's scripted steps, and a fake model that only
says "done" shows the checks catch a task that wasn't done."""

from __future__ import annotations

import re
from pathlib import Path

from flitli import cli, evals
from flitli.config import load
from flitli.llm import Fake


def test_the_suite_has_10_tasks_in_10_languages_with_names_kept():
    tasks, langs = evals.load_suite()
    assert len(tasks) == 10 and len(langs) == 10 and len({t.name for t in tasks}) == 10
    for task in tasks:
        assert set(task.text) == set(langs), task.name
        # file names, folder names and quoted text stay as they are in every language
        kept = set(re.findall(r'"[^"]+"|[A-Za-z]+\.[a-z]{2,4}\b|\b[A-Z][A-Za-z]+\b', task.text["en"])) - {
            "Make", "Create", "Rename", "Move", "How", "Write", "Put", "Which", "JPG", "PDF", "CSV"}
        for lang, text in task.text.items():
            missing = [k for k in kept if k not in text]
            assert not missing, (task.name, lang, missing)


def test_every_task_passes_its_own_scripted_steps():
    tasks, _ = evals.load_suite()
    results = evals.run_suite(load(), ["fake:dry-run"], tasks, ["en", "hi"], dry_run=True)
    assert len(results) == 20
    failed = [(r.task, r.language, r.why) for r in results if not r.passed]
    assert failed == []


def test_saying_done_is_not_enough():
    tasks, _ = evals.load_suite()
    lazy = lambda spec, task: Fake(replies=['done "All done!"'])  # noqa: E731
    results = evals.run_suite(load(), ["lazy:model"], tasks, ["ta"], model_factory=lazy)
    assert not any(r.passed for r in results)
    why = {r.task: r.why for r in results}
    assert why["make-folder"] == "no folder Reports"
    assert "new.txt" in why["rename"] and "old.txt is still there" in why["rename"]
    assert "PDFs/bill.pdf" in why["move-pdfs"]
    assert "doesn't say 4" in why["count-photos"]
    assert "photos.zip is not a zip file" in why["zip-folder"]
    summary = evals.summarize(results)["lazy:model"]
    assert summary["passed"] == 0 and summary["said_done_but_wrong"] == 10
    assert "| `lazy:model` | 0/10 (0%) | 10 |" in evals.table(results)


def test_answers_in_indian_digits_and_words_count():
    assert evals._said("कुल ४ फ़ोटो हैं", ["4"])
    assert evals._said("மொத்தம் நான்கு படங்கள்", ["4", "நான்கு"])
    assert evals._said("There are 4.", ["4"])
    assert not evals._said("There are 14 photos.", ["4"])
    assert not evals._said("There are 5 photos.", ["4"])


def test_csv_and_copy_checks(tmp_path):
    (tmp_path / "marks.csv").write_text("Name, Marks\nAsha, 90\n", encoding="utf-8")
    rules = {"csv": {"marks.csv": {"header": ["name", "marks"], "row": ["Asha", "90"]}}}
    assert evals.check(tmp_path, rules, "") == ""
    (tmp_path / "marks.csv").write_text("name,marks\nAsha,80\n", encoding="utf-8")
    assert "no row Asha, 90" in evals.check(tmp_path, rules, "")
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    (tmp_path / "b.txt").write_text("y", encoding="utf-8")
    assert evals.check(tmp_path, {"same": [["a.txt", "b.txt"]]}, "") == "b.txt is not a copy of a.txt"


def test_questions_get_yes_only_inside_the_sandbox(tmp_path):
    box = tmp_path / "t1"
    box.mkdir()
    inside = str(box / "old.txt")
    assert evals.sandbox_safe(f"Replace the file {inside}?", box)
    assert evals.sandbox_safe("This command deletes files:\n  Remove-Item old.txt\nRun it?", box)
    assert not evals.sandbox_safe(f"Replace the file {tmp_path / 'other.txt'}?", box)
    assert not evals.sandbox_safe("Delete C:\\Users\\me\\Documents\\x.txt?", box)
    assert not evals.sandbox_safe("This command deletes files:\n  rm -rf ~/Documents\nRun it?", box)
    assert not evals.sandbox_safe("This app command installs software:\n  app winget install vlc\nRun it?", box)
    assert not evals.sandbox_safe("This command downloads: curl -o x https://example.com", box)


def test_flitli_eval_dry_run_writes_the_benchmarks_page(tmp_path, capsys):
    page = tmp_path / "BENCHMARKS.md"
    out = tmp_path / "results.json"
    assert cli.main(["eval", "--dry-run", "--task", "rename", "--task", "count-photos", "--language", "gu",
                     "--markdown", str(page), "-o", str(out)]) == 0
    text = capsys.readouterr().out
    assert "pass  fake:dry-run  rename [gu]" in text and "2/2 (100%)" in text
    md = page.read_text(encoding="utf-8")
    assert md.startswith("# Benchmarks") and "This is a dry run" in md and "| gu | 2/2 |" in md
    assert '"passed": true' in out.read_text(encoding="utf-8")
    assert cli.main(["eval", "--dry-run", "--task", "nope"]) == 2


def test_suite_file_paths_are_relative(tmp_path):
    tasks, _ = evals.load_suite()
    for task in tasks:
        for rel in task.setup:
            assert not Path(rel).is_absolute() and ".." not in rel
