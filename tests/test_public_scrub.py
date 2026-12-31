"""agent-engines is a public repository (the board's docs/engines.md, "Phase B"). This test fails when a file in it carries
an obvious personal path, a credential, an e-mail address, the owner's account or repository name, an internal host
name or the name of a hosting provider. The provider names are kept here only as truncated SHA-256 digests, so this
test carries no such literal either. It catches obvious leaks, not every private idea: read the diff by eye as well.
Run:  python -I tests/test_public_scrub.py"""

import hashlib
import pathlib
import re
import unittest

HERE = pathlib.Path(__file__).resolve().parent.parent
# every text file that ships or that the repository shows; LICENSE names the copyright holder by design
SCANNED = sorted(
    p
    for pattern in ("src/**/*.py", "src/**/*.typed", "tests/**/*.py", "*.md", "*.toml", ".github/**/*.yml", ".git*")
    for p in HERE.glob(pattern)
    if p.is_file()
)

CHECKS = {
    "a user's home folder on Windows": re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+(?!person\b|<)[^\\/\s\"']+", re.I),
    "a user's home folder on Linux or macOS": re.compile(r"(?<![\w.~])/(?:home|Users)/(?!person\b|<|\.\.\.)[\w.-]+"),
    "the root user's home": re.compile(r"(?<![\w.~])/ro" + "ot/"),
    "a credential": re.compile(
        r"\b(?:ghp_|gho_|ghs_|github_pat_|sk-ant-|sk-proj-|xox[abpr]-|AKIA|AIza)[A-Za-z0-9_-]{8,}"
        r"|\bsk-[A-Za-z0-9]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
        r"|\bBearer\s+[A-Za-z0-9._~+/=-]{24,}"
    ),
    "an e-mail address": re.compile(r"\b[\w.+-]+@(?!example\.(?:com|org)\b)[\w-]+\.(?:com|org|net|io|de|ch|ai|dev)\b"),
    "the owner's account or repository name": re.compile("osn" + "ova|enterprise" + "ai", re.I),
    "an internal host name": re.compile(r"\b[\w-]+\.(?:internal|corp|lan|local)\b(?<!localhost\.local)"),
}

# sha256(name)[:16] of hosting providers' names, lower case
PROVIDERS = frozenset(
    {
        "294aa8d75483b833",
        "042e9398f2cc8902",
        "200e997d97c7a78a",
        "439fc2dcdf5d69fa",
        "9790b8f4a5994bc8",
        "68a5bbea9518e7e2",
        "7d1507284a5757ca",
        "7c10d15b2908f69e",
        "79f43c3b9c23fbdf",
        "3347d0bdd97e6df8",
        "ec5df277195755d8",
        "58465a6f6cb16f27",
        "9d3508a8484ee252",
        "acbe5993eb7b1715",
        "645e3597571c5c8b",
        "ec61bcb4e4f93d6f",
        "fefaa42da40ecf93",
        "738e22f0acab814c",
        "a3c4d61dbebabbaf",
        "19eda5e2da7b4252",
        "87b0048667befa56",
        "cfe79b2740e9cb40",
        "79fbe4ba398c29cb",
        "047364b9be67f665",
        "5a5c07672a4efaf6",
        "33184048a238e8f5",
    }
)
WORD = re.compile(r"[a-z0-9]+")


def digest(word: str) -> str:
    return hashlib.sha256(word.encode()).hexdigest()[:16]


def leaks(text: str, providers: frozenset[str] = PROVIDERS) -> list[str]:
    """What in the text one of the checks names, as 'what: match'. providers: the digests of the names to refuse."""
    found = []
    for n, line in enumerate(text.splitlines(), 1):
        for what, rx in CHECKS.items():
            m = rx.search(line)
            if m:
                found.append(f"{n}: {what}: {m.group(0)!r}")
        found += [f"{n}: a hosting provider's name" for w in WORD.findall(line.lower()) if digest(w) in providers]
    return found


class TheRepositoryIsScrubbed(unittest.TestCase):
    def test_there_are_files_to_check(self) -> None:
        names = {p.relative_to(HERE).as_posix() for p in SCANNED}
        self.assertGreaterEqual(len([n for n in names if n.startswith("src/agent_engines/")]), 22)
        for must in ("README.md", "pyproject.toml", ".github/workflows/ci.yml", "tests/test_public_scrub.py"):
            self.assertIn(must, names)

    def test_no_personal_paths_tokens_names_hosts_or_providers(self) -> None:
        found = []
        for path in SCANNED:
            for leak in leaks(path.read_text(encoding="utf-8")):
                found.append(f"{path.relative_to(HERE).as_posix()}:{leak}")
        self.assertEqual(found, [], "\n".join(found))

    def test_the_checks_catch_what_they_name(self) -> None:
        samples = {
            "a user's home folder on Windows": "C:" + "\\" + "Users" + "\\" + "alice\\x",
            "a user's home folder on Linux or macOS": "/ho" + "me/alice/x",
            "the root user's home": "/ro" + "ot/.config",
            "a credential": "ghp_" + "a" * 20,
            "an e-mail address": "alice@" + "corp-mail.com",
            "the owner's account or repository name": "Osn" + "ova-x",
            "an internal host name": "build" + ".corp",
        }
        for what, text in samples.items():
            with self.subTest(what):
                self.assertTrue(CHECKS[what].search(text))
        self.assertFalse(
            CHECKS["a user's home folder on Windows"].search("C:" + "\\" + "Users" + "\\" + "person\\.codex")
        )
        self.assertFalse(CHECKS["an e-mail address"].search("someone@" + "example.com"))
        stand_in = frozenset({digest("zzqhostco")})  # a made-up provider name, checked through its digest only
        self.assertTrue(leaks("deployed on ZZQHostCo today", stand_in))
        self.assertFalse(leaks("deployed on ZZQHostCo today"))
        self.assertFalse(leaks("a plain sentence about agents"))
        self.assertTrue(all(len(d) == 16 for d in PROVIDERS))


if __name__ == "__main__":
    unittest.main()
