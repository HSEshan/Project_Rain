"""The agent guides name real files.

AGENTS.md, .claude/ and docs/ tell an agent where to look and which rules to
load for a file. A renamed file would leave them wrong without anything failing.
"""

import re
import subprocess
import unittest
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
GUIDES = [
    ROOT / "AGENTS.md",
    *sorted((ROOT / ".claude").glob("*/**/*.md")),
    ROOT / "docs/architecture.md",
    ROOT / "docs/working-with-agents.md",
]
# Written on each machine or kept private, so never in the repository
LOCAL = re.compile(
    r"(^|/)(\.env|Caddyfile|livekit\.yaml|STATUS\.md|[\w.]*\*?\.env|blog_site/|docs/plans/|docs/deploy/)$"
)
NAMED = re.compile(r"`([\w@.*-]*(?:/[\w@.*-]+)*/?)`")
SUFFIX = re.compile(r"\w\.(py|tsx?|md|ya?ml|json|sh|css|js|mjs|toml|html|tf|ini)$")


def tracked() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.splitlines()


class AgentDocsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.guides = [path for path in GUIDES if path.is_file()]
        if not cls.guides:
            raise unittest.SkipTest("no agent guides in this checkout")
        cls.files = tracked() + [path.relative_to(ROOT).as_posix() for path in cls.guides]
        cls.files.append(".claude/settings.json")

    def exists(self, name: str) -> bool:
        if name.endswith("/"):
            return any(f"/{name}" in f"/{file}" for file in self.files)
        return any(fnmatch(f"/{file}", f"*/{name}") for file in self.files)

    def test_every_file_named_in_a_guide_exists(self):
        for guide in self.guides:
            for name in sorted(set(NAMED.findall(guide.read_text(encoding="utf-8")))):
                a_path = SUFFIX.search(name) or (name.endswith("/") and "/" in name[:-1])
                if not a_path or name.startswith("/") or LOCAL.search(name):
                    continue
                with self.subTest(guide=guide.name, names=name):
                    self.assertTrue(self.exists(name.removeprefix("./")))

    def test_every_rule_loads_for_some_file(self):
        for guide in self.guides:
            head = re.match(r"---\n(.*?)\n---", guide.read_text(encoding="utf-8"), re.DOTALL)
            for glob in re.findall(r'^\s+- "(.+)"$', head.group(1) if head else "", re.MULTILINE):
                with self.subTest(guide=guide.name, glob=glob):
                    pattern = glob.replace("**/", "*").replace("**", "*")
                    self.assertTrue(any(fnmatch(file, pattern) for file in self.files))


if __name__ == "__main__":
    unittest.main()
