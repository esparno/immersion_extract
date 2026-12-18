"""The test files are split into groups in the CI workflow; none may be left out or repeated."""

import re
import unittest

from helpers import ROOT

WORKFLOW = ROOT / ".github" / "workflows" / "tests.yml"


def grouped_modules():
    """Every test module the workflow runs, with repeats kept, from its `modules:` lines."""
    text = WORKFLOW.read_text(encoding="utf-8")
    return [
        name for line in re.findall(r"^\s*modules:\s*(.+)$", text, re.M) for name in line.split()
    ]


class WorkflowGroupTests(unittest.TestCase):
    def test_every_test_file_is_in_exactly_one_ci_group(self):
        tests = ROOT / "tests"
        on_disk = sorted(
            ".".join(path.relative_to(tests).with_suffix("").parts)
            for path in tests.rglob("test_*.py")
        )
        listed = grouped_modules()

        self.assertEqual(sorted(set(listed) - set(on_disk)), [], "listed but there is no such file")
        self.assertEqual(sorted(set(on_disk) - set(listed)), [], "not in any CI group")
        repeated = sorted({name for name in listed if listed.count(name) > 1})
        self.assertEqual(repeated, [], "in more than one CI group")

    def test_there_are_groups_to_check(self):
        self.assertGreaterEqual(len(grouped_modules()), 20)


if __name__ == "__main__":
    unittest.main()
